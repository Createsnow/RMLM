<script setup>
import { computed, nextTick, onDeactivated, ref, shallowRef, watch, watchEffect } from 'vue'
import { ElMessage } from 'element-plus'
import { api } from '../api'
import { listErpDocs } from '../apis/requisitions'
import { fmtQty, fromMilli } from '../disposalFlow'
import {
  awaitingReceipt,
  buildAutoReturnWires,
  groupEventsByRequisition,
  inDefaultReceiveQueue,
  matchReqGroups,
  multiAllocationReceipt,
  normalizeReturnDoc,
  pendingEvents,
  rankReturnDocs,
  reqGroupKey,
  reviewReturnWires,
  sanitizeReturnWires,
  selectedReturnDocs
} from '../components/warehouse/returnWork'
import { hasPerm } from '../store'
import { findTab } from '../tabs'
import { copyText } from '../utils'
import ReceiveQueue from '../components/warehouse/ReceiveQueue.vue'
import { receiptNotice } from '../components/warehouse/receiveResult'
import ReturnDocDrawer from '../components/warehouse/ReturnDocDrawer.vue'
import ReturnMappingCanvas from '../components/warehouse/ReturnMappingCanvas.vue'

const props = defineProps({
  mode: { type: String, default: 'pending' },
  grouped: { type: Boolean, default: true },
  eventId: { type: Number, default: null },
  canSync: Boolean
})
const emit = defineEmits(['mode', 'stats', 'changed', 'open-fetch', 'select', 'clear-event'])

const rows = shallowRef([])
const docs = shallowRef([])
const extraDocs = shallowRef([])
const pendingLoading = ref(false)
const docsLoading = ref(false)
const hasLoadedPending = ref(false)
const hasLoadedDocs = ref(false)
const pendingFailed = ref(false)
const docsFailed = ref(false)
const allocating = ref(false)
const receiveMounted = ref(props.mode === 'receive')
const docsRefreshToken = ref(0)

const receiveQueue = ref(null)
const queueRef = ref(null)
const canvasRef = ref(null)

const search = ref('')
const filter = ref('全部')
const ledgerLine = ref(null)
const reqFocus = ref(null)
const fromRecon = ref(false)
const multiMode = ref(false)
const selectedReqKeys = ref([])
const joinedDocIdsByScope = ref({})
const wiresByScope = ref({})
const reconBackTo = computed(() => findTab('/recon')?.fullPath || '/recon?tab=docs')

const drawerOpen = ref(false)
const confirmOpen = ref(false)
const alsoReceive = ref(false)
const receipt = ref(null)

const loading = computed(() => pendingLoading.value || docsLoading.value)
const failed = computed(() => pendingFailed.value && docsFailed.value)
const canAllocate = computed(() => hasPerm('disposal:allocate'))
const canPick = computed(() => hasPerm('disposal:view') || hasPerm('erp:view'))
const canReceivePerm = computed(() => hasPerm('wh:receive'))

watch(() => props.mode, m => {
  if (m === 'receive') receiveMounted.value = true
}, { immediate: true })

const allDocs = computed(() => {
  if (!extraDocs.value.length) return docs.value
  const map = new Map()
  for (const d of docs.value) map.set(d.id, d)
  for (const d of extraDocs.value) if (!map.has(d.id)) map.set(d.id, d)
  return [...map.values()]
})
const docById = computed(() => new Map(allDocs.value.map(d => [d.id, d])))
const waiting = computed(() => docs.value.filter(inDefaultReceiveQueue))
const managedUnalloc = computed(() =>
  docs.value.filter(d => d.allocState !== 'DONE' && !d.history_source_only && d.erp_cancel_status !== 'B')
)

const filteredRows = computed(() =>
  ledgerLine.value === null ? rows.value : rows.value.filter(e => e.line_id === ledgerLine.value)
)

const allReqGroups = computed(() => groupEventsByRequisition(filteredRows.value, managedUnalloc.value))
const reqGroupByKey = computed(() => new Map(allReqGroups.value.map(g => [g.key, g])))

const searchedGroups = computed(() => {
  const kw = search.value.trim().toLowerCase()
  if (!kw) return allReqGroups.value
  return allReqGroups.value.filter(g => g.searchText.includes(kw))
})

const filterBuckets = computed(() => ({
  全部: searchedGroups.value,
  多单: searchedGroups.value.filter(g => g.multi),
  超期: searchedGroups.value.filter(g => g.overdue),
  待审: searchedGroups.value.filter(g => g.hasUnapprovedOnly)
}))

const visibleReqGroups = computed(() => filterBuckets.value[filter.value] || [])

const activeReqGroups = computed(() => {
  if (reqFocus.value?.missedAll) return []
  const picked = selectedReqKeys.value.map(k => reqGroupByKey.value.get(k)).filter(Boolean)
  if (picked.length) return picked
  return visibleReqGroups.value.length ? [visibleReqGroups.value[0]] : []
})

const activeScopeKey = computed(() => activeReqGroups.value.map(g => g.key).sort().join('+'))
const activeEvents = computed(() => activeReqGroups.value.flatMap(g => g.events))
const candidateDocs = computed(() => selectedReturnDocs(activeReqGroups.value))
const activeOutboundGroups = computed(() => activeReqGroups.value.flatMap(g => g.outboundDocs))

const targetEvent = computed(() =>
  props.eventId === null ? null : (rows.value.find(e => e.event_id === props.eventId) || null)
)

function defaultJoinedIdsFor(events) {
  const ranked = rankReturnDocs(managedUnalloc.value, events)
  const sameSrc = ranked.filter(c => c.sourceMatched > 0).map(c => c.doc.id)
  if (sameSrc.length) return sameSrc
  return ranked.length ? [ranked[0].doc.id] : []
}

function ensureScopeInitialized(scopeKey, events) {
  if (!scopeKey || !events.length) return
  if (!joinedDocIdsByScope.value[scopeKey]) {
    const ids = defaultJoinedIdsFor(events)
    joinedDocIdsByScope.value = { ...joinedDocIdsByScope.value, [scopeKey]: ids }
  }
  if (!wiresByScope.value[scopeKey]) {
    const joinedDocs = (joinedDocIdsByScope.value[scopeKey] || []).map(id => docById.value.get(id)).filter(Boolean)
    const wires = buildAutoReturnWires(events, joinedDocs)
    wiresByScope.value = { ...wiresByScope.value, [scopeKey]: wires }
  }
}

watch(
  [activeScopeKey, activeEvents, hasLoadedDocs, hasLoadedPending, loading],
  ([scopeKey, events, docsReady, pendingReady, isLoading]) => {
    if (isLoading || !scopeKey || !events.length || !docsReady || !pendingReady) return
    ensureScopeInitialized(scopeKey, events)
  },
  { immediate: true }
)

watch(visibleReqGroups, list => {
  if (reqFocus.value?.missedAll) return
  const valid = selectedReqKeys.value.filter(k => reqGroupByKey.value.has(k))
  if (valid.length !== selectedReqKeys.value.length) {
    selectedReqKeys.value = valid
  }
  if (!selectedReqKeys.value.length && list.length) {
    selectedReqKeys.value = [list[0].key]
  }
}, { immediate: true })

const currentJoinedDocIds = computed(() => joinedDocIdsByScope.value[activeScopeKey.value] || [])
const currentJoinedDocIdSet = computed(() => new Set(currentJoinedDocIds.value))
const currentTlDocs = computed(() =>
  currentJoinedDocIds.value
    .map(id => docById.value.get(id))
    .filter(d => d && d.allocState !== 'DONE')
)
const currentWires = computed(() => wiresByScope.value[activeScopeKey.value] || [])

const review = computed(() =>
  reviewReturnWires(currentWires.value, activeEvents.value, currentTlDocs.value, { canAllocate: canAllocate.value })
)

const canReceiveInConfirm = computed(() => canReceivePerm.value && review.value.receivableDocs.length > 0)

watch([activeScopeKey, currentWires], () => {
  if (!activeScopeKey.value) drawerOpen.value = false
  alsoReceive.value = false
  confirmOpen.value = false
})

function setScopeWires(nextWires) {
  const key = activeScopeKey.value
  if (!key) return
  wiresByScope.value = { ...wiresByScope.value, [key]: nextWires }
}

function setScopeJoinedIds(nextIds) {
  const key = activeScopeKey.value
  if (!key) return
  joinedDocIdsByScope.value = { ...joinedDocIdsByScope.value, [key]: nextIds }
}

function onAddWire({ eventId, erpDocId, erpLineId, qtyMilli }) {
  const pairKey = `${eventId}:${erpLineId}`
  const existing = currentWires.value.filter(w => w.key !== pairKey)
  setScopeWires([...existing, { key: pairKey, eventId, erpDocId, erpLineId, qtyMilli, manual: true }])
}

function onUpdateWire({ key, qtyMilli }) {
  setScopeWires(currentWires.value.map(w => (w.key === key ? { ...w, qtyMilli, manual: true } : w)))
}

function onRemoveWire(key) {
  setScopeWires(currentWires.value.filter(w => w.key !== key))
  ElMessage.success('已断开该连线')
}

function autoWireCurrent() {
  if (!activeScopeKey.value) return
  canvasRef.value?.cancelLinking()
  canvasRef.value?.closePopover()
  const wires = buildAutoReturnWires(activeEvents.value, currentTlDocs.value)
  setScopeWires(wires)
  ElMessage.success(wires.length ? `已自动连线 ${wires.length} 条（同源优先）` : '当前画布暂无可自动匹配的同物料连线')
}

function clearCurrentWires() {
  if (!activeScopeKey.value) return
  canvasRef.value?.cancelLinking()
  canvasRef.value?.closePopover()
  setScopeWires([])
  ElMessage.info('已清空连线，可点击或拖拽端口手动连线')
}

function rememberExtraDoc(d) {
  if (!d || docs.value.some(item => item.id === d.id)) return
  extraDocs.value = [...extraDocs.value.filter(item => item.id !== d.id), d]
}

function onAddDocToCanvas(doc) {
  if (!doc || !activeScopeKey.value) return
  rememberExtraDoc(doc)
  if (!currentJoinedDocIds.value.includes(doc.id)) {
    setScopeJoinedIds([...currentJoinedDocIds.value, doc.id])
    ElMessage.success(`已加入退库单 ${doc.no}，可手动连线或点击「自动连线」`)
  }
}

function onRemoveDocFromCanvas(docId) {
  if (!activeScopeKey.value) return
  canvasRef.value?.closePopover()
  setScopeJoinedIds(currentJoinedDocIds.value.filter(id => id !== docId))
  setScopeWires(currentWires.value.filter(w => w.erpDocId !== docId))
}

function selectReqGroup(group) {
  if (props.eventId !== null && (!targetEvent.value || reqGroupKey(targetEvent.value) !== group.key)) {
    emit('clear-event')
  }
  reqFocus.value = null
  canvasRef.value?.cancelLinking()
  canvasRef.value?.closePopover()
  if (multiMode.value) {
    toggleMultiReq(group.key)
    return
  }
  selectedReqKeys.value = [group.key]
  emit('select')
}

function toggleMultiReq(key) {
  if (props.eventId !== null) emit('clear-event')
  reqFocus.value = null
  const exists = selectedReqKeys.value.includes(key)
  if (exists && selectedReqKeys.value.length === 1) {
    ElMessage.info('至少保留 1 个选中申请')
    return
  }
  selectedReqKeys.value = exists
    ? selectedReqKeys.value.filter(k => k !== key)
    : [...selectedReqKeys.value, key]
  emit('select')
}

function toggleMultiMode() {
  multiMode.value = !multiMode.value
  if (!multiMode.value && selectedReqKeys.value.length > 1) {
    selectedReqKeys.value = [selectedReqKeys.value[0]]
  }
  if (multiMode.value && props.eventId !== null) emit('clear-event')
}

function rowTooltip(group) {
  return [
    group.requisitionNo,
    group.projectCode,
    `${group.outDocCount} 张出库单`,
    `${group.eventCount} 条待核退库`,
    group.tlCount ? `匹配 ${group.tlCount} 张退库单` : '暂无匹配退库单'
  ].filter(Boolean).join(' · ')
}

function resetFilters() {
  ledgerLine.value = null
  reqFocus.value = null
  filter.value = '全部'
  search.value = ''
}

function clearReqFocus() {
  reqFocus.value = null
  if (!selectedReqKeys.value.length && visibleReqGroups.value.length) {
    selectedReqKeys.value = [visibleReqGroups.value[0].key]
  }
}

function resetQueue() {
  resetFilters()
  fromRecon.value = false
  multiMode.value = false
  selectedReqKeys.value = allReqGroups.value.length ? [allReqGroups.value[0].key] : []
  joinedDocIdsByScope.value = {}
  wiresByScope.value = {}
  receipt.value = null
  alsoReceive.value = false
  confirmOpen.value = false
  drawerOpen.value = false
  canvasRef.value?.cancelLinking()
  canvasRef.value?.closePopover()
  receiveQueue.value?.reset()
}

function focusLedgerLine(id) {
  resetQueue()
  ledgerLine.value = id
  const matched = rows.value.filter(e => e.line_id === id)
  if (matched.length) {
    selectedReqKeys.value = [reqGroupKey(matched[0])]
  }
  return matched.length
}

function focusEvent() {
  resetFilters()
  multiMode.value = false
  drawerOpen.value = false
  confirmOpen.value = false
  if (!targetEvent.value) return
  const key = reqGroupKey(targetEvent.value)
  selectedReqKeys.value = [key]
  nextTick(() => {
    queueRef.value?.querySelector('.row.selected')?.scrollIntoView({ block: 'nearest' })
  })
}

watch(() => props.eventId, id => {
  if (id !== null && hasLoadedPending.value) focusEvent()
})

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

watchEffect(() => {
  if (failed.value) {
    emit('stats', {})
    return
  }
  const ready = !loading.value && hasLoadedPending.value && hasLoadedDocs.value && !pendingFailed.value && !docsFailed.value
  emit('stats', {
    unallocDocs: ready ? candidateDocs.value.length : undefined,
    canOpenDocs: ready && activeEvents.value.length > 0,
    pendingEvents: hasLoadedPending.value ? rows.value.length : undefined,
    pendingReceive: hasLoadedDocs.value ? waiting.value.length : undefined
  })
})

let version = 0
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

function reconcileCachedScopes() {
  const nextJoined = {}
  const nextWires = {}
  for (const [scopeKey, ids] of Object.entries(joinedDocIdsByScope.value)) {
    const reqKeys = scopeKey.split('+')
    const events = reqKeys.flatMap(k => reqGroupByKey.value.get(k)?.events || [])
    if (!events.length) continue
    const aliveIds = ids.filter(id => {
      const d = docById.value.get(id)
      return d && d.allocState !== 'DONE' && d.erp_cancel_status !== 'B'
    })
    nextJoined[scopeKey] = aliveIds
    if (wiresByScope.value[scopeKey]) {
      const aliveDocs = aliveIds.map(id => docById.value.get(id)).filter(Boolean)
      nextWires[scopeKey] = sanitizeReturnWires(wiresByScope.value[scopeKey], events, aliveDocs)
    }
  }
  joinedDocIdsByScope.value = nextJoined
  wiresByScope.value = nextWires
}

async function load({ afterWrite = false } = {}) {
  const request = ++version
  pendingLoading.value = true
  docsLoading.value = true
  if (afterWrite) {
    extraDocs.value = []
    joinedDocIdsByScope.value = {}
    wiresByScope.value = {}
    reqFocus.value = null
  }

  const pendingTask = api.get('/api/returns/pending')
    .then(pending => {
      if (request !== version) return
      pendingFailed.value = false
      rows.value = pendingEvents(pending)
      hasLoadedPending.value = true
      if (!afterWrite && props.eventId !== null) focusEvent()
      else if (!afterWrite && reqFocus.value && !reqFocus.value.invalid) {
        const { matched, missedIds } = matchReqGroups(allReqGroups.value, reqFocus.value.reqIds)
        const matchedKeys = matched.map(g => g.key)
        reqFocus.value = {
          ...reqFocus.value,
          matchedKeys,
          matchedNos: matched.map(g => g.requisitionNo),
          missedIds,
          missedAll: !matchedKeys.length
        }
        selectedReqKeys.value = matchedKeys
        multiMode.value = matchedKeys.length > 1
      }
    })
    .catch(() => {
      if (request === version) pendingFailed.value = true
    })
    .finally(() => {
      if (request === version) pendingLoading.value = false
    })

  const docsTask = loadManagedDocs(request)
    .then(incoming => {
      if (request !== version) return
      docsFailed.value = false
      docs.value = incoming
      hasLoadedDocs.value = true
      if (receipt.value) {
        const waitingIds = new Set(waiting.value.map(d => d.id))
        receipt.value = {
          ...receipt.value,
          pendingReceiveDocs: receipt.value.pendingReceiveDocs.filter(d => waitingIds.has(d.id))
        }
      }
      docsRefreshToken.value++
    })
    .catch(() => {
      if (request === version) {
        docsFailed.value = true
        drawerOpen.value = false
      }
    })
    .finally(() => {
      if (request === version) docsLoading.value = false
    })

  await Promise.allSettled([pendingTask, docsTask])
  if (request === version && hasLoadedPending.value && hasLoadedDocs.value) {
    if (!afterWrite) reconcileCachedScopes()
    if (activeScopeKey.value && activeEvents.value.length) {
      ensureScopeInitialized(activeScopeKey.value, activeEvents.value)
    }
  }
}

async function refreshAfterWrite() {
  await load({ afterWrite: true })
  emit('changed')
}

function afterReceive(ids) {
  if (receipt.value) {
    const idSet = new Set(ids)
    receipt.value = {
      ...receipt.value,
      pendingReceiveDocs: receipt.value.pendingReceiveDocs.filter(d => !idSet.has(d.id))
    }
  }
  return refreshAfterWrite()
}

async function submitManualWires() {
  if (!confirmOpen.value || loading.value || failed.value || allocating.value || !review.value.canSubmit) return
  confirmOpen.value = false
  const plan = review.value
  const submittedEvents = activeEvents.value.slice()
  const docsSnapshot = new Map(plan.usedDocs.map(d => [d.id, d]))
  const wantReceive = alsoReceive.value && canReceiveInConfirm.value
  const receivableIds = plan.receivableDocs.map(d => d.id)

  allocating.value = true
  try {
    const result = await api.post('/api/returns/allocate-manual', {
      allocations: plan.wires.map(w => ({
        event_id: w.eventId,
        erp_line_id: w.erpLineId,
        qty: w.qty
      }))
    })

    let receivedIds = []
    let failedReceiveIds = []
    let receiveNotice = ''
    if (wantReceive && result.allocations > 0 && receivableIds.length) {
      try {
        const received = receivableIds.length === 1
          ? [await api.post('/api/erp/docs/' + receivableIds[0] + '/receive', {}, { silent: true })]
          : (await api.post('/api/erp/docs/receive-batch', { doc_ids: receivableIds }, { silent: true })).docs
        receiveNotice = receiptNotice(received)
        receivedIds = receivableIds
      } catch {
        failedReceiveIds = receivableIds
        ElMessage.warning('核销已成功，但实物收货确认失败，请在「待收货」中补办收货')
      }
    }

    receipt.value = multiAllocationReceipt(docsSnapshot, result, receivedIds, failedReceiveIds, submittedEvents)
    if (!failedReceiveIds.length) {
      ElMessage.success(
        `已核销 ${result.allocations} 条连线（${plan.usedDocs.length} 张退库单）` +
        (receiveNotice ? '。' + receiveNotice : receivedIds.length ? '并确认实物收货' : '')
      )
    }
    ledgerLine.value = null
    drawerOpen.value = false
    await refreshAfterWrite()
  } catch (error) {
    if (!error.status) ElMessage.error('核销结果暂时无法确认，请刷新后核对')
  } finally {
    allocating.value = false
  }
}

async function copyScopeMaterials() {
  const lines = activeEvents.value.map(e => [
    e.material_code,
    e.material,
    fmtQty(e.rest) + (e.unit || ''),
    e.return_kind_name,
    e.source_doc ? '源单 ' + e.source_doc : ''
  ].filter(Boolean).join(' '))
  const ok = await copyText(lines.join('\n'))
  if (ok) ElMessage.success('已复制 ' + lines.length + ' 条待退物料明细')
  else ElMessage.warning('复制失败')
}

async function copySimple(text) {
  const ok = await copyText(text)
  if (ok) ElMessage.success('已复制 ' + text)
}

function showDocs() {
  drawerOpen.value = true
}

async function openReceiveQueue(id) {
  receiveMounted.value = true
  emit('mode', 'receive')
  if (!id) return
  let target = docs.value.find(d => d.id === id && awaitingReceipt(d))
  if (!target) {
    const fetched = await fetchSingleDoc(id)
    if (fetched && awaitingReceipt(fetched)) target = fetched
  }
  if (!target && docsFailed.value) return
  await nextTick()
  if (target) receiveQueue.value?.focus(target)
  else ElMessage.info('该退库单暂不需要确认收货')
}

async function focusReqs(reqIds, { docIds = [], outDoc = '', from = '' } = {}) {
  resetFilters()
  drawerOpen.value = false
  confirmOpen.value = false
  receipt.value = null
  fromRecon.value = from === 'recon'

  const ids = Array.isArray(reqIds) ? reqIds : []
  if (!ids.length) {
    reqFocus.value = {
      reqIds: [],
      matchedKeys: [],
      matchedNos: [],
      missedIds: [],
      outDoc,
      from,
      invalid: true,
      missedAll: true
    }
    multiMode.value = false
    selectedReqKeys.value = []
    return 0
  }
  if (pendingFailed.value) return 0

  const { matched, missedIds } = matchReqGroups(allReqGroups.value, ids)
  if (!matched.length) {
    reqFocus.value = {
      reqIds: ids,
      matchedKeys: [],
      matchedNos: [],
      missedIds,
      outDoc,
      from,
      invalid: false,
      missedAll: true
    }
    multiMode.value = false
    selectedReqKeys.value = []
    return 0
  }

  const matchedKeys = matched.map(g => g.key)
  const matchedNos = matched.map(g => g.requisitionNo)
  reqFocus.value = {
    reqIds: ids,
    matchedKeys,
    matchedNos,
    missedIds,
    outDoc,
    from,
    invalid: false,
    missedAll: false
  }
  multiMode.value = matchedKeys.length > 1
  selectedReqKeys.value = matchedKeys
  await nextTick()
  queueRef.value?.querySelector('.row.selected')?.scrollIntoView({ block: 'nearest' })

  if (docIds?.length) {
    const extraTargets = []
    for (const did of docIds) {
      let docObj = docById.value.get(did)
      if (!docObj) docObj = await fetchSingleDoc(did)
      if (docObj && docObj.allocState !== 'DONE' && docObj.erp_cancel_status !== 'B') {
        rememberExtraDoc(docObj)
        extraTargets.push(docObj.id)
      }
    }
    if (extraTargets.length && activeScopeKey.value) {
      const scope = activeScopeKey.value
      const baseIds = joinedDocIdsByScope.value[scope] || defaultJoinedIdsFor(activeEvents.value)
      const merged = [...new Set([...extraTargets, ...baseIds])]
      joinedDocIdsByScope.value = { ...joinedDocIdsByScope.value, [scope]: merged }
      const joinedDocs = merged.map(id => docById.value.get(id)).filter(Boolean)
      wiresByScope.value = { ...wiresByScope.value, [scope]: buildAutoReturnWires(activeEvents.value, joinedDocs) }
    }
  }
  emit('select')
  return matchedKeys.length
}

async function focusDoc(id, { from = '' } = {}) {
  fromRecon.value = from === 'recon'
  let target = docById.value.get(id)
  if (!target) {
    target = await fetchSingleDoc(id)
  }
  if (!target && docsFailed.value) return
  if (target && target.allocState !== 'DONE' && target.erp_cancel_status !== 'B') {
    emit('mode', 'pending')
    rememberExtraDoc(target)
    resetFilters()
    const matSet = new Set((target.lines || []).map(l => l.material_code).filter(Boolean))
    const srcSet = new Set((target.lines || []).map(l => l.src_bill_no).filter(Boolean))
    let matchedReqs = allReqGroups.value.filter(g => g.outboundDocs.some(od => od.docNo && srcSet.has(od.docNo)))
    if (!matchedReqs.length) {
      matchedReqs = allReqGroups.value.filter(g => g.events.some(e => matSet.has(e.material_code)))
    }
    if (matchedReqs.length) {
      multiMode.value = matchedReqs.length > 1
      selectedReqKeys.value = matchedReqs.map(g => g.key)
      await nextTick()
      const scope = activeScopeKey.value
      const curIds = joinedDocIdsByScope.value[scope] || []
      const nextIds = curIds.includes(target.id) ? curIds : [target.id, ...curIds]
      joinedDocIdsByScope.value = { ...joinedDocIdsByScope.value, [scope]: nextIds }
      const joinedDocs = nextIds.map(did => docById.value.get(did)).filter(Boolean)
      wiresByScope.value = { ...wiresByScope.value, [scope]: buildAutoReturnWires(activeEvents.value, joinedDocs) }
      emit('select')
    } else if (awaitingReceipt(target)) {
      await openReceiveQueue(id)
    } else {
      ElMessage.info('未找到与该退库单匹配的待核销申请')
    }
  } else if (target && awaitingReceipt(target)) {
    await openReceiveQueue(id)
  } else if (waiting.value.some(d => d.id === id)) {
    await openReceiveQueue(id)
  } else {
    ElMessage.info('该退库单暂无在管待办')
  }
}

const headerTitle = computed(() => {
  if (!activeReqGroups.value.length) return ''
  if (activeReqGroups.value.length === 1) return activeReqGroups.value[0].requisitionNo
  return `联合核销 ${activeReqGroups.value.length} 个申请`
})

onDeactivated(() => {
  drawerOpen.value = false
  confirmOpen.value = false
  alsoReceive.value = false
})

defineExpose({ load, focusDoc, focusReqs, focusLedgerLine, openReceiveQueue, showDocs, resetQueue })
</script>

<template>
  <div class="returns" v-loading="allocating">
    <div v-if="failed" class="empty">
      <span v-if="receipt">最近一次核销已完成 {{ receipt.count }} 条连线</span>
      退库数据加载失败，请重新加载后核对。
      <button type="button" class="btn" @click="load()">重新加载</button>
    </div>

    <div v-if="mode === 'pending' && eventId !== null && !pendingFailed && !pendingLoading"
      class="info target-info" :class="{ caution: !targetEvent }" role="status">
      <span v-if="targetEvent" class="grow">
        来自待办 · 已定位退库物料 <b class="mono">{{ targetEvent.material_code }}</b> · {{ targetEvent.material }}（待核 {{ fmtQty(targetEvent.rest) }} {{ targetEvent.unit }}）
      </span>
      <span v-else class="grow">该退库记录已处理、已冲销或不在待核销范围内。</span>
      <router-link class="link" to="/todos">返回待办</router-link>
    </div>
    <div v-else-if="mode === 'pending' && ledgerLine !== null && !pendingFailed && !pendingLoading"
      class="info target-info" role="status">
      <span class="grow">来自领用台账 · {{ filteredRows.length ? '当前领用行匹配 ' + filteredRows.length + ' 条待核销记录' : '该领用行暂无待核销记录' }}</span>
      <button type="button" class="link" @click="resetFilters">查看全部</button>
    </div>
    <div v-else-if="mode === 'pending' && reqFocus && !pendingFailed && !pendingLoading"
      class="info target-info" :class="{ caution: reqFocus.missedAll || reqFocus.missedIds.length }" role="status">
      <span v-if="reqFocus.missedAll" class="grow">
        {{ reqFocus.from === 'recon' ? '来自对账 · ' : '' }}
        <template v-if="reqFocus.invalid">申请单定位参数无效，未自动选中其他无关申请。</template>
        <template v-else>
          <template v-if="reqFocus.outDoc">出库单 <b class="mono">{{ reqFocus.outDoc }}</b> 对应的</template>申请当前暂无待核销退库记录（可能已核平或尚未登记退库），未自动选中其他申请。
        </template>
      </span>
      <span v-else class="grow">
        {{ reqFocus.from === 'recon' ? '来自对账 · ' : '' }}已定位申请
        <b class="mono">{{ reqFocus.matchedNos.join(' + ') }}</b>
        <template v-if="reqFocus.matchedKeys.length > 1">（已自动开启多选联核）</template>
        <template v-if="reqFocus.outDoc"> · 关联出库单 <span class="mono">{{ reqFocus.outDoc }}</span></template>
        <template v-if="reqFocus.missedIds.length"> · 另有 {{ reqFocus.missedIds.length }} 份关联申请暂无待核退库</template>
      </span>
      <button v-if="rows.length" type="button" class="link" @click="clearReqFocus">查看全部</button>
      <router-link v-if="reqFocus.from === 'recon'" class="link" :to="reconBackTo">返回对账</router-link>
    </div>

    <!-- 主工作区：左栏申请号单行队列 + 右栏出库单↔退库单手动连线 -->
    <div v-show="mode === 'pending' && !failed" class="split">
      <aside class="queue return-queue" aria-label="待核销申请列表">
        <div class="tools">
          <label class="search">
            <el-icon :size="15"><Search /></el-icon>
            <input v-model="search" type="search" aria-label="搜索待核销申请"
              placeholder="搜索申请号、出库单、退库单或物料编码" />
          </label>
          <div class="filters" role="group" aria-label="待核销申请筛选">
            <button v-for="(list, name) in filterBuckets" :key="name" type="button"
              :aria-pressed="filter === name" @click="filter = name">
              {{ name }}<span>{{ list.length }}</span>
            </button>
          </div>
        </div>

        <div class="queue-subbar">
          <span>待核销申请（单行）</span>
          <button type="button" class="multi-btn" :class="{ on: multiMode }"
            title="开启后可勾选多个申请号，用于核销跨申请合并开具的一张退库单" @click="toggleMultiMode">
            <input type="checkbox" :checked="multiMode" tabindex="-1" aria-hidden="true" />
            <span>多选联核</span>
          </button>
        </div>

        <div ref="queueRef" class="scroll" v-loading="pendingLoading && !hasLoadedPending">
          <div v-if="pendingFailed" class="empty">
            待核销记录加载失败，请重试。
            <button type="button" class="btn" @click="load()">重新加载</button>
          </div>
          <template v-else-if="visibleReqGroups.length">
            <div v-for="group in visibleReqGroups" :key="group.key" class="row"
              :class="{ selected: activeReqGroups.some(g => g.key === group.key) }"
              :title="rowTooltip(group)" @click="selectReqGroup(group)">
              <input v-if="multiMode" type="checkbox" class="req-chk"
                :checked="selectedReqKeys.includes(group.key)"
                @click.stop="toggleMultiReq(group.key)" />
              <span class="req-one-line">
                <strong class="req-no truncate">{{ group.requisitionNo }}</strong>
                <span class="q-chip">{{ group.outDocCount }}出</span>
                <span class="q-chip" :class="group.tlCount ? 'ok' : ''">{{ group.tlCount }}退</span>
                <span class="q-stage" :class="group.tone">{{ group.stage }}</span>
              </span>
            </div>
          </template>
          <div v-else-if="hasLoadedPending" class="empty">
            {{ rows.length ? '没有符合条件的待核销申请' : '暂无待核销退库申请' }}
            <button v-if="rows.length" type="button" class="link" @click="resetFilters">清空搜索和筛选</button>
          </div>
        </div>
      </aside>

      <!-- 右栏详情与双向连线工作台 -->
      <section v-if="activeReqGroups.length" class="detail return-detail">
        <!-- 极简右栏头部 -->
        <header class="return-right-top">
          <div class="top-r1">
            <h2 class="mono req-title" title="点击复制申请号" @click="copySimple(headerTitle)">{{ headerTitle }}</h2>
            <span v-if="activeReqGroups.length > 1" class="tag blue">跨申请联核</span>
            <span v-else-if="activeReqGroups[0].projectCode" class="tag">{{ activeReqGroups[0].projectCode }}</span>
            <span v-if="review.manualCount" class="tag blue">手动连线 {{ review.manualCount }} 条</span>
            <span v-else-if="review.wires.length" class="tag ok">同源自动预连</span>
            <span v-if="review.crossWires.length" class="tag warn">跨源单 {{ review.crossWires.length }} 条</span>
            <span class="top-summary">
              {{ activeOutboundGroups.length }} 组出库 · {{ activeEvents.length }} 项待核 · 已接入 {{ currentTlDocs.length }} 张退库单
            </span>
            <span class="spacer"></span>
            <button v-if="canAllocate" type="button" class="btn sm-btn"
              title="按同源优先与先进先出重新自动连线" @click="autoWireCurrent">自动连线</button>
            <button v-if="canAllocate" type="button" class="btn sm-btn" :disabled="!currentWires.length"
              @click="clearCurrentWires">清空连线</button>
            <button v-if="canPick" type="button" class="btn add-doc-top" :class="{ active: drawerOpen }"
              @click="drawerOpen = !drawerOpen">
              <el-icon><Plus /></el-icon>添加退库单
            </button>
            <el-dropdown trigger="click" placement="bottom-end">
              <button type="button" class="icon more-btn" title="更多操作" aria-label="更多操作">
                <el-icon :size="17"><MoreFilled /></el-icon>
              </button>
              <template #dropdown>
                <el-dropdown-menu>
                  <el-dropdown-item @click="copyScopeMaterials">复制待退物料（开单用）</el-dropdown-item>
                  <el-dropdown-item @click="emit('open-fetch')">按单号查找{{ canSync ? ' / 同步' : '' }}</el-dropdown-item>
                </el-dropdown-menu>
              </template>
            </el-dropdown>
          </div>
        </header>

        <!-- 核销完成回执条 -->
        <div v-if="receipt" class="info receipt-bar"
          :class="{ caution: receipt.hasLeftover || receipt.pendingReceiveDocs.length || receipt.hasReceiveFailed }"
          role="status">
          <div class="grow">
            <b>核销完成</b> · 写入 {{ receipt.count }} 条连线（同源 {{ receipt.sourceMatched }} 条），涉及
            <span class="mono">{{ receipt.docResults.map(d => d.no).join('、') }}</span>
            <template v-if="receipt.pendingReceiveDocs.length && canReceivePerm">
              · 仍有 {{ receipt.pendingReceiveDocs.length }} 张待实物收货
              <button type="button" class="link" @click="openReceiveQueue(receipt.pendingReceiveDocs[0].id)">去确认收货</button>
            </template>
            <router-link v-if="(fromRecon || receipt.crossDoc) && hasPerm('recon:view')" class="link" style="margin-left:8px;" :to="reconBackTo">
              {{ fromRecon ? '返回对账' : '查看对账台' }}
            </router-link>
          </div>
          <button type="button" class="icon" aria-label="关闭回执" @click="receipt = null">
            <el-icon :size="15"><Close /></el-icon>
          </button>
        </div>

        <!-- 双向连线画布 -->
        <ReturnMappingCanvas
          ref="canvasRef"
          :outbound-groups="activeOutboundGroups"
          :tl-docs="currentTlDocs"
          :wires="currentWires"
          :review="review"
          :multi-req="activeReqGroups.length > 1"
          :can-allocate="canAllocate"
          :can-pick="canPick"
          :highlight-event-id="targetEvent?.event_id ?? null"
          @add-wire="onAddWire"
          @update-wire="onUpdateWire"
          @remove-wire="onRemoveWire"
          @remove-doc="onRemoveDocFromCanvas"
          @open-drawer="drawerOpen = true"
          @copy="copySimple"
        />

        <!-- 底部极简提交栏 -->
        <footer class="action return-footer">
          <div class="foot-stats">
            <span>连线 <b>{{ review.wires.length }}</b> 条</span>
            <span>·</span>
            <span>核销总量 <b>{{ review.totalQtyText }}</b></span>
            <span>·</span>
            <span>退库单 <b>{{ review.usedDocs.length }}</b> 张</span>
            <span v-if="review.crossWires.length" class="tag warn">
              含 {{ review.crossWires.length }} 条跨源单（对账将标记源单不符）
            </span>
          </div>
          <span class="spacer"></span>
          <span v-if="review.error" class="foot-block">{{ review.error }}</span>
          <button type="button" class="primary" :disabled="!review.canSubmit || loading || allocating"
            @click="confirmOpen = true">
            确认核销（{{ review.wires.length }} 条连线 · {{ review.usedDocs.length }} 张单）
          </button>
        </footer>

        <!-- 右侧滑出退库单选单抽屉（不遮挡左子表） -->
        <ReturnDocDrawer
          :open="drawerOpen"
          :events="activeEvents"
          :managed-docs="candidateDocs"
          :joined-doc-ids="currentJoinedDocIdSet"
          :can-sync="canSync"
          @close="drawerOpen = false"
          @add-doc="onAddDocToCanvas"
          @remove-doc="onRemoveDocFromCanvas"
          @open-fetch="drawerOpen = false; emit('open-fetch', $event)"
        />
      </section>

      <section v-else class="detail empty">
        <el-icon :size="32"><CircleCheck /></el-icon>
        <template v-if="reqFocus?.missedAll">
          <p>{{ reqFocus.invalid ? '申请定位参数无效，请返回对账刷新后重试' : '该单据对应的申请当前暂无待核销的退库记录' }}</p>
          <div class="empty-actions">
            <button v-if="rows.length" type="button" class="btn" @click="clearReqFocus">查看全部待核销</button>
            <router-link v-if="reqFocus.from === 'recon'" class="btn" :to="reconBackTo">返回对账</router-link>
          </div>
        </template>
        <p v-else>{{ rows.length ? '请选择左侧申请查看核销连线' : '当前没有待核销的退库记录' }}</p>
      </section>
    </div>

    <!-- 待收货页签 -->
    <ReceiveQueue v-if="receiveMounted" v-show="mode === 'receive'" ref="receiveQueue"
      :docs="waiting" :active="mode === 'receive'" :loading="docsLoading" :refresh-token="docsRefreshToken"
      @received="afterReceive" />

    <!-- 提交核销确认弹窗 -->
    <el-dialog v-model="confirmOpen" class="return-dialog" append-to-body destroy-on-close
      width="min(640px, 94vw)" top="8vh" title="确认提交退库核销连线">
      <div class="confirm-body">
        <div v-if="review.crossWires.length" class="confirm-warn">
          <el-icon :size="16"><Warning /></el-icon>
          <span>
            本次包含 <b>{{ review.crossWires.length }} 条跨源单连线</b>（出库单号与金蝶退库单标注的源出库单不一致），
            写入后将在对账台标记源单不符。确认继续？
          </span>
        </div>

        <div class="confirm-table-wrap">
          <table class="confirm-table">
            <thead>
              <tr>
                <th>出库单 · 物料编码</th>
                <th>退库单</th>
                <th class="num">核销量</th>
                <th>校验</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="w in review.wires" :key="w.key">
                <td>
                  <span class="mono">{{ w.ev.source_doc || '无源出库单' }}</span> · <b>{{ w.ev.material_code }}</b>
                  <small>{{ w.ev.material }}</small>
                </td>
                <td class="mono">{{ w.doc.no }}</td>
                <td class="num mono"><b>{{ fmtQty(w.qty) }}</b> {{ w.ev.unit }}</td>
                <td>
                  <span class="tag" :class="w.cross ? 'warn' : 'ok'">{{ w.cross ? '跨源单' : '同源一致' }}</span>
                </td>
              </tr>
            </tbody>
          </table>
        </div>

        <label v-if="canReceiveInConfirm" class="check confirm-recv">
          <input v-model="alsoReceive" type="checkbox" />
          <span>同时确认所涉 {{ review.receivableDocs.length }} 张退库单的整单实物收货</span>
        </label>
        <p class="confirm-note">提交后将原子写入分摊记录、结清已核平退库待办并自动刷新单据对账快照。</p>
      </div>

      <template #footer>
        <el-button :disabled="allocating" @click="confirmOpen = false">返回调整连线</el-button>
        <el-button type="primary" :loading="allocating" :disabled="!review.canSubmit" @click="submitManualWires">
          确认写入核销
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.returns { flex: 1; min-height: 0; min-width: 0; display: flex; flex-direction: column; }
.target-info {
  margin: 0; border: 0; border-bottom: 1px solid #d5e6fe; border-radius: 0;
  padding: 9px 18px; display: flex; align-items: center; gap: 12px; flex: none;
}
.target-info.caution { border-color: #f3dfb0; }
.mono {
  font-family: Consolas, "SFMono-Regular", Menlo, Monaco, monospace;
  font-variant-numeric: tabular-nums;
}

.queue-subbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 6px 11px;
  border-bottom: 1px solid var(--line);
  background: #f4f7fc;
  font-size: 11.5px;
  color: #5c708a;
}
.multi-btn {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 23px;
  padding: 0 8px !important;
  border-radius: 6px;
  border: 1px solid #d5e0ee !important;
  background: #fff !important;
  color: #3f5571 !important;
  font-size: 11.5px !important;
}
.multi-btn.on {
  border-color: #7caef8 !important;
  background: #eaf2ff !important;
  color: var(--blue) !important;
  font-weight: 600;
}
.multi-btn input[type="checkbox"] {
  width: 13px !important;
  height: 13px !important;
  pointer-events: none;
}
.req-chk {
  width: 15px !important;
  height: 15px !important;
  flex: none;
}

.return-detail { position: relative; overflow: hidden; background: #fbfcfe; }
.return-right-top {
  flex: none;
  padding: 10px clamp(14px, 1.6vw, 20px);
  border-bottom: 1px solid var(--line);
  background: #fff;
}
.top-r1 {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.req-title {
  font-size: 15.5px;
  font-weight: 700;
  color: var(--ink);
  cursor: pointer;
}
.req-title:hover { color: var(--blue); }
.top-summary { font-size: 12px; color: var(--muted); }
.sm-btn {
  height: 30px !important;
  padding: 0 10px !important;
  font-size: 12.5px !important;
}
.add-doc-top {
  height: 30px !important;
  padding: 0 11px !important;
  font-size: 12.5px !important;
  font-weight: 600 !important;
  background: #edf4ff !important;
  border-color: #bfd8fd !important;
  color: var(--blue) !important;
}
.add-doc-top.active, .add-doc-top:hover {
  background: #dfeaff !important;
  border-color: #7eb0f9 !important;
}
.more-btn { width: 30px; height: 30px; }

.receipt-bar {
  margin: 10px clamp(14px, 1.6vw, 20px) 0 !important;
  padding: 9px 12px !important;
  display: flex !important;
  align-items: center;
  gap: 10px;
  flex: none;
  font-size: 12.5px;
}

.return-footer {
  padding: 10px clamp(14px, 1.6vw, 20px) !important;
  min-height: 54px !important;
  gap: 10px !important;
}
.foot-stats {
  display: flex;
  align-items: center;
  gap: 7px;
  flex-wrap: wrap;
  font-size: 12.5px;
  color: #546881;
}
.foot-stats b { color: var(--ink); font-size: 13.5px; }
.foot-block { font-size: 12px; color: #c43f33; font-weight: 500; }

.confirm-body { display: flex; flex-direction: column; gap: 12px; }
.confirm-warn {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 9px 11px;
  border-radius: 8px;
  background: #fff7e6;
  border: 1px solid #f4d399;
  color: #9e5606;
  font-size: 12.5px;
  line-height: 1.5;
}
.confirm-table-wrap {
  max-height: 44vh;
  overflow: auto;
  border: 1px solid #e5ebf4;
  border-radius: 8px;
}
.confirm-table { width: 100%; border-collapse: collapse; font-size: 12.5px; }
.confirm-table th, .confirm-table td {
  padding: 8px 10px;
  border-bottom: 1px solid #edf2f8;
  text-align: left;
}
.confirm-table th { background: #f5f8fc; color: #566881; font-weight: 600; position: sticky; top: 0; }
.confirm-table tr:last-child td { border-bottom: 0; }
.confirm-table td small { display: block; color: #6e8097; font-size: 11.5px; margin-top: 2px; }
.confirm-table .num { text-align: right; white-space: nowrap; }
.confirm-recv { font-size: 13px; color: #2b415e; }
.confirm-note { margin: 0; font-size: 12px; color: #6d7f96; }
.empty-actions { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; margin-top: 8px; }
</style>
