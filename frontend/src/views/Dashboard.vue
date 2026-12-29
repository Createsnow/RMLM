<template>
  <!--
    首页工作台（方案 C · 深蓝强指向版）：
    1 深蓝品牌顶带（融合问候、岗位说明、主操作与 7 步燕尾契合业务流程）
    2 5 格一体式核心态势条（按岗聚焦、无冗余折行）
    3 首屏双栏主作业区（左：待我处理支持分类筛选；右：需处理物料 / 最近流向含今日汇总）
  -->
  <div class="wb">
    <el-alert v-if="store.user?.frozen" type="error" show-icon :closable="false" class="frozen"
      title="您的新领用已冻结：名下有超期未处理的物料。请先在「领用台账」处理超期物料，再由直属上级解冻。" />

    <!-- 1 深蓝品牌顶带 + 7 步燕尾契合业务流程 -->
    <section class="hero-c">
      <div class="hero-top">
        <div class="hero-hello">
          <h1>你好，{{ store.user?.name }}</h1>
          <span v-if="roleLabel" class="role-pill">{{ roleLabel }}</span>
          <el-popover placement="bottom-start" :width="380" trigger="click" popper-class="help-pop">
            <template #reference>
              <button type="button" class="help-dot" title="查看我的岗位与平台说明" aria-label="查看我的岗位与平台说明">
                <el-icon :size="14"><QuestionFilled /></el-icon>
              </button>
            </template>
            <div class="pop-sec">
              <div class="pop-title">当前岗位与汇报关系</div>
              <div class="pop-roles">
                <el-tag v-for="r in store.user?.role_names || []" :key="r" size="small" effect="plain">{{ r }}</el-tag>
                <span v-if="store.user?.manager_name" class="muted">直属上级：{{ store.user.manager_name }}</span>
              </div>
            </div>
            <div class="pop-sec">
              <div class="pop-title">平台定位</div>
              <div class="pop-desc">{{ t('dash.bannerDesc') }}</div>
            </div>
          </el-popover>
        </div>

        <div class="hero-actions">
          <button type="button" class="hero-btn ghost" @click="go('/scan')">
            <el-icon :size="14"><Camera /></el-icon><span>扫码登记</span>
          </button>
          <button v-if="hasPerm('req:create')" type="button" class="hero-btn solid" @click="go('/apply')">
            <el-icon :size="14"><Plus /></el-icon><span>新建申请</span>
          </button>
          <button type="button" class="hero-btn ghost icon-only" :disabled="loading"
            :title="t('app.refresh')" :aria-label="t('app.refresh')" @click="reload">
            <el-icon :size="14" :class="{ 'is-loading': loading }"><Refresh /></el-icon>
          </button>
        </div>
      </div>

      <div class="hero-flow-hd">
        <div class="hf-hd-left">
          <span class="hf-title">研发物料全生命周期业务流程</span>
          <span class="hf-legend">
            <i class="hf-lg" />蓝标为您负责的环节，沿箭头方向闭环流转，点击直达
          </span>
        </div>
        <span class="hf-dir-hint">起点：申请 ──→ 终点：关账</span>
      </div>

      <ol class="flow-chev-row" aria-label="业务流程七个环节">
        <li v-for="s in flow" :key="s.no" class="chev-wrap" :class="{ mine: s.mine }">
          <button type="button" class="chev-node" :title="`${s.dest} · ${s.hint}`" @click="enterStep(s.path)">
            <div class="chev-main">
              <div class="chev-top">
                <span class="chev-ident">
                  <span class="chev-no">{{ s.no }}</span>
                  <b class="chev-name">{{ s.name }}</b>
                </span>
                <span v-if="stepBadge(s)" class="chev-badge num" :class="stepBadge(s).tone">
                  {{ stepBadge(s).text }}
                </span>
              </div>
              <div class="chev-who">{{ s.who }}</div>
            </div>
            <div class="chev-go">
              <span>{{ s.dest }}</span>
              <el-icon :size="12" class="chev-go-ic" aria-hidden="true"><ArrowRight /></el-icon>
            </div>
          </button>
        </li>
      </ol>
    </section>

    <!-- 2 一体式 5 格核心态势条 -->
    <section v-if="d" class="stat-strip" aria-label="核心业务态势">
      <div
        v-for="k in kpiCards"
        :key="k.key"
        class="stat-seg"
        :class="[k.value ? k.tone : '', { clickable: !!k.path }]"
        :role="k.path ? 'button' : undefined"
        :tabindex="k.path ? 0 : undefined"
        @click="k.path && go(k.path)"
        @keyup.enter="k.path && go(k.path)"
      >
        <div class="st-label">
          <span>{{ k.label }}</span>
          <el-icon v-if="k.path" :size="13" class="st-arr"><ArrowRight /></el-icon>
        </div>
        <div class="st-val num">
          {{ k.value == null ? '—' : fmtInt(k.value) }}
          <small>{{ k.unit }}</small>
        </div>
        <div class="st-hint">
          <template v-if="k.value == null">
            <span>{{ loading ? '加载中…' : '暂不可用，请刷新' }}</span>
          </template>
          <template v-else-if="k.key === 'returns' && k.subLink">
            <button type="button" class="st-sub-link warn" @click.stop="go(k.subLink.path)">
              {{ k.subLink.label }} ›
            </button>
          </template>
          <template v-else-if="k.subLink">
            <button type="button" class="st-sub-link" @click.stop="go(k.subLink.path)">
              {{ k.subLink.label }} ›
            </button>
            <span class="st-sep">·</span>
            <span class="st-hint-txt" :title="k.hint">{{ k.hint }}</span>
          </template>
          <span v-else class="st-hint-txt" :title="k.hint">{{ k.hint }}</span>
        </div>
      </div>
    </section>

    <!-- 3 首屏双栏主作业区：待我处理 + 需处理物料 / 最近流向 -->
    <section v-if="d" class="ops-grid">
      <div class="panel todo-panel">
        <div class="panel-head">
          <span class="panel-title">
            待我处理
            <span v-if="todoCount" class="cnt-pill num">{{ todoCount }}</span>
          </span>
          <a class="more-link" :href="dashboardTodoPath(selectedTodoKind)"
            @click.prevent="go(dashboardTodoPath(selectedTodoKind))">
            全部待办 <el-icon :size="13"><ArrowRight /></el-icon>
          </a>
        </div>

        <div v-if="groups.length" class="chips" role="tablist" aria-label="待办分类筛选">
          <button type="button" class="chip" :class="{ on: !selectedTodoKind }" @click="selectedTodoKind = ''">
            全部 <b class="num">{{ openTodos.length }}</b>
          </button>
          <button
            v-for="g in groups"
            :key="g.kind"
            type="button"
            class="chip"
            :class="{ note: g.notice, on: selectedTodoKind === g.kind }"
            @click="toggleTodoKind(g.kind)"
          >
            {{ TODO_KINDS[g.kind] || g.kind }}<b class="num">{{ g.n }}</b>
          </button>
        </div>

        <div v-if="filteredTodos.length" class="todo-list">
          <div v-for="item in filteredTodos.slice(0, 7)" :key="item.id" class="todo-row" @click="openTodo(item)">
            <el-tag size="small" :type="item.is_notice ? 'info' : item.level > 1 || item.overdue ? 'danger' : 'primary'">
              {{ TODO_KINDS[item.kind] || item.kind }}
            </el-tag>
            <div class="todo-txt">
              <div class="todo-t1" :title="item.title">{{ item.title }}</div>
              <div class="muted">
                {{ item.created_at }}
                <span v-if="item.due_at" :class="{ late: item.overdue }"> · 期限 {{ item.due_at }}</span>
              </div>
            </div>
            <span class="todo-act">{{ item.is_notice ? '查看' : '处理' }} ›</span>
          </div>
        </div>
        <div v-else-if="todosLoaded" class="empty-done">
          <el-icon :size="26"><CircleCheck /></el-icon>
          <span>没有待处理的事项</span>
        </div>
      </div>

      <div class="panel feed-panel">
        <div class="panel-head">
          <div class="mini-tabs" role="tablist">
            <button type="button" class="mtab" :class="{ on: feedTab === 'need' }" @click="selectFeedTab('need')">
              需处理物料
              <span v-if="d.need_today.length" class="cnt-pill sm num">{{ d.need_today.length }}</span>
            </button>
            <button type="button" class="mtab" :class="{ on: feedTab === 'events' }" @click="selectFeedTab('events')">
              最近流向
            </button>
          </div>
          <a v-if="feedTab === 'need'" class="more-link" href="/ledger?status=S5&scope=visible&from=dashboard"
            @click.prevent="go('/ledger?status=S5&scope=visible&from=dashboard')">
            领用台账 <el-icon :size="13"><ArrowRight /></el-icon>
          </a>
          <a v-else class="more-link" href="/reports?tab=projects" @click.prevent="go('/reports?tab=projects')">
            项目报表 <el-icon :size="13"><ArrowRight /></el-icon>
          </a>
        </div>

        <template v-if="feedTab === 'need'">
          <div v-if="d.need_today.length" class="need-list">
            <div v-for="row in d.need_today.slice(0, 6)" :key="row.id" class="need-row" @click="go(`/line/${row.id}`)">
              <div class="need-main">
                <div class="need-name" :title="row.material">{{ row.material }}</div>
                <div class="muted need-meta">
                  <span class="mono">{{ row.project }}</span> · {{ row.holder }} · 结存 <b class="num">{{ row.balance }} {{ row.unit }}</b>
                </div>
              </div>
              <div class="need-right">
                <el-tag :type="STATUS_TYPE[row.status]" size="small">{{ statusName(row.status) }}</el-tag>
                <el-button size="small" @click.stop="go(`/line/${row.id}`)">处理</el-button>
              </div>
            </div>
          </div>
          <div v-else class="empty-done">
            <el-icon :size="26"><CircleCheck /></el-icon>
            <span>暂无超期或待退库核销的物料</span>
          </div>
        </template>

        <template v-else>
          <div v-if="(d.today_ops || []).length" class="today-bar">
            <span class="today-lbl">今日流向：</span>
            <span v-for="op in d.today_ops" :key="op.etype" class="today-chip num">
              {{ op.label }} <b>{{ fmtInt(op.count) }}</b>
            </span>
          </div>

          <div v-if="d.recent_events.length" class="ev-list">
            <div v-for="row in d.recent_events.slice(0, 6)" :key="row.id" class="ev-row" @click="go(`/line/${row.line_id}`)">
              <el-tag :type="EV_TYPE[row.etype] || 'primary'" size="small">{{ row.etype_name }}</el-tag>
              <div class="ev-main">
                <div class="ev-mat" :title="row.material">{{ row.material }}</div>
                <div class="muted ev-meta">
                  <span>{{ row.operator }}</span>
                  <el-tag v-if="row.is_proxy" size="small" type="warning" class="proxy-tag">代</el-tag>
                  <span> · {{ fmtTime(row.created_at) }}</span>
                </div>
              </div>
              <span class="ev-qty num">{{ +row.qty ? `${row.qty} ${row.unit}` : '—' }}</span>
            </div>
          </div>
          <div v-else class="empty-done">
            <span>暂无流向登记</span>
          </div>
        </template>
      </div>
    </section>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api } from '../api'
import { t } from '../i18n'
import { hasPerm, store } from '../store'
import { dashboardMetrics, dashboardTodoPath } from '../dashboardMetrics'
import { STATUS_TYPE, TODO_KINDS, dictName, todoLink } from '../utils'
import { badgeOf, canOpen, flowSteps, isOps, visibleModules } from '../nav'
import { findTab, refreshTab } from '../tabs'
import { useRefresh } from '../useRefresh'

const router = useRouter()
const d = ref(null)
const todos = ref([])
const todosLoaded = ref(false)
const loading = ref(false)
const selectedTodoKind = ref('')
const feedTab = ref('need')
let feedTabTouched = false

const EV_TYPE = {
  SCRAP: 'danger', RETURN: 'success', TRANSFER_OK: '', TRANSFER_REQ: '',
  HOLD: 'info', MOVE: 'info', SIGN: 'primary', CONCLUSION: 'success'
}
const statusName = k => k === 'VOID' ? '已作废' : (dictName('LINE_STATUS', k).replace(/^S\d /, '') || k)
const fmtInt = v => Number(v || 0).toLocaleString('zh-CN')
const fmtTime = v => (v ? String(v).slice(5, 16) : '—')
const fmtBadge = n => (n > 99 ? '99+' : String(n))

// ---------------- 导航、岗位与 7 步流程

const mods = computed(() => visibleModules())
const can = path => canOpen(path, mods.value)
const ops = computed(() => isOps())
const flow = computed(() => flowSteps(mods.value))

const roleLabel = computed(() => {
  const roles = store.user?.role_names || []
  if (!roles.length) return ''
  return roles.length > 1 ? `${roles[0]} 等 ${roles.length} 岗` : roles[0]
})

function go(path) {
  router.push(path.includes('?') ? path : (findTab(path)?.fullPath ?? path))
}

function enterStep(path) {
  // 申请表沿用已打开的页签，保留未提交的普通草稿。
  if (path === '/apply') return go(path)
  // 流程节点要回到指定视图。相同地址也可能已切换内部页签、筛选或扫码结果。
  // 台账和出入库页面自行处理入口参数，保留它们的缓存和配单上下文。
  const key = path.split('?')[0]
  if (['/approve', '/reqs', '/scan', '/reports', '/recon'].includes(key) && findTab(key)?.fullPath === path) {
    refreshTab(key)
  }
  return router.push(path)
}

// ---------------- 看板与作业页共用汇总口径，侧栏仍按个人待办计数

const disposal = ref(null)
const recon = ref(null)
const canReturn = computed(() => ops.value && can('/returns'))
// 待办明细有条数上限，首页总数沿用侧栏的个人待办统计。
const todoCount = computed(() => store.counts?.tasks != null ? badgeOf({ kinds: 'ALL' }) : todos.value.length)
const reconScope = computed(() => {
  if (!ops.value || !can('/recon') || !hasPerm('recon:view')) return ''
  return hasPerm('recon:view_all') ? 'all' : 'mine'
})

const kpiCards = computed(() => d.value ? dashboardMetrics({
  counts: d.value.counts,
  todoCount: todoCount.value,
  ops: ops.value,
  canReturn: canReturn.value,
  reconScope: reconScope.value,
  disposal: disposal.value,
  recon: recon.value
}) : [])

// 7 步节点角标严格对齐点击后目标页的真实待办/异常口径，避免跨范围数字误导。
function stepBadge(step) {
  if (step.no === 2 && step.mine) {
    const n = badgeOf({ kinds: ['APPROVE', 'LINE_APPROVE'] })
    return n > 0 ? { text: fmtBadge(n), tone: 'primary' } : null
  }
  if (step.no === 3 && step.mine) {
    const n = badgeOf({ kinds: ['ISSUE', 'ERP_UNBOUND'] })
    return n > 0 ? { text: fmtBadge(n), tone: 'primary' } : null
  }
  if (step.no === 4) {
    const n = badgeOf({ kinds: ['SIGN'] })
    return n > 0 ? { text: fmtBadge(n), tone: 'primary' } : null
  }
  if (step.no === 5) {
    const n = badgeOf({ kinds: ['OVERDUE', 'MUST_RETURN', 'QCONFIRM', 'LAB_CONCLUSION', 'PROJECT_CLOSED', 'LOCKED_LINE'] })
    return n > 0 ? { text: fmtBadge(n), tone: 'danger' } : null
  }
  if (step.no === 6 && canReturn.value) {
    const n = Number(disposal.value?.return_pending_events || 0)
    return n > 0 ? { text: fmtBadge(n), tone: 'primary' } : null
  }
  if (step.no === 7 && reconScope.value) {
    const n = Number(recon.value?.unclosed_issue_docs || 0)
    return n > 0 ? { text: fmtBadge(n), tone: 'danger' } : null
  }
  return null
}

// ---------------- 待办与右侧动态

const openTodos = computed(() => [...todos.value].sort((a, b) => Number(a.is_notice) - Number(b.is_notice)))
const groups = computed(() => {
  const m = new Map()
  for (const item of openTodos.value) {
    const g = m.get(item.kind) || { kind: item.kind, n: 0, notice: item.is_notice }
    g.n++
    m.set(item.kind, g)
  }
  return [...m.values()]
})
const filteredTodos = computed(() =>
  selectedTodoKind.value
    ? openTodos.value.filter(item => item.kind === selectedTodoKind.value)
    : openTodos.value
)

function toggleTodoKind(kind) {
  selectedTodoKind.value = selectedTodoKind.value === kind ? '' : kind
}

function selectFeedTab(tab) {
  feedTabTouched = true
  feedTab.value = tab
}

function openTodo(item) {
  if (item.is_notice) api.post(`/api/todos/${item.id}/read`).catch(() => {})
  const link = todoLink(item)
  if (link) go(link)
}

let refreshId = 0

async function loadSummary(target, url, id) {
  target.value = null
  if (!url) return
  const data = await api.get(url, { silent: true }).catch(() => null)
  if (id === refreshId) target.value = data
}

async function fetchAll() {
  const id = ++refreshId
  loading.value = true
  try {
    // 附加汇总并行只读加载，单项不可用时保留看板和其他卡片，不能误报为 0。
    const summaries = Promise.all([
      loadSummary(disposal, canReturn.value && '/api/disposal/summary', id),
      loadSummary(recon, reconScope.value && `/api/recon/summary?scope=${reconScope.value}&skip_sync=true`, id)
    ])
    const [dash, list, counts] = await Promise.all([
      api.get('/api/reports/dashboard'),
      api.get('/api/todos?state=OPEN'),
      api.get('/api/todos/count', { silent: true }).catch(() => null)
    ])
    if (id !== refreshId) return
    d.value = dash
    todos.value = list
    todosLoaded.value = true
    if (counts) store.counts = counts
    if (selectedTodoKind.value && !list.some(item => item.kind === selectedTodoKind.value)) {
      selectedTodoKind.value = ''
    }
    if (!feedTabTouched) {
      feedTab.value = dash.need_today?.length ? 'need' : (dash.recent_events?.length ? 'events' : 'need')
    }
    await summaries
  } finally {
    if (id === refreshId) loading.value = false
  }
}

function reload() {
  fetchAll()
}

useRefresh(fetchAll)
</script>

<style scoped>
.wb { max-width: 1520px; display: flex; flex-direction: column; gap: 14px; }
.frozen { margin: 0; }
.late { color: #d93025; font-weight: 500; }

/* 1 深蓝品牌顶带 + 7 步燕尾契合业务流程 */
.hero-c {
  position: relative;
  overflow: hidden;
  border-radius: 11px;
  padding: 14px 18px 16px;
  color: #fff;
  background: linear-gradient(102deg, #0c203d 0%, #143a72 56%, #1b5099 100%);
  box-shadow: 0 4px 16px rgba(12, 32, 61, .16);
}
.hero-c::before {
  content: '';
  position: absolute;
  right: -60px;
  top: -80px;
  width: 320px;
  height: 320px;
  border-radius: 50%;
  background: radial-gradient(circle, rgba(96, 165, 250, .18) 0%, transparent 70%);
  pointer-events: none;
}

.hero-top {
  position: relative;
  z-index: 1;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px 14px;
  padding-bottom: 12px;
  border-bottom: 1px solid rgba(255, 255, 255, .12);
}
.hero-hello {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}
.hero-hello h1 {
  margin: 0;
  font-size: 18px;
  font-weight: 700;
  color: #fff;
  letter-spacing: .3px;
}
.role-pill {
  display: inline-flex;
  align-items: center;
  height: 22px;
  padding: 0 10px;
  border-radius: 999px;
  font-size: 12px;
  font-weight: 500;
  color: #dbeafe;
  background: rgba(255, 255, 255, .14);
  border: 1px solid rgba(255, 255, 255, .16);
}
.help-dot {
  width: 22px;
  height: 22px;
  padding: 0;
  border: 0;
  border-radius: 50%;
  background: none;
  color: rgba(214, 231, 252, .75);
  cursor: pointer;
  display: grid;
  place-items: center;
  transition: color .14s, background .14s;
}
.help-dot:hover {
  color: #fff;
  background: rgba(255, 255, 255, .16);
}

.hero-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}
.hero-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
  height: 30px;
  padding: 0 12px;
  border-radius: 7px;
  font: inherit;
  font-size: 12.5px;
  font-weight: 500;
  cursor: pointer;
  white-space: nowrap;
  transition: background .14s, border-color .14s, color .14s;
}
.hero-btn:disabled {
  opacity: .55;
  cursor: not-allowed;
}
.hero-btn.ghost {
  background: rgba(255, 255, 255, .11);
  border: 1px solid rgba(255, 255, 255, .22);
  color: #eef5ff;
}
.hero-btn.ghost:hover:not(:disabled) {
  background: rgba(255, 255, 255, .22);
  border-color: rgba(255, 255, 255, .45);
  color: #fff;
}
.hero-btn.solid {
  background: #ffffff;
  border: 1px solid #ffffff;
  color: #124899;
  font-weight: 600;
  box-shadow: 0 2px 6px rgba(6, 22, 50, .2);
}
.hero-btn.solid:hover {
  background: #eaf2ff;
  border-color: #eaf2ff;
}
.hero-btn.icon-only {
  width: 30px;
  padding: 0;
}

.hero-flow-hd {
  position: relative;
  z-index: 1;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 6px 12px;
  margin: 10px 0 9px;
  font-size: 12px;
  color: rgba(214, 231, 252, .86);
}
.hf-hd-left {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}
.hf-title {
  font-size: 13px;
  font-weight: 700;
  color: #fff;
}
.hf-legend {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}
.hf-lg {
  display: inline-block;
  width: 9px;
  height: 9px;
  border-radius: 50%;
  background: #2f84ff;
  box-shadow: 0 0 0 2px rgba(147, 197, 253, .38);
}
.hf-dir-hint {
  color: #a9c8f2;
  white-space: nowrap;
}

/* 燕尾契合步进（7 步首尾嵌合指向箭头） */
.flow-chev-row {
  position: relative;
  z-index: 1;
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  align-items: stretch;
}
.chev-wrap {
  flex: 1 1 0;
  min-width: 0;
  position: relative;
  margin-left: -6px;
  filter: drop-shadow(0 1px 0 rgba(147, 197, 253, .28));
}
.chev-wrap:first-child { margin-left: 0; }
.chev-wrap.mine {
  filter: drop-shadow(0 0 1px rgba(147, 197, 253, .85));
}
.chev-wrap:has(.chev-node:focus-visible) {
  filter: drop-shadow(0 0 3px #c1e4ff);
}
.chev-node {
  width: 100%;
  height: 100%;
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  padding: 9px 17px 8px 20px;
  border: 0;
  font: inherit;
  line-height: 1.4;
  color: #fff;
  text-align: left;
  cursor: pointer;
  background: rgba(255, 255, 255, .09);
  clip-path: polygon(0 0, calc(100% - 12px) 0, 100% 50%, calc(100% - 12px) 100%, 0 100%, 12px 50%);
  transition: background .15s;
}
.chev-wrap:first-child .chev-node {
  padding-left: 13px;
  border-radius: 8px 0 0 8px;
  clip-path: polygon(0 0, calc(100% - 12px) 0, 100% 50%, calc(100% - 12px) 100%, 0 100%);
}
.chev-wrap:last-child .chev-node {
  padding-right: 12px;
  border-radius: 0 8px 8px 0;
  clip-path: polygon(0 0, 100% 0, 100% 100%, 0 100%, 12px 50%);
}
.chev-wrap.mine .chev-node {
  background: linear-gradient(135deg, rgba(47, 132, 255, .44) 0%, rgba(28, 92, 196, .52) 100%);
}
.chev-node:hover,
.chev-node:focus-visible {
  background: rgba(59, 147, 255, .58);
  outline: none;
}
.chev-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 4px;
  min-width: 0;
}
.chev-ident {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  min-width: 0;
}
.chev-no {
  flex: none;
  width: 19px;
  height: 19px;
  border-radius: 50%;
  display: grid;
  place-items: center;
  font-size: 11px;
  font-weight: 700;
  background: rgba(255, 255, 255, .16);
  color: rgba(232, 241, 252, .85);
}
.chev-wrap.mine .chev-no {
  background: #2f84ff;
  color: #fff;
  box-shadow: 0 0 0 2px rgba(147, 197, 253, .32);
}
.chev-name,
.chev-who,
.chev-go span {
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.chev-name {
  min-width: 0;
  font-size: 12.5px;
  font-weight: 600;
  color: rgba(235, 243, 255, .92);
}
.chev-wrap.mine .chev-name { color: #fff; }
.chev-badge {
  flex: none;
  min-width: 17px;
  height: 17px;
  line-height: 17px;
  padding: 0 5px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 700;
  text-align: center;
  color: #fff;
  background: #1d4ed8;
}
.chev-badge.danger { background: #ef4444; }
.chev-who {
  margin-top: 4px;
  font-size: 11px;
  color: rgba(207, 226, 251, .82);
}
.chev-go {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 3px;
  margin-top: 8px;
  font-size: 12px;
  font-weight: 500;
  color: #d4e9ff;
}
.chev-go-ic { transition: transform .15s ease; }
.chev-node:hover .chev-go-ic { transform: translateX(2px); }

/* 2 一体式 5 格核心态势条 */
.stat-strip {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  background: #fff;
  border: 1px solid var(--line);
  border-radius: 10px;
  overflow: hidden;
}
.stat-seg {
  display: flex;
  flex-direction: column;
  gap: 3px;
  padding: 13px 16px;
  border-right: 1px solid var(--line-soft);
  min-width: 0;
  transition: background .14s;
}
.stat-seg:last-child { border-right: 0; }
.stat-seg.clickable { cursor: pointer; }
.stat-seg.clickable:hover { background: #f5f9ff; }
.stat-seg.clickable:focus-visible { outline: 2px solid var(--brand); outline-offset: -2px; }

.st-label {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  font-size: 12.5px;
  font-weight: 500;
  color: #52647a;
}
.st-arr { color: #94a3b8; flex: none; }
.st-val {
  font-size: 24px;
  font-weight: 700;
  line-height: 1.25;
  color: #162438;
  margin-top: 1px;
}
.st-val small {
  font-size: 12px;
  font-weight: 400;
  color: var(--ink2);
  margin-left: 2px;
}
.stat-seg.primary .st-val { color: var(--brand); }
.stat-seg.warn .st-val { color: #c26d00; }
.stat-seg.danger .st-val { color: #d93025; }

.st-hint {
  display: flex;
  align-items: center;
  gap: 5px;
  min-width: 0;
  font-size: 12px;
  color: var(--ink2);
  margin-top: 1px;
}
.st-hint-txt {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.st-sep { color: #cbd5e1; flex: none; }
.st-sub-link {
  flex: none;
  padding: 0;
  border: 0;
  background: none;
  font: inherit;
  font-size: 12px;
  font-weight: 500;
  color: var(--brand);
  cursor: pointer;
  white-space: nowrap;
}
.st-sub-link.warn { color: #b45d00; }
.st-sub-link:hover { text-decoration: underline; }

/* 3 首屏双栏主作业区 */
.ops-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.35fr) minmax(0, 1fr);
  gap: 14px;
  align-items: stretch;
}
.panel {
  background: #fff;
  border: 1px solid var(--line);
  border-radius: 10px;
  padding: 15px 18px;
  display: flex;
  flex-direction: column;
  min-width: 0;
}
.panel-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding-bottom: 11px;
  border-bottom: 1px solid var(--line-soft);
}
.panel-title {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  font-size: 14.5px;
  font-weight: 700;
  color: #142338;
}
.cnt-pill {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 18px;
  height: 18px;
  padding: 0 6px;
  border-radius: 9px;
  background: #ef4444;
  color: #fff;
  font-size: 11px;
  font-weight: 600;
}
.cnt-pill.sm {
  height: 16px;
  min-width: 16px;
  padding: 0 5px;
  font-size: 10.5px;
  margin-left: 4px;
}
.more-link {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  font-size: 12.5px;
  color: var(--brand);
  white-space: nowrap;
}
.more-link:hover { text-decoration: underline; }

/* 待我处理分类芯片与列表 */
.chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  padding: 10px 0 8px;
}
.chip {
  border: 1px solid #cfe0f5;
  background: #f3f8fe;
  color: var(--ink);
  border-radius: 999px;
  padding: 2px 10px;
  font: inherit;
  font-size: 12px;
  cursor: pointer;
  transition: border-color .12s, background .12s, color .12s;
}
.chip b { margin-left: 4px; color: var(--brand); }
.chip.note { border-color: var(--line); background: #f7f9fc; }
.chip.note b { color: var(--ink2); }
.chip:hover { border-color: var(--brand); }
.chip.on {
  border-color: var(--brand);
  background: var(--brand);
  color: #fff;
  font-weight: 600;
}
.chip.on b { color: #fff; }

.todo-list { display: flex; flex-direction: column; }
.todo-row {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 9px 8px;
  margin: 0 -8px;
  border-top: 1px solid #f0f4f9;
  cursor: pointer;
  border-radius: 7px;
  transition: background .12s;
}
.todo-row:first-child { border-top: 0; }
.todo-row:hover { background: #f5f9ff; }
.todo-txt { flex: 1; min-width: 0; }
.todo-t1 {
  font-size: 13px;
  font-weight: 500;
  color: #162438;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.todo-act {
  flex: none;
  font-size: 12px;
  font-weight: 500;
  color: var(--brand);
  white-space: nowrap;
}

.empty-done {
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 6px;
  padding: 30px 0;
  color: #47a879;
  font-size: 13px;
}
.empty-done span { color: var(--ink2); }

/* 右栏：需处理物料 / 最近流向 */
.mini-tabs { display: inline-flex; align-items: center; gap: 4px; }
.mtab {
  display: inline-flex;
  align-items: center;
  height: 28px;
  padding: 0 10px;
  border: 0;
  border-radius: 6px;
  background: none;
  color: #64748b;
  font: inherit;
  font-size: 13.5px;
  font-weight: 600;
  cursor: pointer;
  transition: background .14s, color .14s;
}
.mtab:hover { color: var(--ink); background: #f2f5fa; }
.mtab.on { background: #ebf2fc; color: var(--brand); }

.need-list,
.ev-list {
  display: flex;
  flex-direction: column;
  margin-top: 4px;
}
.need-row,
.ev-row {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 9px 8px;
  margin: 0 -8px;
  border-top: 1px solid #f0f4f9;
  border-radius: 7px;
  cursor: pointer;
  transition: background .12s;
}
.need-row:first-child,
.ev-row:first-child { border-top: 0; }
.need-row:hover,
.ev-row:hover { background: #f5f9ff; }
.need-main,
.ev-main { flex: 1; min-width: 0; }
.need-name,
.ev-mat {
  font-size: 13px;
  font-weight: 600;
  color: #162438;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.ev-mat { font-weight: 500; }
.need-meta,
.ev-meta {
  margin-top: 2px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.need-right {
  flex: none;
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.today-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  padding: 9px 0 8px;
  border-bottom: 1px solid var(--line-soft);
  font-size: 12px;
  color: var(--ink2);
}
.today-lbl { color: var(--ink2); }
.today-chip {
  padding: 2px 8px;
  border-radius: 5px;
  background: #f3f6fa;
  color: #162438;
}
.today-chip b { color: var(--brand); margin-left: 2px; }
.proxy-tag { margin-left: 4px; }
.ev-qty {
  flex: none;
  font-size: 12.5px;
  font-weight: 600;
  color: #162438;
  white-space: nowrap;
}

/* 问候旁帮助浮层 */
.pop-sec + .pop-sec { margin-top: 12px; padding-top: 12px; border-top: 1px solid var(--line); }
.pop-title { font-size: 13px; font-weight: 700; color: #142338; margin-bottom: 8px; }
.pop-roles { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; }
.pop-desc { font-size: 12.5px; line-height: 1.65; color: var(--ink2); }

@media (max-width: 1420px) {
  .chev-node { padding: 9px 14px 8px 17px; }
  .chev-wrap:first-child .chev-node { padding-left: 11px; }
  .chev-name { font-size: 12px; }
}
@media (max-width: 1220px) {
  .flow-chev-row {
    display: grid;
    grid-template-columns: repeat(4, minmax(0, 1fr));
    gap: 8px;
  }
  .chev-wrap { margin-left: 0; }
  .chev-wrap .chev-node,
  .chev-wrap:first-child .chev-node,
  .chev-wrap:last-child .chev-node {
    clip-path: none;
    border-radius: 8px;
    padding: 9px 11px;
    border: 1px solid rgba(255, 255, 255, .14);
  }
  .chev-wrap.mine .chev-node {
    border-color: rgba(147, 197, 253, .55);
  }
  .stat-strip { grid-template-columns: repeat(3, minmax(0, 1fr)); }
  .stat-seg { border-bottom: 1px solid var(--line-soft); }
}
@media (max-width: 1040px) {
  .ops-grid { grid-template-columns: 1fr; }
}
@media (max-width: 720px) {
  .flow-chev-row { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .stat-strip { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .hf-dir-hint { display: none; }
}
</style>
