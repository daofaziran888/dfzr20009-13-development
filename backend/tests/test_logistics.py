"""巡展物流批量交件与车次回执：覆盖封箱清单、验件闸门、迟到回执、空柜提领、补发转单全链路。"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.store import store

client = TestClient(app)

MEI_VASE = 1      # 青花缠枝莲纹梅瓶（已验件、已排定）
LACQUER_TRAY = 6  # 闽漆描金漆盘（未验件、已排定）
TRIP_1 = 1
TRIP_2 = 2


@pytest.fixture(autouse=True)
def setup_db(monkeypatch):
    """复用业务测试的临时库重置逻辑（含 logistics_records 表）。"""
    import json
    import sqlite3
    import tempfile
    from pathlib import Path

    from app.seed import LOGISTICS_SEED, SEED_ROWS

    tmpdir = tempfile.mkdtemp()
    db_path = f"{tmpdir}/test_logistics.sqlite3"
    monkeypatch.setenv("WORKBENCH_DB", db_path)
    p = Path(db_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(str(p))
    db.execute("CREATE TABLE IF NOT EXISTS modules (name TEXT PRIMARY KEY, records TEXT NOT NULL)")
    db.executemany(
        "INSERT OR IGNORE INTO modules VALUES (?,?)",
        [(name, json.dumps(rows, ensure_ascii=False)) for name, rows in SEED_ROWS.items()],
    )
    db.execute(
        "CREATE TABLE IF NOT EXISTS logistics_records "
        "(name TEXT PRIMARY KEY, records TEXT NOT NULL)"
    )
    db.executemany(
        "INSERT OR IGNORE INTO logistics_records VALUES (?,?)",
        [(name, json.dumps(rows, ensure_ascii=False)) for name, rows in LOGISTICS_SEED.items()],
    )
    db.commit()
    db.close()
    store.path = p
    store.reset_runtime_state()
    store.__init__()
    yield


def _post(path: str, payload: dict | None = None):
    return client.post(path, json=payload or {})


def _ok(resp) -> dict:
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["ok"] is True, data["message"]
    return data


def _denied(resp, keyword: str):
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is False
    assert keyword in data["message"]
    return data


def _shipments():
    return store.logistics_rows("shipments")


def _trips():
    return {t["id"]: t for t in store.logistics_rows("trips")}


# ==================== 批量交件：多选作品一次提交封箱清单 ====================

def test_batch_outbound_creates_sealing_list_with_receipts_and_cabinets():
    """L1: 巡展工作台多选两件，一次提交车次1封箱清单，逐件取得柜位与批次出库回执。"""
    data = _ok(_post("/api/logistics/shipments/batch-outbound",
                     {"artifact_ids": [MEI_VASE, LACQUER_TRAY], "trip_id": TRIP_1}))
    ship = data["entry"]
    assert ship["封箱单号"] == "SEAL-0001"
    assert ship["批次出库回执"] == "BATCH-0001"
    assert ship["状态"] == "候装"
    # 逐件分配不同柜位
    cabinets = sorted(i["cabinet_no"] for i in ship["items"])
    assert cabinets == [1, 2]
    # 验件状态随作品：梅瓶已验、漆盘未验
    by_artifact = {i["artifact_id"]: i for i in ship["items"]}
    assert by_artifact[MEI_VASE]["inspected"] is True
    assert by_artifact[LACQUER_TRAY]["inspected"] is False
    assert all(i["状态"] == "候装柜" for i in ship["items"])
    # 作品收录逐件关联批次出库回执
    for aid in (MEI_VASE, LACQUER_TRAY):
        artifact = store.find("artifact", aid)
        assert artifact["batch_outbound_receipt"] == "BATCH-0001"
        assert artifact["logistics_state"] == "候装柜"


def test_batch_outbound_requires_scheduled_artifact():
    """L2: 未排定展览的作品不能批量交件。"""
    # 作品 3（紫砂石瓢壶）有排期；新增一件无展览的作品 id=7
    with store.edit("artifact"):
        store.rows("artifact").append({
            "id": 7, "status": "已确认", "作品名称": "无排期作品",
            "artifact_status_verified": True,
        })
    _denied(_post("/api/logistics/shipments/batch-outbound",
                  {"artifact_ids": [7], "trip_id": TRIP_1}), "尚未排定")


def test_batch_outbound_rejects_duplicate_active_artifact():
    """L3: 一件藏品在还回库房前只能落在一条未结清物流上。"""
    _ok(_post("/api/logistics/shipments/batch-outbound",
              {"artifact_ids": [MEI_VASE], "trip_id": TRIP_1}))
    _denied(_post("/api/logistics/shipments/batch-outbound",
                  {"artifact_ids": [MEI_VASE], "trip_id": TRIP_2}), "未结清")


def test_batch_outbound_respects_cabinet_capacity():
    """L4: 车次2只有一个柜，不能一次交两件。"""
    _denied(_post("/api/logistics/shipments/batch-outbound",
                  {"artifact_ids": [MEI_VASE, LACQUER_TRAY], "trip_id": TRIP_2}), "柜位不足")


# ==================== 验件闸门：未验件不能从候装柜移到已出库 ====================

def test_unverified_artifact_cannot_be_loaded():
    """L5: 未验漆盘直接装车被拒，仍留候装柜。"""
    ship = _ok(_post("/api/logistics/shipments/batch-outbound",
                     {"artifact_ids": [MEI_VASE, LACQUER_TRAY], "trip_id": TRIP_1}))["entry"]
    sid = ship["id"]
    _denied(_post(f"/api/logistics/shipments/{sid}/load",
                  {"artifact_id": LACQUER_TRAY}), "尚未验件")
    item = next(i for s in _shipments() for i in s["items"] if i["artifact_id"] == LACQUER_TRAY)
    assert item["状态"] == "候装柜"
    assert item["trip_receipt"] is None


def test_verified_artifact_loads_and_gets_trip_receipt():
    """L6: 梅瓶已验，装车后取得车次回执、移到已出库。"""
    sid = _ok(_post("/api/logistics/shipments/batch-outbound",
                    {"artifact_ids": [MEI_VASE, LACQUER_TRAY], "trip_id": TRIP_1}))["entry"]["id"]
    data = _ok(_post(f"/api/logistics/shipments/{sid}/load", {"artifact_id": MEI_VASE}))
    assert data["entry"]["receipt"].startswith("TRIP-RCPT-01")
    item = next(i for s in _shipments() for i in s["items"] if i["artifact_id"] == MEI_VASE)
    assert item["状态"] == "已出库"
    assert item["receipt_status"] == "已签收"
    assert store.find("artifact", MEI_VASE)["trip_receipt"] == item["trip_receipt"]


def test_inspect_then_load_moves_verified_gate():
    """L7: 漆盘验件后才允许出库，验件结论回写作品收录。"""
    sid = _ok(_post("/api/logistics/shipments/batch-outbound",
                    {"artifact_ids": [LACQUER_TRAY], "trip_id": TRIP_2}))["entry"]["id"]
    _denied(_post(f"/api/logistics/shipments/{sid}/load",
                  {"artifact_id": LACQUER_TRAY}), "尚未验件")
    _ok(_post(f"/api/logistics/shipments/{sid}/inspect", {"artifact_id": LACQUER_TRAY}))
    assert store.find("artifact", LACQUER_TRAY)["artifact_status_verified"] is True
    _ok(_post(f"/api/logistics/shipments/{sid}/load", {"artifact_id": LACQUER_TRAY}))
    item = next(i for s in _shipments() for i in s["items"] if i["artifact_id"] == LACQUER_TRAY)
    assert item["状态"] == "已出库"


# ==================== 原清单回执迟到 + 空柜提领须等原柜释放 ====================

def _prepare_late_receipt_scenario():
    sid = _ok(_post("/api/logistics/shipments/batch-outbound",
                    {"artifact_ids": [MEI_VASE, LACQUER_TRAY], "trip_id": TRIP_1}))["entry"]["id"]
    _ok(_post(f"/api/logistics/shipments/{sid}/load", {"artifact_id": MEI_VASE}))
    _ok(_post(f"/api/logistics/shipments/{sid}/inspect", {"artifact_id": LACQUER_TRAY}))
    _ok(_post(f"/api/logistics/shipments/{sid}/receipt-late", {"artifact_id": LACQUER_TRAY}))
    return sid


def test_late_receipt_keeps_tray_in_original_cabinet_without_loading_receipt():
    """L8: 漆盘回执迟到：仍占车次1原柜、无实际装车回执。"""
    sid = _prepare_late_receipt_scenario()
    item = next(i for s in _shipments() for i in s["items"] if i["artifact_id"] == LACQUER_TRAY)
    assert item["receipt_status"] == "回执迟到"
    assert item["trip_receipt"] is None
    assert item["状态"] == "候装柜"
    assert item["cabinet_no"] == 2
    # 车次1被梅瓶和漆盘占满，车次2保留一个空柜
    overview = client.get("/api/logistics/overview").json()
    by_trip = {t["车次编号"]: t for t in overview["trips"]}
    assert by_trip["TRIP-0001"]["空柜数"] == 0
    assert by_trip["TRIP-0002"]["空柜数"] == 1


def test_pickup_blocked_until_original_cabinet_released():
    """L9: 原柜未释放，车次2空柜提领漆盘被拒（司机不能装车，须等释放）。"""
    _prepare_late_receipt_scenario()
    _denied(_post("/api/logistics/pickups",
                  {"artifact_id": LACQUER_TRAY, "trip_id": TRIP_2}), "须等原柜释放")


def test_resend_releases_cabinet_and_then_pickup_allowed_into_empty_cabinet():
    """L10: 清单回执超时再送一次→原柜释放、新封箱单/到站；随后车次2空柜提领获准。"""
    old_sid = _prepare_late_receipt_scenario()
    data = _ok(_post(f"/api/logistics/shipments/{old_sid}/resend",
                     {"到站": "上海巡展中心"}))
    new_seal = data["entry"]["new_shipment"]
    assert data["entry"]["transferred"] == [LACQUER_TRAY]

    new_ship = next(s for s in _shipments() if s["封箱单号"] == new_seal)
    old_ship = next(s for s in _shipments() if s["id"] == old_sid)
    # 补发不带走原封箱记录与原到站
    assert new_ship["封箱单号"] != old_ship["封箱单号"]
    assert new_ship["到站"] == "上海巡展中心"
    assert new_ship["source_batch_receipt"] == old_ship["批次出库回执"]
    assert new_ship["trip_id"] is None  # 待重新提领，不绑定原车
    new_item = new_ship["items"][0]
    assert new_item["cabinet_no"] is None and new_item["trip_receipt"] is None
    assert new_item["inspected"] is True  # 验件结论随藏品保留
    # 原清单里的漆盘已转单、原柜释放；梅瓶的已装车封箱记录不动
    old_tray = next(i for i in old_ship["items"] if i["artifact_id"] == LACQUER_TRAY)
    old_mei = next(i for i in old_ship["items"] if i["artifact_id"] == MEI_VASE)
    assert old_tray["状态"] == "转单" and old_tray["cabinet_no"] is None
    assert old_mei["状态"] == "已出库" and old_mei["trip_receipt"].startswith("TRIP-RCPT-01")

    # 原柜释放后，车次2空柜提领获准
    pickup = _ok(_post("/api/logistics/pickups",
                       {"artifact_id": LACQUER_TRAY, "trip_id": TRIP_2}))
    assert pickup["entry"]["柜号"] == 1
    assert pickup["entry"]["车次编号"] == "TRIP-0002"


def test_tray_leaves_on_only_one_vehicle_after_reissue():
    """L11: 补发后漆盘只随车次2离场，全程只有一张实际装车回执。"""
    old_sid = _prepare_late_receipt_scenario()
    new_seal = _ok(_post(f"/api/logistics/shipments/{old_sid}/resend",
                         {"到站": "上海巡展中心"}))["entry"]["new_shipment"]
    new_sid = next(s["id"] for s in _shipments() if s["封箱单号"] == new_seal)
    _ok(_post("/api/logistics/pickups", {"artifact_id": LACQUER_TRAY, "trip_id": TRIP_2}))
    load = _ok(_post(f"/api/logistics/shipments/{new_sid}/load",
                     {"artifact_id": LACQUER_TRAY}))
    receipt = load["entry"]["receipt"]
    assert receipt.startswith("TRIP-RCPT-02")
    # 漆盘所有历史条目里只有一条实际装车回执
    receipts = [
        i["trip_receipt"] for s in _shipments() for i in s["items"]
        if i["artifact_id"] == LACQUER_TRAY and i["trip_receipt"]
    ]
    assert receipts == [receipt]
    # 已出库后不能再提领（一件藏品一张实际装车回执）
    _denied(_post("/api/logistics/pickups",
                  {"artifact_id": LACQUER_TRAY, "trip_id": TRIP_2}), "实际装车回执")


def test_resend_only_affects_pending_items_not_loaded_ones():
    """L12: 补发只处理候装件，已装车梅瓶不被带走，仍留在原封箱清单。"""
    old_sid = _prepare_late_receipt_scenario()
    _ok(_post(f"/api/logistics/shipments/{old_sid}/resend", {"到站": "上海巡展中心"}))
    old_ship = next(s for s in _shipments() if s["id"] == old_sid)
    mei = next(i for i in old_ship["items"] if i["artifact_id"] == MEI_VASE)
    assert mei["状态"] == "已出库"
    assert old_ship["封箱单号"] == "SEAL-0001"  # 梅瓶仍挂原封箱记录与原到站


def test_original_shipment_settles_after_loaded_item_returns():
    """L12b: 补发后原清单的候装件转单，已装车梅瓶返库后原清单结清（无在途/候装件）。"""
    old_sid = _prepare_late_receipt_scenario()
    new_seal = _ok(_post(f"/api/logistics/shipments/{old_sid}/resend",
                         {"到站": "上海巡展中心"}))["entry"]["new_shipment"]
    assert next(s for s in _shipments() if s["id"] == old_sid)["状态"] == "回执超时"
    # 原清单已无候装件（梅瓶在途、漆盘转单），梅瓶返库后原清单应结清
    _ok(_post(f"/api/logistics/shipments/{old_sid}/deliver", {"artifact_id": MEI_VASE}))
    _ok(_post(f"/api/logistics/shipments/{old_sid}/return", {"artifact_id": MEI_VASE}))
    old_ship = next(s for s in _shipments() if s["id"] == old_sid)
    assert old_ship["状态"] == "已结清"
    # 补发清单独立存在，不受原清单结清影响
    assert next(s for s in _shipments() if s["封箱单号"] == new_seal)["状态"] == "候装"


# ==================== 交付与返库：关联两类回执，返库释放锁 ====================

def test_deliver_requires_both_receipts_and_return_releases_lock():
    """L13: 关联车次回执+批次出库回执后逐件交付；返库后释放唯一回执锁，可再次交件。"""
    sid = _ok(_post("/api/logistics/shipments/batch-outbound",
                    {"artifact_ids": [MEI_VASE], "trip_id": TRIP_1}))["entry"]["id"]
    # 未出库不能交付
    _denied(_post(f"/api/logistics/shipments/{sid}/deliver",
                  {"artifact_id": MEI_VASE}), "尚未实际装车")
    _ok(_post(f"/api/logistics/shipments/{sid}/load", {"artifact_id": MEI_VASE}))
    delivered = _ok(_post(f"/api/logistics/shipments/{sid}/deliver",
                          {"artifact_id": MEI_VASE}))
    assert delivered["entry"]["车次回执"].startswith("TRIP-RCPT-01")
    assert delivered["entry"]["批次出库回执"] == "BATCH-0001"
    assert store.find("artifact", MEI_VASE)["logistics_state"] == "已交付"

    # 返库接收
    returned = _ok(_post(f"/api/logistics/shipments/{sid}/return",
                         {"artifact_id": MEI_VASE}))
    assert returned["entry"]["返库回执"] == "RET-0001"
    assert returned["entry"]["原车次回执"].startswith("TRIP-RCPT-01")
    item = next(i for s in _shipments() for i in s["items"] if i["artifact_id"] == MEI_VASE)
    # 活动装车回执锁释放，但历史回执号保留供审计
    assert item["状态"] == "返库" and item["trip_receipt"] is None
    assert item["last_trip_receipt"].startswith("TRIP-RCPT-01")
    assert store.find("artifact", MEI_VASE)["last_trip_receipt"] == item["last_trip_receipt"]
    # 锁释放：可重新交件（车次1已占柜释放，仍可用其空柜）
    again = _ok(_post("/api/logistics/shipments/batch-outbound",
                      {"artifact_ids": [MEI_VASE], "trip_id": TRIP_1}))
    assert again["entry"]["封箱单号"] == "SEAL-0002"


def test_depart_requires_real_loading_receipts():
    """L14: 没有实际装车回执的车次不能发车；回执齐全才能发车。"""
    sid = _ok(_post("/api/logistics/shipments/batch-outbound",
                    {"artifact_ids": [MEI_VASE, LACQUER_TRAY], "trip_id": TRIP_1}))["entry"]["id"]
    # 尚无装车件
    _denied(_post("/api/logistics/trips/1/depart"), "没有实际装车件")
    _ok(_post(f"/api/logistics/shipments/{sid}/load", {"artifact_id": MEI_VASE}))
    _ok(_post(f"/api/logistics/shipments/{sid}/inspect", {"artifact_id": LACQUER_TRAY}))
    # 漆盘仍候装（无回执）不影响车次1就梅瓶发车
    departed = _ok(_post("/api/logistics/trips/1/depart"))
    assert departed["entry"]["回执"] == ["TRIP-RCPT-01-0001"]
    assert _trips()[TRIP_1]["状态"] == "已发车"
    # 已发车车次不能再交件
    _denied(_post("/api/logistics/shipments/batch-outbound",
                  {"artifact_ids": [2], "trip_id": TRIP_1}), "已发车")
