<script setup>
import { computed, nextTick, onDeactivated, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  bindErpBatch, claimIssueRequisition, deleteRequisition, fetchErpDoc, formatCascadeHint, listErpDocs,
  listErpSuggestions, listRequisitions, releaseIssueRequisition, returnRequisition
} from '../apis/requisitions'
import ErpDocDrawer from '../components/issue/ErpDocDrawer.vue'
import IssueMappingCanvas from '../components/issue/IssueMappingCanvas.vue'
import UnboundDocs from '../components/issue/UnboundDocs.vue'
import { filterForRequest, issueGroups, issueProgress, issueStage, stageTones } from '../components/issue/queue'
import {
  ambiguousLines, buildCandidateOptions, conflictNotice, mergeDocIntoOptions, multiReqLines, outstanding,
  reqMatchStats, restoreChecked, restoreManualRows, reviewPlan, safeMatches
} from '../components/issue/matching'
import { fmtQty } from '../disposalFlow'
import { hasPerm, store } from '../store'
import { copyText, dictName } from '../utils'

const props = defineProps({ mode: { type: String, required: true }, canSync: Boolean })
const emit = defineEmits(['stats', 'changed', 'select', 'open-fetch', 'mode'])
const router = useRouter()
const pending = ref([])
const version = ref(0)
const focusNo = ref('')
const focusLine = ref(null)
const focusKey = ref(0)
const suggestions = ref([])
const phase = ref('loading')
const suggestionsFailed = ref(false)
const saving = ref(false)
const search = ref('')
const filter = ref('全部')
const queue = ref(null)
const currentId = ref(null)
const tab = ref('items')
const onlyLeft = ref(false)
const drawerOpen = ref(false)
const drawerKeyword = ref('')

const owned = req => req.issue_claimed_by_id === store.user?.id
const canBind = req => req.can_bind_issue && owned(req) && hasPerm('issue:bind')
const canPick = computed(() => hasPerm('erp:view'))
const filterTitles = {
  全部: '所有未开齐申请，含他人已接，优先显示本人已接',
  待接单: '尚无人接单的申请，含释放后待接的申请',
  待配单: '我已接单，还未开单',
  待补单: '我已接单，已开一部分，需补齐剩余数量'
}
const badge = req => issueStage(req, store.user?.id)
const tone = req => stageTones[badge(req)]
const inspect = id => router.push('/req/' + id)
const filtered = computed(() => search.value || filter.value !== '全部')
const matching = computed(() => {
  const keyword = search.value.trim().toLowerCase()
  if (!keyword) return pending.value
  const matches = values => values.some(value => String(value ?? '').toLowerCase().includes(keyword))
  return pending.value.filter(req => matches([req.no, req.user, req.project_name, req.project, req.customer_code,
    req.remark, req.issue_claimed_by]) || req.items.some(item => matches([item.material_code, item.material, item.spec]))
    || req.bound_docs.some(doc => matches([doc.no])))
})
const groups = computed(() => issueGroups(matching.value, store.user?.id))
const requests = computed(() => groups.value[filter.value])
const r = computed(() => requests.value.find(req => req.id === currentId.value) || requests.value[0])
const locked = computed(() => !r.value || !canBind(r.value))
const left = computed(() => r.value.items.filter(outstanding))
const ambiguous = computed(() => ambiguousLines(suggestions.value))
const sharedAcrossReqs = computed(() => multiReqLines(suggestions.value))
const suggestionsByReq = computed(() => {
  const map = new Map()
  for (const row of suggestions.value) {
    if (!map.has(row.req_id)) map.set(row.req_id, [])
    map.get(row.req_id).push(row)
  }
  return map
})

const matchStatsByReq = computed(() => {
  const map = new Map()
  for (const req of pending.value) {
    map.set(req.id, reqMatchStats(req, suggestionsByReq.value.get(req.id) || [], ambiguous.value))
  }
  return map
})

function matchStats(req) {
  return matchStatsByReq.value.get(req.id) || { docCount: 0, lineCount: 0, safeCount: 0, needsReview: false }
}

function rowTooltip(req) {
  const stats = matchStats(req)
  const docTip = suggestionsFailed.value
    ? '匹配建议加载失败'
    : stats.docCount
      ? `匹配 ${stats.docCount} 张出库单` + (stats.needsReview ? '（含冲突或超量候选，请手工核对）' : '')
      : '暂无备注匹配出库单'
  return [
    req.no,
    req.project_name || req.project,
    req.user,
    issueProgress(req),
    docTip,
    req.issue_claimed_by ? `${req.issue_claimed_by} 已接单` : '待接单'
  ].filter(Boolean).join(' · ')
}

function recommendations(req) {
  if (!req.issue_claimed_by_id) return []
  const rows = suggestionsByReq.value.get(req.id) || []
  return safeMatches(req, rows.filter(row => row.issue_claimed_by_id === req.issue_claimed_by_id), ambiguous.value)
}

const batch = computed(() => pending.value.filter(canBind).flatMap(recommendations))
const batchNos = computed(() => [...new Set(batch.value.map(pair => pair.req_no))])
const source = ref(null)
const options = ref([])
const selected = ref([])
const manual = ref(false)
const review = computed(() => reviewPlan(r.value, selected.value))
const documents = computed(() => [...new Map(options.value.map(pair => [pair.erp_doc_id, pair])).values()])
const addedDocIds = computed(() => new Set(options.value.map(pair => pair.erp_doc_id)))
const selectedLineIds = computed(() => new Set(selected.value.map(pair => pair.erp_line_id)))
const selectedDocCount = computed(() => new Set(selected.value.map(pair => pair.erp_doc_id)).size)
const unapproved = computed(() => selected.value.some(pair => !pair.erp_approved))

const conflictHint = computed(() => {
  if (!r.value || locked.value || manual.value || selected.value.length) return ''
  return conflictNotice(r.value, scopedRawRows(r.value), ambiguous.value, sharedAcrossReqs.value)
})

const canRestoreSuggestions = computed(() => {
  if (!r.value) return false
  const raw = sourceCandidates(r.value)
  if (!raw.length) return false
  const present = new Set(options.value.map(row => row.erp_line_id))
  return raw.some(row => !present.has(row.erp_line_id))
})

function scopedRawRows(req) {
  const rows = suggestionsByReq.value.get(req.id) || []
  const src = source.value
  if (!src || src.id !== req.id) return rows
  return rows.filter(row => row.erp_doc_id === src.docId && (!src.lineId || row.erp_line_id === src.lineId))
}

function sourceCandidates(req) {
  return buildCandidateOptions(req, scopedRawRows(req), sharedAcrossReqs.value)
}

function sourceSafeSelection(req, candidates, isLocked) {
  if (isLocked) return []
  const rows = scopedRawRows(req).filter(row => row.issue_claimed_by_id === req.issue_claimed_by_id)
  const safeIds = new Set(safeMatches(req, rows, ambiguous.value).map(row => row.erp_line_id))
  return candidates.filter(row => safeIds.has(row.erp_line_id))
}

function setOptions(rows, isManual, checkedRows = null, isLocked = locked.value) {
  manual.value = isManual
  options.value = rows
  selected.value = isLocked ? [] : [...(checkedRows ?? rows)]
  tab.value = 'items'
}

function loadRecommendedFor(req) {
  const isLocked = !req || !canBind(req)
  if (!req) return setOptions([], false, [], true)
  const candidates = sourceCandidates(req)
  setOptions(candidates, false, sourceSafeSelection(req, candidates, isLocked), isLocked)
}

watch(r, (req, previous) => {
  if (req?.id !== previous?.id) {
    onlyLeft.value = false
    drawerOpen.value = false
    drawerKeyword.value = ''
  }
  if (source.value?.id !== req?.id) source.value = null
  loadRecommendedFor(req)
}, { immediate: true })

function toggleLine(pair, checked) {
  if (locked.value) return
  const others = selected.value.filter(row => row.erp_line_id !== pair.erp_line_id)
  selected.value = checked ? [...others, pair] : others
}

function toggleDoc(doc) {
  if (locked.value) return
  const lineIds = new Set(doc.lines.map(line => line.erp_line_id))
  const allOn = doc.lines.length > 0 && doc.lines.every(line => selected.value.some(row => row.erp_line_id === line.erp_line_id))
  const others = selected.value.filter(row => !lineIds.has(row.erp_line_id))
  selected.value = allOn ? others : [...others, ...doc.lines]
}

function addDocFromDrawer(doc) {
  if (locked.value || !r.value) return
  const suggestedLineIds = new Set((suggestionsByReq.value.get(r.value.id) || []).map(row => row.erp_line_id))
  const merged = mergeDocIntoOptions(r.value, doc, options.value, selected.value, {
    suggestedLineIds,
    sharedAcrossReqs: sharedAcrossReqs.value,
    ambiguous: ambiguous.value,
    focusLine: source.value?.id === r.value.id ? source.value.lineId : null
  })
  if (!merged.addedCount) return
  source.value = null
  manual.value = true
  options.value = merged.options
  selected.value = merged.selected
  tab.value = 'items'
  ElMessage.success(`已加入出库单 ${doc.no}`)
}

function removeDoc(docId) {
  if (locked.value) return
  const doc = documents.value.find(d => d.erp_doc_id === docId)
  options.value = options.value.filter(row => row.erp_doc_id !== docId)
  selected.value = selected.value.filter(row => row.erp_doc_id !== docId)
  if (doc) ElMessage.info(`已移出 ${doc.erp_doc_no}`)
}

function setLineTarget({ pair, itemId }) {
  if (locked.value) return
  const updated = { ...pair, req_item_id: itemId }
  options.value = options.value.map(row => row.erp_line_id === pair.erp_line_id ? updated : row)
  selected.value = [...selected.value.filter(row => row.erp_line_id !== pair.erp_line_id), updated]
}

function restoreSuggestions() {
  if (!r.value) return
  source.value = null
  loadRecommendedFor(r.value)
}

function clearFilters() {
  filter.value = '全部'
  search.value = ''
}

watch([filter, search], () => {
  if (queue.value) queue.value.scrollTop = 0
})

// 定位请求可以先于首轮加载到达。读取失败时保留意图，重试成功后再判断是否仍待开单。
let afterLoad = null
let draft = null
function captureDraft() {
  return { id: r.value.id, tab: tab.value, manual: manual.value, options: options.value, checked: selected.value }
}
onDeactivated(() => {
  afterLoad = null
  drawerOpen.value = false
  if (draft) draft.drawer = null
  if (phase.value === 'ready' && !saving.value && r.value) {
    draft = captureDraft()
  }
})

function selectStage(req) {
  if (search.value && !matching.value.includes(req)) search.value = ''
  filter.value = filterForRequest(req, store.user?.id)
  currentId.value = req.id
}

function revealSelection() {
  queue.value?.querySelector('.selected')?.scrollIntoView({ block: 'nearest' })
}

function focusReq(id) {
  if (phase.value !== 'ready') {
    afterLoad = () => focusReq(id)
    return
  }
  const req = pending.value.find(row => row.id === id)
  if (!req) return inspect(id)
  selectStage(req)
  emit('select')
  nextTick(revealSelection)
}

function openUnboundDocs(keyword, lineId = null) {
  if (!canPick.value) return
  drawerOpen.value = false
  focusNo.value = keyword
  focusLine.value = lineId
  focusKey.value++
}

function openDrawer(keyword = '') {
  if (phase.value !== 'ready' || locked.value || !canPick.value) return
  tab.value = 'items'
  drawerKeyword.value = keyword || ''
  drawerOpen.value = true
}

function toggleDrawer() {
  if (drawerOpen.value) drawerOpen.value = false
  else openDrawer(source.value?.id === r.value?.id ? source.value.no : '')
}

// 反查时保留来源。若已接单，直接展示这张单的候选行；否则在接单后继续。
async function fromDoc(id, doc) {
  emit('mode', 'pending')
  focusReq(id)
  source.value = { id, no: doc.no, docId: doc.id, lineId: doc.targetLine }
  await nextTick()
  if (r.value?.id !== id) return
  loadRecommendedFor(r.value)
  if (!locked.value && !options.value.length) openDrawer(doc.no)
}

async function syncForRequest(no) {
  const originReq = r.value
  if (!originReq || !props.canSync || locked.value || saving.value || !no) return
  // 单号同步也会触发自动绑定。只在原申请仍可办理时恢复侧滑抽屉，并复核原有配单行。
  await save(async () => {
    const doc = await fetchErpDoc(no)
    if (originReq !== r.value) return
    if (doc.erp_cancel_status === 'B') ElMessage.warning('该单据已作废，无法绑定')
    else if (doc.doc_type === 'TL') ElMessage.warning('该单据为退库单，无法用于出库配单')
    else ElMessage.success(`已同步 ${doc.no}`)
    draft = { ...captureDraft(), drawer: { keyword: doc.no } }
  }, originReq)
}

async function copy(value) {
  if (await copyText(value)) ElMessage.success('已复制')
  else ElMessage.warning('复制失败，请手动选中复制')
}

function copyOutstanding() {
  const req = r.value
  const rows = left.value.map(item => [item.material_code, item.material, item.spec, fmtQty(item.remaining_qty), item.unit])
  copy([[req.no, req.user, req.project, req.customer_code], ...rows].map(row => row.join('\t')).join('\n'))
}

// 手选的行可能没有申请号备注，不在推荐列表中。只复核本次手选涉及的单据。
async function reloadManualDocs(previous) {
  if (!previous || !canPick.value) return []
  const rows = previous.manual ? previous.options : []
  const numbers = [...new Set(rows.map(row => row.erp_doc_no))]
  const docs = await Promise.all(numbers.map(no =>
    listErpDocs({
      doc_types: 'LL,AB', unbound_only: true, exclude_cancelled: true, exclude_closed: true, exact_no: no
    }).catch(() => [])
  ))
  return docs.flat()
}

// 写入后以服务端返回的实际状态定位。申请开齐或移出时，优先接着办当前列表的下一份。
function continueQueue({ id, index }) {
  const req = pending.value.find(row => row.id === id)
  if (req) return selectStage(req)
  if (!matching.value.length) search.value = ''
  if (!requests.value.length) filter.value = '全部'
  currentId.value = (requests.value[index] || requests.value[0])?.id ?? null
}

let sequence = 0
async function load(follow) {
  const token = ++sequence
  const previous = draft
  const active = r.value
  const index = requests.value.indexOf(active)
  phase.value = 'loading'
  drawerOpen.value = false
  try {
    const [reqs, rows, manualDocs] = await Promise.all([
      listRequisitions({ scope: 'issue', pending_only: true }),
      listErpSuggestions().catch(() => null),
      reloadManualDocs(previous)
    ])
    if (sequence !== token) return
    draft = null
    pending.value = reqs.filter(req => req.status === 'APPROVED' && !req.issue_done)
    suggestionsFailed.value = !rows
    suggestions.value = rows || []
    if (follow) continueQueue(follow)
    else if (active && !requests.value.some(req => req.id === active.id)) continueQueue({ id: active.id, index })
    if (previous && requests.value.some(req => req.id === previous.id)) {
      currentId.value = previous.id
      await nextTick()
      if (sequence !== token) return
      tab.value = previous.tab
      if (!locked.value && previous.options.length) {
        if (previous.manual) {
          const suggestedLineIds = new Set((suggestionsByReq.value.get(r.value.id) || []).map(row => row.erp_line_id))
          options.value = restoreManualRows(previous.options, manualDocs, r.value.items).map(row => ({
            ...row,
            is_manual: !suggestedLineIds.has(row.erp_line_id),
            is_shared: sharedAcrossReqs.value.has(row.erp_line_id)
          }))
          manual.value = true
        } else {
          // 保留用户切换过的同料号目标序号，避免切回页签时还原到默认首个序号。
          const validTargets = new Map(r.value.items.filter(outstanding).map(item => [item.id, item.material_code]))
          const savedTargetByLine = new Map(previous.checked.map(row => [row.erp_line_id, row.req_item_id]))
          options.value = options.value.map(row => {
            const targetId = savedTargetByLine.get(row.erp_line_id)
            return targetId && validTargets.get(targetId) === row.material_code
              ? { ...row, req_item_id: targetId }
              : row
          })
        }
        selected.value = restoreChecked(previous.checked, options.value)
        if (selected.value.length !== previous.checked.length) ElMessage.warning('部分配单行未能恢复，请重新核对')
      }
    }
    phase.value = 'ready'
    if (previous?.drawer && previous.id === r.value?.id && props.mode === 'pending' && !locked.value) {
      openDrawer(previous.drawer.keyword)
    }
    version.value++
    emit('stats', { pendingReqs: pending.value.length })
  } catch {
    if (sequence !== token) return
    phase.value = 'error'
    pending.value = []
    suggestions.value = []
    emit('stats', { pendingReqs: null })
    return
  }
  await nextTick()
  if (sequence === token && follow) revealSelection()
  if (sequence === token && afterLoad) {
    const action = afterLoad
    afterLoad = null
    return action()
  }
}

async function save(write, req = r.value, recheckSelection = false) {
  if (saving.value || phase.value !== 'ready') return
  const follow = { id: req.id, index: requests.value.indexOf(req) }
  saving.value = true
  try {
    await write()
    await load(follow)
    emit('changed')
  } catch (error) {
    // 提交可能已在服务端完成，网络异常时重新核对，避免重复绑定。
    if (!error.status || recheckSelection) {
      if (!error.status) ElMessage.warning('未能确认操作结果，正在重新加载待开单申请')
      // 提交前金蝶可能已改量或失效。失败时按最新数据恢复有效勾选，避免再次提交旧数量。
      if (recheckSelection && r.value?.id === req.id) draft = captureDraft()
      await load()
    }
  } finally {
    saving.value = false
  }
}

async function confirmAction(message, title, confirmButtonText) {
  try {
    await ElMessageBox.confirm(message, title, { type: 'warning', confirmButtonText })
    return true
  } catch {
    return false
  }
}

async function claim(req) {
  if (!req.can_claim_issue) return
  if (req.issue_claim_invalid) {
    if (!await confirmAction(req.no + ' 原接单人已不具备办理资格。请先核对金蝶已开单和剩余数量，避免重复开单。', '核对并接管申请', '已核对，接管此单')) return
  } else if (req.issue_claimed_by_id && !await confirmAction(req.no + ' 已由 ' + req.issue_claimed_by + ' 接单。接管后将由你负责配单。', '接管申请', '确认接管')) return
  await save(async () => {
    await claimIssueRequisition(req.id, req.issue_claim_invalid ? req.issue_claimed_by_id : undefined)
    ElMessage.success('已接单 ' + req.no)
  }, req)
  if (source.value?.id === req.id && r.value?.id === req.id && !options.value.length) openDrawer(source.value.no)
}

function release(req) {
  return save(async () => {
    await releaseIssueRequisition(req.id)
    ElMessage.success('已释放 ' + req.no)
  }, req)
}

async function bind(all = false) {
  if (saving.value || phase.value !== 'ready') return
  if (!all && (locked.value || review.value.error)) return
  const pairs = all ? batch.value : selected.value
  if (!pairs.length) return
  const waiting = pairs.some(pair => !pair.erp_approved)
  if (all) {
    const message = '将绑定以下申请的全部明确匹配行，共 ' + pairs.length + ' 行。' + batchNos.value.join('、')
      + (waiting ? '。含未审核单据，审核生效后才能签收。' : '')
    if (!await confirmAction(message, '批量绑定我接的申请', '确认绑定')) return
  }
  await save(async () => {
    const result = await bindErpBatch(pairs.map(({ req_item_id, erp_line_id, qty }) => ({
      req_item_id, erp_line_id, expected_qty: qty
    })))
    source.value = null
    drawerOpen.value = false
    ElMessage.success('已绑定 ' + result.count + ' 行' + (waiting ? '，未审核单据待金蝶审核后签收' : ''))
  }, r.value, true)
}

async function doReturn(req) {
  let reason = ''
  try {
    const res = await ElMessageBox.prompt(
      `请填写申请 ${req.no} 的退单原因，退单后将通知申请人修改重提或删除。`,
      '退单打回',
      {
        confirmButtonText: '确认退单',
        inputType: 'textarea', inputPlaceholder: '填写退单原因',
        inputValidator: v => ((v || '').trim() ? true : '请填写退单原因')
      }
    )
    reason = res.value
  } catch {
    return
  }
  return save(async () => {
    await returnRequisition(req.id, reason.trim())
    ElMessage.success('已退单 ' + req.no)
  })
}

async function doDeleteReq(req) {
  const docNos = (req.bound_docs || []).map(d => d.no).filter(Boolean)
  const docHint = docNos.length ? `（关联金蝶单据：${docNos.join('、')}）` : ''
  const msg = req.has_lines
    ? `申请「${req.no}」已开单生成领用行${docHint}。作为系统管理员强制删除将级联清理其全部领用台账行（含拆分子行）、流转事件、物料码、退库分摊与关联待办且无法恢复！金蝶只读单据镜像将保留并释放原绑定与分摊、自动刷新对账（若关联单据已逐单关账或所在月份已关账，请再次确认风险）。`
    : `申请「${req.no}」已通过审核${req.issue_claimed_by ? `（当前由 ${req.issue_claimed_by} 处理中）` : ''}。确认作为系统管理员直接删除并清理关联待开单待办？删除后无法恢复。`
  if (!await confirmAction(msg, req.has_lines ? '强制删除已开单申请' : '删除已审核申请', '确认删除')) return
  return save(async () => {
    const res = await deleteRequisition(req.id)
    ElMessage.success('已删除申请 ' + req.no + formatCascadeHint(res))
  })
}

defineExpose({ load, focusReq, openUnboundDocs })
</script>

<template>
  <div v-if="phase !== 'ready'" class="split" aria-live="polite">
    <div class="issue-state">
      <div class="empty" v-if="phase === 'error'">
        待开单申请加载失败
        <button class="btn" @click="load()"><el-icon><Refresh /></el-icon>重新加载</button>
      </div>
      <div class="empty" v-else>
        <el-icon class="is-loading"><Loading /></el-icon>正在加载待开单申请
      </div>
    </div>
  </div>
  <div v-else v-show="mode === 'pending'" class="split" v-loading="saving">
    <aside class="queue issue-queue" aria-label="待开单申请列表">
      <div class="tools">
        <label class="search">
          <el-icon :size="16"><Search /></el-icon>
          <input v-model="search" type="search" placeholder="搜索待开单申请、项目、物料或姓名"
            title="可查单号、使用人、项目、物料和客户代码" aria-label="搜索待开单申请" />
        </label>
        <div class="filters" role="group" aria-label="待开单筛选">
          <button v-for="(group, name) in groups" :key="name" :aria-pressed="filter === name"
            :title="filterTitles[name]" @click="filter = name">
            {{ name }}<span>{{ group.length }}</span>
          </button>
        </div>
      </div>
      <div ref="queue" class="scroll">
        <button v-for="req in requests" :key="req.id" class="row" :class="{ selected: r === req }"
          :aria-current="r === req" :title="rowTooltip(req)" @click="currentId = req.id; emit('select')">
          <span class="req-one-line">
            <strong class="req-no">{{ req.no }}</strong>
            <span class="q-chip">{{ req.items.length }}料</span>
            <span v-if="!suggestionsFailed" class="q-chip"
              :class="matchStats(req).docCount ? (matchStats(req).needsReview ? 'warn' : 'ok') : ''">
              {{ matchStats(req).docCount }}单
            </span>
            <span v-else class="q-chip">—</span>
            <span class="q-stage" :class="tone(req)">{{ badge(req) }}</span>
          </span>
        </button>
        <div v-if="!requests.length" class="empty">
          {{ filtered ? '没有符合条件的待开单申请' : '暂无待开单申请' }}
          <button v-if="filtered" class="link" @click="clearFilters">清空搜索和筛选</button>
        </div>
      </div>
    </aside>

    <section v-if="r" class="detail issue-detail">
      <!-- 极简右栏头部：单号 + 状态 + 关键元数据一行 + 唯一「+ 添加出库单」 + 静默「···」 -->
      <header class="issue-right-top">
        <div class="top-r1">
          <h2 class="mono req-title" title="点击复制申请号" @click="copy(r.no)">{{ r.no }}</h2>
          <span v-if="r.issue_claim_invalid" class="tag warn">待交接</span>
          <span v-else class="tag" :class="tone(r)">{{ !owned(r) && r.issue_claimed_by ? r.issue_claimed_by + ' 已接单' : badge(r) }}</span>
          <span class="top-summary">未开齐 {{ left.length }}/{{ r.items.length }} 项 · 已加入 {{ documents.length }} 张出库单</span>
          <button v-if="r.bound_docs.length" type="button" class="bound-pill"
            :class="{ on: tab === 'bound' }" @click="tab = tab === 'bound' ? 'items' : 'bound'">
            已绑 {{ r.bound_docs.length }} 单
          </button>
          <span class="spacer"></span>
          <button v-if="!locked && canPick && tab === 'items'" type="button" class="btn add-doc-top"
            :class="{ active: drawerOpen }" @click="toggleDrawer">
            <el-icon><Plus /></el-icon>添加出库单
          </button>
          <button v-else-if="tab === 'bound'" type="button" class="btn back-map-btn" @click="tab = 'items'">
            <el-icon><ArrowLeft /></el-icon>返回配单
          </button>
          <el-dropdown trigger="click" placement="bottom-end">
            <button class="icon more-btn" title="次要操作" aria-label="次要操作">
              <el-icon :size="17"><MoreFilled /></el-icon>
            </button>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item @click="onlyLeft = !onlyLeft">
                  {{ onlyLeft ? '✓ ' : '' }}仅看未开齐物料
                </el-dropdown-item>
                <el-dropdown-item @click="copyOutstanding">复制待开物料（开单用）</el-dropdown-item>
                <el-dropdown-item @click="tab = tab === 'bound' ? 'items' : 'bound'">
                  {{ tab === 'bound' ? '返回配单映射' : `查看已绑单据（${r.bound_docs.length}）` }}
                </el-dropdown-item>
                <el-dropdown-item v-if="batchNos.length > 1" @click="bind(true)">
                  批量绑定我接的申请（{{ batchNos.length }}）
                </el-dropdown-item>
                <el-dropdown-item divided @click="inspect(r.id)">打开申请详情 ↗</el-dropdown-item>
                <el-dropdown-item v-if="r.can_release_issue" @click="release(r)">释放接单</el-dropdown-item>
                <el-dropdown-item v-if="r.can_return_req" @click="doReturn(r)">退回申请</el-dropdown-item>
                <el-dropdown-item v-if="r.can_delete" @click="doDeleteReq(r)">
                  <span class="delete">删除申请</span>
                </el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </div>

        <div class="top-r2">
          <span>使用人 <b>{{ r.user }}</b></span>
          <i class="sep-dot"></i>
          <span>
            项目 <b>{{ r.project_name || '—' }}</b>
            <button v-if="r.project" type="button" class="inline-copy mono" title="复制项目编码" @click="copy(r.project)">
              {{ r.project }}
            </button>
          </span>
          <i class="sep-dot"></i>
          <span>{{ dictName('REASON', r.reason_code) || '—' }}</span>
          <i class="sep-dot"></i>
          <span>归还 <b class="mono">{{ r.expected_return || '—' }}</b></span>
          <template v-if="r.long_cycle">
            <i class="sep-dot"></i>
            <span class="meta-chip">长周期 {{ r.long_cycle_months }} 个月</span>
          </template>
          <template v-if="r.customer_code">
            <i class="sep-dot"></i>
            <button type="button" class="meta-chip" title="复制客户代码" @click="copy(r.customer_code)">
              客户 {{ r.customer_code }}
            </button>
          </template>
          <template v-if="r.remark">
            <i class="sep-dot"></i>
            <span class="remark-inline truncate" :title="r.remark">{{ r.remark }}</span>
          </template>
        </div>
      </header>

      <div class="detail-scroll" :key="r.id">
        <div v-if="tab === 'items' && suggestionsFailed" class="alert-strip warn">
          <span>匹配建议加载失败，可重新加载{{ canPick && !locked ? '或从右侧抽屉选单' : '' }}。</span>
          <button class="link" @click="load()">重新加载</button>
        </div>
        <div v-else-if="tab === 'items' && source?.id === r.id && !options.length" class="alert-strip blue">
          <span>来源出库单 <b class="mono">{{ source.no }}</b>：{{ locked ? '接单后可核对出库行' : '请从右侧抽屉确认需绑定的物料行' }}</span>
        </div>
        <div v-else-if="tab === 'items' && !locked && unapproved" class="alert-strip warn">
          <span>当前勾选包含金蝶未审核出库单：可先绑定占位，金蝶审核生效后使用人方可扫码签收。</span>
        </div>
        <div v-else-if="tab === 'items' && conflictHint" class="alert-strip blue">
          <span>{{ conflictHint }}</span>
        </div>

        <IssueMappingCanvas v-if="tab === 'items'"
          :req="r"
          :options="options"
          :selected="selected"
          :review="review"
          :locked="locked"
          :can-pick="canPick"
          :only-left="onlyLeft"
          :can-restore="canRestoreSuggestions"
          @toggle-line="toggleLine"
          @toggle-doc="toggleDoc"
          @remove-doc="removeDoc"
          @set-target="setLineTarget"
          @choose="openDrawer"
          @copy="copy"
          @restore="restoreSuggestions" />

        <div v-else class="bound-pane">
          <div class="bound-head">
            <b>历史已绑出库单（{{ r.bound_docs.length }} 张）</b>
            <button type="button" class="link" @click="tab = 'items'">← 返回配单映射</button>
          </div>
          <div class="empty" v-if="!r.bound_docs.length">当前申请还没有历史关联出库单</div>
          <article class="bound" v-for="doc in r.bound_docs" :key="doc.id">
            <div class="line">
              <b class="mono">{{ doc.no }}</b>
              <span class="tag" :class="doc.erp_cancel_status === 'B' ? 'warn' : doc.erp_approved ? 'ok' : 'warn'">
                {{ doc.erp_cancel_status === 'B' ? '已作废' : doc.erp_approved ? '已审核' : '未审核' }}
              </span>
              <span v-if="doc.doc_date" class="muted mono">{{ doc.doc_date }}</span>
              <div class="spacer"></div>
              <button class="link" @click="inspect(r.id)">查看绑定明细<el-icon><TopRight /></el-icon></button>
            </div>
            <div class="line" v-for="line in doc.items" :key="line.line_id">
              <span class="muted mono">行{{ line.erp_line_no }}</span>
              <b class="mono">{{ line.material_code }}</b>
              <span class="muted">{{ line.material }}</span>
              <b class="blue mono">{{ fmtQty(line.qty) }} {{ line.unit }}</b>
              <span class="spacer"></span>
              <span class="tag" :class="line.signed ? 'ok' : ''">{{ line.signed ? '已签收' : '待签收' }}</span>
            </div>
          </article>
        </div>
      </div>

      <!-- 极简底栏：左侧状态总结 + 右侧唯一主按钮 -->
      <footer class="action">
        <template v-if="r.can_claim_issue">
          <el-icon><InfoFilled /></el-icon>
          <span v-if="r.issue_claim_invalid">原接单人已不具备办理资格，自动配单已暂停。请先核对金蝶开单。</span>
          <span v-else>{{ r.issue_claimed_by_id ? r.issue_claimed_by + ' 正在处理这份申请。' : '接单锁定后将由你负责配单。' }}</span>
          <div class="spacer"></div>
          <button class="primary" @click="claim(r)">
            {{ r.issue_claim_invalid ? '核对并接管' : r.issue_claimed_by_id ? '接管此单' : '接单并开始配单' }}<el-icon><Right /></el-icon>
          </button>
        </template>
        <template v-else-if="locked">
          <el-icon><Lock /></el-icon>
          <span v-if="r.issue_claim_invalid">已暂停自动配单，请联系系统管理员核对金蝶开单并接管。</span>
          <span v-else>{{ r.issue_claimed_by_id && !owned(r) ? r.issue_claimed_by + ' 正在处理这份申请。' : '当前仅可查看，暂无配单权限。' }}</span>
        </template>
        <template v-else-if="tab === 'items'">
          <span v-if="review.error" class="danger">{{ review.error }}</span>
          <span v-else-if="selected.length" class="foot-summary">
            本次绑定 <strong class="blue mono">{{ selected.length }}</strong> 行（来自 <strong>{{ selectedDocCount }}</strong> 张单）
            <span v-if="review.finished" class="tag ok">本次开齐 {{ review.finished }} 项</span>
            <span v-if="review.totals.size > review.finished" class="tag warn">未开齐 {{ review.totals.size - review.finished }} 项</span>
          </span>
          <span v-else class="muted">请先添加并勾选右侧出库单分录行</span>
          <span class="spacer"></span>
          <button class="primary" @click="bind()" :disabled="!selected.length || !!review.error || saving">
            <el-icon><Link /></el-icon>确认绑定{{ selected.length ? `（${selected.length} 行）` : '' }}
          </button>
        </template>
        <template v-else>
          <span>还有 {{ left.length }} 项未开齐</span>
          <div class="spacer"></div>
          <button class="primary" @click="tab = 'items'">继续配单<el-icon><Right /></el-icon></button>
        </template>
      </footer>

      <!-- 右侧贴边滑出选单抽屉（不遮挡左侧申请物料表） -->
      <ErpDocDrawer v-if="canPick && !locked"
        :open="drawerOpen"
        :req="r"
        :added-doc-ids="addedDocIds"
        :selected-line-ids="selectedLineIds"
        :review="review"
        :keyword="drawerKeyword"
        :focus-line="source?.id === r.id ? source.lineId : null"
        :can-sync="canSync"
        :syncing="saving"
        @close="drawerOpen = false"
        @add-doc="addDocFromDrawer"
        @remove-doc="removeDoc"
        @sync="syncForRequest" />
    </section>

    <div v-else class="empty">
      <el-icon :size="36"><Box /></el-icon>{{ filtered ? '没有匹配的待开单申请' : '待开单申请已全部处理' }}
      <button v-if="filtered" class="link" @click="clearFilters">清空搜索和筛选</button>
    </div>
  </div>
  <UnboundDocs v-if="canPick" v-show="mode === 'unbound' && phase === 'ready'"
    :active="mode === 'unbound' && phase === 'ready'" :version="version" :pending="pending"
    :focus-no="focusNo" :focus-line="focusLine" :focus-key="focusKey" @focus="fromDoc" @select="emit('select')"
    @open-fetch="emit('open-fetch', $event)" />
</template>

<style scoped>
.issue-state { grid-column: 1 / -1; align-self: center; }
.delete { color: var(--el-color-danger); }
.issue-detail {
  position: relative;
  overflow: hidden;
}
.issue-right-top {
  padding: 13px var(--pad, 20px) 11px;
  border-bottom: 1px solid #edf2f8;
  background: #fff;
  display: flex;
  flex-direction: column;
  gap: 5px;
  flex: none;
}
.top-r1 {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}
.req-title {
  margin: 0;
  font-size: 16.5px;
  font-weight: 700;
  color: var(--ink);
  cursor: pointer;
}
.req-title:hover { color: var(--blue); }
.top-summary {
  font-size: 12px;
  color: var(--muted);
}
.bound-pill {
  height: 22px;
  padding: 0 8px;
  border-radius: 99px;
  font-size: 11.5px;
  font-weight: 500;
  background: #f1f5fa;
  color: #4f637c;
}
.bound-pill:hover, .bound-pill.on {
  background: #e6f0ff;
  color: var(--blue);
  font-weight: 600;
}
.add-doc-top {
  height: 30px;
  padding: 0 11px;
  font-size: 12.5px;
  border-radius: 7px;
  background: #edf4ff;
  border-color: #bfd8fd;
  color: var(--blue);
  font-weight: 600;
}
.add-doc-top.active {
  background: var(--blue);
  border-color: var(--blue);
  color: #fff;
}
.back-map-btn {
  height: 30px;
  padding: 0 10px;
  font-size: 12.5px;
}
.more-btn {
  width: 29px;
  height: 29px;
  border-radius: 7px;
  color: var(--muted);
}
.more-btn:hover {
  background: #eff4fb;
  color: var(--ink);
}
.top-r2 {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px 10px;
  font-size: 12px;
  color: var(--muted);
}
.top-r2 b {
  color: var(--ink);
  font-weight: 500;
}
.sep-dot {
  width: 3px;
  height: 3px;
  border-radius: 50%;
  background: #c8d4e3;
  display: inline-block;
}
.inline-copy {
  color: var(--muted);
  font-size: 12px;
  margin-left: 3px;
}
.inline-copy:hover {
  color: var(--blue);
  text-decoration: underline;
}
.meta-chip {
  font-size: 11.5px;
  padding: 0 6px;
  line-height: 19px;
  border-radius: 5px;
  background: #f2f5fa;
  color: #50637c;
}
button.meta-chip:hover {
  background: #e8f1ff;
  color: var(--blue);
}
.remark-inline {
  max-width: 380px;
  color: #6b7d94;
}

.alert-strip {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 7px 12px;
  border-radius: 8px;
  margin-bottom: 12px;
  font-size: 12px;
}
.alert-strip.warn {
  background: #fff6e6;
  color: #985000;
}
.alert-strip.blue {
  background: #eff5ff;
  color: #245094;
}

.bound-pane {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.bound-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 13px;
  color: var(--ink);
}
.bound .line { flex-wrap: wrap; }

.foot-summary {
  display: inline-flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 7px;
  font-size: 13px;
}
</style>
