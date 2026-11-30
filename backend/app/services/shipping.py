"""巡展物流领域服务：批量交件封箱、车次装车回执、迟到回执、空柜提领与补发转单。

领域不变量（状态流转只允许在本服务内修改）：
1. 未验件藏品只能落在候装柜，不得移到已出库（装车前强制验件闸门）。
2. 一件藏品在还回库房前只能落在一张实际装车回执上（已装车未返库件禁止再次提领/装车）。
3. 调给下一班车的待装作品不带走已装车件的封箱记录与原到站信息：补发生成全新封箱单号与到站。
4. 原柜未释放前，空柜提领请求不能装车（须等原柜释放）。
5. 清单回执超时后可再送一次原清单（补发），同一藏品最终只随一辆车离场。
"""
from __future__ import annotations

from typing import Any

from app.store import store

# 封箱清单（批次出库单）整体状态
SHIPMENT_STATUSES = ["候装", "部分装车", "已装车", "回执超时", "已转单", "已结清"]
# 单件藏品的物流位置
ITEM_STATUSES = ["候装柜", "已出库", "返库", "转单"]
# 单件的装车回执状态
RECEIPT_STATUSES = ["", "回执迟到", "已签收"]


class ShippingService:
    """巡展工作台的批量交件与车次回执领域服务（不走通用资源路由）。"""

    TRIP_TABLE = "trips"
    SHIPMENT_TABLE = "shipments"

    # ----------------------------- 查询 -----------------------------

    def overview(self) -> dict[str, Any]:
        trips = store.logistics_rows(self.TRIP_TABLE)
        shipments = store.logistics_rows(self.SHIPMENT_TABLE)
        items = [item for ship in shipments for item in ship.get("items", [])]
        # 柜位占用：仍占用柜位的件 = 候装柜或已出库（返库/转单已释放柜位）。
        def occupied(trip_id: int) -> int:
            return sum(
                1
                for ship in shipments
                if ship.get("trip_id") == trip_id
                for item in ship.get("items", [])
                if item.get("状态") in ("候装柜", "已出库")
            )

        trip_cards = []
        for trip in trips:
            used = occupied(int(trip["id"]))
            trip_cards.append({
                **trip,
                "已占柜位": used,
                "空柜数": max(0, int(trip["柜位数"]) - used),
                "items": [
                    item for ship in shipments
                    if ship.get("trip_id") == trip["id"]
                    for item in ship.get("items", [])
                    if item.get("状态") in ("候装柜", "已出库")
                ],
            })
        return {
            "trips": trip_cards,
            "shipments": shipments,
            "counters": {
                "封箱清单数": len(shipments),
                "候装件": sum(1 for i in items if i.get("状态") == "候装柜"),
                "已出库件": sum(1 for i in items if i.get("状态") == "已出库"),
                "返库件": sum(1 for i in items if i.get("状态") == "返库"),
                "回执迟到件": sum(1 for i in items if i.get("receipt_status") == "回执迟到"),
            },
        }

    def loading_list(self) -> list[dict[str, Any]]:
        """作品收录的装车列表：每件藏品当前的物流位置、柜位与回执。"""
        shipments = store.logistics_rows(self.SHIPMENT_TABLE)
        result = []
        for ship in shipments:
            for item in ship.get("items", []):
                result.append({
                    "artifact_id": item["artifact_id"],
                    "作品名称": item.get("作品名称"),
                    "封箱单号": ship.get("封箱单号"),
                    "批次出库回执": ship.get("批次出库回执"),
                    "车次回执": item.get("trip_receipt") or "",
                    "历史车次回执": item.get("last_trip_receipt") or "",
                    "车次编号": ship.get("车次编号") or "",
                    "柜号": item.get("cabinet_no") or "",
                    "到站": ship.get("到站"),
                    "状态": item.get("状态"),
                    "已验件": bool(item.get("inspected")),
                    "receipt_status": item.get("receipt_status", ""),
                    "shipment_id": ship["id"],
                })
        return result

    # ----------------------------- 工具 -----------------------------

    @staticmethod
    def _next_id(rows: list[dict[str, Any]]) -> int:
        return max((int(r.get("id", 0)) for r in rows), default=0) + 1

    @staticmethod
    def _find(rows: list[dict[str, Any]], row_id: int) -> dict[str, Any] | None:
        return next((r for r in rows if int(r["id"]) == int(row_id)), None)

    @staticmethod
    def _find_item(shipments: list[dict[str, Any]], shipment_id: int,
                   artifact_id: int) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        ship = next((s for s in shipments if int(s["id"]) == int(shipment_id)), None)
        if ship is None:
            return None, None
        item = next((i for i in ship.get("items", [])
                     if int(i["artifact_id"]) == int(artifact_id)), None)
        return ship, item

    def _active_item(self, shipments: list[dict[str, Any]],
                     artifact_id: int) -> dict[str, Any] | None:
        """藏品当前未结清（候装柜/已出库）的物流条目；返库/转单不再占锁。"""
        for ship in shipments:
            for item in ship.get("items", []):
                if int(item["artifact_id"]) == int(artifact_id) \
                        and item.get("状态") in ("候装柜", "已出库"):
                    return item
        return None

    @staticmethod
    def _occupied_count(shipments: list[dict[str, Any]], trip_id: int) -> int:
        return sum(
            1
            for ship in shipments
            if ship.get("trip_id") == trip_id
            for item in ship.get("items", [])
            if item.get("状态") in ("候装柜", "已出库")
        )

    @staticmethod
    def _sync_shipment_status(ship: dict[str, Any]) -> None:
        """根据条目状态回算封箱清单整体状态（已转单/回执超时为外部设定，满足条件才覆盖）。"""
        if ship.get("状态") == "已转单":
            return
        statuses = [i.get("状态") for i in ship.get("items", [])]
        if not statuses:
            return
        # 没有任何候装/在途件（全部返库或转单）→ 清单结清
        if not any(s in ("候装柜", "已出库") for s in statuses):
            ship["状态"] = "已结清"
            return
        # 仍有未结清件时保留回执超时标记
        if ship.get("状态") == "回执超时":
            return
        if any(s == "已出库" for s in statuses) and any(s == "候装柜" for s in statuses):
            ship["状态"] = "部分装车"
        elif statuses and all(s == "已出库" for s in statuses):
            ship["状态"] = "已装车"
        else:
            ship["状态"] = "候装"

    @staticmethod
    def _stamp_artifact(artifact_id: int, **changes: Any) -> None:
        with store.edit("artifact"):
            artifact = store.find("artifact", artifact_id)
            if artifact is not None:
                artifact.update(changes)

    # ----------------------------- 1. 批量交件（封箱清单） -----------------------------

    def batch_outbound(self, payload: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        artifact_ids = payload.get("artifact_ids") or []
        trip_id = payload.get("trip_id")
        if not isinstance(artifact_ids, list) or not artifact_ids:
            return None, "请至少勾选一件已排定作品"
        try:
            artifact_ids = [int(a) for a in artifact_ids]
        except (TypeError, ValueError):
            return None, "作品标识不合法"
        if len(artifact_ids) != len(set(artifact_ids)):
            return None, "同一件作品在一张封箱清单上不能重复出现"
        if trip_id is None:
            return None, "缺少车次，无法生成封箱清单"
        trip_id = int(trip_id)

        with store.edit_logistics(self.SHIPMENT_TABLE) as shipments:
            trips = store.logistics_rows(self.TRIP_TABLE)
            trip = self._find(trips, trip_id)
            if trip is None:
                return None, f"车次 {trip_id} 不存在"
            if trip.get("状态") == "已发车":
                return None, f"车次 {trip.get('车次编号')} 已发车，不能再交件"

            # 柜位容量（按仍占用柜位的件计算）
            free = int(trip["柜位数"]) - self._occupied_count(shipments, trip_id)
            if free < len(artifact_ids):
                return None, (
                    f"车次 {trip.get('车次编号')} 仅剩 {free} 个空柜，"
                    f"本次勾选 {len(artifact_ids)} 件，柜位不足"
                )

            items: list[dict[str, Any]] = []
            for aid in artifact_ids:
                artifact = store.find("artifact", aid)
                if artifact is None:
                    return None, f"作品 {aid} 不存在，不能交件"
                # 已排定：存在关联该作品的展览排期
                if not store.cross_exists("exhibition", "artifact_id", aid):
                    return None, f"作品 {artifact.get('作品名称', aid)} 尚未排定展览，不能批量交件"
                # 一件藏品在还回库房前只能落在一张实际装车回执/一条未结清物流上
                if self._active_item(shipments, aid) is not None:
                    return None, (
                        f"作品 {artifact.get('作品名称', aid)} 已有未结清的出库记录，"
                        "返库前不能再次交件"
                    )
                items.append({
                    "artifact_id": aid,
                    "作品名称": artifact.get("作品名称"),
                    "状态": "候装柜",
                    "inspected": bool(artifact.get("artifact_status_verified")),
                    "cabinet_no": None,
                    "trip_receipt": None,
                    "receipt_status": "",
                })

            # 分配柜位：取该车次未被占用的柜号
            used_cabinets = {
                i.get("cabinet_no")
                for ship in shipments if ship.get("trip_id") == trip_id
                for i in ship.get("items", [])
                if i.get("状态") in ("候装柜", "已出库") and i.get("cabinet_no")
            }
            for item in items:
                for no in range(1, int(trip["柜位数"]) + 1):
                    if no not in used_cabinets:
                        item["cabinet_no"] = no
                        used_cabinets.add(no)
                        break

            shipment_id = self._next_id(shipments)
            seal_no = f"SEAL-{shipment_id:04d}"
            batch_receipt = f"BATCH-{shipment_id:04d}"
            shipment = {
                "id": shipment_id,
                "封箱单号": seal_no,
                "批次出库回执": batch_receipt,
                "trip_id": trip_id,
                "车次编号": trip.get("车次编号"),
                "到站": payload.get("到站") or trip.get("目的地"),
                "状态": "候装",
                "resend_count": 0,
                "items": items,
            }
            shipments.append(shipment)

        # 逐件关联批次出库回执，写入作品收录（在物流事务之外顺序提交）
        for aid in artifact_ids:
            self._stamp_artifact(
                aid,
                batch_outbound_receipt=batch_receipt,
                logistics_state="候装柜",
                trip_receipt=None,
            )
        return shipment, f"封箱清单 {seal_no} 已办结，批次出库回执 {batch_receipt}"

    # ----------------------------- 2. 验件 -----------------------------

    def inspect_item(self, shipment_id: int, artifact_id: int) -> tuple[dict[str, Any] | None, str]:
        artifact_id = int(artifact_id)
        with store.edit_logistics(self.SHIPMENT_TABLE) as shipments:
            ship, item = self._find_item(shipments, shipment_id, artifact_id)
            if item is None:
                return None, "封箱清单或藏品条目不存在"
            if item.get("状态") == "已出库":
                return None, "藏品已出库，无需重复验件"
            item["inspected"] = True
        self._stamp_artifact(artifact_id, artifact_status_verified=True)
        return item, "验件完成，藏品具备出库条件"

    # ----------------------------- 3. 装车（取得车次回执） -----------------------------

    def load_item(self, shipment_id: int, artifact_id: int) -> tuple[dict[str, Any] | None, str]:
        artifact_id = int(artifact_id)
        with store.edit_logistics(self.SHIPMENT_TABLE) as shipments:
            ship, item = self._find_item(shipments, shipment_id, artifact_id)
            if item is None:
                return None, "封箱清单或藏品条目不存在"
            # 不变量 1：未验件不能从候装柜移到已出库
            if not item.get("inspected"):
                return None, "藏品尚未验件，不能从候装柜移到已出库"
            if item.get("状态") == "已出库":
                return None, "藏品已在装车回执上，不能重复装车"
            # 不变量 2：已有实际装车回执且未返库的件，禁止再上一张回执
            active = self._active_item(shipments, artifact_id)
            if active is not None and active is not item and active.get("trip_receipt"):
                return None, "藏品已落在一张实际装车回执上，返库前不能换车"

            trip = self._find(store.logistics_rows(self.TRIP_TABLE), ship["trip_id"])
            if trip is not None and trip.get("状态") == "已发车":
                return None, f"车次 {trip.get('车次编号')} 已发车，不能再装车"

            receipt_no = f"TRIP-RCPT-{ship['trip_id']:02d}-{artifact_id:04d}"
            item["状态"] = "已出库"
            item["trip_receipt"] = receipt_no
            item["receipt_status"] = "已签收"
            self._sync_shipment_status(ship)
            snapshot = {"receipt": receipt_no, "封箱单号": ship["封箱单号"],
                        "车次编号": ship["车次编号"], "到站": ship["到站"]}

        self._stamp_artifact(
            artifact_id, logistics_state="已出库", trip_receipt=snapshot["receipt"])
        return snapshot, f"装车完成，车次回执 {snapshot['receipt']}"

    # ----------------------------- 4. 原清单装车回执迟到 -----------------------------

    def mark_receipt_late(self, shipment_id: int,
                          artifact_id: int) -> tuple[dict[str, Any] | None, str]:
        artifact_id = int(artifact_id)
        with store.edit_logistics(self.SHIPMENT_TABLE) as shipments:
            ship, item = self._find_item(shipments, shipment_id, artifact_id)
            if item is None:
                return None, "封箱清单或藏品条目不存在"
            if item.get("状态") == "已出库":
                return None, "藏品已实际装车并取得回执，不能再标记回执迟到"
            if not item.get("inspected"):
                return None, "藏品尚未验件，先完成验件再处理回执"
            # 仍占原柜、仍在候装，但回执迟到：不产生实际装车回执
            item["receipt_status"] = "回执迟到"
            item["trip_receipt"] = None
            if ship.get("状态") != "回执超时":
                ship["状态"] = "部分装车" if any(
                    i.get("状态") == "已出库" for i in ship["items"]) else "候装"
            late = {"封箱单号": ship["封箱单号"], "车次编号": ship["车次编号"],
                    "cabinet_no": item.get("cabinet_no"), "到站": ship["到站"]}
        self._stamp_artifact(artifact_id, logistics_state="候装柜", trip_receipt=None)
        return late, "原清单装车回执迟到，藏品留在原车次候装柜，未生成实际装车回执"

    # ----------------------------- 5. 空柜提领请求 -----------------------------

    def pickup_request(self, payload: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        artifact_id = int(payload.get("artifact_id"))
        trip_id = int(payload.get("trip_id"))
        new_destination = (payload.get("到站") or "").strip()

        with store.edit_logistics(self.SHIPMENT_TABLE) as shipments:
            trips = store.logistics_rows(self.TRIP_TABLE)
            target_trip = self._find(trips, trip_id)
            if target_trip is None:
                return None, f"车次 {trip_id} 不存在"
            if target_trip.get("状态") == "已发车":
                return None, f"车次 {target_trip.get('车次编号')} 已发车，不能再提领"

            active = self._active_item(shipments, artifact_id)
            artifact = store.find("artifact", artifact_id)
            name = artifact.get("作品名称", artifact_id) if artifact else artifact_id
            if active is None:
                return None, f"作品 {name} 没有未结清的待装记录，无需提领"
            # 不变量 2：已取得实际装车回执（已出库）的件不能再提领
            if active.get("状态") == "已出库" and active.get("trip_receipt"):
                return None, (
                    f"作品 {name} 已随车次回执 {active['trip_receipt']} 实际装车，"
                    "一件藏品返库前只能落在一张实际装车回执上"
                )
            # 不变量 1：未验件不能提领出库
            if not active.get("inspected"):
                return None, f"作品 {name} 尚未验件，不能从候装柜移到已出库"

            old_ship = next(s for s in shipments
                            for i in s.get("items", []) if i is active)
            # 不变量 4：原柜仍被占用（候装柜）→ 必须等原柜释放，司机不能装车
            if active.get("状态") == "候装柜" and active.get("cabinet_no"):
                return None, (
                    f"作品 {name} 仍占用车次 {old_ship.get('车次编号')} 的"
                    f"{active['cabinet_no']} 号柜，须等原柜释放后才能用"
                    f"车次 {target_trip.get('车次编号')} 的空柜装车"
                )

            # 原柜已释放（转单后的补发件）→ 可挂到目标车次的空柜
            free = int(target_trip["柜位数"]) - self._occupied_count(shipments, trip_id)
            if free <= 0:
                return None, f"车次 {target_trip.get('车次编号')} 没有空柜，无法提领"
            used_cabinets = {
                i.get("cabinet_no")
                for ship in shipments if ship.get("trip_id") == trip_id
                for i in ship.get("items", [])
                if i.get("状态") in ("候装柜", "已出库") and i.get("cabinet_no")
            }
            cabinet_no = next(no for no in range(1, int(target_trip["柜位数"]) + 1)
                              if no not in used_cabinets)
            active["cabinet_no"] = cabinet_no
            active["状态"] = "候装柜"
            active["receipt_status"] = ""
            old_ship["trip_id"] = trip_id
            old_ship["车次编号"] = target_trip.get("车次编号")
            if new_destination:
                old_ship["到站"] = new_destination
            self._sync_shipment_status(old_ship)
            result = {"artifact_id": artifact_id, "作品名称": name,
                      "车次编号": target_trip.get("车次编号"), "柜号": cabinet_no,
                      "到站": old_ship["到站"], "封箱单号": old_ship["封箱单号"]}
        self._stamp_artifact(artifact_id, logistics_state="候装柜", trip_receipt=None)
        return result, (
            f"原柜已释放，提领请求获准：{name} 已分配车次 "
            f"{result['车次编号']} 的 {cabinet_no} 号柜，待装车"
        )

    # ----------------------------- 6. 清单回执超时 → 再送一次（补发转单） -----------------------------

    def resend_shipment(self, shipment_id: int,
                        payload: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        shipment_id = int(shipment_id)
        new_destination = (payload.get("到站") or "").strip()
        with store.edit_logistics(self.SHIPMENT_TABLE) as shipments:
            old = self._find(shipments, shipment_id)
            if old is None:
                return None, f"封箱清单 {shipment_id} 不存在"
            pending = [i for i in old.get("items", []) if i.get("状态") == "候装柜"]
            if not pending:
                return None, "清单上没有仍在候装柜的作品，无需补发"
            # 标记原清单回执超时（已装车件的封箱记录与原到站保留，不被待装件带走）
            old["状态"] = "回执超时"
            old["resend_count"] = int(old.get("resend_count", 0)) + 1

            new_id = self._next_id(shipments)
            new_seal = f"SEAL-{new_id:04d}"
            new_batch = f"BATCH-{new_id:04d}"
            new_items: list[dict[str, Any]] = []
            transferred: list[int] = []
            for item in pending:
                # 不变量 3：不带走原封箱记录与原到站，生成全新条目；原柜释放
                old_item_status = item
                old_item_status["状态"] = "转单"
                old_item_status["cabinet_no"] = None
                old_item_status["receipt_status"] = ""
                transferred.append(int(item["artifact_id"]))
                new_items.append({
                    "artifact_id": int(item["artifact_id"]),
                    "作品名称": item.get("作品名称"),
                    "状态": "候装柜",
                    # 验件结论随藏品保留，但封箱/装车/到站信息全部新建
                    "inspected": bool(item.get("inspected")),
                    "cabinet_no": None,
                    "trip_receipt": None,
                    "receipt_status": "",
                })
            new_shipment = {
                "id": new_id,
                "封箱单号": new_seal,
                "批次出库回执": new_batch,
                "trip_id": None,
                "车次编号": None,
                "到站": new_destination or old.get("到站"),
                "状态": "候装",
                "resend_count": 0,
                "source_shipment_id": old["id"],
                "source_batch_receipt": old["批次出库回执"],
                "items": new_items,
            }
            shipments.append(new_shipment)
            self._sync_shipment_status(old)
            # 全部条目都已转单（没有已装车件）时原清单结单为已转单；
            # 仍有已出库件时保留回执超时状态，已装车件的原封箱记录与到站不动。
            if all(i.get("状态") in ("转单", "返库") for i in old["items"]):
                old["状态"] = "已转单"
            snapshot = {"new_shipment": new_seal, "new_batch_receipt": new_batch,
                        "transferred": transferred, "old_seal": old["封箱单号"]}

        for aid in transferred:
            self._stamp_artifact(
                aid,
                batch_outbound_receipt=new_batch,
                logistics_state="候装柜",
                trip_receipt=None,
            )
        return snapshot, (
            f"原清单 {snapshot['old_seal']} 已再送一次，补发封箱清单 {new_seal}，"
            f"新批次出库回执 {new_batch}；原柜已释放，待装件须重新提领装车"
        )

    # ----------------------------- 7. 逐件交付 / 接收返库 -----------------------------

    def deliver_item(self, shipment_id: int,
                     artifact_id: int) -> tuple[dict[str, Any] | None, str]:
        """作品收录关联车次回执和批次出库回执后逐件交付。"""
        artifact_id = int(artifact_id)
        with store.edit_logistics(self.SHIPMENT_TABLE) as shipments:
            ship, item = self._find_item(shipments, shipment_id, artifact_id)
            if item is None:
                return None, "封箱清单或藏品条目不存在"
            if item.get("状态") != "已出库":
                return None, "藏品尚未实际装车出库，不能交付"
            if not item.get("trip_receipt") or not ship.get("批次出库回执"):
                return None, "缺少车次回执或批次出库回执，不能逐件交付"
            item["delivered"] = True
            result = {"artifact_id": artifact_id, "车次回执": item["trip_receipt"],
                      "批次出库回执": ship["批次出库回执"]}
        self._stamp_artifact(artifact_id, logistics_state="已交付")
        return result, f"藏品已逐件交付（车次回执 {result['车次回执']}）"

    def receive_return(self, shipment_id: int,
                       artifact_id: int) -> tuple[dict[str, Any] | None, str]:
        """巡展结束接收返库：释放唯一装车回执锁，藏品可再次流转。"""
        artifact_id = int(artifact_id)
        with store.edit_logistics(self.SHIPMENT_TABLE) as shipments:
            ship, item = self._find_item(shipments, shipment_id, artifact_id)
            if item is None:
                return None, "封箱清单或藏品条目不存在"
            if item.get("状态") == "返库":
                return None, "藏品已返库，不能重复接收"
            if item.get("状态") != "已出库":
                return None, "藏品未实际出库，无需返库接收"
            item["状态"] = "返库"
            item["cabinet_no"] = None
            returned_receipt = item.get("trip_receipt")
            # 释放当前装车回执锁，但保留历史回执号供作品收录审计追溯。
            item["trip_receipt"] = None
            item["last_trip_receipt"] = returned_receipt
            item["receipt_status"] = "已签收"
            self._sync_shipment_status(ship)
            result = {"artifact_id": artifact_id, "返库回执": f"RET-{artifact_id:04d}",
                      "原车次回执": returned_receipt, "封箱单号": ship["封箱单号"]}
        self._stamp_artifact(
            artifact_id, logistics_state="返库", trip_receipt=None,
            last_trip_receipt=returned_receipt)
        return result, f"藏品已接收返库，回执 {result['返库回执']}，装车回执锁已释放"

    # ----------------------------- 8. 车次发车 -----------------------------

    def depart_trip(self, trip_id: int) -> tuple[dict[str, Any] | None, str]:
        trip_id = int(trip_id)
        with store.edit_logistics(self.TRIP_TABLE) as trips:
            trip = self._find(trips, trip_id)
            if trip is None:
                return None, f"车次 {trip_id} 不存在"
            shipments = store.logistics_rows(self.SHIPMENT_TABLE)
            onboard = [
                item for ship in shipments if ship.get("trip_id") == trip_id
                for item in ship.get("items", []) if item.get("状态") == "已出库"
            ]
            if not onboard:
                return None, f"车次 {trip.get('车次编号')} 还没有实际装车件，不能发车"
            # 每件随车离场件都必须有实际装车回执（最终漆盘只能随一辆车离场）
            missing = [i for i in onboard if not i.get("trip_receipt")]
            if missing:
                return None, "存在没有实际装车回执的藏品，不能发车"
            trip["状态"] = "已发车"
            result = {"车次编号": trip.get("车次编号"), "随车件数": len(onboard),
                      "回执": [i["trip_receipt"] for i in onboard]}
        return result, f"车次 {result['车次编号']} 已发车，随车 {result['随车件数']} 件"


shipping_service = ShippingService()
