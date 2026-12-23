<template>
  <!--
    首页工作台（参考溯码中台布局）：
    1 顶行问候 + 流程提示 + 快捷操作/刷新
    2 深蓝品牌定位横幅
    3 紧凑多列白底 KPI 指标卡
    4 核心排行卡片（时间范围切换 + 浅蓝汇总条 + 左侧项目进度条排行 + 右侧物料 Top 10 联动）
    5 底部双栏：今日作业量 + 胶囊式快捷入口
    6 作业明细双栏：待我处理 + 最近流向 / 需处理物料
  -->
  <div class="wb">
    <!-- 1 问候与操作栏 -->
    <section class="dash-top">
      <div class="dash-hello">
        <h1>你好，{{ store.user?.name }}</h1>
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
      <div class="dash-actions">
        <el-button size="small" class="act-btn" @click="go('/scan')">
          <el-icon><Camera /></el-icon><span>扫码登记</span>
        </el-button>
        <el-button size="small" type="primary" class="act-btn" @click="go('/apply')">
          <el-icon><Plus /></el-icon><span>新建申请</span>
        </el-button>
        <el-button size="small" class="act-btn refresh-btn" :loading="loading" @click="reload">
          <el-icon v-if="!loading"><Refresh /></el-icon><span>{{ t('app.refresh') }}</span>
        </el-button>
      </div>
    </section>

    <el-alert v-if="store.user?.frozen" type="error" show-icon :closable="false" class="frozen"
      title="您的新领用已冻结：名下有超期未处理的物料。请先在「领用台账」处理超期物料，再由直属上级解冻。" />

    <!-- 2 深蓝品牌定位横幅 + 七步可跳转业务流程 -->
    <section class="hero-banner">
      <div class="hero-head">
        <span class="hero-ic" aria-hidden="true">
          <svg viewBox="0 0 24 24" width="18" height="18" fill="none">
            <path d="M12 2.8L20 7.2v9.6L12 21.2 4 16.8V7.2L12 2.8z" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" />
            <path d="M12 12l8-4.8M12 12v9.2M12 12L4 7.2" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round" />
          </svg>
        </span>
        <span class="hero-title">{{ t('dash.bannerTitle') }}</span>
        <span class="hero-sub">
          <i class="hf-lg" />蓝色编号表示您负责的环节，点击卡片进入对应功能
        </span>
        <span class="grow" />
        <a v-if="ops && d?.gate" class="gate-pill" :class="{ ok: d.gate.passed, warn: !d.gate.passed }"
          href="/reports" @click.prevent="go('/reports?tab=metrics')">
          <i class="gdot" />
          <span>一期验收门槛：{{ d.gate.passed ? '已达标' : '未达标' }}</span>
          <el-icon :size="12"><ArrowRight /></el-icon>
        </a>
      </div>
      <ol class="hero-flow" aria-label="业务流程七个环节">
        <li v-for="s in flow" :key="s.no" class="hf-item">
          <button type="button" class="hf-node" :class="{ mine: s.mine }"
            :title="`${s.dest} · ${s.hint}`" @click="enterStep(s.path)">
            <span class="hf-top">
              <span class="hf-no">{{ s.no }}</span>
              <b class="hf-name">{{ s.name }}</b>
            </span>
            <span class="hf-who">{{ s.who }}</span>
            <span class="hf-go">
              <span>{{ s.dest }}</span>
              <el-icon :size="14" aria-hidden="true"><Right /></el-icon>
            </span>
          </button>
        </li>
      </ol>
    </section>

    <!-- 3 紧凑多列 KPI 指标卡 -->
    <section v-if="d" class="kpi-grid" :class="`cols-${kpiCards.length}`">
      <a v-for="k in kpiCards" :key="k.key" class="kpi-card" :class="[k.value ? k.tone : '', { link: !!k.path }]"
        :href="k.path || undefined" @click.prevent="k.path && go(k.path)">
        <div class="kl">{{ k.label }} <el-icon v-if="k.path"><ArrowRight /></el-icon></div>
        <div class="kv">{{ k.value == null ? '—' : fmtInt(k.value) }} <small>{{ k.unit }}</small></div>
        <div class="kh">{{ k.value != null ? k.hint : loading ? '加载中…' : '暂不可用，请刷新' }}</div>
      </a>
    </section>

    <!-- 4 核心排行卡片（时间范围切换 + 浅蓝汇总条 + 左侧项目排行 + 右侧物料 Top 10） -->
    <section v-if="d" class="panel rank-card" v-loading="rankLoading">
      <div class="panel-head">
        <div class="panel-title">
          <el-icon :size="17" class="trophy"><Trophy /></el-icon>
          <span>{{ t('dash.rankingTitle') }}</span>
          <el-tooltip content="按所选周期统计当前权限范围内的研发项目与物料流转动态；点击左侧项目可联动查看该项目物料 Top 10">
            <el-icon :size="14" class="tip-ic"><QuestionFilled /></el-icon>
          </el-tooltip>
        </div>
        <div class="seg" role="tablist" aria-label="统计周期">
          <button v-for="p in PERIODS" :key="p.key" type="button" class="seg-btn"
            :class="{ on: period === p.key }" :aria-selected="period === p.key" @click="switchPeriod(p.key)">
            {{ t(p.labelKey) }}
          </button>
        </div>
      </div>

      <!-- 浅蓝汇总条 -->
      <div class="rank-strip">
        <div class="strip-stats">
          <div class="st primary">
            <div class="sv">{{ fmtInt(ranking.summary.lines) }}</div>
            <div class="sl">涉及领用行</div>
          </div>
          <div class="st">
            <div class="sv">{{ fmtInt(ranking.summary.events) }}</div>
            <div class="sl">流向登记次</div>
          </div>
          <div class="st">
            <div class="sv">{{ fmtInt(ranking.summary.projects) }}</div>
            <div class="sl">研发项目数</div>
          </div>
          <div class="st">
            <div class="sv">¥{{ fmtMoney(ranking.summary.balance_amount) }}</div>
            <div class="sl">当前在制金额</div>
          </div>
        </div>
        <div class="strip-since">
          <el-icon :size="13"><Calendar /></el-icon>
          <span v-if="ranking.since">自 {{ ranking.since }} (UTC+08:00) 起</span>
          <span v-else>全部周期 · 截至 {{ d.today }}</span>
        </div>
      </div>

      <!-- 左右联动排行 -->
      <div class="rank-split">
        <!-- 左：项目排行 -->
        <div class="rank-left">
          <div class="sub-head">
            <span class="sub-title">研发项目排行</span>
            <span class="sub-hint">点项目查看其物料排行</span>
          </div>
          <div v-if="ranking.projects.length" class="proj-list">
            <div v-for="(p, idx) in ranking.projects.slice(0, 8)" :key="p.project_id"
              class="proj-row" :class="{ active: selectedProjectId === p.project_id }"
              role="button" tabindex="0" @click="toggleProject(p.project_id)" @keyup.enter="toggleProject(p.project_id)">
              <span class="medal" :class="medalClass(idx)">{{ idx + 1 }}</span>
              <div class="proj-main">
                <div class="proj-top">
                  <span class="proj-name" :title="`${p.project} ${p.name}`">
                    <b>{{ p.project }}</b>
                    <span v-if="p.name" class="proj-sub">{{ p.name }}</span>
                  </span>
                  <span class="proj-val">{{ fmtInt(p.lines) }}</span>
                </div>
                <div class="prog-track">
                  <div class="prog-fill" :style="{ width: `${Math.max(2, (p.lines / maxProjLines) * 100).toFixed(1)}%` }" />
                </div>
                <div class="proj-meta">
                  在制 {{ p.active }} 行 · 物料 {{ p.materials }} 种 · 流向 {{ p.events }} 次 · 占 {{ p.share }}%
                  <template v-if="p.latest_at"> · 最近 {{ fmtTime(p.latest_at) }}</template>
                </div>
              </div>
            </div>
          </div>
          <el-empty v-else description="当前周期暂无项目动态" :image-size="48" />
        </div>

        <!-- 右：物料排行 Top 10 -->
        <div class="rank-right">
          <div class="sub-head">
            <span class="sub-title">
              物料排行 Top 10
              <span class="sub-scope">· {{ selectedProject ? selectedProject.project : '全部项目' }}</span>
            </span>
            <a v-if="selectedProject" class="reset-link" href="#" @click.prevent="selectedProjectId = null">查看全部</a>
            <a v-else class="reset-link" href="/reports" @click.prevent="go('/reports?tab=projects')">项目报表</a>
          </div>
          <div v-if="topItems.length" class="rank-table-wrap">
            <table class="rank-table">
              <thead>
                <tr>
                  <th class="col-rk">名次</th>
                  <th>物料</th>
                  <th v-if="!selectedProject">研发项目</th>
                  <th class="col-num">领用/在制</th>
                  <th class="col-tm">最近动态</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="(it, idx) in topItems" :key="`${it.project_id}-${it.material_id}`"
                  @click="go(`/line/${it.sample_line_id}`)">
                  <td class="col-rk"><span class="medal sm" :class="medalClass(idx)">{{ idx + 1 }}</span></td>
                  <td class="col-mat">
                    <div class="mat-name" :title="`${it.material_code} ${it.material}`">{{ it.material }}</div>
                    <div class="mat-code mono">{{ it.material_code }}</div>
                  </td>
                  <td v-if="!selectedProject" class="col-proj" :title="it.project_name">{{ it.project }}</td>
                  <td class="col-num">
                    <b>{{ fmtInt(it.lines) }}</b>
                    <span class="sub-cnt"> / {{ it.active }}</span>
                  </td>
                  <td class="col-tm">{{ fmtTime(it.latest_at) }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <el-empty v-else description="暂无物料排行数据" :image-size="48" />
        </div>
      </div>
    </section>

    <!-- 5 底部双栏：今日作业量 + 快捷入口（复刻参考图底部双栏） -->
    <section v-if="d" class="bottom-grid">
      <div class="panel">
        <div class="panel-head compact">
          <span class="panel-title-sm">{{ t('dash.todayOps') }}</span>
          <span class="strip-since">
            <el-icon :size="13"><Calendar /></el-icon>
            <span>自 {{ d.today }} 00:00 (UTC+08:00) 起</span>
          </span>
        </div>
        <table class="ops-table">
          <thead>
            <tr>
              <th>项目</th>
              <th class="num-col">数量</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="op in d.today_ops || []" :key="op.etype">
              <td>{{ op.label }}</td>
              <td class="num-col"><b>{{ fmtInt(op.count) }}</b></td>
            </tr>
            <tr v-if="!(d.today_ops || []).length" class="empty-row">
              <td>今日流向作业</td>
              <td class="num-col">0</td>
            </tr>
          </tbody>
        </table>
      </div>

      <div class="panel">
        <div class="panel-head compact">
          <span class="panel-title-sm">{{ t('dash.quickEntries') }}</span>
        </div>
        <div class="quick-pills">
          <a v-for="q in quickList" :key="q.path" class="quick-pill" :href="q.path" @click.prevent="go(q.path)">
            <el-icon :size="14" class="qp-ic"><component :is="q.icon" /></el-icon>
            <span>{{ q.name }}</span>
            <span v-if="q.badge" class="qp-badge">{{ q.badge > 99 ? '99+' : q.badge }}</span>
          </a>
        </div>
      </div>
    </section>

    <!-- 6 作业明细双栏：待我处理 + 最近流向 / 需处理物料 -->
    <section v-if="d" class="ops-grid">
      <div class="panel todo-panel">
        <div class="panel-head compact">
          <span class="panel-title-sm">
            待我处理
            <span v-if="todoCount" class="cnt-pill">{{ todoCount }}</span>
          </span>
          <a class="more-link" :href="dashboardTodoPath()" @click.prevent="go(dashboardTodoPath())">
            全部待办 <el-icon :size="13"><ArrowRight /></el-icon>
          </a>
        </div>
        <div v-if="groups.length" class="chips">
          <button v-for="g in groups" :key="g.kind" type="button" class="chip" :class="{ note: g.notice }"
            @click="go(dashboardTodoPath(g.kind))">
            {{ TODO_KINDS[g.kind] || g.kind }}<b>{{ g.n }}</b>
          </button>
        </div>
        <div v-if="openTodos.length" class="todo-list">
          <div v-for="item in openTodos.slice(0, 6)" :key="item.id" class="todo-row" @click="openTodo(item)">
            <el-tag size="small" :type="item.is_notice ? 'info' : item.level > 1 ? 'danger' : 'primary'">
              {{ TODO_KINDS[item.kind] || item.kind }}
            </el-tag>
            <div class="todo-txt">
              <div class="todo-t1">{{ item.title }}</div>
              <div class="muted">
                {{ item.created_at }}
                <span v-if="item.due_at" :class="{ late: item.overdue }"> · 期限 {{ item.due_at }}</span>
              </div>
            </div>
            <el-icon class="todo-go"><ArrowRight /></el-icon>
          </div>
        </div>
        <div v-else-if="todosLoaded" class="empty-done">
          <el-icon :size="26"><CircleCheck /></el-icon>
          <span>没有待处理的事项</span>
        </div>
      </div>

      <div class="panel">
        <div class="panel-head compact">
          <div class="mini-tabs" role="tablist">
            <button type="button" class="mtab" :class="{ on: feedTab === 'events' }" @click="feedTab = 'events'">
              最近流向事件
            </button>
            <button type="button" class="mtab" :class="{ on: feedTab === 'need' }" @click="feedTab = 'need'">
              需处理物料
              <span v-if="d.need_today.length" class="cnt-pill sm">{{ d.need_today.length }}</span>
            </button>
          </div>
          <a v-if="feedTab === 'need'" class="more-link" href="/ledger?status=S5" @click.prevent="go('/ledger?status=S5')">
            领用台账 <el-icon :size="13"><ArrowRight /></el-icon>
          </a>
          <span v-else class="muted">点击行查看物料详情</span>
        </div>

        <el-table v-if="feedTab === 'events'" :data="d.recent_events.slice(0, 6)" size="small" class="clickable clean-tbl"
          empty-text="暂无流向登记" @row-click="r => go(`/line/${r.line_id}`)">
          <el-table-column label="时间" width="136">
            <template #default="{ row }"><span class="num muted">{{ fmtTime(row.created_at) }}</span></template>
          </el-table-column>
          <el-table-column label="事件" width="84">
            <template #default="{ row }">
              <el-tag :type="EV_TYPE[row.etype] || 'primary'" size="small">{{ row.etype_name }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="material" label="物料" min-width="110" show-overflow-tooltip />
          <el-table-column label="数量" width="84" align="right">
            <template #default="{ row }"><span class="num">{{ +row.qty ? `${row.qty} ${row.unit}` : '—' }}</span></template>
          </el-table-column>
          <el-table-column label="经手人" width="96" show-overflow-tooltip>
            <template #default="{ row }">
              {{ row.operator }}
              <el-tag v-if="row.is_proxy" size="small" type="warning" style="margin-left: 3px">代</el-tag>
            </template>
          </el-table-column>
        </el-table>

        <el-table v-else :data="d.need_today.slice(0, 6)" size="small" class="clean-tbl" :show-header="false"
          empty-text="没有超期或待报废处置的物料">
          <el-table-column>
            <template #default="{ row }">
              <b>{{ row.material }}</b>
              <div class="muted">{{ row.project }} · {{ row.holder }} · <span class="mono">{{ row.code }}</span></div>
            </template>
          </el-table-column>
          <el-table-column width="96">
            <template #default="{ row }">
              <el-tag :type="STATUS_TYPE[row.status]" size="small">{{ statusName(row.status) }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column width="68" align="right">
            <template #default="{ row }">
              <el-button size="small" @click="go(`/line/${row.id}`)">处理</el-button>
            </template>
          </el-table-column>
        </el-table>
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
import { STATUS_TYPE, TODO_KINDS, dictName, fmtMoney, todoLink } from '../utils'
import { badgeOf, canOpen, flowSteps, isOps, quickEntries, visibleModules } from '../nav'
import { findTab, refreshTab } from '../tabs'
import { useRefresh } from '../useRefresh'

const router = useRouter()
const d = ref(null)
const todos = ref([])
const todosLoaded = ref(false)
const loading = ref(false)
const rankLoading = ref(false)
const period = ref('year')
const selectedProjectId = ref(null)
const feedTab = ref('events')

const PERIODS = [
  { key: 'today', labelKey: 'dash.periodToday' },
  { key: 'week', labelKey: 'dash.periodWeek' },
  { key: 'month', labelKey: 'dash.periodMonth' },
  { key: 'year', labelKey: 'dash.periodYear' },
  { key: 'all', labelKey: 'dash.periodAll' }
]

const EV_TYPE = {
  SCRAP: 'danger', RETURN: 'success', TRANSFER_OK: '', TRANSFER_REQ: '',
  HOLD: 'info', MOVE: 'info', SIGN: 'primary', CONCLUSION: 'success'
}
const statusName = k => k === 'VOID' ? '已作废' : (dictName('LINE_STATUS', k).replace(/^S\d /, '') || k)
const fmtInt = v => Number(v || 0).toLocaleString('zh-CN')
const fmtTime = v => (v ? String(v).slice(0, 16) : '—')
const medalClass = idx => (idx === 0 ? 'm1' : idx === 1 ? 'm2' : idx === 2 ? 'm3' : 'm4')

// ---------------- 导航与权限

const mods = computed(() => visibleModules())
const can = path => canOpen(path, mods.value)
const ops = computed(() => isOps())
const flow = computed(() => flowSteps(mods.value))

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
  counts: d.value.counts, todoCount: todoCount.value, ops: ops.value,
  canReturn: canReturn.value, reconScope: reconScope.value,
  disposal: disposal.value, recon: recon.value
}) : [])

// ---------------- 排行卡片数据与联动

const EMPTY_RANKING = {
  period: 'year',
  since: null,
  summary: { lines: 0, active: 0, events: 0, projects: 0, materials: 0, balance_amount: '0.00' },
  projects: [],
  items: []
}
const ranking = computed(() => d.value?.ranking || EMPTY_RANKING)
const maxProjLines = computed(() => Math.max(1, ...ranking.value.projects.map(p => p.lines || 0)))
const selectedProject = computed(() => ranking.value.projects.find(p => p.project_id === selectedProjectId.value) || null)
const topItems = computed(() => {
  const src = ranking.value.items || []
  const filtered = selectedProject.value ? src.filter(x => x.project_id === selectedProject.value.project_id) : src
  return filtered.slice(0, 10)
})

function toggleProject(pid) {
  selectedProjectId.value = selectedProjectId.value === pid ? null : pid
}

async function switchPeriod(p) {
  if (period.value === p) return
  period.value = p
  selectedProjectId.value = null
  rankLoading.value = true
  try {
    d.value = await api.get(`/api/reports/dashboard?period=${encodeURIComponent(p)}`)
  } finally {
    rankLoading.value = false
  }
}

// ---------------- 胶囊式快捷入口

const quickList = computed(() => {
  const base = [
    { path: '/apply', name: '新建申请', icon: 'Plus', badge: 0 },
    { path: '/scan', name: '扫码签收', icon: 'Camera', badge: badgeOf({ kinds: ['SIGN'] }) },
    { path: '/ledger?scope=mine', name: '我持有的物料', icon: 'Tickets', badge: 0 },
    { path: '/reqs', name: '领料申请', icon: 'EditPen', badge: 0 }
  ]
  const seen = new Set(base.map(x => x.path))
  const extra = quickEntries(mods.value)
    .filter(q => !seen.has(q.path))
    .map(q => ({ path: q.path, name: q.name, icon: q.icon, badge: badgeOf(q) }))
  return [...base, ...extra]
})

// ---------------- 待办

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
      api.get(`/api/reports/dashboard?period=${encodeURIComponent(period.value)}`),
      api.get('/api/todos?state=OPEN'),
      api.get('/api/todos/count', { silent: true }).catch(() => null)
    ])
    if (id !== refreshId) return
    d.value = dash
    todos.value = list
    todosLoaded.value = true
    if (counts) store.counts = counts
    if (selectedProjectId.value && !dash.ranking?.projects?.some(p => p.project_id === selectedProjectId.value)) {
      selectedProjectId.value = null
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
.grow { flex: 1; }
.late { color: #d93025; }

/* 1 顶行问候 */
.dash-top { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; padding: 2px 2px 0; }
.dash-hello { display: flex; align-items: center; gap: 8px; }
.dash-hello h1 { margin: 0; font-size: 19px; font-weight: 700; color: #142338; letter-spacing: .2px; }
.help-dot { width: 22px; height: 22px; padding: 0; border: 0; border-radius: 50%; background: none; color: #8c9db2;
  cursor: pointer; display: grid; place-items: center; transition: color .14s, background .14s; }
.help-dot:hover { color: var(--brand); background: #e8f1fc; }
.dash-actions { display: flex; align-items: center; gap: 8px; }
.act-btn .el-icon + span { margin-left: 5px; }
.refresh-btn { background: #fff; border-color: #dce3ee; color: #334155; }
.refresh-btn:hover { border-color: #b5cef2; color: var(--brand); background: #f5f9ff; }
.frozen { margin: 0; }

/* 2 深蓝品牌横幅 + 七步流程条 */
.hero-banner { position: relative; overflow: hidden; border-radius: 10px; padding: 14px 18px 16px; color: #fff;
  background: linear-gradient(100deg, #0d2240 0%, #153c74 58%, #1c5096 100%);
  box-shadow: 0 2px 10px rgba(13, 34, 64, .12); }
.hero-banner::after { content: ''; position: absolute; right: -40px; top: -50px; width: 260px; height: 260px;
  border-radius: 50%; background: radial-gradient(circle, rgba(96, 165, 250, .18) 0%, transparent 70%); pointer-events: none; }
.hero-head { position: relative; z-index: 1; display: flex; align-items: center; gap: 9px; flex-wrap: wrap; }
.hero-ic { width: 26px; height: 26px; border-radius: 7px; background: rgba(255, 255, 255, .14); color: #93c5fd;
  display: grid; place-items: center; flex: none; }
.hero-title { font-size: 15px; font-weight: 700; letter-spacing: .3px; }
.hero-sub { font-size: 12px; color: rgba(214, 230, 250, .78); margin-left: 4px; display: inline-flex; align-items: center; flex-wrap: wrap; }
.hf-lg { display: inline-block; width: 10px; height: 10px; border-radius: 50%; background: #3b93ff;
  box-shadow: 0 0 0 2px rgba(147, 197, 253, .35); margin: 0 4px; }
.gate-pill { display: inline-flex; align-items: center; gap: 6px; padding: 3px 10px; border-radius: 14px;
  font-size: 12px; color: #eaf2ff; background: rgba(255, 255, 255, .12); border: 1px solid rgba(255, 255, 255, .18);
  transition: background .14s; }
.gate-pill:hover { background: rgba(255, 255, 255, .2); }
.gdot { width: 7px; height: 7px; border-radius: 50%; background: #4ade80; }
.gate-pill.warn .gdot { background: #fbbf24; }

.hero-flow { position: relative; z-index: 1; list-style: none; margin: 12px 0 0; padding: 0;
  display: grid; grid-template-columns: repeat(7, minmax(0, 1fr)); gap: 12px; }
.hf-item { position: relative; min-width: 0; }
.hf-item:not(:last-child)::after { content: ''; position: absolute; right: -9px; top: 50%; width: 6px; height: 6px;
  border-top: 1.8px solid rgba(191, 219, 254, .48); border-right: 1.8px solid rgba(191, 219, 254, .48);
  transform: translateY(-50%) rotate(45deg); pointer-events: none; }
.hf-node { display: flex; flex-direction: column; width: 100%; height: 100%; padding: 10px 11px 9px;
  font: inherit; line-height: 1.42; text-align: left; color: #fff; cursor: pointer; border-radius: 8px;
  background: rgba(255, 255, 255, .06); border: 1px solid rgba(255, 255, 255, .11);
  transition: background .15s, border-color .15s, transform .15s, box-shadow .15s; }
.hf-node.mine { background: rgba(255, 255, 255, .13); border-color: rgba(147, 197, 253, .46);
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, .14); }
.hf-node:focus-visible { outline: 2px solid #c1e4ff; outline-offset: 2px; }
.hf-node:hover, .hf-node:focus-visible { background: rgba(255, 255, 255, .22);
  border-color: rgba(191, 219, 254, .82); transform: translateY(-1px);
  box-shadow: 0 4px 12px rgba(7, 21, 45, .25); }
.hf-top { display: flex; align-items: center; gap: 6px; min-width: 0; }
.hf-no { flex: none; width: 19px; height: 19px; border-radius: 50%; display: grid; place-items: center;
  font-size: 11px; font-weight: 700; background: rgba(255, 255, 255, .15); color: rgba(226, 238, 252, .78); }
.hf-node.mine .hf-no { background: #2f84ff; color: #fff; box-shadow: 0 0 0 2px rgba(147, 197, 253, .32); }
.hf-name, .hf-who, .hf-go span { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.hf-name { min-width: 0; font-size: 13px; font-weight: 600; color: rgba(232, 241, 252, .85); }
.hf-node.mine .hf-name { color: #fff; }
.hf-who { margin-top: 5px; font-size: 11px; color: #c0d4ec; }
.hf-node.mine .hf-who { color: rgba(219, 234, 254, .88); }
.hf-go { display: flex; align-items: center; justify-content: space-between; gap: 3px; margin-top: 9px;
  font-size: 12px; font-weight: 500; line-height: 1.5; color: #b2dcff; }
.hf-node.mine .hf-go { color: #d1e9ff; }
.hf-node:hover .hf-go { color: #fff; }
.hf-go .el-icon { transition: transform .17s; }
.hf-node:hover .hf-go .el-icon { transform: translateX(2px); }

/* 3 紧凑多列 KPI 指标卡 */
.kpi-grid { display: grid; grid-template-columns: repeat(8, minmax(0, 1fr)); gap: 10px; }
.kpi-grid.cols-6 { grid-template-columns: repeat(6, minmax(0, 1fr)); }
.kpi-grid.cols-9 { grid-template-columns: repeat(9, minmax(0, 1fr)); }
.kpi-card { display: flex; flex-direction: column; gap: 5px; background: #fff; border: 1px solid var(--line);
  border-radius: 10px; padding: 12px; color: inherit; transition: border-color .15s, box-shadow .15s, transform .15s; }
.kpi-card.link { cursor: pointer; }
.kpi-card.link:hover { border-color: #b5cef2; box-shadow: 0 3px 12px rgba(27, 101, 212, .08); transform: translateY(-1px); }
.kl { display: flex; align-items: center; justify-content: space-between; font-size: 13px; color: #142338; }
.kl .el-icon { color: var(--ink2); }
.kv { font-size: 23px; font-weight: 700; color: var(--brand); line-height: 1.2; font-variant-numeric: tabular-nums; overflow-wrap: anywhere; }
.kv small, .kh { font-size: 12px; color: var(--ink2); font-weight: 400; }
.kpi-card.primary .kv { color: var(--brand); }
.kpi-card.danger .kv { color: #d93025; }
.kpi-card.warn .kv { color: #d97706; }

/* 通用白卡 */
.panel { background: #fff; border: 1px solid var(--line); border-radius: 10px; padding: 16px 20px; }
.panel-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
.panel-head.compact { margin-bottom: 12px; }
.panel-title { display: inline-flex; align-items: center; gap: 7px; font-size: 15px; font-weight: 700; color: #142338; }
.panel-title-sm { display: inline-flex; align-items: center; gap: 6px; font-size: 14.5px; font-weight: 700; color: #142338; }
.trophy { color: #e59a24; }
.tip-ic { color: #94a3b8; cursor: help; }

/* 4 排行卡片 */
.seg { display: inline-flex; align-items: center; padding: 2px; border: 1px solid #dce4ef; border-radius: 7px; background: #fff; }
.seg-btn { height: 26px; padding: 0 11px; border: 0; border-radius: 5px; background: none; color: #475569;
  font: inherit; font-size: 12px; cursor: pointer; transition: background .14s, color .14s; }
.seg-btn:hover { color: var(--brand); }
.seg-btn.on { background: #1652a8; color: #fff; font-weight: 600; }

.rank-strip { display: flex; align-items: center; justify-content: space-between; gap: 16px; flex-wrap: wrap;
  margin: 14px 0 18px; padding: 12px 18px; border-radius: 8px;
  background: linear-gradient(90deg, #eff6ff 0%, #f7faff 100%); border: 1px solid #e4eefb; }
.strip-stats { display: flex; align-items: baseline; gap: 34px; flex-wrap: wrap; }
.st .sv { font-size: 20px; font-weight: 700; color: #142338; font-variant-numeric: tabular-nums; line-height: 1.25; }
.st.primary .sv { color: #1652a8; }
.st .sl { font-size: 11.5px; color: var(--ink2); margin-top: 2px; }
.strip-since { display: inline-flex; align-items: center; gap: 5px; font-size: 12px; color: #8394a8; white-space: nowrap; }

.rank-split { display: grid; grid-template-columns: minmax(0, 1.05fr) minmax(0, 1fr); gap: 26px; align-items: start; }
.sub-head { display: flex; align-items: center; justify-content: space-between; gap: 10px; margin-bottom: 12px; }
.sub-title { font-size: 13.5px; font-weight: 700; color: #1e293b; }
.sub-scope { font-weight: 500; color: var(--ink2); margin-left: 2px; }
.sub-hint { font-size: 12px; color: #8c9db2; }
.reset-link { font-size: 12px; color: var(--brand); }
.reset-link:hover { text-decoration: underline; }

.proj-list { display: flex; flex-direction: column; gap: 6px; }
.proj-row { display: flex; align-items: flex-start; gap: 12px; padding: 9px 10px; border-radius: 8px;
  cursor: pointer; transition: background .14s; }
.proj-row:hover { background: #f5f8fd; }
.proj-row.active { background: #edf4ff; box-shadow: inset 0 0 0 1px #c3dbf9; }

.medal { flex: none; width: 24px; height: 24px; border-radius: 50%; display: grid; place-items: center;
  font-size: 12px; font-weight: 700; margin-top: 2px; font-variant-numeric: tabular-nums; }
.medal.sm { width: 21px; height: 21px; font-size: 11.5px; margin-top: 0; }
.medal.m1 { background: #e89f25; color: #fff; }
.medal.m2 { background: #94a3b8; color: #fff; }
.medal.m3 { background: #cd7f48; color: #fff; }
.medal.m4 { background: #e6ecf4; color: #52647a; }

.proj-main { flex: 1; min-width: 0; }
.proj-top { display: flex; align-items: baseline; justify-content: space-between; gap: 10px; }
.proj-name { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 13.5px; color: #142338; }
.proj-sub { font-weight: 400; color: #64748b; margin-left: 6px; font-size: 12.5px; }
.proj-val { flex: none; font-size: 14px; font-weight: 700; color: #142338; font-variant-numeric: tabular-nums; }
.prog-track { height: 6px; border-radius: 4px; background: #edf1f7; margin: 7px 0 6px; overflow: hidden; }
.prog-fill { height: 100%; border-radius: 4px; background: linear-gradient(90deg, #2d79ed 0%, #1b65d4 100%); transition: width .25s ease; }
.proj-meta { font-size: 11.5px; color: #8394a8; line-height: 1.4; }

.rank-table-wrap { overflow-x: auto; }
.rank-table { width: 100%; border-collapse: collapse; font-size: 12.5px; }
.rank-table th { text-align: left; font-weight: 500; color: #8394a8; padding: 6px 8px 9px; border-bottom: 1px solid #eef2f7; white-space: nowrap; }
.rank-table td { padding: 9px 8px; border-bottom: 1px solid #f1f4f9; color: #1e293b; vertical-align: middle; }
.rank-table tbody tr { cursor: pointer; transition: background .12s; }
.rank-table tbody tr:hover { background: #f5f9ff; }
.rank-table tbody tr:last-child td { border-bottom: 0; }
.rank-table .col-rk { width: 46px; }
.rank-table .col-mat { max-width: 190px; }
.mat-name { font-weight: 600; color: #1652a8; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.mat-code { font-size: 11px; color: #8394a8; margin-top: 1px; }
.rank-table .col-proj { max-width: 130px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: #475569; }
.rank-table .col-num { text-align: right; white-space: nowrap; font-variant-numeric: tabular-nums; }
.sub-cnt { color: #8394a8; font-size: 11.5px; }
.rank-table .col-tm { text-align: right; white-space: nowrap; color: #8394a8; font-variant-numeric: tabular-nums; font-size: 12px; }

/* 5 底部双栏：今日作业量 + 快捷入口 */
.bottom-grid { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 14px; }
.ops-table { width: 100%; border-collapse: collapse; font-size: 13px; }
.ops-table th { text-align: left; font-weight: 500; color: #8394a8; padding: 6px 6px 9px; border-bottom: 1px solid #eef2f7; }
.ops-table td { padding: 10px 6px; border-bottom: 1px solid #f1f4f9; color: #1e293b; }
.ops-table tr:last-child td { border-bottom: 0; }
.ops-table .num-col { text-align: right; font-variant-numeric: tabular-nums; width: 100px; }
.ops-table .empty-row td { color: #8394a8; }

.quick-pills { display: flex; flex-wrap: wrap; gap: 9px; padding-top: 2px; }
.quick-pill { display: inline-flex; align-items: center; gap: 6px; height: 35px; padding: 0 13px;
  border: 1px solid #dfe6f0; border-radius: 8px; background: #fff; color: #27374d; font-size: 13px; font-weight: 500;
  transition: border-color .14s, color .14s, background .14s; }
.quick-pill:hover { border-color: #9ec1f3; color: var(--brand); background: #f3f8ff; }
.qp-ic { color: #5b718c; }
.quick-pill:hover .qp-ic { color: var(--brand); }
.qp-badge { background: #ef4444; color: #fff; font-size: 10.5px; line-height: 16px; min-width: 16px;
  text-align: center; padding: 0 5px; border-radius: 8px; font-weight: 600; }

/* 6 作业明细双栏：待我处理 + 最近流向/需处理 */
.ops-grid { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1.15fr); gap: 14px; }
.todo-panel { display: flex; flex-direction: column; }
.cnt-pill { display: inline-flex; align-items: center; justify-content: center; min-width: 18px; height: 18px;
  padding: 0 6px; border-radius: 9px; background: #ef4444; color: #fff; font-size: 11px; font-weight: 600; }
.cnt-pill.sm { height: 16px; min-width: 16px; padding: 0 5px; font-size: 10.5px; margin-left: 4px; }
.more-link { display: inline-flex; align-items: center; gap: 3px; font-size: 12.5px; color: var(--brand); }
.more-link:hover { text-decoration: underline; }

.chips { display: flex; flex-wrap: wrap; gap: 7px; margin-bottom: 8px; }
.chip { border: 1px solid #cfe0f5; background: #f3f8fe; color: var(--ink); border-radius: 14px; padding: 2px 10px;
  font: inherit; font-size: 12px; cursor: pointer; transition: border-color .12s; }
.chip b { margin-left: 5px; color: var(--brand); }
.chip.note { border-color: var(--line); background: #f7f9fc; }
.chip.note b { color: var(--ink2); }
.chip:hover { border-color: var(--brand); }

.todo-list { display: flex; flex-direction: column; }
.todo-row { display: flex; align-items: center; gap: 10px; padding: 9px 6px; border-top: 1px solid #f0f3f8;
  cursor: pointer; border-radius: 6px; transition: background .12s; }
.todo-row:hover { background: #f5f9ff; }
.todo-txt { flex: 1; min-width: 0; }
.todo-t1 { font-size: 13px; color: #1e293b; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.todo-go { color: #b6c2d1; flex: none; }
.empty-done { flex: 1; display: flex; flex-direction: column; align-items: center; justify-content: center;
  gap: 6px; padding: 26px 0; color: #47a879; font-size: 13px; }
.empty-done span { color: var(--ink2); }

.mini-tabs { display: inline-flex; align-items: center; gap: 4px; }
.mtab { display: inline-flex; align-items: center; height: 28px; padding: 0 10px; border: 0; border-radius: 6px;
  background: none; color: #64748b; font: inherit; font-size: 13.5px; font-weight: 600; cursor: pointer;
  transition: background .14s, color .14s; }
.mtab:hover { color: var(--ink); background: #f2f5fa; }
.mtab.on { color: #142338; background: #ebf2fc; color: var(--brand); }

.clickable :deep(.el-table__row) { cursor: pointer; }
.clean-tbl { --el-table-border-color: #f1f4f9; }

/* 问候旁帮助浮层：岗位与平台说明 */
.pop-sec + .pop-sec { margin-top: 12px; padding-top: 12px; border-top: 1px solid var(--line); }
.pop-title { font-size: 13px; font-weight: 700; color: #142338; margin-bottom: 8px; display: flex; align-items: center; gap: 8px; }
.pop-roles { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; }
.pop-desc { font-size: 12.5px; line-height: 1.65; color: var(--ink2); }

@media (min-width: 1421px) and (max-width: 1540px) {
  .kpi-grid.cols-9 .kpi-card { padding-inline: 8px; }
  .kpi-grid.cols-9 .kl .el-icon { font-size: 11px; }
}
@media (max-width: 1420px) {
  .kpi-grid { grid-template-columns: repeat(4, minmax(0, 1fr)); }
  .kpi-grid.cols-6 { grid-template-columns: repeat(3, minmax(0, 1fr)); }
  .kpi-grid.cols-9 { grid-template-columns: repeat(6, minmax(0, 1fr)); }
  .kpi-grid.cols-9 .kpi-card:nth-child(n+7) { grid-column: span 2; }
}
@media (min-width: 1261px) and (max-width: 1410px) {
  .hf-node { padding-inline: 7px; }
  .hf-top { gap: 4px; }
  .hf-name { font-size: 12px; }
  .hf-who { font-size: 10.8px; }
}
@media (max-width: 1260px) {
  .hero-flow { grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 10px 14px; }
  .hf-item:nth-child(4n)::after { display: none; }
}
@media (max-width: 1140px) {
  .kpi-grid.cols-9 { grid-template-columns: repeat(3, minmax(0, 1fr)); }
  .kpi-grid.cols-9 .kpi-card:nth-child(n+7) { grid-column: auto; }
  .rank-split, .bottom-grid, .ops-grid { grid-template-columns: 1fr; }
}
@media (max-width: 760px) {
  .kpi-grid, .kpi-grid.cols-6, .kpi-grid.cols-9 { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .kpi-grid.cols-9 .kpi-card:last-child { grid-column: span 2; }
  .hero-flow { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .hf-item:nth-child(4n)::after { display: block; }
  .hf-item:nth-child(2n)::after { display: none; }
  .hero-sub { margin-left: 0; }
}
</style>
