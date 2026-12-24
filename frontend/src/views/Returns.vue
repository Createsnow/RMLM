<script setup>
import { computed, nextTick, onBeforeUnmount, onDeactivated, ref, shallowRef, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { api } from '../api'
import { listErpDocs } from '../apis/requisitions'
import {
  bestEventMatchTier, countMatchedEventsIndexed, fmtQty, indexEventsByMaterial, simulateAllocation, srcScopeMeta
} from '../disposalFlow'
import {
  allocationReceipt, awaitingReceipt, normalizeReturnDoc, pendingEvents, returnDate, returnSelection, setReturnSelection
} from '../components/warehouse/returnWork'
import { hasPerm } from '../store'
import { copyText, dictName } from '../utils'
import ReceiveQueue from '../components/warehouse/ReceiveQueue.vue'
import ReturnGroups from '../components/warehouse/ReturnGroups.vue'

const PICKER_PAGE_SIZE = 50
const props = defineProps({
  mode: { type: String, default: 'pending' },
  grouped: { type: Boolean, default: true },
  eventId: { type: Number, default: null }
})
const emit = defineEmits(['mode', 'stats', 'changed', 'open-fetch', 'select', 'clear-event'])
const rows = shallowRef([])
const docs = shallowRef([])
const extraDocs = shallowRef([])
const pickerHistoryDocs = shallowRef([])
const pickerHistoryTotal = ref(0)
const pickerHistoryPage = ref(0)
const pickerHistoryLoading = ref(false)
const pickerHistoryLoaded = ref(false)
const pickerHistoryError = ref(false)
const pickerVisibleLimit = ref(PICKER_PAGE_SIZE)
const pendingLoading = ref(false)
const docsLoading = ref(false)
const hasLoadedPending = ref(false)
const hasLoadedDocs = ref(false)
const pendingFailed = ref(false)
const docsFailed = ref(false)
const loading = computed(() => pendingLoading.value || docsLoading.value)
const failed = computed(() => pendingFailed.value && docsFailed.value)
const allocating = ref(false)
const receiveMounted = ref(props.mode === 'receive')
const docsRefreshToken = ref(0)
const receiveQueue = ref(null)
const queue = ref(null)
const detail = ref(null)
const receipt = ref(null)
const query = ref('')
const ledgerLine = ref(null)
const filter = ref('ALL')
const checked = ref(new Set())
const pinnedId = ref(null)
const alsoReceive = ref(false)
const reviewing = ref(false)
const picking = ref(false)
const docQuery = ref('')
const includeHistory = ref(false)
const canAllocate = computed(() => hasPerm('disposal:allocate'))

watch(() => props.mode, m => {
  if (m === 'receive') receiveMounted.value = true
}, { immediate: true })

const filters = [
  { value: 'ALL', label: '全部' },
  { value: 'GOOD', label: '良品' },
  { value: 'SCRAP', label: '报废' },
  { value: 'OVERDUE', label: '超期' }
]
const overdueCount = computed(() => rows.value.filter(e => e.overdue_diff).length)
const visible = computed(() => {
  const keyword = query.value.trim().toLowerCase()
  return rows.value.filter(e => {
    if (ledgerLine.value !== null && e.line_id !== ledgerLine.value) return false
    if (filter.value === 'OVERDUE' && !e.overdue_diff) return false
    if (['GOOD', 'SCRAP'].includes(filter.value) && e.return_kind !== filter.value) return false
    return !keyword || [e.material, e.material_code, e.spec, e.code, e.holder, e.source_doc, e.project_code, e.return_kind_name]
      .some(text => String(text || '').toLowerCase().includes(keyword))
  })
})
const selected = computed(() => rows.value.filter(e => checked.value.has(e.event_id)))
const target = computed(() => props.eventId === null ? undefined : returnSelection(rows.value, checked.value, props.eventId)[0])
const selectedVisible = computed(() => visible.value.filter(e => checked.value.has(e.event_id)))
const hiddenCount = computed(() => selected.value.length - selectedVisible.value.length)
const all = computed(() => visible.value.length > 0 && selectedVisible.value.length === visible.value.length)

function selectRows(events) {
  checked.value = new Set(events.map(e => e.event_id))
}

function resetFilters() {
  ledgerLine.value = null
  filter.value = 'ALL'
  query.value = ''
}

function resetQueue() {
  resetFilters()
  checked.value.clear()
  pinnedId.value = null
  receipt.value = null
  alsoReceive.value = false
  reviewing.value = false
  picking.value = false
  receiveQueue.value?.reset()
  if (detail.value) detail.value.scrollTop = 0
}

// 一条台账可能对应多次退库。只有唯一一条记录时才预选。
function focusLedgerLine(id) {
  resetQueue()
  ledgerLine.value = id
  if (visible.value.length === 1) selectRows(visible.value)
  return visible.value.length
}

// 同一源单可以有多次退库，待办只定位当前事件，失效时不选替代记录。
function focusEvent() {
  resetQueue()
  if (!target.value) return
  selectRows([target.value])
  nextTick(() => queue.value?.querySelector('.row.selected')?.scrollIntoView({ block: 'nearest' }))
}

watch(() => props.eventId, (id, previous) => {
  if (id !== null) focusEvent()
  else if (selected.value.length === 1 && selected.value[0].event_id === previous) selectRows([])
})

const allDocs = computed(() => {
  if (!extraDocs.value.length && !pickerHistoryDocs.value.length) return docs.value
  const map = new Map()
  for (const d of docs.value) map.set(d.id, d)
  for (const d of extraDocs.value) if (!map.has(d.id)) map.set(d.id, d)
  for (const d of pickerHistoryDocs.value) if (!map.has(d.id)) map.set(d.id, d)
  return [...map.values()]
})
const waiting = computed(() => docs.value.filter(awaitingReceipt))
const unallocated = computed(() => allDocs.value.filter(d => d.allocState !== 'DONE'))
const managed = computed(() => docs.value.filter(d => d.allocState !== 'DONE' && !d.history_source_only))

// 自动推荐只看在管范围。按物料编码预索引事件，排序结果与关键字过滤分离，输入筛选不重排。
const eventsIndex = computed(() => indexEventsByMaterial(selected.value.length ? selected.value : rows.value))
function rankList(list, index) {
  return list.map(doc => ({ doc, ...countMatchedEventsIndexed(doc, index) }))
    .sort((a, b) => b.sourceMatched - a.sourceMatched || b.total - a.total ||
      Number(b.doc.erp_approved) - Number(a.doc.erp_approved) || b.doc.id - a.doc.id)
}
const candidates = computed(() => (selected.value.length || picking.value) ? rankList(managed.value, eventsIndex.value) : [])
const rankedPickerPool = computed(() => {
  if (!picking.value) return []
  if (!includeHistory.value) return candidates.value
  return rankList(unallocated.value, eventsIndex.value)
})
const options = computed(() => {
  const keyword = docQuery.value.trim().toLowerCase()
  return keyword ? rankedPickerPool.value.filter(({ doc }) => doc.searchText.includes(keyword)) : rankedPickerPool.value
})
const displayedOptions = computed(() => options.value.slice(0, pickerVisibleLimit.value))
const hasMorePickerLocal = computed(() => options.value.length > displayedOptions.value.length)
const hasMorePickerServer = computed(() => includeHistory.value && pickerHistoryLoaded.value && pickerHistoryDocs.value.length < pickerHistoryTotal.value)
const doc = computed(() => {
  if (pinnedId.value != null) return unallocated.value.find(d => d.id === pinnedId.value)
  return selected.value.length ? candidates.value[0]?.doc : null
})
const sameSource = computed(() => rows.value.filter(e => bestEventMatchTier(doc.value, e) <= 1))
const compatible = computed(() => rows.value.filter(e => bestEventMatchTier(doc.value, e) <= 2))
const sim = computed(() => simulateAllocation(doc.value, selected.value))
const tierNames = ['同源单行', '同源单号', '同料跨单', '不匹配']
const preview = e => sim.value.eventPreviews[e.event_id]
const remainingEvent = computed(() => sim.value.eventRemains.length === 1
  ? selected.value.find(e => e.event_id === sim.value.eventRemains[0].event_id)
  : null)
const canReceive = computed(() => hasPerm('wh:receive') && awaitingReceipt(doc.value))
const withReceipt = computed(() => alsoReceive.value && canReceive.value)
const blocked = computed(() => {
  if (!canAllocate.value) return '当前仅可查看和试算'
  if (!selected.value.length) return '请勾选退库记录'
  if (!doc.value) return '暂无待分摊退库单'
  if (doc.value.erp_cancel_status === 'B') return '退库单已作废，请更换单据'
  if (!doc.value.erp_approved) return '金蝶未审核，仅可试算'
  if (!sim.value.allocCount) return '物料不匹配，请更换单据'
  return ''
})

// 整单收货须针对当前试算明确勾选，换单、增减记录、刷新数据后均重新确认。
watch([selected, doc, () => props.mode], () => {
  alsoReceive.value = false
  reviewing.value = false
  if (props.eventId !== null && (selected.value.length > 1 || selected.value[0] !== target.value)) {
    emit('clear-event')
  }
})

function approvalStatus(d) {
  return d.erp_cancel_status === 'B' ? '已作废' : d.erp_approved ? '已审核' : d.erp_doc_status_name || '未审核'
}

function rememberExtraDoc(d) {
  if (!d || docs.value.some(item => item.id === d.id)) return
  const next = extraDocs.value.filter(item => item.id !== d.id)
  next.push(d)
  extraDocs.value = next
}

async function fetchSingleDoc(id) {
  try {
    const data = await listErpDocs({ doc_id: id, doc_type: 'TL', compact: true })
    const items = Array.isArray(data) ? data : (data?.items || [])
    if (!items.length) return null
    const normalized = normalizeReturnDoc(items[0])
    rememberExtraDoc(normalized)
    return normalized
  } catch {
    return null
  }
}

let pickerHistSeq = 0
let pickerSearchTimer = null
function clearPickerTimer() {
  if (pickerSearchTimer) {
    clearTimeout(pickerSearchTimer)
    pickerSearchTimer = null
  }
}

async function loadPickerHistory({ page = 1, reset = false } = {}) {
  const seq = ++pickerHistSeq
  pickerHistoryLoading.value = true
  pickerHistoryError.value = false
  try {
    const data = await listErpDocs({
      doc_type: 'TL',
      biz_state: 'RETURN_WORK',
      src_scope: 'HISTORY',
      compact: true,
      q: docQuery.value.trim(),
      page,
      page_size: PICKER_PAGE_SIZE
    })
    if (seq !== pickerHistSeq) return
    const raw = Array.isArray(data) ? data : (data?.items || [])
    const normalized = raw.map(normalizeReturnDoc).filter(d => d.allocState !== 'DONE')
    if (reset || page === 1) {
      pickerHistoryDocs.value = normalized
    } else {
      const merged = new Map(pickerHistoryDocs.value.map(d => [d.id, d]))
      for (const d of normalized) merged.set(d.id, d)
      pickerHistoryDocs.value = [...merged.values()]
    }
    pickerHistoryPage.value = page
    pickerHistoryTotal.value = Array.isArray(data) ? normalized.length : Number(data?.total || 0)
    pickerHistoryLoaded.value = true
  } catch {
    if (seq === pickerHistSeq) pickerHistoryError.value = true
  } finally {
    if (seq === pickerHistSeq) pickerHistoryLoading.value = false
  }
}

async function showMorePickerOptions() {
  if (hasMorePickerLocal.value) {
    pickerVisibleLimit.value += PICKER_PAGE_SIZE
    return
  }
  if (hasMorePickerServer.value && !pickerHistoryLoading.value) {
    await loadPickerHistory({ page: pickerHistoryPage.value + 1, reset: false })
    pickerVisibleLimit.value += PICKER_PAGE_SIZE
  }
}

watch([picking, includeHistory], ([open, hist]) => {
  clearPickerTimer()
  pickerVisibleLimit.value = PICKER_PAGE_SIZE
  if (open && hist) loadPickerHistory({ page: 1, reset: true })
})

watch(docQuery, () => {
  pickerVisibleLimit.value = PICKER_PAGE_SIZE
  clearPickerTimer()
  if (picking.value && includeHistory.value) {
    pickerSearchTimer = setTimeout(() => {
      pickerSearchTimer = null
      if (picking.value && includeHistory.value) loadPickerHistory({ page: 1, reset: true })
    }, 250)
  }
})

function showDocs() {
  docQuery.value = ''
  pickerVisibleLimit.value = PICKER_PAGE_SIZE
  includeHistory.value = !!doc.value?.history_source_only
  picking.value = true
}

function choose(d, fromDoc = false) {
  if (d.history_source_only) rememberExtraDoc(d)
  pinnedId.value = d.id
  picking.value = false
  if (fromDoc || !selected.value.length) {
    resetFilters()
    selectRows(sameSource.value.length ? sameSource.value : compatible.value)
  }
  emit('select')
  if (detail.value) detail.value.scrollTop = 0
}

function selectMatches(events) {
  // 锁定当前单据，避免勾选同源或同物料后重新排序而切换到另一张单。
  pinnedId.value = doc.value.id
  selectRows(events)
  emit('select')
}

async function copyRows() {
  const lines = selected.value.map(e => [
    e.material_code, e.material, fmtQty(e.rest) + e.unit, e.return_kind_name,
    e.source_doc && ('源单 ' + e.source_doc + (e.source_line_no ? ' #' + e.source_line_no : ''))
  ].filter(Boolean).join(' '))
  const ok = await copyText(lines.join('\n'))
  if (ok) ElMessage.success('已复制 ' + lines.length + ' 条退库开单明细')
  else ElMessage.warning('复制失败')
}

let version = 0
function emitStats() {
  if (pendingFailed.value && docsFailed.value) {
    emit('stats', {})
    return
  }
  emit('stats', {
    unallocDocs: hasLoadedDocs.value ? managed.value.length : undefined,
    pendingEvents: hasLoadedPending.value ? rows.value.length : undefined,
    pendingReceive: hasLoadedDocs.value ? waiting.value.filter(d => !d.history_source_only).length : undefined
  })
}

async function loadManagedDocs(request) {
  const result = new Map()
  for (let page = 1; request === version; page++) {
    const data = await listErpDocs({
      doc_type: 'TL',
      biz_state: 'RETURN_WORK',
      exclude_history_src: true,
      compact: true,
      page,
      page_size: 500
    })
    const items = Array.isArray(data) ? data : data.items
    for (const d of items) result.set(d.id, normalizeReturnDoc(d))
    if (Array.isArray(data) || !items.length || page * (data.page_size || 500) >= (data.total || 0)) break
  }
  return [...result.values()]
}

async function load({ afterWrite = false } = {}) {
  const request = ++version
  pendingLoading.value = true
  docsLoading.value = true
  if (afterWrite) {
    pickerHistoryLoaded.value = false
    pickerHistoryDocs.value = []
    pickerHistoryTotal.value = 0
    extraDocs.value = []
  }

  const pendingTask = api.get('/api/returns/pending')
    .then(pending => {
      if (request !== version) return
      pendingFailed.value = false
      rows.value = pendingEvents(pending)
      hasLoadedPending.value = true
      // 提交后清理待办地址是异步的，刷新时不能再次勾选刚核销的记录或清掉回执。
      if (!afterWrite && props.eventId !== null) focusEvent()
      else selectRows(returnSelection(rows.value, checked.value, null))
      emitStats()
    })
    .catch(() => {
      if (request === version) {
        pendingFailed.value = true
        emitStats()
      }
    })
    .finally(() => {
      if (request === version) pendingLoading.value = false
    })

  const docsTask = loadManagedDocs(request)
    .then(async incoming => {
      if (request !== version) return
      docsFailed.value = false
      docs.value = incoming
      if (pinnedId.value != null && !incoming.some(d => d.id === pinnedId.value)) {
        const refreshed = await fetchSingleDoc(pinnedId.value)
        if (request !== version) return
        if (!refreshed || refreshed.allocState === 'DONE') pinnedId.value = null
      }
      hasLoadedDocs.value = true
      if (receipt.value && waiting.value.every(d => d.id !== receipt.value.id)) receipt.value.pendingReceive = false
      docsRefreshToken.value++
      emitStats()
    })
    .catch(() => {
      if (request === version) {
        docsFailed.value = true
        picking.value = false
        emitStats()
      }
    })
    .finally(() => {
      if (request === version) docsLoading.value = false
    })

  await Promise.allSettled([pendingTask, docsTask])
}

async function refreshAfterWrite() {
  await load({ afterWrite: true })
  emit('changed')
}

function afterReceive(ids) {
  if (receipt.value && ids.includes(receipt.value.id)) {
    receipt.value.receivedNow = true
    receipt.value.pendingReceive = false
    receipt.value.receiveFailed = false
  }
  return refreshAfterWrite()
}

async function allocate() {
  if (!reviewing.value || loading.value || failed.value || allocating.value || blocked.value) return
  reviewing.value = false
  const d = doc.value
  const submitted = selected.value
  const wantReceive = withReceipt.value
  allocating.value = true
  try {
    const result = await api.post('/api/returns/allocate', {
      erp_doc_id: d.id,
      event_ids: submitted.map(e => e.event_id)
    })
    let receivedNow = false
    if (wantReceive && result.allocations > 0) {
      try {
        await api.post('/api/erp/docs/' + d.id + '/receive', {}, { silent: true })
        receivedNow = true
      } catch {
        ElMessage.warning('核销已成功，请在「待收货」中核对并补办收货，无需再次核销')
      }
    }
    receipt.value = allocationReceipt(d, result, wantReceive, receivedNow, submitted)
    if (!result.allocations) ElMessage.warning('退库记录已变化，本次未产生核销，请重新核对')
    else if (!wantReceive || receivedNow) {
      ElMessage.success('已核销 ' + result.allocations + ' 笔' + (receivedNow ? '并确认实物收货' : ''))
    }
    checked.value.clear()
    ledgerLine.value = null
    pinnedId.value = null
    if (detail.value) detail.value.scrollTop = 0
    await refreshAfterWrite()
  } catch (error) {
    if (!error.status) ElMessage.error('核销结果暂时无法确认，请刷新后核对')
  } finally {
    allocating.value = false
  }
}

async function openReceiveQueue(id) {
  receiveMounted.value = true
  emit('mode', 'receive')
  if (!id) return
  let target = waiting.value.find(d => d.id === id)
  if (!target) {
    const fetched = await fetchSingleDoc(id)
    if (fetched && awaitingReceipt(fetched)) target = fetched
  }
  if (!target && docsFailed.value) return
  await nextTick()
  if (target) receiveQueue.value?.focus(target)
  else ElMessage.info('该退库单暂不需要确认收货')
}

async function focusDoc(id) {
  let target = unallocated.value.find(d => d.id === id)
  if (!target) {
    const fetched = await fetchSingleDoc(id)
    if (fetched) target = fetched
  }
  if (!target && docsFailed.value) return
  if (target && target.allocState !== 'DONE' && !target.history_source_only) {
    emit('mode', 'pending')
    choose(target, true)
  } else if (target && awaitingReceipt(target)) {
    await openReceiveQueue(id)
  } else if (waiting.value.some(d => d.id === id)) {
    await openReceiveQueue(id)
  } else {
    ElMessage.info('该退库单暂无在管待办')
  }
}

onDeactivated(() => {
  clearPickerTimer()
  picking.value = false
  reviewing.value = false
  alsoReceive.value = false
})
onBeforeUnmount(clearPickerTimer)
defineExpose({ load, focusDoc, focusLedgerLine, openReceiveQueue, showDocs, resetQueue })
</script>

<template>
  <div class="returns" v-loading="allocating">
    <div v-if="failed" class="empty">
      <span v-if="receipt">最近一次核销 · {{ receipt.no }} 已核销 {{ receipt.count }} 笔</span>
      退库数据加载失败，请重新加载后核对。
      <button class="btn" @click="load">重新加载</button>
    </div>
    <div v-if="mode === 'pending' && eventId !== null && !pendingFailed && !pendingLoading"
      class="info target-info" :class="{ caution: !target }" role="status">
      <span v-if="target" class="grow">
        来自待办 · 已定位退库记录 #{{ target.event_id }}　{{ target.holder }} · {{ target.material }} {{ fmtQty(target.rest) }} {{ target.unit }}
      </span>
      <span v-else class="grow">该退库记录已处理、已冲销或不在待核销范围内，未勾选其他记录。</span>
      <router-link class="link" to="/todos">返回待办</router-link>
    </div>
    <div v-else-if="mode === 'pending' && ledgerLine !== null && !pendingFailed && !pendingLoading" class="info target-info" role="status">
      <span class="grow">来自领用台账 · {{ visible.length ? '当前领用行匹配 ' + visible.length + ' 条待核销记录' : '该领用行暂无匹配记录' }}</span>
      <button class="link" @click="resetFilters">查看全部</button>
    </div>
    <div v-show="mode === 'pending' && !failed" class="split">
      <aside class="queue">
        <div class="tools">
          <label class="search">
            <el-icon><Search /></el-icon>
            <input type="search" v-model="query" aria-label="搜索待核销退库记录" placeholder="搜索物料、持有人、源出库单" />
          </label>
          <div class="filters">
            <button v-for="f in filters" :key="f.value" :class="{ on: filter === f.value }" :aria-pressed="filter === f.value"
              @click="filter = f.value">
              {{ f.label }}<template v-if="f.value === 'OVERDUE'"> {{ overdueCount }}</template>
            </button>
          </div>
        </div>
        <div class="all">
          <label class="check">
            <input type="checkbox" :checked="all" :disabled="!visible.length" :indeterminate="!all && !!selectedVisible.length"
              @change="checked = setReturnSelection(checked, visible, $event.target.checked)" />全选当前 {{ visible.length }} 条
          </label>
          <button v-if="selected.length" class="link" @click="checked.clear()">清空已选</button>
        </div>
        <div ref="queue" class="scroll" :class="{ grouped }" v-loading="pendingLoading && !hasLoadedPending">
          <div v-if="pendingFailed" class="empty">
            待核销记录加载失败，请重试。
            <button class="btn" @click="load">重新加载</button>
          </div>
          <ReturnGroups v-else v-model="checked" :events="visible" :grouped="grouped"
            :filtered="ledgerLine !== null || filter !== 'ALL' || !!query.trim()" />
          <div v-if="!pendingFailed && !visible.length && hasLoadedPending" class="empty">
            {{ rows.length ? '没有匹配的退库记录' : '暂无待核销记录' }}
            <button v-if="rows.length" class="link" @click="resetFilters">清空筛选</button>
          </div>
        </div>
        <footer class="compact-toolbar">
          <button class="primary" @click="emit('select')">查看试算（{{ selected.length }} 条）</button>
        </footer>
      </aside>

      <section class="detail">
        <div ref="detail" class="detail-scroll">
          <div class="title-row">
            <h2>核销明细</h2><span class="tag blue">已选 {{ selected.length }} 条</span>
            <div class="spacer"></div>
            <button class="link" @click="copyRows" :disabled="!selected.length">
              <el-icon :size="15"><CopyDocument /></el-icon>复制开单明细
            </button>
          </div>
          <div v-if="receipt" class="info receipt" :class="{ caution: receipt.leftover.length || receipt.pendingReceive }" role="status">
            <div class="grow">
              <b>{{ receipt.no }}</b> 已核销 {{ receipt.count }} 笔，同源 {{ receipt.sourceMatched }} 笔
              <template v-if="receipt.receivedNow"> · 已确认实物收货</template>
              <template v-else-if="receipt.pendingReceive">
                · {{ receipt.receiveFailed ? '收货未确认，请仅补办收货' : '实物待收' }}
                <button v-if="hasPerm('wh:receive')" class="link" @click="openReceiveQueue(receipt.id)">去确认收货</button>
              </template>
              <div v-if="receipt.details.length" class="receipt-lines">
                <div v-for="r in receipt.details" :key="r.event_id">
                  {{ r.code }} · 登记 #{{ r.event_id }} · 已核销 {{ fmtQty(r.allocated) }} {{ r.unit }}
                  <strong v-if="Number(r.remaining) > 0">，仍有 {{ fmtQty(r.remaining) }} {{ r.unit }} 待核销</strong>
                </div>
              </div>
              <small v-if="receipt.leftover.length">
                退库单剩余待摊 {{ receipt.leftover.map(l => '第' + l.line_no + '行 ' + fmtQty(l.unallocated)).join('，') }}
                <router-link v-if="hasPerm('recon:view')" class="link" to="/recon">查看对账差异</router-link>
              </small>
            </div>
            <button class="icon" aria-label="关闭核销回执" @click="receipt = null"><el-icon><Close /></el-icon></button>
          </div>
          <div v-if="hiddenCount" class="info caution" role="status">
            <span>有 {{ hiddenCount }} 条已选记录在筛选范围外，仍参与本次试算和复制。</span>
            <button class="link" @click="selectRows(selectedVisible)">移除这些记录</button>
          </div>
          <div v-if="doc" class="suggest" :class="{ caution: !doc.erp_approved }">
            <span class="symbol"><el-icon :size="21"><Document /></el-icon></span>
            <div class="grow">
              <div class="line">
                <b>{{ pinnedId ? '指定退库单' : '推荐退库单' }}</b>
                <router-link v-if="hasPerm('erp:view')" :to="{ path: '/erp', query: { q: doc.no, exact: '1' } }">
                  <b class="bill">{{ doc.no }}</b>
                </router-link>
                <b v-else class="bill">{{ doc.no }}</b>
                <span v-if="doc.erp_approved" class="verified"><el-icon :size="14"><CircleCheck /></el-icon>已审核</span>
                <span v-else class="warn">{{ approvalStatus(doc) }}</span>
                <span v-if="doc.history_source_only || doc.src_scope === 'MIXED'" class="tag warn">{{ srcScopeMeta(doc).label }}</span>
              </div>
              <small>
                源出库单 {{ doc.sourceNos }}　·　{{ doc.lines.length }} 行物料　·　
                <button v-if="canReceive" class="link" @click="openReceiveQueue(doc.id)">实物待收</button>
                <template v-else>{{ doc.received ? '实物已收' : '实物待收' }}</template>
              </small>
            </div>
            <button class="link change-bill" @click="showDocs"><el-icon :size="15"><Switch /></el-icon>更换单据</button>
          </div>
          <details v-if="doc" class="bill-details" :key="doc.id" open>
            <summary>
              <el-icon><ArrowDown /></el-icon>
              <b>退库单明细</b><span class="muted">{{ doc.lines.length }} 行</span>
              <span class="spacer"></span>
              <span class="status" :class="sim.leftoverLines.length ? 'warn' : 'ok'">
                <el-icon><Warning v-if="sim.leftoverLines.length" /><CircleCheck v-else /></el-icon>
                {{ sim.leftoverLines.length ? '试算后 ' + sim.leftoverLines.length + ' 行仍有余量' : '本次可全部分摊' }}
              </span>
            </summary>
            <table>
              <thead>
                <tr><th>物料 / 源单行</th><th class="num">待摊</th><th class="num">本次分摊</th><th class="num">剩余待摊</th></tr>
              </thead>
              <tbody>
                <tr v-for="l in doc.lines" :key="l.id">
                  <td>
                    <span class="muted">#{{ l.line_no }}</span> <b>{{ l.material }}</b>
                    <span class="muted">{{ l.material_code }}</span>
                    <span v-if="l.src_bill_no" class="muted">
                      <router-link v-if="hasPerm('erp:view')" :to="{ path: '/erp', query: { q: l.src_bill_no, exact: '1' } }">{{ l.src_bill_no }}</router-link>
                      <template v-else>{{ l.src_bill_no }}</template>
                      <template v-if="l.src_line_no"> #{{ l.src_line_no }}</template>
                    </span>
                  </td>
                  <td class="num">{{ sim.linePreviews[l.id].before }} {{ l.unit }}</td>
                  <td class="num blue"><b>{{ sim.linePreviews[l.id].willAlloc }} {{ l.unit }}</b></td>
                  <td class="num" :class="{ warn: sim.linePreviews[l.id].after }">{{ sim.linePreviews[l.id].after }} {{ l.unit }}</td>
                </tr>
              </tbody>
            </table>
          </details>
          <div v-else-if="docsFailed" class="info caution missing">
            在管退库单加载失败，请重试。
            <button class="link" @click="load">重新加载</button>
          </div>
          <div v-else-if="docsLoading && !hasLoadedDocs" class="info docs-loading" role="status">
            <el-icon class="is-loading"><Loading /></el-icon>
            <span>正在加载在管退库单…（左侧待核销记录可先筛选和勾选）</span>
          </div>
          <div v-else-if="selected.length" class="info missing">
            暂无在管待分摊退库单。
            <button class="link" @click="emit('open-fetch')">按单号查找</button>
            <router-link v-if="hasPerm('erp:view')" class="link" to="/erp?doc_type=TL">查看金蝶单据</router-link>
          </div>
          <div v-else-if="hasLoadedPending || hasLoadedDocs" class="empty">
            {{ rows.length ? '勾选退库记录后，系统将推荐退库单并试算核销数量。' : '暂无待核销记录' }}
            <button v-if="managed.length" class="link" @click="showDocs">选择待分摊退库单</button>
          </div>

          <div v-if="doc || selected.length" class="line sub">
            <h3>{{ doc ? '退库记录试算' : '已选退库明细' }}</h3><div class="spacer"></div>
            <div v-if="doc" class="line picks">
              <button v-if="pinnedId" class="link" @click="pinnedId = null">恢复自动推荐</button>
              <button class="link" :disabled="!sameSource.length" @click="selectMatches(sameSource)">选同源记录 <b>{{ sameSource.length }}</b></button>
              <button class="link" :disabled="!compatible.length" @click="selectMatches(compatible)">选同物料 <b>{{ compatible.length }}</b></button>
            </div>
          </div>
          <table v-if="selected.length" class="trial">
            <thead>
              <tr>
                <th>退库物料 / 源单</th><th>持有人 / 登记日</th><th class="num">待核销</th>
                <template v-if="doc">
                  <th class="num">本次核销</th><th class="num">剩余待核销</th>
                  <th class="result" title="同源优先，同级按登记时间分摊">匹配结果 <el-icon><InfoFilled /></el-icon></th>
                </template>
                <th aria-label="移出选择"></th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="e in selected" :key="e.event_id">
                <td>
                  <div class="line material">
                    <b :title="[e.material_code, e.spec].filter(Boolean).join(' · ')">{{ e.material }}</b>
                    <span class="kind" :class="e.return_kind === 'SCRAP' ? 'warn' : 'ok'">{{ e.return_kind === 'SCRAP' ? '报废' : '良品' }}</span>
                  </div>
                  <small>
                    {{ e.source_doc || '无源单' }}<template v-if="e.source_line_no"> #{{ e.source_line_no }}</template> ·
                    <router-link :to="'/line/' + e.line_id" :title="e.created_at">{{ e.code }}</router-link>
                    <template v-if="e.scrap_reason"> · {{ dictName('SCRAP_REASON', e.scrap_reason) }}</template>
                  </small>
                </td>
                <td class="holder">{{ e.holder || '—' }}<small :title="e.created_at">{{ returnDate(e.created_at) }}</small></td>
                <td class="num" data-label="待核销">{{ fmtQty(e.rest) }} {{ e.unit }}</td>
                <template v-if="doc">
                  <td class="num blue" data-label="本次核销"><b>{{ preview(e).willAlloc }} {{ e.unit }}</b></td>
                  <td class="num" data-label="剩余待核销" :class="{ warn: preview(e).after }">{{ preview(e).after }} {{ e.unit }}</td>
                  <td class="result">
                    <span class="status" :class="preview(e).tier < 2 ? 'ok' : 'warn'">
                      <el-icon :size="15"><CircleCheck v-if="preview(e).tier < 2" /><Warning v-else /></el-icon>
                      {{ tierNames[preview(e).tier] }}
                    </span>
                  </td>
                </template>
                <td class="remove">
                  <button class="icon" title="移出已选" :aria-label="'移出 ' + e.material" @click="checked.delete(e.event_id)">
                    <el-icon><Close /></el-icon>
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
          <div v-else-if="doc" class="empty">{{ rows.length ? '请勾选退库记录，或选择同源记录试算。' : '暂无待核销记录' }}</div>
          <div v-if="sim.eventRemains.length" class="info caution remainder" role="status">
            <el-icon :size="17"><InfoFilled /></el-icon><b>余量提醒</b>
            <span v-if="remainingEvent">
              {{ remainingEvent.holder }} {{ returnDate(remainingEvent.created_at) }} 登记的{{ remainingEvent.material }}仍有
              <strong>{{ preview(remainingEvent).after }} {{ remainingEvent.unit }}</strong> 待核销。
            </span>
            <span v-else>{{ sim.eventRemains.length }} 条记录仍有余量，需继续核销。</span>
          </div>
          <div v-if="sim.crossDoc || sim.unmatchedSelected.length" class="info caution">
            {{ sim.crossDoc ? '包含不同源出库单，请核对跨单分摊。' : '' }}
            {{ sim.unmatchedSelected.length ? sim.unmatchedSelected.length + ' 条物料不匹配，本次不会核销。' : '' }}
          </div>
        </div>
        <footer class="action">
          <span v-if="blocked" class="warn">{{ blocked }}</span>
          <span v-else>本次核销 <strong class="blue">{{ sim.allocCount }}</strong> 笔</span>
          <div class="spacer"></div>
          <template v-if="canAllocate">
            <label class="check" v-if="canReceive">
              <input type="checkbox" v-model="alsoReceive" :disabled="!!blocked || allocating || loading" />
              <span>同时确认整单实物已收<template v-if="doc.lines.length === 1">（{{ fmtQty(doc.lines[0].qty) }} {{ doc.lines[0].unit }}）</template></span>
            </label>
            <button class="primary" :disabled="!!blocked || allocating || loading" @click="reviewing = true">
              <el-icon :size="17"><Check /></el-icon>{{ withReceipt ? '核销并确认收货' : '仅确认核销' }}
            </button>
          </template>
        </footer>
      </section>
    </div>

    <div v-if="mode === 'receive' && docsFailed && !failed" class="empty">
      退库单数据加载失败，请重新加载后核对。
      <button class="btn" @click="load">重新加载</button>
    </div>
    <ReceiveQueue v-if="receiveMounted" v-show="mode === 'receive' && !docsFailed" ref="receiveQueue" :docs="waiting"
      :active="mode === 'receive' && !docsFailed" :loading="docsLoading || allocating" :refresh-token="docsRefreshToken"
      @received="afterReceive" />

    <el-dialog v-model="reviewing" class="return-dialog" append-to-body destroy-on-close width="min(560px, 94vw)" top="8vh"
      :title="withReceipt ? '核销并确认整单收货' : '仅确认核销'">
      <div v-if="doc" class="review">
        <div>退库单 <b>{{ doc.no }}</b> · 已选 {{ selected.length }} 条记录</div>
        <div class="scope" :class="{ warning: withReceipt }">
          {{ withReceipt ? '请确认整单实物均已收到，包括本次未核销的物料。' : '本次仅核销，不改变实物收货状态。' }}
        </div>
        <div class="review-lines">
          <table>
            <thead><tr><th>退库单物料</th><th>本次核销</th><th>整单应收</th></tr></thead>
            <tbody>
              <tr v-for="l in doc.lines" :key="l.id">
                <td>#{{ l.line_no }} {{ l.material }}<small>{{ l.material_code }} {{ l.spec }}</small></td>
                <td><b>{{ sim.linePreviews[l.id].willAlloc }} {{ l.unit }}</b></td>
                <td>{{ fmtQty(l.qty) }} {{ l.unit }}</td>
              </tr>
            </tbody>
          </table>
        </div>
        <div v-if="sim.crossDoc" class="warning">含跨单分摊，请核对源出库单 {{ doc.sourceNos }}。</div>
        <div v-if="hiddenCount" class="warning">包含筛选范围外的 {{ hiddenCount }} 条记录。</div>
        <div v-if="sim.unmatchedSelected.length" class="warning">{{ sim.unmatchedSelected.length }} 条记录物料不匹配，本次不会核销。</div>
        <div v-if="sim.eventRemains.length">{{ sim.eventRemains.length }} 条记录仍有余量，需继续核销。</div>
      </div>
      <template #footer>
        <el-button @click="reviewing = false">返回核对</el-button>
        <el-button type="primary" :disabled="!!blocked || allocating || loading || failed" @click="allocate">
          {{ withReceipt ? '确认核销并收货' : '确认核销' }}
        </el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="picking" class="return-dialog" append-to-body title="选择待分摊退库单" width="min(610px, 94vw)" top="8vh">
      <div class="pick-search">
        <el-input v-model="docQuery" clearable placeholder="搜索单号、源单号、物料或备注" aria-label="搜索待分摊退库单" />
        <el-checkbox v-model="includeHistory">包含历史源单</el-checkbox>
      </div>
      <div class="options" v-loading="(docsLoading && !hasLoadedDocs) || (pickerHistoryLoading && !displayedOptions.length)">
        <button v-for="{ doc: d, sourceMatched, total } in displayedOptions" :key="d.id" :class="{ current: doc?.id === d.id }"
          :disabled="loading || allocating" @click="choose(d)">
          <span>
            <b>{{ d.no }}</b> <small v-if="d.history_source_only">历史源单</small>
            <small>源单 {{ d.sourceNos }} · {{ d.lines.length }} 行 · {{ d.doc_date }}</small>
          </span>
          <span :class="{ matched: sourceMatched, partial: !sourceMatched && total }">
            {{ sourceMatched ? '同源 ' + sourceMatched + ' 条' : total ? '同物料 ' + total + ' 条' : '未匹配' }}
          </span>
          <span>{{ approvalStatus(d) }}</span>
          <el-icon><ArrowRight /></el-icon>
        </button>
        <div v-if="pickerHistoryError" class="picker-more">
          <span class="warn">历史源单加载失败</span>
          <button class="link" @click="loadPickerHistory({ page: Math.max(1, pickerHistoryPage), reset: !pickerHistoryDocs.length })">重试</button>
        </div>
        <div v-else-if="hasMorePickerLocal || hasMorePickerServer" class="picker-more">
          <button class="btn" :disabled="pickerHistoryLoading" @click="showMorePickerOptions">
            <template v-if="pickerHistoryLoading">正在加载更多…</template>
            <template v-else-if="hasMorePickerLocal">显示更多（还有 {{ options.length - displayedOptions.length }} 张）</template>
            <template v-else>继续加载历史源单（已加载 {{ pickerHistoryDocs.length }} / {{ pickerHistoryTotal }} 张）</template>
          </button>
        </div>
        <el-empty v-if="!displayedOptions.length && !docsLoading && !pickerHistoryLoading" description="未找到可分摊的退库单" :image-size="64" />
      </div>
      <template #footer>
        <el-button @click="picking = false">取消</el-button>
        <el-button type="primary" plain @click="picking = false; emit('open-fetch', docQuery)">按单号查找</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.returns { flex: 1; display: flex; flex-direction: column; min-width: 0; min-height: 0; }
.target-info { display: flex; margin: 0; border-radius: 0; border-width: 0 0 1px; padding: 10px 20px; overflow-wrap: anywhere; }
.target-info .link { white-space: nowrap; }
.review { display: grid; grid-template-columns: minmax(0, 1fr); gap: 10px; line-height: 1.6; overflow-wrap: anywhere; }
.review .scope { padding: 9px 12px; border-radius: 7px; background: #f0f6ff; color: #315786; }
.review .warning { color: #9a5b09; }
.review .scope.warning { background: #fffbf1; }
.review-lines { max-height: 42vh; overflow: auto; }
.review table { width: 100%; border-spacing: 0; font-size: 13px; }
.review th, .review td { text-align: right; padding: 9px; white-space: nowrap; border-bottom: 1px solid var(--line); }
.review th { position: sticky; top: 0; background: #f5f8fc; font-weight: 500; }
.review th:first-child, .review td:first-child { text-align: left; white-space: normal; }
.review small { display: block; color: var(--ink2); }
.split { grid-template-columns: clamp(344px, 29%, 413px) minmax(0, 1fr); }
.queue { background: #f8fafd; }
.tools { padding: var(--return-gap) 15px 10px; background: white; border: 0; }
.filters { display: grid; grid-template-columns: repeat(4, 1fr); gap: 2px; background: #f2f5f9; padding: 3px; border-radius: 8px; }
.filters button { padding: 6px 0; }
.filters button.on { background: white; box-shadow: 0 1px 4px #273c5b21; color: #1b58da; }
.all {
  display: flex; justify-content: space-between; align-items: center; gap: 6px; flex-wrap: wrap;
  padding: 4px 17px 12px; border-bottom: 1px solid var(--line); background: white;
}
.grouped { padding: 14px; }
.queue .compact-toolbar { background: white; border-block: 1px solid var(--line); }
.queue .primary { width: 100%; }
.detail { min-width: 0; --pad: clamp(18px, 1.9vw, 32px); }
.detail-scroll { padding-block: var(--return-gap); }
.title-row .link { color: #425b7a; }
.receipt { display: flex; align-items: flex-start; }
.receipt:not(.caution) { background: #f0f9f6; border-color: #d2eddf; color: #11694f; }
.missing, .picks, .sub, .material { flex-wrap: wrap; }
.receipt-lines { margin-top: 5px; max-height: 104px; overflow: auto; line-height: 1.6; }
.receipt-lines strong { color: #985600; }
.suggest, .receipt, td, .remainder { overflow-wrap: anywhere; }
.detail .suggest {
  margin-top: var(--return-gap); padding: clamp(7px, 4vh - 22px, 15px) 16px;
  border-radius: 11px 11px 0 0;
}
.suggest .symbol { width: 42px; height: 42px; border: 1px solid #dae8ff; color: var(--blue); background: white; }
.suggest .bill { font-size: 18px; color: #16396c; }
.suggest a:hover .bill { color: var(--blue); }
.suggest .verified { padding: 2px 7px; border-radius: 6px; background: #def5ea; }
.suggest .change-bill {
  background: white; color: #255ecf; border: 1px solid #cfdef8; border-radius: 7px; padding: 7px 11px;
}
.suggest .change-bill:hover { background: #f7faff; border-color: #9ebbf2; text-decoration: none; }
.bill-details { border: 1px solid #d5e4fc; border-top: 0; border-radius: 0 0 11px 11px; overflow: hidden; }
.caution + .bill-details { border-color: #fae8bf; }
summary {
  cursor: pointer; display: flex; gap: 7px; align-items: center; flex-wrap: wrap; font-size: 13px;
  padding: clamp(5px, 3vh - 17px, 10px) 17px; list-style: none;
}
summary:hover { background: #fafcff; }
summary::-webkit-details-marker { display: none; }
summary > .el-icon { color: #577296; }
details:not([open]) summary > .el-icon { transform: rotate(-90deg); }
.bill-details :is(td, th) { padding: clamp(5px, 2.5vh - 13px, 9px) 17px; }
.bill-details td .muted { font-size: 12px; margin-right: 4px; }
.bill-details td b { margin-right: 5px; }
.bill-details tr:last-child td { border-bottom: none; }
.bill-details .status { font-size: 12px; }
.sub { margin: var(--return-gap) 0 10px; }
.sub h3 { font-size: 17px; }
.sub .picks { margin: 0; gap: 12px; }
.picks b { background: #eef4ff; border-radius: 5px; padding-inline: 5px; font-size: 12px; line-height: 20px; }
.detail td.num { font-size: 15px; font-variant-numeric: tabular-nums; }
.detail td.blue b { font-size: inherit; font-weight: 650; }
.detail td.blue + td { color: #76869d; }
.detail td.blue + td.warn { color: #ae5a07; font-weight: 650; }
.trial td { padding-block: clamp(5px, 3vh - 17px, 11px); }
.trial small { margin-top: 3px; color: #627692; }
.trial .material b { font-weight: 600; }
.trial .result { padding-left: clamp(12px, 2vw, 38px); width: auto; }
.trial th .el-icon { color: #8496ae; vertical-align: middle; }
.trial .holder { max-width: 13em; }
.trial .remove { padding-inline: 0; width: 30px; }
.remove button { width: 26px; height: 26px; }
.remove button:hover { color: #be3e30; background: #ffeeea; }
.remainder {
  display: flex; align-items: center; gap: 9px; background: #fff8eb; border-color: #f8e6c7; color: #835017;
  margin-top: var(--return-gap); padding: 9px 13px;
}
.remainder > b { flex: none; }
.remainder .el-icon { color: #d48217; }
.pick-search { display: flex; align-items: center; gap: 12px; margin-bottom: 12px; }
.options { display: grid; gap: 9px; min-height: 70px; max-height: 54vh; overflow: auto; }
.options button {
  display: flex; align-items: center; cursor: pointer; background: white; color: var(--ink2);
  padding: 12px 14px; border: 1px solid var(--line); border-radius: 8px; text-align: left;
  gap: 12px; font-size: 13px; white-space: nowrap;
}
.options button.current, .options button:hover { border-color: #97baf1; background: var(--brand-soft); }
.options button span:first-child { flex: 1; overflow-wrap: anywhere; white-space: normal; }
.options b { color: var(--ink); font-size: 14px; }
.options small { font-size: 12px; }
.options small:last-child { display: block; margin-top: 5px; }
.options .matched { color: var(--ok); }
.options .partial { color: var(--warn); }
.docs-loading { display: flex; align-items: center; gap: 8px; }
.picker-more { display: flex; align-items: center; justify-content: center; gap: 10px; padding: 6px 0 2px; }
@container warehouse (max-width: 1150px) {
  .split { grid-template-columns: 306px minmax(0, 1fr); }
  .grouped { padding: 10px; }
  .detail { --pad: 16px; }
  .trial :is(th, td) { padding-inline: 6px; }
  .trial .result, .bill-details :is(td, th) { padding-inline: 10px; }
}
@container warehouse (max-width: 960px) {
  .split { grid-template-columns: 284px minmax(0, 1fr); }
  .detail { --pad: 13px; }
  .detail .suggest { padding-inline: 10px; }
  .suggest .bill { font-size: 15px; }
  .trial .result .el-icon { display: none; }
  .trial :is(th, td), .trial .result { padding-inline: 4px; font-size: 12px; }
  .detail td.num { font-size: 14px; }
  .trial .remove { width: 25px; }
  .sub .picks { gap: 8px; }
}
@container warehouse (max-width: 660px) {
  .detail { --pad: 11px; }
  .detail-scroll .bill-details table, .detail-scroll .trial { display: table; }
  .detail .suggest { position: relative; display: block; }
  .suggest .grow > .line { padding-right: 74px; }
  .suggest .change-bill { position: absolute; top: 8px; right: 8px; padding: 4px 6px; font-size: 12px; }
  .suggest .change-bill .el-icon, .suggest .verified .el-icon { display: none; }
  .bill-details summary { padding: 7px 9px; font-size: 12px; gap: 5px; }
  .sub h3 { font-size: 15px; }
  .sub button { font-size: 12px; }
  .remainder { font-size: 12px; align-items: baseline; }
}
@container warehouse (max-width: 560px) {
  .target-info { padding: 8px 11px; font-size: 12px; }
  .bill-details { overflow-x: auto; }
  /* 在窄屏上允许物料列收窄，保留数量的小数位。 */
  .detail .detail-scroll .bill-details table tr > :is(th, td):first-child { min-width: 0; width: auto; white-space: normal; }
  .detail-scroll .bill-details table .num { white-space: normal; overflow-wrap: normal; font-size: 12px; }
  .detail-scroll .bill-details table th.num { white-space: nowrap; }
  .detail-scroll .bill-details table td.blue b { margin: 0; font-size: inherit; }
  .bill-details td .muted:not(:first-child) { display: block; font-size: 11px; }
  .detail-scroll .trial { display: block; }
  .detail-scroll .trial thead { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
  .trial tbody { display: grid; gap: 8px; }
  .trial tr {
    display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); align-items: center;
    border: 1px solid var(--line); border-radius: 8px; padding: 8px; gap: 8px 0;
  }
  .detail-scroll .trial tr td { padding: 0; border: none; white-space: normal; overflow-wrap: anywhere; }
  .detail-scroll .trial tr td:first-child { grid-area: 1 / 1 / 2 / 4; min-width: 0; padding-right: 24px; }
  .trial .remove { grid-area: 1 / 3; justify-self: end; align-self: start; }
  .trial .holder { grid-area: 3 / 1 / 4 / 3; display: flex; align-items: center; gap: 5px; }
  .trial .holder small { margin-top: 0; }
  .trial .result { grid-area: 3 / 3; justify-self: end; }
  .detail-scroll .trial tr .num { grid-row: 2; text-align: center; background: #f5f8fc; padding-block: 6px; }
  .trial .num::before { content: attr(data-label); display: block; font-size: 11px; color: var(--ink2); margin-bottom: 3px; }
  .action .check { order: -1; flex-basis: 100%; max-width: none; }
  .action .primary { margin-left: auto; }
}
@media (max-width: 480px) {
  .options button { gap: 6px; padding: 10px 8px; flex-wrap: wrap; font-size: 12px; }
  .options button span:first-child { flex-basis: 100%; }
}
</style>
