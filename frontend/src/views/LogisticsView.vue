<template>
  <section class="page" data-module="logistics">
    <header class="page-head">
      <div>
        <h2>巡展工作台</h2>
        <p class="page-desc">
          多选已排定作品一次批量交件到作品收录办出库，办结取得封箱清单与批次出库回执；
          车次回执、迟到回执、空柜提领与补发转单在此统一办理。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn" data-testid="refresh-logistics" type="button" @click="reload">刷新物流状态</button>
      </div>
    </header>

    <p v-if="errorMessage" class="error-text" role="alert">{{ errorMessage }}</p>
    <p v-if="noticeMessage" class="notice-text" role="status">{{ noticeMessage }}</p>

    <!-- 指标 -->
    <div class="stat-row">
      <article v-for="(value, label) in overview.counters" :key="label" class="stat-card">
        <span class="stat-label">{{ label }}</span><strong class="stat-value">{{ value }}</strong>
      </article>
    </div>

    <!-- 1. 批量交件：多选已排定作品 -->
    <section class="panel">
      <h3 class="panel-title">① 批量交件（封箱清单）</h3>
      <p class="panel-hint">勾选已排定且未在出库流程中的作品，选择车次一次提交；未验件可先封箱候装，装车前须完成验件。</p>
      <div class="table-scroll">
        <table class="data-table">
          <thead>
            <tr>
              <th class="col-check">多选</th><th>作品</th><th>关联排期</th><th>验件</th>
              <th>当前物流</th><th>选择</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in scheduledRows" :key="row.artifact_id" :data-testid="`scheduled-${row.artifact_id}`">
              <td><input v-model="selectedIds" type="checkbox" :value="row.artifact_id" :disabled="!row.eligible"
                         :data-testid="`select-${row.artifact_id}`" /></td>
              <td>{{ row.作品名称 }}<span class="muted">（ID:{{ row.artifact_id }}）</span></td>
              <td>{{ row.展览名称 }}</td>
              <td><span class="status-badge" :class="row.已验件 ? 'status-confirmed' : 'status-pending'">
                {{ row.已验件 ? '已验件' : '未验件' }}</span></td>
              <td>{{ row.物流状态 || '在库' }}</td>
              <td>
                <span v-if="!row.eligible" class="muted">{{ row.reason }}</span>
                <span v-else class="muted">可交件</span>
              </td>
            </tr>
            <tr v-if="!scheduledRows.length"><td colspan="6" class="empty-state">暂无已排定作品</td></tr>
          </tbody>
        </table>
      </div>
      <form class="bulk-bar" @submit.prevent="submitBatch">
        <label class="create-field inline"><span>提交到车次</span>
          <select v-model.number="batchTripId" data-testid="batch-trip">
            <option v-for="trip in overview.trips" :key="trip.id" :value="trip.id"
                    :disabled="trip.状态 === '已发车'">
              {{ trip.车次编号 }}（空柜 {{ trip.空柜数 }}/{{ trip.柜位数 }}）
            </option>
          </select>
        </label>
        <label class="create-field inline grow"><span>到站（可选，默认取车次目的地）</span>
          <input v-model="batchDestination" data-testid="batch-destination" placeholder="默认使用车次目的地" />
        </label>
        <button class="btn primary" data-testid="submit-batch" type="submit" :disabled="busy || !selectedIds.length">
          {{ busy ? '提交中…' : `一次提交所选 ${selectedIds.length} 件` }}
        </button>
      </form>
    </section>

    <!-- 2. 车次与柜位 -->
    <section class="panel">
      <h3 class="panel-title">② 车次与柜位（含空柜）</h3>
      <div class="trip-grid">
        <article v-for="trip in overview.trips" :key="trip.id" class="trip-card"
                 :data-testid="`trip-${trip.id}`">
          <header class="trip-head">
            <strong>{{ trip.车次编号 }}</strong>
            <span class="status-badge" :class="trip.状态 === '已发车' ? 'status-withdrawn' : 'status-confirmed'">
              {{ trip.状态 }}
            </span>
          </header>
          <p class="muted">{{ trip.线路名称 }} → {{ trip.目的地 }}</p>
          <p>柜位：<strong>{{ trip.柜位数 - trip.已占柜位 }} 空 / {{ trip.柜位数 }}</strong></p>
          <ul class="cabinet-list">
            <li v-for="item in trip.items" :key="`${item.shipment_id}-${item.artifact_id}`">
              {{ item.柜号 || '未排柜' }}号柜 · {{ item.作品名称 }}
              <span class="status-badge" :class="item.状态 === '已出库' ? 'status-confirmed' : 'status-pending'">
                {{ item.状态 }}
              </span>
              <span v-if="item.receipt_status === '回执迟到'" class="status-badge status-late">回执迟到</span>
            </li>
            <li v-if="!trip.items.length" class="muted">暂无在途/候装件</li>
          </ul>
          <button class="btn" type="button" :disabled="busy || trip.状态 === '已发车'"
                  :data-testid="`depart-${trip.id}`" @click="onDepart(trip.id)">发车离场</button>
        </article>
      </div>
    </section>

    <!-- 3. 作品收录装车列表 -->
    <section class="panel">
      <h3 class="panel-title">③ 作品收录 · 装车列表（逐件交付 / 接收返库）</h3>
      <p class="panel-hint">
        未验件不能从候装柜移到已出库；一件藏品返库前只能落在一张实际装车回执上；
        原柜未释放时空柜提领须等待，清单回执超时可再送一次原清单（补发）。
      </p>
      <div class="table-scroll">
        <table class="data-table">
          <thead>
            <tr>
              <th>作品</th><th>封箱单号</th><th>批次回执</th><th>车次/柜号</th>
              <th>到站</th><th>位置</th><th>验件</th><th>车次回执</th><th>可执行动作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in loadingRows" :key="`${row.shipment_id}-${row.artifact_id}`"
                :data-testid="`loading-${row.shipment_id}-${row.artifact_id}`">
              <td>{{ row.作品名称 }}</td>
              <td>{{ row.封箱单号 }}</td>
              <td>{{ row.批次出库回执 }}</td>
              <td>{{ row.车次编号 || '待提领' }}<span v-if="row.柜号"> · {{ row.柜号 }}号柜</span></td>
              <td>{{ row.到站 }}</td>
              <td><span class="status-badge" :class="locationClass(row.状态)">{{ row.状态 }}</span></td>
              <td><span class="status-badge" :class="row.已验件 ? 'status-confirmed' : 'status-pending'">
                {{ row.已验件 ? '已验' : '未验' }}</span></td>
              <td>
                <span v-if="row.车次回执">{{ row.车次回执 }}</span>
                <span v-else-if="row.receipt_status === '回执迟到'" class="status-badge status-late">回执迟到</span>
                <span v-else-if="row.历史车次回执" class="muted">已返库（原 {{ row.历史车次回执 }}）</span>
                <span v-else class="muted">—</span>
              </td>
              <td class="row-actions">
                <button v-if="row.状态 === '候装柜' && !row.已验件" class="link" type="button"
                        :data-testid="`inspect-${row.shipment_id}-${row.artifact_id}`"
                        @click="onInspect(row)">验件</button>
                <button v-if="row.状态 === '候装柜'" class="link" type="button"
                        :data-testid="`load-${row.shipment_id}-${row.artifact_id}`"
                        @click="onLoad(row)">装车取回执</button>
                <button v-if="row.状态 === '候装柜' && row.已验件" class="link" type="button"
                        :data-testid="`late-${row.shipment_id}-${row.artifact_id}`"
                        @click="onLate(row)">标记回执迟到</button>
                <button v-if="canPickup(row)" class="link" type="button"
                        :data-testid="`pickup-${row.artifact_id}`" @click="onPickup(row)">空柜提领</button>
                <button v-if="canResend(row)" class="link" type="button"
                        :data-testid="`resend-${row.shipment_id}`" @click="onResend(row)">清单超时再送（补发）</button>
                <button v-if="row.状态 === '已出库'" class="link" type="button"
                        :data-testid="`deliver-${row.shipment_id}-${row.artifact_id}`"
                        @click="onDeliver(row)">逐件交付</button>
                <button v-if="row.状态 === '已出库'" class="link" type="button"
                        :data-testid="`return-${row.shipment_id}-${row.artifact_id}`"
                        @click="onReturn(row)">接收返库</button>
              </td>
            </tr>
            <tr v-if="!loadingRows.length"><td colspan="9" class="empty-state">暂无封箱清单，先在上方批量交件</td></tr>
          </tbody>
        </table>
      </div>
    </section>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  batchOutbound,
  deliverItem,
  departTrip,
  fetchLoadingList,
  fetchLogisticsOverview,
  inspectItem,
  loadItem,
  markReceiptLate,
  receiveReturn,
  requestPickup,
  resendShipment,
  type LoadingRow,
  type LogisticsOverview,
  type Shipment,
} from '@/api/logistics'
import { listEntries } from '@/api/backend-service'
import type { EntryRow } from '@/data/types'

const emptyOverview: LogisticsOverview = { trips: [], shipments: [], counters: {} }
const overview = ref<LogisticsOverview>(emptyOverview)
const loadingRows = ref<LoadingRow[]>([])
const exhibitions = ref<EntryRow[]>([])
const artifacts = ref<EntryRow[]>([])

const selectedIds = ref<number[]>([])
const batchTripId = ref<number>(1)
const batchDestination = ref('')
const busy = ref(false)
const errorMessage = ref('')
const noticeMessage = ref('')

const activeByArtifact = computed(() => {
  const map = new Map<number, LoadingRow>()
  for (const row of loadingRows.value) {
    if (row.状态 === '候装柜' || row.状态 === '已出库') map.set(row.artifact_id, row)
  }
  return map
})

const scheduledRows = computed(() => {
  const artifactMap = new Map<number, EntryRow>()
  for (const artifact of artifacts.value) artifactMap.set(Number(artifact.id), artifact)
  return exhibitions.value
    .map((ex) => {
      const aid = Number(ex.artifact_id)
      const artifact = artifactMap.get(aid)
      const active = activeByArtifact.value.get(aid)
      const verified = Boolean(artifact?.artifact_status_verified)
      const eligible = !active
      return {
        artifact_id: aid,
        作品名称: String(ex.参展作品 ?? artifact?.['作品名称'] ?? `作品${aid}`),
        展览名称: String(ex['展览名称'] ?? '—'),
        已验件: verified,
        物流状态: active ? `${active.状态}（${active.封箱单号}）` : '',
        eligible,
        reason: active ? '出库流程未结清' : '',
      }
    })
    .filter((row) => Number.isFinite(row.artifact_id))
})

function locationClass(status: string): string {
  if (status === '已出库') return 'status-confirmed'
  if (status === '返库') return 'status-withdrawn'
  if (status === '转单') return 'status-late'
  return 'status-pending'
}

function canPickup(row: LoadingRow): boolean {
  // 候装且未绑定车次柜位（补发后待提领）才走空柜提领；仍占原柜时后端会拒绝并提示等释放
  return row.状态 === '候装柜'
}

function canResend(row: LoadingRow): boolean {
  const ship = overview.value.shipments.find((s) => s.id === row.shipment_id)
  return row.状态 === '候装柜' && (ship?.状态 === '回执超时' || row.receipt_status === '回执迟到')
}

async function reload() {
  errorMessage.value = ''
  try {
    const [ov, loading, exList, artList] = await Promise.all([
      fetchLogisticsOverview(),
      fetchLoadingList(),
      listEntries('exhibition', {}),
      listEntries('artifact', {}),
    ])
    overview.value = ov
    loadingRows.value = loading
    exhibitions.value = exList.items
    artifacts.value = artList.items
    selectedIds.value = selectedIds.value.filter((id) =>
      scheduledRows.value.some((row) => row.artifact_id === id && row.eligible))
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '巡展物流数据读取失败'
  }
}

function flash(ok: boolean, message: string) {
  if (ok) {
    noticeMessage.value = message
    errorMessage.value = ''
  } else {
    errorMessage.value = message
    noticeMessage.value = ''
  }
}

async function run(task: () => Promise<{ ok: boolean; message: string }>) {
  busy.value = true
  try {
    const result = await task()
    flash(result.ok, result.message)
    await reload()
  } catch (error) {
    flash(false, error instanceof Error ? error.message : '操作失败')
  } finally {
    busy.value = false
  }
}

function submitBatch() {
  const ids = [...selectedIds.value]
  if (!ids.length) return
  void run(async () => {
    const result = await batchOutbound(ids, batchTripId.value, batchDestination.value.trim())
    if (result.ok) {
      selectedIds.value = []
      batchDestination.value = ''
    }
    return result
  })
}

function onInspect(row: LoadingRow) {
  void run(() => inspectItem(row.shipment_id, row.artifact_id))
}
function onLoad(row: LoadingRow) {
  void run(() => loadItem(row.shipment_id, row.artifact_id))
}
function onLate(row: LoadingRow) {
  void run(() => markReceiptLate(row.shipment_id, row.artifact_id))
}
function onDeliver(row: LoadingRow) {
  void run(() => deliverItem(row.shipment_id, row.artifact_id))
}
function onReturn(row: LoadingRow) {
  void run(() => receiveReturn(row.shipment_id, row.artifact_id))
}
function onDepart(tripId: number) {
  void run(() => departTrip(tripId))
}

function onPickup(row: LoadingRow) {
  const target = pickTargetTrip(row)
  if (!target) {
    flash(false, '没有可用的空柜车次')
    return
  }
  const destination = window.prompt('提领到站（留空沿用清单到站）', row.到站 || '') ?? ''
  void run(() => requestPickup(row.artifact_id, target.id, destination.trim()))
}

function onResend(row: LoadingRow) {
  const destination = window.prompt('补发新到站（留空沿用原到站）', row.到站 || '') ?? ''
  void run(() => resendShipment(row.shipment_id, destination.trim()))
}

function pickTargetTrip(row: LoadingRow): LogisticsOverview['trips'][number] | undefined {
  return overview.value.trips.find(
    (trip) => trip.状态 !== '已发车' && trip.空柜数 > 0 && trip.车次编号 !== row.车次编号,
  ) ?? overview.value.trips.find((trip) => trip.状态 !== '已发车' && trip.空柜数 > 0)
}

onMounted(reload)
</script>

<style scoped>
.panel {
  background: #fff;
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 16px;
  margin-bottom: 18px;
}
.panel-title { margin: 0 0 6px; font-size: 16px; }
.panel-hint { color: var(--muted); font-size: 12px; margin: 0 0 12px; }
.col-check { width: 42px; }
.muted { color: var(--muted); font-size: 12px; }
.bulk-bar {
  display: flex;
  gap: 12px;
  align-items: flex-end;
  flex-wrap: wrap;
  margin-top: 14px;
  padding-top: 14px;
  border-top: 1px solid var(--border);
}
.create-field.inline { display: flex; flex-direction: column; gap: 4px; }
.create-field.inline.grow { flex: 1; min-width: 200px; }
.create-field select, .create-field input {
  padding: 8px; border: 1px solid #9eafa4; border-radius: 6px; font: inherit;
}
.trip-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
  gap: 12px;
}
.trip-card {
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 14px;
  background: #fbfdfb;
}
.trip-head { display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px; }
.cabinet-list { list-style: none; padding: 0; margin: 8px 0 12px; display: flex; flex-direction: column; gap: 6px; }
.cabinet-list li { font-size: 13px; display: flex; gap: 6px; align-items: center; flex-wrap: wrap; }
.status-badge { display: inline-block; padding: 1px 8px; border-radius: 10px; font-size: 12px; font-weight: 500; }
.status-confirmed { background: #e6f7e6; color: #2e7d32; }
.status-pending { background: #fff3e0; color: #e65100; }
.status-withdrawn { background: #fce4ec; color: #c62828; }
.status-late { background: #fef3c7; color: #b45309; }
.notice-text { color: #2e7d32; background: #e6f7e6; padding: 8px 12px; border-radius: 6px; font-size: 13px; }
</style>
