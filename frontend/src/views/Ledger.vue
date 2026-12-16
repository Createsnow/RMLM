<template>
  <div class="ledger-page">
    <!-- 1. 极简顶栏 + 流程速查浮层 + 范围切换 -->
    <header class="page-head">
      <div class="head-title">
        <div class="head-row">
          <h2>领用台账</h2>
          <el-popover placement="bottom-start" :width="620" trigger="click" popper-class="flow-guide-pop">
            <template #reference>
              <button type="button" class="guide-trigger">
                <el-icon :size="14"><QuestionFilled /></el-icon>
                <span>什么时候做什么？</span>
              </button>
            </template>
            <div class="fg-wrap">
              <div class="fg-head">
                <b>领用台账全生命周期与场景速查</b>
                <span class="muted">① 待签收 → ② 在制流转（超期高亮） → ③ 待单据核销（退/废时）→ ④ 已结案</span>
              </div>
              <div class="fg-list">
                <div v-for="item in SCENARIO_CHEATSHEET" :key="item.when" class="fg-row">
                  <div class="fg-when">{{ item.when }}</div>
                  <div class="fg-act"><el-tag size="small" effect="plain">{{ item.action }}</el-tag></div>
                  <div class="fg-detail">{{ item.detail }}</div>
                </div>
              </div>
            </div>
          </el-popover>
        </div>
        <span class="sub">按生命周期跟踪每份物料的签收、流转、退库核销与结案；每行明确提示当前该谁做什么，支持行内直接办理</span>
      </div>

      <div class="head-actions">
        <div class="scope-seg" role="tablist" aria-label="数据范围">
          <button
            type="button"
            class="seg-btn"
            :class="{ on: scope === 'mine' }"
            @click="switchScope('mine')"
          >我持有的</button>
          <button
            type="button"
            class="seg-btn"
            :class="{ on: scope === 'visible' }"
            @click="switchScope('visible')"
          >可见范围</button>
        </div>
        <el-button size="small" type="primary" plain @click="$router.push('/scan')">
          <el-icon><Camera /></el-icon>扫码登记
        </el-button>
        <el-button size="small" @click="$router.push('/apply')">
          <el-icon><Plus /></el-icon>新建申请
        </el-button>
        <el-tooltip content="刷新台账" placement="bottom">
          <el-button size="small" :loading="loading" @click="load">
            <el-icon v-if="!loading"><Refresh /></el-icon>
          </el-button>
        </el-tooltip>
      </div>
    </header>

    <!-- 外部受让待认领（仅存在待指派记录且具备指派权限时展示；归属领用流转异常） -->
    <section v-if="extTransfers.length" class="ext-card">
      <div class="ext-head" @click="extExpanded = !extExpanded">
        <span class="ext-dot" />
        <b class="ext-title">外部受让待认领</b>
        <span class="ext-pill">{{ extTransfers.length }}</span>
        <span class="muted">持有人转交给了通讯录外人员，请指派系统账号承接确认</span>
        <span class="grow" />
        <el-button link size="small" type="primary">{{ extExpanded ? '收起' : '展开处理' }}</el-button>
      </div>
      <el-table v-show="extExpanded" :data="extTransfers" size="small" style="margin-top: 10px">
        <el-table-column label="物料码" width="135">
          <template #default="{ row }">
            <router-link :to="`/line/${row.line.id}`" class="mono">{{ row.line.code }}</router-link>
          </template>
        </el-table-column>
        <el-table-column label="物料名称" min-width="150" show-overflow-tooltip>
          <template #default="{ row }">{{ row.line.material }}</template>
        </el-table-column>
        <el-table-column label="结存" width="95" align="right">
          <template #default="{ row }"><span class="num">{{ row.line.balance }} {{ row.line.unit }}</span></template>
        </el-table-column>
        <el-table-column label="持有人" width="84">
          <template #default="{ row }">{{ row.line.holder }}</template>
        </el-table-column>
        <el-table-column prop="external" label="外部受让人" width="120" />
        <el-table-column prop="reason" label="原因" min-width="120" show-overflow-tooltip />
        <el-table-column label="指派账号" width="265">
          <template #default="{ row }">
            <div style="display: flex; gap: 6px">
              <RemoteSelect v-model="extAssign[row.event_id]" kind="user" :exclude="[row.line.holder_id]" />
              <el-button size="small" type="primary" :disabled="!extAssign[row.event_id]" @click="doAssignExternal(row)">指派</el-button>
            </div>
          </template>
        </el-table-column>
      </el-table>
    </section>

    <!-- 2. 交互式全生命周期流程条（一眼看清物料走到哪一步、每阶段有多少条、该谁做什么） -->
    <section class="pipeline-card">
      <div class="pipeline-track">
        <!-- 左侧：需我处理聚合入口 -->
        <button
          type="button"
          class="stage-node todo-node"
          :class="{ active: stage === 'todo', has: counts.todo > 0 }"
          @click="selectStage('todo')"
        >
          <div class="sn-top">
            <span class="sn-tag todo">待办聚焦</span>
            <span class="sn-cnt num" :class="{ brand: counts.todo > 0 }">{{ counts.todo }}</span>
          </div>
          <div class="sn-title">需我处理</div>
          <div class="sn-sub">{{ todoHintText }}</div>
        </button>

        <div class="pipe-sep" aria-hidden="true" />

        <!-- 中间：4 阶段主线 + 超期异常告警 -->
        <div class="pipe-flow">
          <template v-for="(s, idx) in PIPELINE_STAGES" :key="s.key">
            <el-icon v-if="idx > 0 && !s.isAlert" class="pipe-arrow" :size="13"><ArrowRight /></el-icon>
            <button
              type="button"
              class="stage-node"
              :class="[
                `tone-${s.tone}`,
                {
                  active: stage === s.key,
                  alert: s.isAlert,
                  'has-alert': s.isAlert && counts[s.key] > 0
                }
              ]"
              @click="selectStage(s.key)"
            >
              <div class="sn-top">
                <span v-if="!s.isAlert" class="sn-step">{{ s.step }}</span>
                <span v-else class="sn-alert-ic">!</span>
                <span class="sn-title">{{ s.label }}</span>
                <span class="sn-cnt num" :class="stageCountClass(s)">{{ counts[s.key] }}</span>
              </div>
              <div class="sn-sub">{{ s.sub }}</div>
            </button>
          </template>
        </div>

        <div class="pipe-sep" aria-hidden="true" />

        <!-- 右侧：在制全览 / 全部台账 -->
        <div class="pipe-summary">
          <button
            type="button"
            class="sum-pill"
            :class="{ active: stage === 'active' }"
            @click="selectStage('active')"
          >
            <span>未结案在制</span>
            <b class="num">{{ counts.active }}</b>
          </button>
          <button
            type="button"
            class="sum-pill"
            :class="{ active: stage === 'all' }"
            @click="selectStage('all')"
          >
            <span>全部台账</span>
            <b class="num">{{ counts.all }}</b>
          </button>
        </div>
      </div>

      <!-- 动态阶段作业提示条：点哪个阶段就告诉用户这个阶段“是谁的事、该做什么、怎么流向下一阶段” -->
      <div class="stage-guide" :class="`sg-${activeGuide.tone}`">
        <span class="sg-dot" />
        <b class="sg-title">{{ activeGuide.guideTitle }}</b>
        <span class="sg-text">{{ activeGuide.guide }}</span>
        <span class="grow" />
        <el-button
          v-if="stage === 'S0'"
          size="small"
          type="primary"
          link
          @click="$router.push('/scan')"
        >去扫码整单签收 ›</el-button>
        <el-button
          v-else-if="stage === 'S6' && canDispose"
          size="small"
          type="warning"
          plain
          @click="$router.push('/warehouse?tab=return')"
        >前往出入库作业核销 ›</el-button>
      </div>
    </section>

    <!-- 3. 精简筛选栏（在制流转时带子状态细筛 + 项目/持有人/关键字过滤） -->
    <div class="filter-bar">
      <div v-if="stage === 'in_use'" class="sub-chips">
        <button
          v-for="sf in IN_USE_SUBFILTERS"
          :key="sf.key"
          type="button"
          class="sub-chip"
          :class="{ on: subStatus === sf.key }"
          @click="subStatus = sf.key"
        >
          {{ sf.label }}
          <span class="num">{{ inUseSubCounts[sf.key] ?? 0 }}</span>
        </button>
      </div>

      <el-select
        v-model="projectFilter"
        size="small"
        clearable
        filterable
        placeholder="全部项目"
        style="width: 155px"
      >
        <el-option v-for="p in projectOptions" :key="p.code" :value="p.code" :label="p.label" />
      </el-select>

      <el-select
        v-if="scope === 'visible'"
        v-model="holderFilter"
        size="small"
        clearable
        filterable
        placeholder="全部持有人"
        style="width: 125px"
      >
        <el-option v-for="h in holderOptions" :key="h" :value="h" :label="h" />
      </el-select>

      <el-input
        v-model="q"
        size="small"
        placeholder="搜物料码 / 编码 / 名称 / 规格 / 项目 / 单号"
        clearable
        style="width: 260px"
      >
        <template #prefix><el-icon><Search /></el-icon></template>
      </el-input>

      <el-button v-if="hasActiveLocalFilter" size="small" link type="primary" @click="resetLocalFilters">重置筛选</el-button>

      <span class="grow" />
      <span class="count-hint">
        显示 <b>{{ filteredRows.length }}</b> 条
        <template v-if="filteredBalanceAmount > 0"> · 结存金额 <b class="num">¥{{ fmtMoney(filteredBalanceAmount) }}</b></template>
      </span>
    </div>

    <!-- 4. 任务导向型领用台账表（显示责任方 + 下一步指引 + 行内直办按钮） -->
    <div v-if="isAdmin() && selectedLines.length" class="batch-bar">
      <span>已选择 <b>{{ selectedLines.length }}</b> 条领用台账行</span>
      <span class="grow" />
      <el-button size="small" @click="clearSelection">取消选择</el-button>
      <el-button type="danger" size="small" :loading="batchDeleting" @click="batchRemoveLines">批量删除所选领用行</el-button>
    </div>

    <div class="table-card" v-loading="loading">
      <el-table
        ref="tableRef"
        :data="filteredRows"
        row-key="id"
        :row-class-name="rowClassName"
        style="width: 100%; cursor: pointer"
        @row-click="onTableRowClick"
        @selection-change="onSelectionChange"
      >
        <el-table-column v-if="isAdmin()" type="selection" width="42" />
        <template #empty>
          <div class="empty-box">
            <div class="empty-title">{{ emptyHint.title }}</div>
            <div class="empty-sub">{{ emptyHint.sub }}</div>
            <div class="empty-acts">
              <el-button v-if="hasActiveLocalFilter" size="small" @click="resetLocalFilters">清空筛选条件</el-button>
              <el-button v-if="stage !== 'active' && counts.active > 0" size="small" type="primary" plain @click="selectStage('active')">
                查看未结案在制 ({{ counts.active }})
              </el-button>
              <el-button v-else-if="stage !== 'all' && counts.all > 0" size="small" plain @click="selectStage('all')">
                查看全部台账 ({{ counts.all }})
              </el-button>
            </div>
          </div>
        </template>

        <!-- 列 1：物料名称 + 物料码 + 物料编码/规格 -->
        <el-table-column label="物料与码" min-width="235">
          <template #default="{ row }">
            <div class="cell-stack">
              <div class="mat-top">
                <span class="cell-main" :title="row.material">{{ row.material }}</span>
                <el-tag v-if="row.level === 2" size="small" type="info" effect="plain">子行</el-tag>
                <el-tag v-if="row.long_cycle" size="small" effect="plain">长周期</el-tag>
                <el-tag v-if="row.locked" size="small" type="danger" effect="dark">已锁定</el-tag>
              </div>
              <div class="mat-sub">
                <router-link :to="`/line/${row.id}`" class="mono code-link" @click.stop>{{ row.code }}</router-link>
                <span class="sep">·</span>
                <span class="mono muted">{{ row.material_code }}</span>
                <template v-if="row.spec">
                  <span class="sep">·</span>
                  <span class="muted spec-txt" :title="row.spec">{{ row.spec }}</span>
                </template>
              </div>
            </div>
          </template>
        </el-table-column>

        <!-- 列 2：项目 / 客户 / 来源单号 -->
        <el-table-column label="项目 / 来源" width="160">
          <template #default="{ row }">
            <div class="cell-stack">
              <div class="proj-top">
                <span class="mono cell-main">{{ row.project }}</span>
                <span v-if="row.customer_code" class="cust-chip mono" :title="`客户代码：${row.customer_code}`">{{ row.customer_code }}</span>
              </div>
              <span class="cell-sub" :title="row.project_name || row.erp_doc_no || row.requisition_no || ''">
                {{ row.project_name || row.erp_doc_no || row.requisition_no || '—' }}
              </span>
            </div>
          </template>
        </el-table-column>

        <!-- 列 3：结存与去向分布 -->
        <el-table-column label="结存与去向" width="175">
          <template #default="{ row }">
            <el-tooltip placement="top" :show-after="150">
              <template #content>
                <div style="line-height: 1.65; font-size: 12px">
                  <div>初始领用：{{ row.qty }} {{ row.unit }}</div>
                  <div>正常耗用：{{ row.consumed }} {{ row.unit }}</div>
                  <div>损耗：{{ row.loss }} {{ row.unit }}</div>
                  <div v-if="+(row.split_out || 0)">拆出：{{ row.split_out }} {{ row.unit }}</div>
                  <div>退库：{{ row.returned }} {{ row.unit }}<template v-if="+(row.return_pending || 0)">（待挂单 {{ row.return_pending }}）</template></div>
                  <div>报废：{{ row.scrapped }} {{ row.unit }}<template v-if="+(row.scrap_pending || 0)">（待挂单 {{ row.scrap_pending }}）</template></div>
                  <div>当前结存：{{ row.balance }} {{ row.unit }}（¥{{ fmtMoney(row.balance_amount) }}）</div>
                </div>
              </template>
              <div class="bal-cell">
                <div class="bal-nums">
                  <span class="num">
                    <b :style="{ color: +row.balance > 0 ? 'var(--brand)' : 'var(--ink2)' }">{{ row.balance }}</b>
                    <span class="muted"> / {{ row.qty }} {{ row.unit }}</span>
                  </span>
                  <span v-if="+row.balance_amount > 0" class="muted num bal-money">¥{{ fmtMoney(row.balance_amount) }}</span>
                </div>
                <BalanceBar :line="row" />
                <div class="dist-hint num">
                  <span v-if="+row.consumed">耗{{ row.consumed }}</span>
                  <span v-if="+row.loss">损{{ row.loss }}</span>
                  <span v-if="+(row.split_out || 0)">拆{{ row.split_out }}</span>
                  <span v-if="+row.returned">退{{ row.returned }}</span>
                  <span v-if="+row.scrapped">废{{ row.scrapped }}</span>
                  <span v-if="!+row.consumed && !+row.loss && !+(row.split_out || 0) && !+row.returned && !+row.scrapped" class="muted">
                    {{ row.signed ? '尚未扣减' : '待签收' }}
                  </span>
                </div>
              </div>
            </el-tooltip>
          </template>
        </el-table-column>

        <!-- 列 4：持有人、位置与期限倒计时 -->
        <el-table-column label="持有人 / 期限" width="158">
          <template #default="{ row }">
            <div class="cell-stack">
              <div class="holder-line">
                <span class="cell-main">{{ row.holder }}</span>
                <span v-if="row.location" class="loc-chip" :title="row.location">{{ row.location }}</span>
              </div>
              <div class="due-row num">
                <span class="muted">{{ row.due_date || '—' }}</span>
                <span
                  v-if="row._due.text !== row.due_date && row._due.text !== '—'"
                  class="due-badge"
                  :class="`d-${row._due.tone}`"
                >{{ row._due.text }}</span>
              </div>
            </div>
          </template>
        </el-table-column>

        <!-- 列 5：核心升级——当前流程阶段、责任方与下一步行动指引 -->
        <el-table-column label="当前阶段与下一步" min-width="255">
          <template #default="{ row }">
            <div class="flow-cell">
              <div class="flow-tags">
                <el-tag :type="STATUS_TYPE[row.status]" size="small">{{ row.status_name }}</el-tag>
                <span
                  class="owner-badge"
                  :class="{
                    mine: row._flow.ownerIsMe,
                    crit: row._flow.urgency === 'critical' && row._flow.ownerIsMe,
                    done: row._flow.urgency === 'done'
                  }"
                >{{ row._flow.ownerLabel }}</span>
                <el-tag
                  v-for="fl in visibleRowFlags(row)"
                  :key="fl"
                  size="small"
                  :type="fl.startsWith('外部') || fl === '冻结' || fl === '锁定' ? 'danger' : 'info'"
                  effect="plain"
                >{{ fl }}</el-tag>
              </div>
              <div class="next-line" :class="`nl-${row._flow.urgency}`" :title="row._flow.shortNext">
                {{ row._flow.shortNext }}
              </div>
            </div>
          </template>
        </el-table-column>

        <!-- 列 6：情境化直接操作列（无需跳转即可签收 / 记使用 / 退库 / 报废 / 暂存 / 转交 / 改期） -->
        <el-table-column label="操作" width="152" fixed="right" align="right">
          <template #default="{ row }">
            <div class="op-cell" @click.stop>
              <el-button
                v-if="row._flow.primaryAction"
                size="small"
                :type="row._flow.primaryAction.type || 'primary'"
                :plain="!!row._flow.primaryAction.plain"
                @click="runRowAction(row, row._flow.primaryAction.key, row._flow.primaryAction)"
              >{{ row._flow.primaryAction.label }}</el-button>
              <el-button
                v-else
                size="small"
                plain
                @click="openDrawer(row)"
              >查看</el-button>

              <el-dropdown trigger="click" placement="bottom-end" @command="cmd => runRowAction(row, cmd)">
                <el-button size="small" class="more-ic-btn" title="更多操作">
                  <el-icon><MoreFilled /></el-icon>
                </el-button>
                <template #dropdown>
                  <el-dropdown-menu>
                    <el-dropdown-item command="drawer">速览与流水</el-dropdown-item>
                    <el-dropdown-item command="full_detail">打开完整详情页</el-dropdown-item>
                    <template v-for="grp in buildActionGroups(row)" :key="grp.key">
                      <el-dropdown-item
                        v-for="(it, idx) in grp.items"
                        :key="it.key"
                        :command="it.key"
                        :divided="idx === 0"
                        :class="{ 'danger-item': it.btnType === 'danger' }"
                      >{{ it.label }}</el-dropdown-item>
                    </template>
                    <el-dropdown-item
                      v-if="row.actions?.delete"
                      command="delete"
                      divided
                      class="danger-item"
                    >删除领用行</el-dropdown-item>
                  </el-dropdown-menu>
                </template>
              </el-dropdown>
            </div>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <!-- 右侧速览与快速办理抽屉 -->
    <LineQuickDrawer
      v-model="drawerOpen"
      :line-id="drawerLineId"
      :initial-line="drawerInitialLine"
      @updated="onDrawerUpdated"
    />

    <!-- 列表页直接发起登记操作弹窗（不离开当前筛选与位置） -->
    <LineOps v-if="opTarget" ref="inlineOps" :line="opTarget" @done="onInlineOpDone" />
  </div>
</template>

<script setup>
import { computed, nextTick, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api } from '../api'
import { batchDeleteLedgerLines, deleteLedgerLine, formatCascadeHint, unbindErpLine } from '../apis/requisitions'
import { hasPerm, isAdmin, store } from '../store'
import { closeTab, findTab } from '../tabs'
import { STATUS_TYPE, fmtMoney } from '../utils'
import { useRefresh } from '../useRefresh'
import {
  IN_USE_SUBFILTERS,
  PIPELINE_STAGES,
  SCENARIO_CHEATSHEET,
  STAGE_GUIDE_MAP,
  buildActionGroups,
  compareLedgerRows,
  describeLineFlow,
  fmtDueCountdown,
  stageKeyOf
} from '../ledgerFlow'
import BalanceBar from '../components/BalanceBar.vue'
import LineOps from '../components/LineOps.vue'
import LineQuickDrawer from '../components/ledger/LineQuickDrawer.vue'
import RemoteSelect from '../components/RemoteSelect.vue'

const route = useRoute()
const router = useRouter()

const loading = ref(false)
const rawRows = ref([])
const extTransfers = ref([])
const extAssign = reactive({})
const extExpanded = ref(route.query.ext === '1')

const scope = ref(route.query.scope === 'mine' ? 'mine' : 'visible')
const stage = ref('active') // todo | S0 | in_use | S5 | S6 | S7 | active | all
const subStatus = ref('') // '' | S1 | S2 | S3 | S4 | due_soon
const projectFilter = ref('')
const holderFilter = ref('')
const q = ref('')

// Quick drawer state
const drawerOpen = ref(false)
const drawerLineId = ref(null)
const drawerInitialLine = ref(null)

// Inline LineOps state
const opTarget = ref(null)
const inlineOps = ref(null)
const tableRef = ref(null)
const selectedLines = ref([])
const batchDeleting = ref(false)

const canDispose = computed(() => hasPerm('disposal:allocate') || hasPerm('disposal:view'))

function applyRouteQuery(query) {
  if (query.scope === 'mine' || query.scope === 'visible') {
    scope.value = query.scope
  }
  if (typeof query.project === 'string') {
    projectFilter.value = query.project
  }
  if (typeof query.holder === 'string') {
    holderFilter.value = query.holder
  }
  const st = typeof query.status === 'string' ? query.status : undefined
  if (st === undefined) {
    // 路由不带 status 参数时：若通过菜单点回保留当前状态，首次加载默认未结案在制
    return
  }
  subStatus.value = ''
  if (st === '' || st === 'all') {
    stage.value = 'all'
  } else if (st === 'active') {
    stage.value = 'active'
  } else if (st === 'todo' || st === 'action') {
    stage.value = 'todo'
  } else if (['S0', 'S5', 'S6', 'S7', 'in_use'].includes(st)) {
    stage.value = st
  } else if (['S1', 'S2', 'S3', 'S4'].includes(st)) {
    stage.value = 'in_use'
    subStatus.value = st
  }
}

// 首次初始化解析路由参数
applyRouteQuery(route.query)

// 缓存页签下从首页/报表/团队带参数跳转时同步切换阶段/范围/筛选
watch(
  () => [route.path, route.query.scope, route.query.status, route.query.project, route.query.holder],
  ([path, newScope, newStatus, newProj, newHolder], oldVal) => {
    if (path !== '/ledger') return
    const prevScope = oldVal?.[1]
    if (newScope !== undefined || newStatus !== undefined || newProj !== undefined || newHolder !== undefined) {
      const beforeScope = scope.value
      applyRouteQuery(route.query)
      if (scope.value !== beforeScope && scope.value !== prevScope) {
        load()
      }
    }
  }
)

// 为每条记录附加流程推导与期限信息
const enrichedRows = computed(() => {
  const user = store.user
  return rawRows.value.map(r => ({
    ...r,
    _flow: describeLineFlow(r, user, hasPerm),
    _due: fmtDueCountdown(r),
    _stage: stageKeyOf(r)
  }))
})

// 各生命周期阶段实时统计
const counts = computed(() => {
  const c = { todo: 0, S0: 0, in_use: 0, S5: 0, S6: 0, S7: 0, active: 0, all: enrichedRows.value.length }
  for (const r of enrichedRows.value) {
    if (r._flow.needsMyAction) c.todo += 1
    if (r._stage === 'S0') { c.S0 += 1; c.active += 1 }
    else if (r._stage === 'in_use') { c.in_use += 1; c.active += 1 }
    else if (r._stage === 'S5') { c.S5 += 1; c.active += 1 }
    else if (r._stage === 'S6') c.S6 += 1
    else if (r._stage === 'S7') c.S7 += 1
  }
  return c
})

const todoHintText = computed(() => {
  const mine = enrichedRows.value.filter(r => r._flow.needsMyAction)
  if (!mine.length) return '暂无待办动作'
  const parts = []
  const s0 = mine.filter(r => r.status === 'S0').length
  const tr = mine.filter(r => r.actions?.confirm_transfer || r.actions?.assign_transfer).length
  const s5 = mine.filter(r => r.status === 'S5').length
  const lab = mine.filter(r => (r.lab_pending_count || 0) > 0).length
  const s6 = mine.filter(r => r.status === 'S6').length
  if (s0) parts.push(`${s0}待签`)
  if (tr) parts.push(`${tr}转交`)
  if (s5) parts.push(`${s5}超期`)
  if (lab) parts.push(`${lab}实验`)
  if (s6) parts.push(`${s6}核销`)
  if (!parts.length) parts.push(`${mine.length}项临期`)
  return parts.slice(0, 3).join(' · ')
})

const inUseSubCounts = computed(() => {
  const list = enrichedRows.value.filter(r => r._stage === 'in_use')
  return {
    '': list.length,
    S1: list.filter(r => r.status === 'S1').length,
    S2: list.filter(r => r.status === 'S2').length,
    S3: list.filter(r => r.status === 'S3').length,
    S4: list.filter(r => r.status === 'S4').length,
    due_soon: list.filter(r => typeof r.days_to_due === 'number' && r.days_to_due >= 0 && r.days_to_due <= 7).length
  }
})

const activeGuide = computed(() => STAGE_GUIDE_MAP[stage.value] || STAGE_GUIDE_MAP.active)

const projectOptions = computed(() => {
  const map = new Map()
  for (const r of rawRows.value) {
    if (r.project && !map.has(r.project)) {
      map.set(r.project, r.project_name ? `${r.project} · ${r.project_name}` : r.project)
    }
  }
  return [...map.entries()]
    .sort((a, b) => a[0].localeCompare(b[0]))
    .map(([code, label]) => ({ code, label }))
})

const holderOptions = computed(() => {
  const set = new Set()
  for (const r of rawRows.value) if (r.holder) set.add(r.holder)
  return [...set].sort((a, b) => a.localeCompare(b, 'zh-CN'))
})

const hasActiveLocalFilter = computed(() => Boolean(projectFilter.value || holderFilter.value || q.value.trim() || (stage.value === 'in_use' && subStatus.value)))

const filteredRows = computed(() => {
  let list = enrichedRows.value
  if (stage.value === 'todo') {
    list = list.filter(r => r._flow.needsMyAction)
  } else if (stage.value === 'active') {
    list = list.filter(r => !['S6', 'S7', 'VOID'].includes(r.status))
  } else if (stage.value === 'in_use') {
    list = list.filter(r => r._stage === 'in_use')
    if (subStatus.value === 'due_soon') {
      list = list.filter(r => typeof r.days_to_due === 'number' && r.days_to_due >= 0 && r.days_to_due <= 7)
    } else if (subStatus.value) {
      list = list.filter(r => r.status === subStatus.value)
    }
  } else if (stage.value !== 'all') {
    list = list.filter(r => r._stage === stage.value)
  }

  if (projectFilter.value) {
    list = list.filter(r => r.project === projectFilter.value)
  }
  if (scope.value === 'visible' && holderFilter.value) {
    list = list.filter(r => r.holder === holderFilter.value)
  }
  const kw = q.value.trim().toLowerCase()
  if (kw) {
    list = list.filter(r =>
      [r.code, r.material_code, r.material, r.spec, r.project, r.project_name, r.customer_code, r.holder, r.requisition_no, r.erp_doc_no, r.location]
        .some(v => String(v || '').toLowerCase().includes(kw))
    )
  }
  return [...list].sort(compareLedgerRows)
})

const filteredBalanceAmount = computed(() =>
  filteredRows.value.reduce((sum, r) => sum + (Number(r.balance_amount) || 0), 0)
)

const emptyHint = computed(() => {
  if (hasActiveLocalFilter.value) {
    return { title: '没有符合当前筛选条件的台账行', sub: '可尝试清空项目、持有人或关键词筛选' }
  }
  const map = {
    todo: { title: '太棒了，当前没有需要您紧急处理的物料', sub: '所有待签收、待确认转交、超期或待核销事项已清零' },
    S0: { title: '当前没有待签收的领用行', sub: '领料对账员在「出库配单」绑定金蝶领料单后将出现在此处' },
    in_use: { title: '当前没有处于在制流转中的物料', sub: '签收实物后物料将进入在制流转阶段' },
    S5: { title: '当前没有超期未结案的物料', sub: '继续保持按期登记使用或退库结案' },
    S6: { title: '当前没有等待金蝶单据核销的物料', sub: '登记退库或整件报废且结存归零后会进入此阶段' },
    S7: { title: '暂无已结案的历史台账', sub: '结存归零且单据齐全的物料会自动归档至此' }
  }
  return map[stage.value] || { title: '暂无符合条件的领用台账', sub: '提交领料申请并经审核配单后将生成领用台账' }
})

function stageCountClass(s) {
  if (!counts.value[s.key]) return 'zero'
  if (s.tone === 'danger') return 'danger'
  if (s.tone === 'warning') return 'warn'
  if (s.tone === 'success') return 'ok'
  return 'brand'
}

function visibleRowFlags(row) {
  // 去掉已在首列展示的「长周期」「锁定」，避免视觉重复噪音
  return (row.flags || []).filter(fl => fl !== '长周期' && fl !== '锁定')
}

function rowClassName({ row }) {
  if (row.locked || row.status === 'S5') return 'row-critical'
  if (row._flow.needsMyAction) return 'row-mine'
  return ''
}

function selectStage(key) {
  stage.value = key
  if (key !== 'in_use') subStatus.value = ''
}

function switchScope(val) {
  if (scope.value === val) return
  scope.value = val
  if (val === 'mine') holderFilter.value = ''
  load()
}

function resetLocalFilters() {
  projectFilter.value = ''
  holderFilter.value = ''
  q.value = ''
  subStatus.value = ''
}

watch(
  () => route.query.ext,
  v => { if (v === '1') extExpanded.value = true }
)

function clearSelection() {
  tableRef.value?.clearSelection()
  selectedLines.value = []
}

function onSelectionChange(list) {
  selectedLines.value = list || []
}

function onTableRowClick(row, column) {
  if (column?.type === 'selection') return
  openDrawer(row)
}

function closeDeletedLineTabs(ids) {
  const detailTab = findTab('/line/:id')
  if (detailTab && ids.some(id => detailTab.fullPath === `/line/${id}`)) {
    closeTab('/line/:id', '')
  }
}

async function load() {
  loading.value = true
  try {
    const extPromise = hasPerm('transfer:assign') ? api.get('/api/transfers/external').catch(() => []) : Promise.resolve([])
    const [lines, extRows] = await Promise.all([api.get(`/api/lines?scope=${scope.value}`), extPromise])
    rawRows.value = lines || []
    extTransfers.value = extRows || []
    clearSelection()
    if (route.query.ext === '1' && extTransfers.value.length) extExpanded.value = true
  } finally {
    loading.value = false
  }
}

async function doAssignExternal(row) {
  await api.post(`/api/transfers/${row.event_id}/assign?to_user_id=${extAssign[row.event_id]}`)
  ElMessage.success('已指派，等待受让人确认')
  delete extAssign[row.event_id]
  await load()
}

function openDrawer(row) {
  drawerInitialLine.value = row
  drawerLineId.value = row.id
  drawerOpen.value = true
}

function onDrawerUpdated() {
  load()
}

async function runRowAction(row, key, act) {
  if (key === 'drawer' || key === 'detail' || key === 'conclusion' || key === 'unlock') {
    return openDrawer(row)
  }
  if (key === 'full_detail') {
    return router.push(`/line/${row.id}`)
  }
  if (key === 'labels') {
    return router.push(`/labels?ids=${row.id}`)
  }
  if (key === 'go_dispose') {
    return router.push(act?.route || '/warehouse?tab=return')
  }
  if (key === 'accept_transfer' && row.pending_transfer) {
    try {
      await ElMessageBox.confirm(
        `确认接收来自 ${row.holder} 的物料「${row.material}」（结存 ${row.balance} ${row.unit}）？接收后您将成为持有人并承接后续归还期限。`,
        '确认接收转交',
        { confirmButtonText: '确认接收', type: 'info' }
      )
    } catch { return }
    await api.post(`/api/transfers/${row.pending_transfer.id}/decide?accept=true`)
    ElMessage.success('已确认接收转交')
    return load()
  }
  if (key === 'cancel_transfer' && row.pending_transfer) {
    try {
      await ElMessageBox.confirm(`确认撤回物料 ${row.code} 的待确认转交？`, '撤回转交', { type: 'warning' })
    } catch { return }
    await api.post(`/api/transfers/${row.pending_transfer.id}/cancel`)
    ElMessage.success('已撤回转交')
    return load()
  }
  if (key === 'unbind') {
    let reason = ''
    try {
      const res = await ElMessageBox.prompt(
        `确认撤销未签收领用行 ${row.code} 的开单绑定？撤销后可重新绑定正确的金蝶领料单行。`,
        '撤销绑定',
        { confirmButtonText: '确认撤销', inputPlaceholder: '选填：撤销原因' }
      )
      reason = res.value || ''
    } catch { return }
    await unbindErpLine(row.id, reason)
    ElMessage.success(`已撤销 ${row.code} 的开单绑定`)
    return load()
  }
  if (key === 'delete') {
    return deleteSingleLine(row)
  }
  // 其余流转登记动作直接使用 LineOps 弹窗就地办理
  opTarget.value = row
  await nextTick()
  inlineOps.value?.open(key)
}

function onInlineOpDone(res, kind) {
  load()
  if (kind === 'sign' && res.result?.lines) {
    ElMessageBox.alert(`扫了 ${res.result.lines.length} 个仓储条码，已分成 ${res.result.lines.length} 条领用行：${res.result.lines.map(x => `${x.code}（${x.qty}）`).join('、')}`, '签收完成')
  }
  if (kind === 'split' && res.result) {
    ElMessageBox.confirm(`已生成新码：${res.result.children.join('、')}${res.result.remainder_code ? '，余量新码 ' + res.result.remainder_code : ''}。请打印新标签贴在对应实物上，原标签撕下作废。`, '拆分完成', { confirmButtonText: '打印标签' })
      .then(() => router.push(`/labels?codes=${[...res.result.children, res.result.remainder_code].filter(Boolean).join(',')}`)).catch(() => {})
  }
}

async function deleteSingleLine(row) {
  const docHint = row.erp_doc_no ? `（关联金蝶单据：${row.erp_doc_no} #${row.erp_line_no || ''}）` : ''
  try {
    await ElMessageBox.confirm(
      `确认作为系统管理员强制删除领用行「${row.code}」（${row.material}，状态：${row.status_name}）${docHint}？删除后将级联清理其拆分子行、全部流转事件、物料码、退库分摊与关联待办且无法恢复！金蝶只读单据镜像将保留并释放原绑定与分摊、自动刷新对账（若关联单据已逐单关账或所在月份已关账，请再次确认风险）。`,
      '强制删除领用台账行',
      { type: 'warning', confirmButtonText: '确认删除' }
    )
  } catch { return }
  const res = await deleteLedgerLine(row.id)
  if (drawerOpen.value && drawerLineId.value === row.id) drawerOpen.value = false
  closeDeletedLineTabs([row.id])
  ElMessage.success(`已删除领用行 ${row.code}${formatCascadeHint(res)}`)
  await load()
}

async function batchRemoveLines() {
  const targets = selectedLines.value.filter(r => r.actions?.delete)
  if (!targets.length) return
  try {
    await ElMessageBox.confirm(
      `确认作为系统管理员强制批量删除已勾选的 ${targets.length} 条领用台账行？删除后将级联清理其拆分子行、全部流转事件、物料码、退库分摊与关联待办，保留金蝶只读单据镜像并释放原绑定与分摊、自动刷新对账（若含已逐单关账或已月末关账单据请谨慎确认）。删除后无法恢复！`,
      '批量删除领用行',
      { type: 'warning', confirmButtonText: '确认删除' }
    )
  } catch { return }
  batchDeleting.value = true
  try {
    const ids = targets.map(r => r.id)
    const res = await batchDeleteLedgerLines(ids)
    if (drawerOpen.value && ids.includes(drawerLineId.value)) drawerOpen.value = false
    closeDeletedLineTabs(ids)
    ElMessage.success(`已删除 ${res.deleted_lines} 条领用行${formatCascadeHint(res)}`)
    clearSelection()
    await load()
  } finally {
    batchDeleting.value = false
  }
}

useRefresh(load)
</script>

<style scoped>
.ledger-page { display: flex; flex-direction: column; gap: 12px; }
.ext-card {
  background: #fffdf8;
  border: 1px solid #f3d7a8;
  border-radius: var(--radius);
  padding: 10px 14px;
}
.ext-head {
  display: flex;
  align-items: center;
  gap: 8px;
  cursor: pointer;
  flex-wrap: wrap;
}
.ext-head .grow { flex: 1; }
.ext-dot { width: 7px; height: 7px; border-radius: 50%; background: #d9822b; flex: none; }
.ext-title { font-size: 13.5px; color: var(--ink); }
.ext-pill {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 18px;
  height: 18px;
  padding: 0 6px;
  border-radius: 9px;
  background: #fef3c7;
  color: var(--warn);
  font-size: 11.5px;
  font-weight: 700;
}
.ledger-page .page-head { margin-bottom: 0; }
.ledger-page .filter-bar { margin-bottom: 0; }
.ledger-page .table-card { margin-bottom: 0; }

/* 顶栏流程速查触发器 + 范围切换 */
.guide-trigger {
  display: inline-flex; align-items: center; gap: 4px;
  height: 24px; padding: 0 9px; border-radius: 12px;
  border: 1px solid #d4e3f8; background: #f2f7ff; color: var(--brand);
  font: inherit; font-size: 12px; font-weight: 500; cursor: pointer;
  transition: background .14s, border-color .14s;
}
.guide-trigger:hover { background: #e6f0ff; border-color: #9ec1f3; }

.scope-seg {
  display: inline-flex; padding: 2px; border: 1px solid #d7e0ec;
  border-radius: 7px; background: #fff;
}
.seg-btn {
  height: 26px; padding: 0 11px; border: 0; border-radius: 5px;
  background: none; color: #475569; font: inherit; font-size: 12.5px; cursor: pointer;
  transition: background .14s, color .14s;
}
.seg-btn:hover { color: var(--brand); }
.seg-btn.on { background: var(--brand); color: #fff; font-weight: 600; }

/* 交互式全生命周期流程条 */
.pipeline-card {
  background: #fff;
  border: 1px solid var(--line);
  border-radius: var(--radius);
  overflow: hidden;
}
.pipeline-track {
  display: flex;
  align-items: stretch;
  gap: 10px;
  padding: 12px 14px;
  overflow-x: auto;
}
.pipe-sep {
  width: 1px;
  background: var(--line);
  margin: 4px 0;
  flex: none;
}
.pipe-flow {
  flex: 1;
  min-width: 560px;
  display: flex;
  align-items: center;
  gap: 6px;
}
.pipe-arrow {
  color: #cbd5e1;
  flex: none;
}

.stage-node {
  flex: 1;
  min-width: 108px;
  display: flex;
  flex-direction: column;
  justify-content: center;
  gap: 4px;
  padding: 9px 11px;
  border: 1px solid var(--line);
  border-radius: 8px;
  background: #fafcff;
  text-align: left;
  font: inherit;
  cursor: pointer;
  transition: border-color .15s, background .15s, box-shadow .15s, transform .12s;
}
.stage-node:hover {
  border-color: #a8c7f0;
  background: #f3f8ff;
}
.stage-node.active {
  border-color: var(--brand);
  background: #eef5ff;
  box-shadow: 0 0 0 2px rgba(27, 101, 212, .12);
}

.stage-node.todo-node {
  flex: none;
  width: 150px;
  background: #f8fbff;
}
.stage-node.todo-node.has {
  border-color: #bfd7fb;
  background: #f0f6ff;
}
.stage-node.todo-node.active {
  border-color: var(--brand);
  background: #e6f0ff;
}

.stage-node.alert {
  flex: 0.9;
  border-style: dashed;
  background: #fffafa;
}
.stage-node.alert.has-alert {
  border-color: #fca5a5;
  background: #fef2f2;
}
.stage-node.alert.active {
  border-style: solid;
  border-color: #dc2626;
  background: #fee2e2;
  box-shadow: 0 0 0 2px rgba(220, 38, 38, .12);
}
.stage-node.tone-warning.active {
  border-color: #d97706;
  background: #fffbeb;
  box-shadow: 0 0 0 2px rgba(217, 119, 6, .12);
}
.stage-node.tone-success.active {
  border-color: #16a34a;
  background: #f0fdf4;
  box-shadow: 0 0 0 2px rgba(22, 163, 74, .12);
}

.sn-top {
  display: flex;
  align-items: center;
  gap: 6px;
  width: 100%;
}
.sn-step, .sn-alert-ic {
  width: 18px; height: 18px; border-radius: 50%; flex: none;
  display: grid; place-items: center; font-size: 11px; font-weight: 700;
  background: #e2e8f0; color: #475569;
}
.stage-node.active .sn-step { background: var(--brand); color: #fff; }
.stage-node.tone-warning.active .sn-step { background: #d97706; color: #fff; }
.stage-node.tone-success.active .sn-step { background: #16a34a; color: #fff; }
.sn-alert-ic { background: #fee2e2; color: #dc2626; }
.stage-node.has-alert .sn-alert-ic, .stage-node.alert.active .sn-alert-ic { background: #dc2626; color: #fff; }

.sn-tag.todo {
  font-size: 10.5px; font-weight: 600; padding: 1px 6px; border-radius: 9px;
  background: #dbeafe; color: #1d4ed8;
}
.sn-title {
  font-size: 13px; font-weight: 700; color: var(--ink);
  white-space: nowrap;
}
.sn-cnt {
  margin-left: auto;
  font-size: 17px; font-weight: 800; line-height: 1;
  color: var(--ink);
}
.sn-cnt.brand { color: var(--brand); }
.sn-cnt.warn { color: #b45309; }
.sn-cnt.danger { color: #dc2626; }
.sn-cnt.ok { color: #15803d; }
.sn-cnt.zero { color: #94a3b8; font-weight: 600; }
.sn-sub {
  font-size: 11.5px; color: var(--ink2);
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}

.pipe-summary {
  flex: none;
  display: flex;
  flex-direction: column;
  justify-content: center;
  gap: 5px;
  width: 122px;
}
.sum-pill {
  display: flex; align-items: center; justify-content: space-between;
  padding: 5px 9px; border-radius: 6px;
  border: 1px solid var(--line); background: #fff;
  color: #475569; font: inherit; font-size: 12px; cursor: pointer;
  transition: border-color .14s, background .14s, color .14s;
}
.sum-pill:hover { border-color: #a8c7f0; color: var(--brand); }
.sum-pill.active { border-color: var(--brand); background: #eef5ff; color: var(--brand); font-weight: 600; }

/* 动态阶段作业提示条 */
.stage-guide {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  padding: 9px 14px;
  border-top: 1px solid var(--line-soft);
  font-size: 12.5px;
  line-height: 1.5;
  background: #f8fafd;
  color: #475569;
}
.stage-guide .grow { flex: 1; min-width: 8px; }
.sg-dot { width: 7px; height: 7px; border-radius: 50%; flex: none; background: var(--brand); }
.sg-title { color: var(--ink); white-space: nowrap; }
.sg-text { color: #475569; }

.sg-primary { background: #f2f7ff; }
.sg-primary .sg-dot { background: var(--brand); }
.sg-primary .sg-title { color: #1e3a8a; }

.sg-warning { background: #fffbeb; }
.sg-warning .sg-dot { background: #d97706; }
.sg-warning .sg-title { color: #92400e; }

.sg-danger { background: #fef2f2; }
.sg-danger .sg-dot { background: #dc2626; }
.sg-danger .sg-title { color: #991b1b; }

.sg-success { background: #f2fdf5; }
.sg-success .sg-dot { background: #16a34a; }
.sg-success .sg-title { color: #166534; }

/* 子状态细筛胶囊 */
.sub-chips { display: inline-flex; flex-wrap: wrap; gap: 5px; }
.sub-chip {
  display: inline-flex; align-items: center; gap: 4px;
  height: 26px; padding: 0 9px; border-radius: 13px;
  border: 1px solid var(--line); background: #fff; color: #475569;
  font: inherit; font-size: 12px; cursor: pointer;
  transition: border-color .12s, background .12s, color .12s;
}
.sub-chip span { color: var(--ink3); font-size: 11px; }
.sub-chip:hover { border-color: #a8c7f0; color: var(--brand); }
.sub-chip.on { background: var(--brand); border-color: var(--brand); color: #fff; font-weight: 600; }
.sub-chip.on span { color: rgba(255, 255, 255, .85); }

/* 表格单元格排版（零胶合） */
.mat-top { display: flex; align-items: center; gap: 5px; min-width: 0; }
.mat-sub { display: flex; align-items: center; gap: 4px; font-size: 12px; min-width: 0; }
.code-link { color: var(--brand); font-weight: 500; flex: none; }
.sep { color: var(--ink3); }
.spec-txt { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }

.proj-top { display: flex; align-items: center; gap: 5px; min-width: 0; }
.cust-chip {
  font-size: 11px; padding: 0 5px; border-radius: 4px;
  background: #f1f5f9; color: #475569; border: 1px solid #e2e8f0;
  white-space: nowrap; flex: none;
}

.bal-cell { display: flex; flex-direction: column; gap: 4px; padding: 2px 0; }
.bal-nums { display: flex; align-items: baseline; justify-content: space-between; gap: 6px; font-size: 12.5px; }
.bal-money { font-size: 11px; }
.dist-hint { display: flex; gap: 6px; flex-wrap: wrap; font-size: 11px; color: var(--ink2); }

.holder-line { display: flex; align-items: center; gap: 5px; min-width: 0; }
.loc-chip {
  font-size: 11px; padding: 0 6px; border-radius: 4px;
  background: #f1f5f9; color: #475569;
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap; max-width: 92px;
}
.due-row { display: flex; align-items: center; gap: 5px; font-size: 12px; }
.due-badge { font-size: 11px; font-weight: 600; padding: 0 5px; border-radius: 4px; white-space: nowrap; }
.d-danger { background: #fee2e2; color: #b91c1c; }
.d-warning { background: #fef3c7; color: #b45309; }
.d-muted { color: var(--ink3); font-weight: 400; padding: 0; }

/* 核心列：当前阶段与下一步指引 */
.flow-cell { display: flex; flex-direction: column; gap: 4px; min-width: 0; }
.flow-tags { display: flex; align-items: center; flex-wrap: wrap; gap: 4px; }
.owner-badge {
  display: inline-flex; align-items: center; height: 20px; padding: 0 7px;
  border-radius: 10px; font-size: 11px; font-weight: 600;
  background: #eef2f7; color: #475569; white-space: nowrap;
}
.owner-badge.mine { background: #dbeafe; color: #1d4ed8; }
.owner-badge.crit { background: #fee2e2; color: #b91c1c; }
.owner-badge.done { background: #dcfce7; color: #166534; }

.next-line {
  font-size: 12px;
  color: #475569;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.nl-critical { color: #b91c1c; font-weight: 600; }
.nl-action { color: #1e40af; font-weight: 500; }
.nl-waiting { color: #92400e; }
.nl-done { color: var(--ink3); }

/* 操作列 */
.op-cell { display: inline-flex; align-items: center; gap: 5px; justify-content: flex-end; }
.more-ic-btn { padding: 5px 6px; }

/* 表格高亮提示行 */
:deep(.el-table .row-critical td) { background: #fff9f9; }
:deep(.el-table .row-mine td:first-child) { box-shadow: inset 3px 0 0 var(--brand); }
:deep(.el-table .row-critical td:first-child) { box-shadow: inset 3px 0 0 #dc2626; }

/* 空态引导 */
.empty-box { padding: 36px 16px; text-align: center; }
.empty-title { font-size: 14px; font-weight: 600; color: var(--ink); }
.empty-sub { font-size: 12.5px; color: var(--ink2); margin-top: 4px; }
.empty-acts { margin-top: 12px; display: flex; justify-content: center; gap: 8px; }

/* 流程速查浮层 */
.fg-wrap { display: flex; flex-direction: column; gap: 10px; }
.fg-head { display: flex; flex-direction: column; gap: 3px; padding-bottom: 8px; border-bottom: 1px solid var(--line); }
.fg-head b { font-size: 14px; color: var(--ink); }
.fg-list { display: flex; flex-direction: column; gap: 7px; }
.fg-row {
  display: grid;
  grid-template-columns: 165px 104px minmax(0, 1fr);
  gap: 8px;
  align-items: start;
  font-size: 12px;
  line-height: 1.5;
  padding-bottom: 6px;
  border-bottom: 1px dashed var(--line-soft);
}
.fg-row:last-child { border-bottom: 0; padding-bottom: 0; }
.fg-when { font-weight: 600; color: var(--ink); }
.fg-detail { color: #475569; }
</style>
<style>
.danger-item { color: #c0392b !important; }
</style>
