import { request } from './client'

export type LogisticsCounter = Record<string, number>

export type TripCard = {
  id: number
  车次编号: string
  线路名称: string
  目的地: string
  柜位数: number
  状态: string
  已占柜位: number
  空柜数: number
  items: LoadingRow[]
}

export type ShipmentItem = {
  artifact_id: number
  作品名称: string
  状态: string
  inspected: boolean
  cabinet_no: number | null
  trip_receipt: string | null
  receipt_status: string
  delivered?: boolean
}

export type Shipment = {
  id: number
  封箱单号: string
  批次出库回执: string
  trip_id: number | null
  车次编号: string | null
  到站: string
  状态: string
  resend_count: number
  source_shipment_id?: number
  source_batch_receipt?: string
  items: ShipmentItem[]
}

export type LogisticsOverview = {
  trips: TripCard[]
  shipments: Shipment[]
  counters: LogisticsCounter
}

export type LoadingRow = {
  artifact_id: number
  作品名称: string
  封箱单号: string
  批次出库回执: string
  车次回执: string
  历史车次回执: string
  车次编号: string
  柜号: number | string
  到站: string
  状态: string
  已验件: boolean
  receipt_status: string
  shipment_id: number
}

export type LogisticsResult = {
  ok: boolean
  message: string
  entry?: Record<string, unknown> | null
}

async function call(path: string, body?: Record<string, unknown>): Promise<LogisticsResult> {
  const response = await request(path, {
    method: 'POST',
    body: JSON.stringify(body ?? {}),
  })
  return (await response.json()) as LogisticsResult
}

export async function fetchLogisticsOverview(): Promise<LogisticsOverview> {
  const response = await request('/api/logistics/overview')
  if (!response.ok) throw new Error('巡展物流数据读取失败')
  return (await response.json()) as LogisticsOverview
}

export async function fetchLoadingList(): Promise<LoadingRow[]> {
  const response = await request('/api/logistics/loading-list')
  if (!response.ok) throw new Error('装车列表读取失败')
  const data = (await response.json()) as { items: LoadingRow[] }
  return data.items
}

export const batchOutbound = (artifactIds: number[], tripId: number, 到站?: string) =>
  call('/api/logistics/shipments/batch-outbound', {
    artifact_ids: artifactIds,
    trip_id: tripId,
    到站: 到站 || null,
  })

export const inspectItem = (shipmentId: number, artifactId: number) =>
  call(`/api/logistics/shipments/${shipmentId}/inspect`, { artifact_id: artifactId })

export const loadItem = (shipmentId: number, artifactId: number) =>
  call(`/api/logistics/shipments/${shipmentId}/load`, { artifact_id: artifactId })

export const markReceiptLate = (shipmentId: number, artifactId: number) =>
  call(`/api/logistics/shipments/${shipmentId}/receipt-late`, { artifact_id: artifactId })

export const resendShipment = (shipmentId: number, 到站?: string) =>
  call(`/api/logistics/shipments/${shipmentId}/resend`, { 到站: 到站 || null })

export const requestPickup = (artifactId: number, tripId: number, 到站?: string) =>
  call('/api/logistics/pickups', { artifact_id: artifactId, trip_id: tripId, 到站: 到站 || null })

export const deliverItem = (shipmentId: number, artifactId: number) =>
  call(`/api/logistics/shipments/${shipmentId}/deliver`, { artifact_id: artifactId })

export const receiveReturn = (shipmentId: number, artifactId: number) =>
  call(`/api/logistics/shipments/${shipmentId}/return`, { artifact_id: artifactId })

export const departTrip = (tripId: number) =>
  call(`/api/logistics/trips/${tripId}/depart`)
