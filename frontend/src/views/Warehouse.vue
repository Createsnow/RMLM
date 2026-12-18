<template>
  <div class="wh-page">
    <header class="heading">
      <h1>{{ isIssue ? '出库配单' : '退库核销' }}</h1>
      <button class="help" @click="guideVisible = true">
        <el-icon :size="15"><QuestionFilled /></el-icon>作业指引
      </button>
      <span class="spacer"></span>
      <span v-if="syncTime" class="last" :class="{ warn: syncWarning }" :title="syncStatus.last_run_at">
        <i class="dot"></i>{{ syncWarning ? '上次同步有异常' : '金蝶同步于' }} {{ syncTime }}
      </span>
      <button v-if="canLookup" class="btn" @click="openLookup()">
        <el-icon :size="16"><Search /></el-icon>按单号查找
      </button>
      <button v-if="canSync" class="btn" :disabled="busy" @click="syncLatest">
        <el-icon :size="16" :class="{ 'is-loading': syncing }"><Download /></el-icon>
        {{ syncing ? '同步中' : '同步最新' }}
      </button>
      <button class="icon refresh" title="刷新作业数据" aria-label="刷新作业数据" :disabled="busy" @click="refresh">
        <el-icon :size="17" :class="{ 'is-loading': loading }"><Refresh /></el-icon>
      </button>
    </header>

    <section v-if="canOpen" class="work" :class="{ showQueue }" @keydown.esc="showQueue = false">
      <div class="tabs">
        <template v-if="isIssue">
          <button :class="{ active: mode === 'pending' }" :aria-pressed="mode === 'pending'"
                  title="已通过且未开齐的申请" @click="switchView('pending')">
            <el-icon :size="18"><Tickets /></el-icon>待开单申请<b>{{ stats.pendingReqs ?? '–' }}</b>
          </button>
          <button v-if="canErp" :class="{ active: mode === 'unbound' }" :aria-pressed="mode === 'unbound'"
                  title="仍有未绑定物料行的出库单，不含作废单" @click="switchView('unbound')">
            <el-icon :size="18"><Files /></el-icon>未绑出库单<b>{{ stats.unboundDocs ?? '–' }}</b>
          </button>
        </template>
        <template v-else>
          <button :class="{ active: mode === 'pending' }" :aria-pressed="mode === 'pending'"
                  title="待核销的良品和报废退库记录数" @click="switchView('pending')">
            <el-icon :size="18"><Connection /></el-icon>待核销<b>{{ stats.pendingEvents ?? '–' }} 条</b>
          </button>
          <button :class="{ active: mode === 'receive' }" :aria-pressed="mode === 'receive'"
                  title="待确认实物收货的退库单数，不含纯历史来源" @click="switchView('receive')">
            <el-icon :size="18"><Finished /></el-icon>待收货<b>{{ stats.pendingReceive ?? '–' }} 单</b>
          </button>
        </template>
        <span class="spacer"></span>
        <button v-if="shortcut" class="shortcut" @click="showDocuments">
          <el-icon :size="16"><Files /></el-icon>{{ shortcut.name }}
          <strong>{{ shortcut.count ?? '–' }}</strong><el-icon><ArrowRight /></el-icon>
        </button>
      </div>
      <div v-if="isIssue || mode === 'pending'" class="compact-toolbar">
        <button class="link" @click="showQueue = !showQueue">
          <el-icon><ArrowLeft v-if="showQueue" /><List v-else /></el-icon>
          {{ showQueue ? '返回作业详情' : queueLabel }}
        </button>
        <span class="spacer"></span>
        <button v-if="shortcut" class="link" @click="showDocuments">
          {{ shortcut.name }} {{ shortcut.count }}<el-icon><ArrowRight /></el-icon>
        </button>
      </div>
      <Issue v-if="isIssue" ref="workRef" :mode="mode" @mode="switchView" @stats="stats = $event"
             @select="showQueue = false" @open-fetch="openLookup" @changed="refreshCounts" />
      <Returns v-else ref="workRef" :mode="mode" :event-id="eventId" @clear-event="clearReturnEvent"
               @mode="switchView" @stats="stats = $event"
               @select="showQueue = false" @open-fetch="openLookup" @changed="refreshCounts" />
    </section>
    <div v-else class="empty">暂无{{ isIssue ? '出库配单' : '退库核销' }}权限</div>

    <el-dialog v-model="guideVisible" append-to-body destroy-on-close title="作业指引" width="min(580px, 94vw)">
      <div class="guide-content">
        <template v-if="isIssue">
          <h3>待开单申请</h3>
          <p>先在「待接单」领取申请。本人接单后，未开过的在「待配单」，部分开单的在「待补单」。要查看他人已接的申请，请选「全部」。</p>
          <p>核对申请和金蝶其他出库单（LL / AB）的物料与数量，可分批绑定。未审核的出库单可手动绑定，金蝶审核生效后使用人才能扫码签收。</p>
          <p>开齐后申请自动移出。需要纠错时，在申请详情或台账中撤销符合条件的未签收绑定，仍有待开数量的申请会回到这里。</p>
          <template v-if="canErp">
            <h3>未绑出库单</h3>
            <p>已知出库单号时，可在这里查找仍有未绑行的单据。核对备注和物料，选择对应申请前往配单。已作废的单据可在「金蝶单据」查询。</p>
          </template>
          <div>
            <el-button link type="primary" @click="navigate(approvedRoute)">查看已通过申请</el-button>
            <el-button link type="primary" @click="navigate(unsignedRoute)">跟进待签收</el-button>
          </div>
        </template>
        <template v-else>
          <h3>待核销</h3>
          <p>良品和报废共用金蝶其他入库单（TL）。选择已审核生效的退库单，先试算再核销。优先匹配源出库单，同等条件按时间先后分摊。</p>
          <h3>待收货</h3>
          <p>默认仅核销。整单实物已收到并核对无误后，可同时确认收货，也可稍后在「待收货」中办理。收货与核销分别记录。纯历史来源单默认隐藏，可勾选「包含历史源单」查看。</p>
        </template>
        <el-button v-if="canErp" link type="primary" @click="navigate('/erp')">查看金蝶单据与同步设置</el-button>
      </div>
    </el-dialog>

    <el-dialog v-model="lookupVisible" append-to-body destroy-on-close title="按单号查找" width="min(520px, 94vw)"
               :close-on-click-modal="false" @opened="lookupInput?.focus()">
      <div class="lookup-box">
        <el-input ref="lookupInput" v-model="keyword" clearable placeholder="输入金蝶出库单号或退库单号"
                  :disabled="finding || fetching" @input="matches = null" @keyup.enter="findDocuments">
          <template #append><el-button :disabled="!keyword.trim() || fetching" :loading="finding" @click="findDocuments">查找</el-button></template>
        </el-input>
        <template v-if="matches">
          <p v-if="!matches.total">未找到本地单据。{{ canSync ? '可输入完整单号从金蝶同步。' : '请核对单号或联系同步管理员。' }}</p>
          <div v-else class="lookup-list">
            <p v-if="matches.total > matches.items.length">共 {{ matches.total }} 张，显示前 {{ matches.items.length }} 张，请补充单号缩小范围。</p>
            <button v-for="doc in matches.items" :key="doc.id" :disabled="busy" @click="locate(doc)">
              <strong>{{ doc.no }}</strong>
              <span>{{ doc.doc_type === 'TL' ? '退库单' : '出库单' }} · {{ doc.doc_date }}</span>
              <el-icon><ArrowRight /></el-icon>
            </button>
          </div>
        </template>
        <p v-else>按单号查找本地单据，选择后定位到对应作业。{{ canSync ? '单据未同步或有更新时，可按完整单号同步。' : '' }}</p>
      </div>
      <template #footer>
        <el-button v-if="canErp" @click="navigate('/erp')">金蝶单据</el-button>
        <el-button v-if="canSync" type="primary" :disabled="!keyword.trim() || busy" :loading="fetching"
                   @click="fetchOne">同步并定位</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, inject, nextTick, onActivated, onDeactivated, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { hasPerm } from '../store'
import { tabKeyOf } from '../tabs'
import { fetchErpDoc, getErpDocSyncStatus, listErpDocs, syncErpDocs } from '../apis/requisitions'
import { positiveRouteId, returnEventId, returnView } from '../components/warehouse/navigation'
import Issue from './Issue.vue'
import Returns from './Returns.vue'
import './warehouse.css'

const route = useRoute()
const router = useRouter()
const refreshCounts = inject('refreshTodoCounts', () => {})
const canIssue = computed(() => hasPerm('issue:view'))
const canDispose = computed(() => hasPerm('disposal:view'))
const canErp = computed(() => hasPerm('erp:view'))
const canLookup = computed(() => canErp.value || canDispose.value)
const canSync = computed(() => hasPerm('erp:manage') && syncStatus.value.configured)
const approvedRoute = '/reqs?scope=all&status=APPROVED'
const unsignedRoute = '/ledger?scope=visible&status=S0'

// 两条路由共用顶部查单与同步操作，桌面端分别缓存两个实例。
// 实例所属页面固定，避免切换顶栏页签时让后台页面跟着全局路由改变。
const pagePath = tabKeyOf(route)
const isIssue = pagePath === '/issue'
const canOpen = isIssue ? canIssue : canDispose
const workRef = ref(null)
const stats = ref({})
const mode = ref(isIssue ? 'pending' : returnView(route.query, stats.value))
const eventId = computed(() => !isIssue && tabKeyOf(route) === pagePath ? returnEventId(route.query) : null)
const queueLabel = computed(() => !isIssue ? '选择退库记录' : mode.value === 'unbound' ? '选择出库单' : '选择申请')
const showQueue = ref(!isIssue && eventId.value === null)
const guideVisible = ref(false)
const shortcut = computed(() => !isIssue && mode.value === 'pending'
  ? { name: '待分摊退库单', count: stats.value.unallocDocs } : null)

function showDocuments() {
  showQueue.value = false
  workRef.value.showDocs()
}

function navigate(target) {
  guideVisible.value = false
  lookupVisible.value = false
  return router.push(target)
}

function clearReturnEvent() {
  if (active && eventId.value !== null) return router.replace({ path: pagePath, query: { view: 'pending' } })
}

function switchView(view) {
  if (!active || tabKeyOf(route) !== pagePath) return
  showQueue.value = false
  mode.value = view
  const query = isIssue && view === 'pending' ? {} : { view }
  if (route.query.view !== query.view) return router.replace({ path: pagePath, query })
}

const loading = ref(false)
const syncing = ref(false)
const syncStatus = ref({})
const syncTime = computed(() => {
  const { configured, last_run_at: last } = syncStatus.value
  if (!configured || !last) return ''
  const today = new Date().toLocaleDateString('sv-SE')
  return last.startsWith(today) ? last.slice(11, 16) : last.slice(5, 16)
})
const syncWarning = computed(() => !!syncStatus.value.last_result?.errors?.length)

async function refresh() {
  loading.value = true
  try {
    const tasks = [workRef.value?.load()]
    if (canErp.value || hasPerm('erp:manage')) {
      tasks.push(getErpDocSyncStatus().then(status => { syncStatus.value = status }))
    }
    // 同步状态加载失败时仍可办理本地待办。
    await Promise.allSettled(tasks)
  } finally {
    loading.value = false
  }
  await followLink()
}

// 事件参数保留到用户更改勾选，刷新时仍能定位。其余定位参数只消费一次。
let active = false
async function followLink() {
  if (!active || tabKeyOf(route) !== pagePath || !canOpen.value) return
  const { view, req, doc, q, tab } = route.query
  if (isIssue) {
    if (view === 'unsigned') return router.replace(unsignedRoute)
    if (view === 'all') return router.replace(approvedRoute)
    const unbound = view === 'unbound' && canErp.value
    mode.value = unbound ? 'unbound' : 'pending'
    if (unbound) {
      const line = route.query.line === undefined ? null : positiveRouteId(route.query.line)
      if (route.query.line !== undefined && !line) {
        ElMessage.warning('出库行编号无效，请返回待办刷新')
        return router.replace('/todos')
      }
      if (!q && !line) return
      showQueue.value = false
      workRef.value?.openUnboundDocs(String(q || ''), line)
      return router.replace({ path: pagePath, query: { view } })
    }
    if (view === 'unbound') return router.replace(pagePath)
    if (!Number(req)) return
    await router.replace(pagePath)
    if (!active || tabKeyOf(route) !== pagePath) return
    showQueue.value = false
    await workRef.value?.focusReq(Number(req))
    return
  }

  const target = returnView(route.query, stats.value)
  mode.value = target
  if (eventId.value !== null) {
    showQueue.value = false
    return
  }
  if (target === 'pending' && route.query.ledgerLine !== undefined) {
    const lineId = positiveRouteId(route.query.ledgerLine) ?? 0
    showQueue.value = workRef.value?.focusLedgerLine(lineId) !== 1
    return router.replace({ path: pagePath, query: { view: target } })
  }
  if (route.query.from === 'dashboard') {
    workRef.value?.resetQueue()
    showQueue.value = target === 'pending'
    return router.replace({ path: pagePath, query: { view: target } })
  }
  if (!doc && !tab) return
  await router.replace({ path: pagePath, query: { view: target } })
  await nextTick()
  if (!active || tabKeyOf(route) !== pagePath || !Number(doc)) return
  showQueue.value = false
  if (target === 'receive') await workRef.value?.openReceiveQueue(Number(doc))
  else await workRef.value?.focusDoc(Number(doc))
}

// 新开页签可能在首次挂载后才加入缓存，按激活状态去重，不跳过第一次切回。
async function enterPage() {
  if (active) return
  active = true
  await refresh()
}
onMounted(enterPage)
onActivated(enterPage)
watch(() => route.fullPath, () => {
  if (!loading.value) followLink()
})
onDeactivated(() => {
  active = false
  guideVisible.value = false
  lookupVisible.value = false
})

async function syncLatest() {
  if (busy.value) return
  syncing.value = true
  try {
    const result = await syncErpDocs()
    const errors = result.errors?.length || 0
    ElMessage[errors ? 'warning' : 'success'](
      `金蝶同步完成，取回 ${result.fetched} 张，新增 ${result.created}，更新 ${result.updated}` +
      (result.auto_bound ? `，自动绑定 ${result.auto_bound}` : '') + (errors ? `，异常 ${errors} 项` : '')
    )
    await Promise.all([refresh(), refreshCounts()])
  } catch (error) {
    if (!error.status) ElMessage.error('未能确认金蝶同步结果，请刷新后核对')
  } finally {
    syncing.value = false
  }
}

const lookupVisible = ref(false)
const lookupInput = ref(null)
const keyword = ref('')
const matches = ref(null)
const finding = ref(false)
const fetching = ref(false)
const busy = computed(() => loading.value || syncing.value || finding.value || fetching.value)

function openLookup(no) {
  keyword.value = typeof no === 'string' ? no : ''
  matches.value = null
  lookupVisible.value = true
}

async function findDocuments() {
  const q = keyword.value.trim()
  if (!q || finding.value || fetching.value) return
  finding.value = true
  matches.value = null
  try {
    const result = await listErpDocs({ doc_types: canErp.value ? 'LL,AB,TL' : 'TL', no_contains: q, page: 1, page_size: 20 })
    if (keyword.value.trim() === q) matches.value = result
  } catch (error) {
    if (!error.status) ElMessage.error('查询失败，请重试')
  } finally {
    finding.value = false
  }
}

async function fetchOne() {
  if (!keyword.value.trim() || busy.value) return
  fetching.value = true
  try {
    const doc = await fetchErpDoc(keyword.value)
    await Promise.all([refresh(), refreshCounts()])
    ElMessage.success(`已同步 ${doc.no}`)
    if (lookupVisible.value) await locate(doc)
  } catch (error) {
    if (!error.status) ElMessage.error('单据暂时无法定位，请刷新后查找')
  } finally {
    fetching.value = false
  }
}

// 查单可以跨业务跳转；目标页面已打开时仍交给同一套定位逻辑处理。
function locate(doc) {
  lookupVisible.value = false
  if (doc.doc_type === 'TL' && canDispose.value && doc.erp_approved) {
    const pending = Number(doc.unallocated_qty) > 0 && !doc.history_source_only
    if (pending || !doc.received) {
      return navigate({ path: '/returns', query: { view: pending ? 'pending' : 'receive', doc: doc.id } })
    }
  } else if (['LL', 'AB'].includes(doc.doc_type) && canIssue.value && canErp.value &&
             doc.erp_cancel_status !== 'B' && doc.lines.some(line => !line.bound_line && Number(line.qty) > 0)) {
    return navigate({ path: '/issue', query: { view: 'unbound', q: doc.no } })
  }
  if (doc.doc_type === 'TL' && !doc.erp_approved) ElMessage.warning('退库单尚未审核或已作废，不能核销或确认收货')
  if (canErp.value) return navigate({ path: '/erp', query: { q: doc.no, exact: '1' } })
  ElMessage.info('该单据暂无可办理的作业')
}
</script>

<style scoped>
@container warehouse (max-width: 265px) {
  .compact-toolbar { padding-inline: 8px; gap: 3px; flex-wrap: wrap; }
  .compact-toolbar .link { font-size: 12px; }
  .compact-toolbar .el-icon { display: none; }
}
.guide-content, .lookup-box { display: grid; gap: 12px; line-height: 1.7; }
.guide-content h3 { font-size: 15px; margin: 0; color: var(--ink); }
.guide-content p, .lookup-box p { color: var(--ink2); margin: 0; }
.guide-content > .el-button { justify-self: start; }
.lookup-list { max-height: 42vh; overflow: auto; }
.lookup-list button {
  cursor: pointer; display: flex; align-items: center; gap: 10px; width: 100%;
  background: white; border: 0; border-bottom: 1px solid var(--line); padding: 12px 6px;
  color: var(--ink2); font: inherit;
}
.lookup-list button:hover { background: var(--brand-soft); }
.lookup-list strong { color: var(--brand); margin-right: auto; overflow-wrap: anywhere; }
</style>
