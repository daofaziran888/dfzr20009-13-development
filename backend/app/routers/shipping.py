"""巡展物流接口：批量交件、验件、车次装车回执、空柜提领、补发转单、交付与返库。

路由层只做参数封装与结果包装，所有状态流转与不变量校验在 ShippingService 内完成。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.services.shipping import shipping_service

router = APIRouter(prefix="/api/logistics", tags=["巡展物流"])


class BatchOutboundPayload(BaseModel):
    artifact_ids: list[int] = Field(default_factory=list)
    trip_id: int
    到站: str | None = None


class ItemPayload(BaseModel):
    artifact_id: int


class PickupPayload(BaseModel):
    artifact_id: int
    trip_id: int
    到站: str | None = None


class ResendPayload(BaseModel):
    到站: str | None = None


def _pack(result: tuple[dict[str, Any] | None, str]) -> dict[str, Any]:
    entry, message = result
    return {"ok": entry is not None, "message": message, "entry": entry}


@router.get("/overview")
def logistics_overview() -> dict[str, Any]:
    return shipping_service.overview()


@router.get("/loading-list")
def loading_list() -> dict[str, Any]:
    return {"items": shipping_service.loading_list()}


@router.post("/shipments/batch-outbound")
def batch_outbound(payload: BatchOutboundPayload) -> dict[str, Any]:
    return _pack(shipping_service.batch_outbound(payload.model_dump()))


@router.post("/shipments/{shipment_id}/inspect")
def inspect_item(shipment_id: int, payload: ItemPayload) -> dict[str, Any]:
    return _pack(shipping_service.inspect_item(shipment_id, payload.artifact_id))


@router.post("/shipments/{shipment_id}/load")
def load_item(shipment_id: int, payload: ItemPayload) -> dict[str, Any]:
    return _pack(shipping_service.load_item(shipment_id, payload.artifact_id))


@router.post("/shipments/{shipment_id}/receipt-late")
def receipt_late(shipment_id: int, payload: ItemPayload) -> dict[str, Any]:
    return _pack(shipping_service.mark_receipt_late(shipment_id, payload.artifact_id))


@router.post("/shipments/{shipment_id}/deliver")
def deliver_item(shipment_id: int, payload: ItemPayload) -> dict[str, Any]:
    return _pack(shipping_service.deliver_item(shipment_id, payload.artifact_id))


@router.post("/shipments/{shipment_id}/return")
def receive_return(shipment_id: int, payload: ItemPayload) -> dict[str, Any]:
    return _pack(shipping_service.receive_return(shipment_id, payload.artifact_id))


@router.post("/shipments/{shipment_id}/resend")
def resend_late(shipment_id: int, payload: ResendPayload) -> dict[str, Any]:
    return _pack(shipping_service.resend_shipment(shipment_id, payload.model_dump()))


@router.post("/pickups")
def pickup_request(payload: PickupPayload) -> dict[str, Any]:
    return _pack(shipping_service.pickup_request(payload.model_dump()))


@router.post("/trips/{trip_id}/depart")
def depart_trip(trip_id: int) -> dict[str, Any]:
    return _pack(shipping_service.depart_trip(trip_id))
