<script setup>
import { computed, nextTick, onDeactivated, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  bindErpBatch, claimIssueRequisition, deleteRequisition, fetchErpDoc, formatCascadeHint, listErpDocs,
  listErpSuggestions, listRequisitions, releaseIssueRequisition, returnRequisition
} from '../apis/requisitions'
import BatchBindDialog from '../components/issue/BatchBindDialog.vue'
import UnboundDocs from '../components/issue/UnboundDocs.vue'
import { filterForRequest, issueGroups, issueProgress, issueStage, stageTones } from '../components/issue/queue'
import { ambiguousLines, outstanding, restoreChecked, restoreManualRows, reviewPlan, safeMatches } from '../components/issue/matching'
import { fmtQty, fromMilli, toMilli } from '../disposalFlow'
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
const dialog = ref(null)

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
const suggestionsByReq = computed(() => {
  const map = new Map()
  for (const row of suggestions.value) {
    if (!map.has(row.req_id)) map.set(row.req_id, [])
    map.get(row.req_id).push(row)
  }
  return map
})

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
const billNumbers = computed(() => documents.value.map(pair => pair.erp_doc_no).join('、'))
const unapproved = computed(() => documents.value.some(pair => !pair.erp_approved))
const allChecked = computed(() => options.value.length > 0 && selected.value.length === options.value.length)
// 同一申请项可对应多张单的多行，展示和勾选均保留原候选顺序。
const optionsByItem = computed(() => {
  const map = new Map()
  for (const pair of options.value) {
    if (!map.has(pair.req_item_id)) map.set(pair.req_item_id, [])
    map.get(pair.req_item_id).push(pair)
  }
  return map
})
const itemOptions = item => optionsByItem.value.get(item.id) || []
const planned = item => review.value.totals.get(item.id) || 0

// 项次与选单弹窗一致，按原申请顺序编号，筛选未开齐项时保留原号。
const shown = computed(() => {
  const rows = r.value.items.map((item, index) => ({ item, position: index + 1, pairs: itemOptions(item) }))
  return onlyLeft.value ? rows.filter(({ item }) => outstanding(item)) : rows
})

function setOptions(rows, isManual) {
  manual.value = isManual
  options.value = rows
  selected.value = locked.value ? [] : [...rows]
  tab.value = 'items'
  dialog.value = null
}

function sourceOptions(req) {
  const rows = recommendations(req)
  const src = source.value
  if (!src) return rows
  return rows.filter(row => row.erp_doc_id === src.docId && (!src.lineId || row.erp_line_id === src.lineId))
}

watch(r, (req, previous) => {
  if (req?.id !== previous?.id) onlyLeft.value = false
  if (source.value?.id !== req?.id) source.value = null
  setOptions(req ? sourceOptions(req) : [], false)
}, { immediate: true })

function toggleItem(item, checked) {
  const others = selected.value.filter(pair => pair.req_item_id !== item.id)
  selected.value = checked ? [...others, ...itemOptions(item)] : others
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
  dialog.value = null
  if (draft) draft.chooser = null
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
  dialog.value = null
  focusNo.value = keyword
  focusLine.value = lineId
  focusKey.value++
}

function choose(keyword = '', checked = selected.value) {
  if (phase.value === 'ready' && !locked.value && canPick.value) dialog.value = { req: r.value, keyword, checked }
}

// 反查时保留来源。若已接单，直接展示这张单的候选行；否则在接单后继续。
async function fromDoc(id, doc) {
  emit('mode', 'pending')
  focusReq(id)
  source.value = { id, no: doc.no, docId: doc.id, lineId: doc.targetLine }
  await nextTick()
  if (r.value?.id !== id) return
  setOptions(sourceOptions(r.value), false)
  if (!locked.value && !options.value.length) choose(doc.no)
}

async function syncForRequest(no, chosen) {
  const origin = dialog.value
  if (!origin || !props.canSync || locked.value || origin.req !== r.value || saving.value || !no) return
  // 单号同步也会触发自动绑定。只在原申请仍可办理时恢复选单，并复核原有勾选。
  await save(async () => {
    const doc = await fetchErpDoc(no)
    if (origin !== dialog.value) return
    if (doc.erp_cancel_status === 'B') ElMessage.warning('该单据已作废，无法绑定')
    else if (doc.doc_type === 'TL') ElMessage.warning('该单据为退库单，无法用于出库配单')
    else ElMessage.success(`已同步 ${doc.no}`)
    draft = { ...captureDraft(), chooser: { keyword: doc.no, chosen } }
  }, origin.req)
}

function applySelection(rows) {
  source.value = null
  setOptions(rows, true)
}

function queueTime(req) {
  const date = req.decided_at || req.created_at || ''
  const now = new Date()
  const today = [now.getFullYear(), String(now.getMonth() + 1).padStart(2, '0'), String(now.getDate()).padStart(2, '0')].join('-')
  return date.startsWith(today) ? date.slice(11, 16) : date.slice(5, 10)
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
  const numbers = [...new Set(rows.concat(previous.chooser?.chosen || []).map(row => row.erp_doc_no))]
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
  dialog.value = null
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
          options.value = restoreManualRows(previous.options, manualDocs, r.value.items)
          manual.value = true
        }
        selected.value = restoreChecked(previous.checked, options.value)
        if (selected.value.length !== previous.checked.length) ElMessage.warning('部分配单行未能恢复，请重新核对')
      }
    }
    phase.value = 'ready'
    if (previous?.chooser && previous.id === r.value?.id && props.mode === 'pending' && !locked.value) {
      const { keyword, chosen } = previous.chooser
      const checked = restoreManualRows(chosen, manualDocs, r.value.items)
      if (checked.length !== chosen.length) ElMessage.warning('部分勾选行已变化或无法核实，请重新核对')
      choose(keyword, checked)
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
  if (req.issue_claimed_by_id && !await confirmAction(req.no + ' 已由 ' + req.issue_claimed_by + ' 接单。接管后将由你负责配单。', '接管申请', '确认接管')) return
  await save(async () => {
    await claimIssueRequisition(req.id)
    ElMessage.success('已接单 ' + req.no)
  }, req)
  if (source.value?.id === req.id && r.value?.id === req.id && !options.value.length) choose(source.value.no)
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
          :aria-current="r === req" @click="currentId = req.id; emit('select')">
          <span class="line">
            <strong>{{ req.no }}</strong>
            <span class="status" :class="tone(req)" :title="req.issue_claimed_by ? req.issue_claimed_by + ' 已接单' : '待接单'">
              <i class="dot"></i>{{ badge(req) }}
            </span>
          </span>
          <span class="line row-meta">
            <span class="truncate" :title="req.project_name">{{ req.project_name || req.project }}</span>
            <span class="request-user"><span class="truncate" :title="req.user">{{ req.user }}</span></span>
            <span v-if="req.has_lines" class="progress" :title="req.decided_at || req.created_at">
              {{ issueProgress(req) }}
            </span>
            <time v-else :title="req.decided_at || req.created_at">{{ queueTime(req) }}</time>
          </span>
        </button>
        <div v-if="!requests.length" class="empty">
          {{ filtered ? '没有符合条件的待开单申请' : '暂无待开单申请' }}
          <button v-if="filtered" class="link" @click="clearFilters">清空搜索和筛选</button>
        </div>
      </div>
    </aside>

    <section v-if="r" class="detail">
      <div class="detail-scroll" :key="r.id">
        <div class="title-row">
          <h2>{{ r.no }}</h2>
          <button class="icon copy" title="复制申请号" @click="copy(r.no)"><el-icon><CopyDocument /></el-icon></button>
          <span class="tag" :class="tone(r)">{{ !owned(r) && r.issue_claimed_by ? r.issue_claimed_by + ' 已接单' : badge(r) }}</span>
          <span class="spacer"></span>
          <button class="link" @click="inspect(r.id)">申请详情<el-icon><TopRight /></el-icon></button>
          <el-dropdown v-if="r.can_release_issue || r.can_return_req || r.can_delete || batchNos.length > 1"
            trigger="click" placement="bottom-end">
            <button class="icon outlined" title="更多操作" aria-label="更多操作"><el-icon :size="18"><MoreFilled /></el-icon></button>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item v-if="batchNos.length > 1" @click="bind(true)">批量绑定我接的申请（{{ batchNos.length }}）</el-dropdown-item>
                <el-dropdown-item v-if="r.can_release_issue" @click="release(r)">释放接单</el-dropdown-item>
                <el-dropdown-item v-if="r.can_return_req" @click="doReturn(r)">退回申请</el-dropdown-item>
                <el-dropdown-item v-if="r.can_delete" @click="doDeleteReq(r)"><span class="delete">删除申请</span></el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </div>

        <div class="meta">
          <div><small>使用人</small><b>{{ r.user }}</b></div>
          <div>
            <small>所属项目</small>
            <b>{{ r.project_name }} <button v-if="r.project" @click="copy(r.project)" title="复制项目编码">{{ r.project }}</button></b>
          </div>
          <div><small>领料原因</small><b>{{ dictName('REASON', r.reason_code) || '—' }}</b></div>
          <div><small>预计归还</small><b>{{ r.expected_return || '—' }}</b></div>
        </div>
        <div v-if="r.remark || r.customer_code || r.long_cycle" class="note">
          <span v-if="r.long_cycle">长周期 {{ r.long_cycle_months }} 个月</span>
          <button v-if="r.customer_code" title="复制客户代码" @click="copy(r.customer_code)">客户代码 {{ r.customer_code }}</button>
          <span v-if="r.remark" class="truncate" :title="r.remark">{{ r.remark }}</span>
        </div>

        <div v-if="tab === 'items'" class="suggest" :class="{ caution: unapproved }">
          <span class="symbol"><el-icon :size="21"><Link v-if="documents.length" /><Document v-else /></el-icon></span>
          <div class="grow" v-if="documents.length">
            <div class="line">
              <b>{{ manual ? '已选出库单' : '匹配出库单' }}</b>
              <b class="bill" :title="billNumbers">{{ documents.length > 2 ? documents[0].erp_doc_no + ' 等 ' + documents.length + ' 张' : billNumbers }}</b>
              <span v-if="!unapproved" class="verified"><el-icon><CircleCheck /></el-icon>已审核</span>
              <span v-else class="status warn">含未审核单据</span>
            </div>
            <small v-if="unapproved">可先绑定，金蝶审核生效后才能签收。</small>
            <small v-else-if="!manual">单据备注包含本申请号，匹配到 {{ options.length }} 行同编码物料</small>
            <small v-else>已选 {{ documents.length }} 张金蝶出库单，请核对物料和数量</small>
          </div>
          <div class="grow" v-else-if="source?.id === r.id">
            <b>来源出库单 {{ source.no }}</b><small>{{ locked ? '接单后可核对出库行' : '请手动确认需绑定的物料行' }}</small>
          </div>
          <div class="grow" v-else-if="!r.issue_claimed_by_id">
            <b>申请已通过审核，等待接单</b><small>接单后在金蝶开具出库单，并在备注中填写申请号。</small>
          </div>
          <div class="grow" v-else-if="locked">
            <b>当前仅可查看</b><small>请由接单人核对出库明细。</small>
          </div>
          <div class="grow" v-else-if="suggestionsFailed">
            <b>匹配建议加载失败</b><small>{{ canPick ? '可重新加载或手动选择出库单。' : '请重新加载匹配建议。' }}</small>
          </div>
          <div class="grow" v-else-if="!canPick">
            <b>没有可直接匹配的出库单</b><small>当前没有查看金蝶单据的权限，无法手动选单。</small>
          </div>
          <div class="grow" v-else-if="suggestionsByReq.has(r.id)">
            <b>匹配行需要核对</b><small>请核对出库单状态、物料和可开数量后手动选单。</small>
          </div>
          <div class="grow" v-else>
            <b>未找到可直接匹配的出库单</b><small>在金蝶开单并备注申请号，同步后若未自动绑定，请手动选择出库单。</small>
          </div>
          <button v-if="suggestionsFailed && !locked && !documents.length" class="link" @click="load()">重新加载</button>
          <button class="link" @click="choose()" v-else-if="!locked && canPick && documents.length" title="可从多张出库单中选择物料行">
            <el-icon><Switch /></el-icon>更换或追加
          </button>
        </div>

        <div class="subtabs">
          <button :class="{ active: tab === 'items' }" @click="tab = 'items'">物料明细 <span>{{ r.items.length }}</span></button>
          <button :class="{ active: tab === 'bound' }" @click="tab = 'bound'">已绑单据 <span>{{ r.bound_docs.length }}</span></button>
          <div class="spacer"></div>
          <label class="check" v-if="tab === 'items'"><input type="checkbox" v-model="onlyLeft" />仅看未开齐</label>
        </div>
        <div v-if="tab === 'items'" class="issue-card">
          <div class="table-shell" role="region" aria-label="申请物料明细" tabindex="0">
            <table class="issue-items">
              <thead>
                <tr>
                  <th class="tick" v-if="!locked">
                    <input type="checkbox" aria-label="全选可配物料" :disabled="!options.length" :checked="allChecked"
                      :indeterminate="!!selected.length && !allChecked" @change="selected = $event.target.checked ? [...options] : []" />
                  </th>
                  <th>申请项次</th>
                  <th class="code-cell">物料编码</th>
                  <th title="本次候选的金蝶出库行">ERP 行号 / 编码</th>
                  <th class="num">申请数量</th>
                  <th>物料名称 / 规格</th>
                  <th class="num">已开数量</th>
                  <th class="num">待开数量</th>
                  <th v-if="!locked" class="num">本次绑定</th>
                  <th class="result">配单结果</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="{ item, position, pairs } in shown" :key="item.id">
                  <td class="tick" v-if="!locked">
                    <input type="checkbox" :aria-label="item.material" :disabled="!pairs.length"
                      :checked="!!planned(item)" @change="toggleItem(item, $event.target.checked)" />
                  </td>
                  <td>{{ position }}</td>
                  <td class="code-cell">
                    <button title="复制物料编码" @click="copy(item.material_code)">{{ item.material_code }}</button>
                  </td>
                  <td class="erpnos">
                    <span v-for="pair in pairs" :key="pair.erp_line_id"
                      :title="pair.erp_doc_no + ' #' + (pair.erp_line_no ?? '—') + ' · ' + fmtQty(pair.qty) + ' ' + item.unit
                        + ' · 项目 ' + (pair.erp_project_code || '—') + ' · 备注 ' + (pair.erp_remark || '—')">
                      {{ documents.length > 1 ? pair.erp_doc_no + ' ' : '' }}#{{ pair.erp_line_no ?? '—' }} · {{ pair.material_code }}
                    </span>
                    <template v-if="!pairs.length">—</template>
                  </td>
                  <td class="num">{{ fmtQty(item.qty) }} {{ item.unit }}</td>
                  <td class="name-cell">{{ item.material }}<span v-if="item.spec"> · {{ item.spec }}</span></td>
                  <td class="num">{{ fmtQty(item.issued_qty) }} {{ item.unit }}</td>
                  <td class="num">{{ fmtQty(item.remaining_qty) }} {{ item.unit }}</td>
                  <td v-if="!locked" class="num">
                    <strong v-if="planned(item)" :class="planned(item) > toMilli(item.remaining_qty) ? 'warn' : 'blue'">
                      {{ fromMilli(planned(item)) }} {{ item.unit }}
                    </strong>
                    <span v-else class="subtle">—</span>
                  </td>
                  <td class="result">
                    <span v-if="!outstanding(item)" class="status muted"><el-icon><Check /></el-icon>已开齐</span>
                    <span v-else-if="planned(item) === toMilli(item.remaining_qty)" class="status ok"><el-icon><CircleCheck /></el-icon>本次可开齐</span>
                    <span v-else-if="planned(item) > toMilli(item.remaining_qty)" class="status danger">超出 {{ fromMilli(planned(item) - toMilli(item.remaining_qty)) }} {{ item.unit }}</span>
                    <span v-else-if="planned(item)" class="status ok">可分批，剩余 {{ fromMilli(toMilli(item.remaining_qty) - planned(item)) }} {{ item.unit }}</span>
                    <span v-else-if="locked || pairs.length || !canPick" class="muted">{{ pairs.length && !locked ? '未勾选' : '待开单' }}</span>
                    <button v-else class="link" @click="choose(item.material_code)">选单配对</button>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>

        <template v-else>
          <div class="empty" v-if="!r.bound_docs.length">当前申请还没有关联出库单</div>
          <article class="bound" v-for="doc in r.bound_docs" :key="doc.id">
            <div class="line">
              <b>{{ doc.no }}</b>
              <span :class="doc.erp_approved ? 'ok' : 'warn'">{{ doc.erp_cancel_status === 'B' ? '已作废' : doc.erp_approved ? '已审核' : '未审核' }}</span>
              <div class="spacer"></div>
              <button class="link" @click="inspect(r.id)">查看绑定明细<el-icon><TopRight /></el-icon></button>
            </div>
            <div class="line" v-for="line in doc.items" :key="line.line_id">
              <span class="muted">#{{ line.erp_line_no }}</span>{{ line.material }}
              <span>{{ fmtQty(line.qty) }} {{ line.unit }}</span><span class="spacer"></span>
              <span class="muted">{{ line.material_code }}</span>
            </div>
          </article>
        </template>
      </div>

      <footer class="action">
        <template v-if="r.can_claim_issue">
          <el-icon><InfoFilled /></el-icon>
          {{ r.issue_claimed_by_id ? r.issue_claimed_by + ' 正在处理这份申请。' : '接单后将由你负责配单。' }}
          <div class="spacer"></div>
          <button class="primary" @click="claim(r)">{{ r.issue_claimed_by_id ? '接管此单' : '接单并开始配单' }}<el-icon><Right /></el-icon></button>
        </template>
        <template v-else-if="locked">
          <el-icon><Lock /></el-icon>
          {{ r.issue_claimed_by_id && !owned(r) ? r.issue_claimed_by + ' 正在处理这份申请。' : '当前仅可查看，暂无配单权限。' }}
        </template>
        <template v-else-if="tab === 'items'">
          <span v-if="review.error" class="danger">{{ review.error }}</span>
          <span v-else>已选 <strong class="blue">{{ selected.length }}</strong> 行
            <span v-if="review.finished" class="muted summary">本次可开齐 {{ review.finished }} 项</span>
            <span v-if="review.totals.size > review.finished" class="muted summary">分批开单 {{ review.totals.size - review.finished }} 项</span>
          </span>
          <span class="spacer"></span>
          <button class="btn" @click="copyOutstanding" title="复制申请号、使用人、项目、客户代码和待开物料，便于在金蝶开单">
            <el-icon><CopyDocument /></el-icon>复制待开明细
          </button>
          <button v-if="!documents.length && canPick" class="primary" @click="choose(source?.id === r.id ? source.no : '')">
            <el-icon><Plus /></el-icon>选择出库单
          </button>
          <button v-else-if="documents.length" class="primary" @click="bind()" :disabled="!selected.length || !!review.error || saving">
            <el-icon><Link /></el-icon>确认绑定{{ selected.length ? ' ' + selected.length + ' 行' : '' }}
          </button>
        </template>
        <template v-else>
          <span>还有 {{ left.length }} 项未开齐</span><div class="spacer"></div>
          <button class="btn" @click="tab = 'items'">继续配单<el-icon><Right /></el-icon></button>
        </template>
      </footer>
    </section>
    <div v-else class="empty">
      <el-icon :size="36"><Box /></el-icon>{{ filtered ? '没有匹配的待开单申请' : '待开单申请已全部处理' }}
      <button v-if="filtered" class="link" @click="clearFilters">清空搜索和筛选</button>
    </div>
    <BatchBindDialog v-if="dialog" :req="dialog.req" :keyword="dialog.keyword" :focus-line="source?.lineId"
      :selected="dialog.checked" :ambiguous="ambiguous" @close="dialog = null"
      :can-sync="canSync" :syncing="saving" @apply="applySelection" @sync="syncForRequest" />
  </div>
  <UnboundDocs v-if="canPick" v-show="mode === 'unbound' && phase === 'ready'"
    :active="mode === 'unbound' && phase === 'ready'" :version="version" :pending="pending"
    :focus-no="focusNo" :focus-line="focusLine" :focus-key="focusKey" @focus="fromDoc" @select="emit('select')"
    @open-fetch="emit('open-fetch', $event)" />
</template>

<style scoped>
.issue-state { grid-column: 1 / -1; align-self: center; }
.request-user { max-width: 35%; }
.row time { white-space: nowrap; }
.row .progress { white-space: nowrap; margin-left: auto; font-size: 12px; color: var(--muted); }
.delete { color: var(--el-color-danger); }
.note { display: flex; align-items: center; gap: 13px; color: var(--muted); font-size: 12px; margin: -5px 0 12px; }
.note button:hover, .code-cell button:hover { color: var(--blue); }
.meta > div { overflow-wrap: anywhere; }
.bound .line { flex-wrap: wrap; }

/* 滚动只发生在物料表内，保持申请信息、匹配提示和操作栏的原有布局。 */
.issue-card {
  container: issue-items / inline-size;
  border: 1px solid #6799f7;
  border-radius: 6px;
  overflow: hidden;
}
.table-shell {
  overflow: auto;
  max-height: clamp(185px, calc(100dvh - 546px), 62dvh);
  scrollbar-width: thin;
  scrollbar-color: #c5d1e2 transparent;
}
.table-shell:focus-visible { outline: 2px solid var(--blue); outline-offset: -2px; }
.table-shell .issue-items { display: table; font-size: 12px; line-height: 1.5; color: #384c65; }
.issue-card .table-shell .issue-items :is(th, td) {
  padding: 5px 8px;
  border-bottom: 1px solid #e8eef6;
  vertical-align: middle;
}
.issue-card .table-shell .issue-items tr > :is(th, td):first-child:not(.tick) { width: auto; min-width: 0; }
.issue-items th {
  position: sticky;
  top: 0;
  z-index: 2;
  height: 32px;
  background: #fafbfd;
  color: #687b95;
  font-size: 12px;
  font-weight: 600;
  border-radius: 0;
}
.issue-items td { height: 51px; }
.issue-card .table-shell .issue-items tr:last-child > td { border-bottom: 0; }
.issue-card .table-shell .issue-items .tick { padding: 0 6px 0 13px; width: 34px; min-width: 30px; }
.issue-card .table-shell .issue-items .result { padding-inline: 10px 12px; width: 1%; }
.issue-items input[type=checkbox] { width: 13px; height: 13px; }
.issue-items .code-cell { position: sticky; left: 0; min-width: 84px; }
.issue-items th.code-cell { z-index: 3; }
.issue-items td.code-cell { z-index: 1; background: white; }
.issue-items tr:hover td.code-cell { background: #fafcff; }
.code-cell button { color: #385775; max-width: min(24ch, 40cqw); white-space: normal; overflow-wrap: anywhere; text-align: left; }
.erpnos span { display: block; white-space: nowrap; }
.issue-items .name-cell { min-width: 150px; overflow-wrap: anywhere; }
.name-cell span { color: #566d8b; }
.issue-items :is(.status, .link, strong) { font-size: 12px; gap: 4px; }
@container issue-items (max-width: 840px) {
  .issue-card .table-shell .issue-items :is(th, td) { padding-inline: 5px; }
  .issue-card .table-shell .issue-items .tick { padding-inline: 9px 4px; width: 28px; }
  .issue-card .table-shell .issue-items .result { padding-inline: 6px 8px; }
}
</style>
