<template>
  <div class="ledger-shell">
    <!-- 1. 极简通栏顶行：标题 + 数据范围分段 + 帮助速查 | 业务主操作 -->
    <header class="ls-head">
      <div class="ls-head-left">
        <h2 class="ls-title">领用台账</h2>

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

        <el-popover placement="bottom-start" :width="560" trigger="click" popper-class="flow-guide-pop">
          <template #reference>
            <button type="button" class="icon-help-btn" title="流程与操作说明" aria-label="流程与操作说明">
              <el-icon :size="15"><QuestionFilled /></el-icon>
            </button>
          </template>
          <div class="fg-wrap">
            <div class="fg-head">
              <b>领用台账全生命周期与场景速查</b>
              <span class="muted">① 待签收 → ② 在制流转（超期标红） → ③ 退库核销（出入库作业）→ ④ 已结案</span>
            </div>
            <div class="fg-steps">
              <div class="fg-step"><b>1. 待签收</b><span>本人拍照签收</span></div>
              <div class="fg-step"><b>2. 在制流转</b><span>使用 · 暂存 · 转交</span></div>
              <div class="fg-step"><b>3. 退库核销</b><span>出入库作业匹配单据</span></div>
              <div class="fg-step"><b>4. 已结案</b><span>归零单齐闭环</span></div>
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

      <div class="ls-head-right">
        <el-button
          v-if="subStatus === 'S6' && canDispose"
          size="small"
          link
          type="warning"
          @click="router.push('/returns?view=pending')"
        >前往退库核销 ›</el-button>
        <el-button
          v-else-if="stage === 'S0'"
          size="small"
          link
          type="primary"
          @click="router.push('/scan')"
        >去扫码整单签收 ›</el-button>

        <button type="button" class="ghost-btn" @click="router.push('/scan')">
          <el-icon :size="14"><Camera /></el-icon>
          <span>扫码登记</span>
        </button>
        <el-button size="small" type="primary" @click="router.push('/apply')">
          <el-icon><Plus /></el-icon>新建申请
        </el-button>
        <el-tooltip content="刷新台账" placement="bottom">
          <button
            type="button"
            class="icon-btn"
            :disabled="loading"
            aria-label="刷新台账"
            @click="load"
          >
            <el-icon :size="14" :class="{ 'is-loading': loading }"><Refresh /></el-icon>
          </button>
        </el-tooltip>
      </div>
    </header>

    <!-- 2. 台账状态视图 + 搜索 + 折叠筛选面板 -->
    <div class="ls-bar">
      <nav class="view-tabs" role="tablist" aria-label="台账状态视图">
        <button
          v-for="v in viewTabs"
          :key="v.key"
          type="button"
          class="view-tab"
          :class="{ on: (subStatus === 'S6' ? 'S6' : stage) === v.key }"
          @click="selectStage(v.key)"
        >
          <span>{{ v.label }}</span>
          <span
            class="vt-cnt num"
            :class="{ danger: v.danger && counts[v.key] > 0 }"
          >{{ counts[v.key] }}</span>
        </button>
      </nav>

      <div class="bar-tools">
        <el-input
          v-model="q"
          size="small"
          placeholder="搜物料码 / 名称 / 规格 / 项目 / 单号"
          clearable
          class="search-inp"
        >
          <template #prefix><el-icon><Search /></el-icon></template>
        </el-input>

        <el-popover
          v-model:visible="filterPopOpen"
          placement="bottom-end"
          :width="296"
          trigger="click"
          popper-class="ledger-filter-pop"
        >
          <template #reference>
            <button
              type="button"
              class="filter-btn"
              :class="{ active: activeFacetCount > 0 }"
            >
              <el-icon :size="13"><Filter /></el-icon>
              <span>筛选<template v-if="activeFacetCount"> ({{ activeFacetCount }})</template></span>
            </button>
          </template>

          <div class="fp-body">
            <div class="fp-head">
              <b>筛选与排序</b>
              <el-button v-if="activeFacetCount > 0" link size="small" type="primary" @click="resetFacetFilters">重置</el-button>
            </div>

            <div class="fp-field">
              <label>研发项目</label>
              <el-select
                v-model="projectFilter"
                size="small"
                clearable
                filterable
                :teleported="false"
                placeholder="全部项目"
                style="width: 100%"
              >
                <el-option v-for="p in projectOptions" :key="p.code" :value="p.code" :label="p.label" />
              </el-select>
            </div>

            <div v-if="scope === 'visible'" class="fp-field">
              <label>当前持有人</label>
              <el-select
                v-model="holderFilter"
                size="small"
                clearable
                filterable
                :teleported="false"
                placeholder="全部持有人"
                style="width: 100%"
              >
                <el-option v-for="h in holderOptions" :key="h" :value="h" :label="h" />
              </el-select>
            </div>

            <div class="fp-field">
              <label>状态细项</label>
              <el-select
                v-model="subStatus"
                size="small"
                clearable
                :teleported="false"
                placeholder="不限状态"
                style="width: 100%"
              >
                <el-option value="in_use" label="在制流转（不含待签与超期）" />
                <el-option
                  v-for="sf in subStatusOptions"
                  :key="sf.key"
                  :value="sf.key"
                  :label="sf.label"
                />
                <el-option value="S6" :label="`退库待核销 (${counts.S6})`" />
              </el-select>
            </div>

            <div class="fp-check">
              <el-checkbox v-model="onlyMineAction" size="small">仅看需我操作的台账行</el-checkbox>
            </div>

            <div class="fp-field">
              <label>排序方式</label>
              <el-select
                v-model="sortBy"
                size="small"
                :teleported="false"
                style="width: 100%"
              >
                <el-option value="priority" label="按紧急程度优先" />
                <el-option value="due" label="按预计归还日最近" />
                <el-option value="amount" label="按结存金额降序" />
              </el-select>
            </div>

            <div class="fp-foot">
              <el-button size="small" type="primary" @click="filterPopOpen = false">完成</el-button>
            </div>
          </div>
        </el-popover>
      </div>
    </div>

    <!-- 条件激活标签带（仅存在附加筛选条件时展示） -->
    <div v-if="activeFacetCount > 0" class="active-chips-bar">
      <span class="ac-label">筛选条件</span>
      <span v-if="projectFilter" class="ac-chip">
        项目 {{ projectFilter }}
        <button type="button" @click="projectFilter = ''">×</button>
      </span>
      <span v-if="scope === 'visible' && holderFilter" class="ac-chip">
        持有人 {{ holderFilter }}
        <button type="button" @click="holderFilter = ''">×</button>
      </span>
      <span v-if="subStatus" class="ac-chip">
        {{ subStatusLabel(subStatus) }}
        <button type="button" @click="subStatus = ''">×</button>
      </span>
      <span v-if="onlyMineAction" class="ac-chip primary">
        仅看需我操作
        <button type="button" @click="onlyMineAction = false">×</button>
      </span>
      <span v-if="sortBy !== 'priority'" class="ac-chip">
        {{ sortBy === 'due' ? '归还日优先' : '结存金额降序' }}
        <button type="button" @click="sortBy = 'priority'">×</button>
      </span>
      <button type="button" class="ac-clear" @click="resetLocalFilters">清除全部</button>
    </div>

    <!-- 外部受让待认领（仅存在待指派记录且具备指派权限时展示） -->
    <TodoFocus v-if="extEventId && !loading" label="外部受让记录" :found="!!visibleTransfers.length"
      :target="{ path: '/ledger', query: { ext: '1' } }" />
    <section v-if="visibleTransfers.length" class="ext-strip">
      <div class="ext-head" @click="extExpanded = !extExpanded">
        <span class="ext-dot" />
        <b class="ext-title">外部受让待认领</b>
        <span class="ext-pill num">{{ visibleTransfers.length }}</span>
        <span class="muted">持有人转交给了通讯录外人员，请指派系统账号承接确认</span>
        <span class="grow" />
        <el-button link size="small" type="primary">{{ extExpanded ? '收起' : '展开处理' }}</el-button>
      </div>
      <div v-show="extExpanded" class="ext-table-box">
        <el-table :data="visibleTransfers" size="small">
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
      </div>
    </section>

    <!-- 管理员批量操作内嵌条 -->
    <div v-if="isAdmin() && selectedLines.length" class="batch-strip">
      <span>已选择 <b class="num">{{ selectedLines.length }}</b> 条领用台账行</span>
      <span class="grow" />
      <el-button size="small" @click="clearSelection">取消选择</el-button>
      <el-button type="danger" size="small" :loading="batchDeleting" @click="batchRemoveLines">批量删除所选领用行</el-button>
    </div>

    <!-- 3. 极净单行高扫数据表（44px 黄金行高，零长句与彩虹按钮噪音） -->
    <div class="ls-table-wrap" v-loading="loading">
      <el-table
        ref="tableRef"
        :data="pagedRows"
        row-key="id"
        height="100%"
        :row-class-name="rowClassName"
        class="ledger-table"
        style="width: 100%; cursor: pointer"
        @row-click="onTableRowClick"
        @selection-change="onSelectionChange"
      >
        <el-table-column v-if="isAdmin()" type="selection" width="40" />

        <template #empty>
          <div class="empty-box">
            <div class="empty-ic">
              <el-icon :size="20"><Box /></el-icon>
            </div>
            <div class="empty-title">{{ emptyHint.title }}</div>
            <div class="empty-sub">{{ emptyHint.sub }}</div>
            <div class="empty-acts">
              <el-button v-if="hasActiveLocalFilter" size="small" @click="resetLocalFilters">清空筛选条件</el-button>
              <el-button
                v-if="scope === 'mine' && !hasActiveLocalFilter && counts.all === 0"
                size="small"
                type="primary"
                plain
                @click="switchScope('visible')"
              >切换查看「可见范围」</el-button>
              <el-button
                v-else-if="stage !== 'all' && counts.all > 0"
                size="small"
                plain
                @click="selectStage('all')"
              >查看全部台账 ({{ counts.all }})</el-button>
              <el-button
                v-if="!hasActiveLocalFilter"
                size="small"
                type="primary"
                @click="router.push('/apply')"
              >新建申请</el-button>
            </div>
          </div>
        </template>

        <!-- 列 1：物料码 -->
        <el-table-column label="物料码" width="144">
          <template #default="{ row }">
            <div class="code-cell">
              <router-link :to="`/line/${row.id}`" class="mono code-link" @click.stop>{{ row.code }}</router-link>
              <button
                type="button"
                class="copy-mini"
                title="复制物料码"
                @click.stop="copyCode(row.code)"
              >
                <el-icon :size="12"><CopyDocument /></el-icon>
              </button>
            </div>
          </template>
        </el-table-column>

        <!-- 列 2：物料名称与规格（严格单行，悬停看全称/编码/规格） -->
        <el-table-column label="物料名称与规格" min-width="240">
          <template #default="{ row }">
            <div
              class="mat-line"
              :title="[row.material, row.material_code, row.spec].filter(Boolean).join(' · ')"
            >
              <span class="mat-name">{{ row.material }}</span>
              <span v-if="row.locked" class="micro-tag danger">锁定</span>
              <span v-if="row.long_cycle" class="micro-tag">长周期</span>
              <span v-if="row.level === 2" class="micro-tag">子行</span>
              <span v-if="row.spec || row.material_code" class="mat-spec">
                {{ row.spec || row.material_code }}
              </span>
            </div>
          </template>
        </el-table-column>

        <!-- 待签收按申请和出库单追溯，其他阶段按项目和期限跟进。 -->
        <el-table-column :label="trackingSignatures ? '申请号' : '项目'" :width="trackingSignatures ? 166 : 142" show-overflow-tooltip>
          <template #default="{ row }">
            <template v-if="trackingSignatures">
              <router-link v-if="row.requisition_id" :to="`/req/${row.requisition_id}`" class="mono" @click.stop>
                {{ row.requisition_no }}
              </router-link>
              <span v-else class="muted">—</span>
            </template>
            <span
              v-else
              class="mono proj-txt"
              :title="[row.project, row.project_name, row.customer_code ? `客户 ${row.customer_code}` : '', row.erp_doc_no].filter(Boolean).join(' · ')"
            >{{ row.project || '—' }}</span>
          </template>
        </el-table-column>

        <!-- 列 4：持有人 -->
        <el-table-column label="持有人" width="104" show-overflow-tooltip>
          <template #default="{ row }">
            <span class="holder-txt" :title="row.location ? `${row.holder} · ${row.location}` : row.holder">
              {{ row.holder || '—' }}
            </span>
          </template>
        </el-table-column>

        <!-- 列 5：结存 / 初始（右对齐等宽数字，悬停展示完整去向构成） -->
        <el-table-column :label="trackingSignatures ? '领用数量' : '结存 / 初始'" :width="trackingSignatures ? 96 : 132" align="right">
          <template #default="{ row }">
            <span v-if="trackingSignatures" class="num">{{ row.qty }} {{ row.unit }}</span>
            <el-tooltip v-else placement="top" :show-after="160">
              <template #content>
                <div class="bal-tip-content">
                  <div>初始领用：{{ row.qty }} {{ row.unit }}</div>
                  <div>正常耗用：{{ row.consumed }} {{ row.unit }}</div>
                  <div>损耗：{{ row.loss }} {{ row.unit }}</div>
                  <div v-if="+(row.split_out || 0)">拆出：{{ row.split_out }} {{ row.unit }}</div>
                  <div>退库：{{ row.returned }} {{ row.unit }}<template v-if="+(row.return_pending || 0)">（待挂单 {{ row.return_pending }}）</template></div>
                  <div>报废：{{ row.scrapped }} {{ row.unit }}<template v-if="+(row.scrap_pending || 0)">（待挂单 {{ row.scrap_pending }}）</template></div>
                  <div class="bal-tip-foot">当前结存：{{ row.balance }} {{ row.unit }}（¥{{ fmtMoney(row.balance_amount) }}）</div>
                </div>
              </template>
              <span class="qty-inline num">
                <b :class="{ zero: +row.balance <= 0 }">{{ row.balance }}</b>
                <span class="qty-dim"> / {{ row.qty }} {{ row.unit }}</span>
              </span>
            </el-tooltip>
          </template>
        </el-table-column>

        <!-- 列 6：到期（单行极简日期与超期/临期色标） -->
        <el-table-column :label="trackingSignatures ? '出库单 / 行号' : '到期'" :width="trackingSignatures ? 162 : 118" show-overflow-tooltip>
          <template #default="{ row }">
            <template v-if="trackingSignatures">
              <router-link v-if="row.erp_doc_no && hasPerm('erp:view')" class="mono" :to="{ path: '/erp', query: { q: row.erp_doc_no, exact: '1' } }" @click.stop>{{ row.erp_doc_no }}</router-link>
              <span v-else class="mono">{{ row.erp_doc_no || '—' }}</span>
              <span v-if="row.erp_line_no" class="muted"> #{{ row.erp_line_no }}</span>
            </template>
            <span
              v-else
              class="due-inline num"
              :class="`due-${row._dueBrief.tone}`"
              :title="row.due_date ? `预计归还日：${row.due_date}` : '未设置预计归还日'"
            >{{ row._dueBrief.text }}</span>
          </template>
        </el-table-column>

        <!-- 列 7：状态（极简圆点状态，悬停提示责任人与下一步指引） -->
        <el-table-column label="状态" width="118">
          <template #default="{ row }">
            <el-tooltip placement="top" :show-after="160">
              <template #content>
                <div class="st-tip">
                  <div class="st-tip-owner">{{ row._flow.ownerLabel }}</div>
                  <div>{{ row._flow.shortNext }}</div>
                </div>
              </template>
              <span class="status-dot-cell" :class="`st-${row._dotStatus.tone}`">
                <i class="st-dot" />
                <span class="st-lbl">{{ row._dotStatus.label }}</span>
              </span>
            </el-tooltip>
          </template>
        </el-table-column>

        <!-- 列 8：清爽文字链主操作 + 更多操作菜单 -->
        <el-table-column label="操作" width="114" fixed="right" align="right">
          <template #default="{ row }">
            <div class="op-cell" @click.stop>
              <router-link
                v-if="trackingSignatures && row.requisition_id && (!row._flow.primaryAction || row._flow.primaryAction.key === 'unbind')"
                class="op-link op-primary"
                :to="`/req/${row.requisition_id}`"
              >绑定明细</router-link>
              <button
                v-else-if="row._flow.primaryAction"
                type="button"
                class="op-link"
                :class="`op-${row._flow.primaryAction.type || 'primary'}`"
                @click="runRowAction(row, row._flow.primaryAction.key, row._flow.primaryAction)"
              >{{ row._flow.primaryAction.label }}</button>
              <button
                v-else
                type="button"
                class="op-link op-muted"
                @click="openDrawer(row)"
              >查看</button>

              <el-dropdown trigger="click" placement="bottom-end" @command="cmd => runRowAction(row, cmd)">
                <button type="button" class="more-ic-btn" title="更多操作" aria-label="更多操作">
                  <el-icon :size="14"><MoreFilled /></el-icon>
                </button>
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

    <!-- 4. 极薄底部状态与分页条 -->
    <footer class="ls-foot">
      <div class="foot-stat num">
        共 <b>{{ filteredRows.length }}</b> 条
        <template v-if="filteredBalanceAmount > 0">
          <span class="foot-sep">·</span>
          结存总额 <b>¥{{ fmtMoney(filteredBalanceAmount) }}</b>
        </template>
      </div>
      <div class="foot-right">
        <el-pagination
          v-if="filteredRows.length > pageSize"
          v-model:current-page="page"
          v-model:page-size="pageSize"
          :total="filteredRows.length"
          :page-sizes="[20, 50, 100]"
          size="small"
          layout="sizes, prev, pager, next"
          background
        />
        <span v-else class="foot-hint">点击任意行打开右侧详情与完整操作</span>
      </div>
    </footer>

    <!-- 右侧速览与快速办理抽屉 -->
    <LineQuickDrawer
      v-model="drawerOpen"
      :line-id="drawerLineId"
      :initial-line="drawerInitialLine"
      @updated="onDrawerUpdated"
      @unbind="unbindLine"
    />

    <!-- 列表页直接发起登记操作弹窗（不离开当前筛选与位置） -->
    <LineOps v-if="opTarget" ref="inlineOps" :line="opTarget" @done="onInlineOpDone" />
  </div>
</template>

<script setup>
import { computed, inject, nextTick, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api } from '../api'
import { batchDeleteLedgerLines, deleteLedgerLine, formatCascadeHint } from '../apis/requisitions'
import { useIssueUnbind } from '../useIssueUnbind'
import { hasActiveBalance } from '../dashboardMetrics'
import { hasPerm, isAdmin, store } from '../store'
import { closeTab, findTab } from '../tabs'
import { fmtMoney } from '../utils'
import { useRefresh } from '../useRefresh'
import TodoFocus from '../components/TodoFocus.vue'
import { businessId } from '../todoLink'
import {
  IN_USE_SUBFILTERS,
  SCENARIO_CHEATSHEET,
  buildActionGroups,
  compareLedgerRows,
  describeLineFlow,
  stageKeyOf
} from '../ledgerFlow'
import LineOps from '../components/LineOps.vue'
import LineQuickDrawer from '../components/ledger/LineQuickDrawer.vue'
import RemoteSelect from '../components/RemoteSelect.vue'

const route = useRoute()
const router = useRouter()

const loading = ref(false)
const rawRows = ref([])
const extTransfers = ref([])
const refreshCounts = inject('refreshTodoCounts', () => {})
const extEventId = computed(() => route.query.ext === '1' && hasPerm('transfer:assign') && businessId(route.query.event))
const visibleTransfers = computed(() => extEventId.value
  ? extTransfers.value.filter(row => row.event_id === extEventId.value) : extTransfers.value)
const extAssign = reactive({})
const extExpanded = ref(route.query.ext === '1')

const scope = ref(route.query.scope === 'mine' ? 'mine' : 'visible')
const stage = ref('all') // all | active | S0 | S5 | S7
const trackingSignatures = computed(() => stage.value === 'S0')
const subStatus = ref('') // '' | in_use | S1 | S2 | S3 | S4 | S6 | due_soon
const onlyMineAction = ref(false)
const projectFilter = ref('')
const holderFilter = ref('')
const q = ref('')
const sortBy = ref('priority') // priority | due | amount
const filterPopOpen = ref(false)

const page = ref(1)
const pageSize = ref(50)

// Quick drawer state
const drawerOpen = ref(false)
const drawerLineId = ref(null)
const drawerInitialLine = ref(null)
const { unbindLine } = useIssueUnbind(load, () => { drawerOpen.value = false })

// Inline LineOps state
const opTarget = ref(null)
const inlineOps = ref(null)
const tableRef = ref(null)
const selectedLines = ref([])
const batchDeleting = ref(false)

const canDispose = computed(() => hasPerm('disposal:allocate') || hasPerm('disposal:view'))
const subStatusOptions = IN_USE_SUBFILTERS.filter(sf => sf.key)

const viewTabs = [
  { key: 'all', label: '全部' },
  { key: 'active', label: '在制结存' },
  { key: 'S0', label: '待签收' },
  { key: 'S5', label: '超期', danger: true },
  { key: 'S6', label: '退库待核销' },
  { key: 'S7', label: '已结案' }
]

function applyRouteQuery(query) {
  if (query.from === 'dashboard') {
    // 仅本次从看板进入时清掉旧筛选和翻页。普通切回页签不重复清空。
    resetLocalFilters()
    page.value = 1
    router.replace({ path: '/ledger', query: { ...query, from: undefined } })
  } else if (query.status === 'S0') {
    projectFilter.value = ''
    holderFilter.value = ''
    q.value = ''
  }
  if (query.scope === 'mine' || query.scope === 'visible') {
    scope.value = query.scope
  }
  if (typeof query.project === 'string') {
    projectFilter.value = query.project
  }
  if (typeof query.holder === 'string') {
    holderFilter.value = query.holder
  }
  if (typeof query.q === 'string') q.value = query.q
  const st = typeof query.status === 'string' ? query.status : undefined
  if (st === undefined) return
  subStatus.value = ''
  onlyMineAction.value = false
  if (st === '' || st === 'all') {
    stage.value = 'all'
  } else if (st === 'active') {
    stage.value = 'active'
  } else if (st === 'todo' || st === 'action') {
    stage.value = 'all'
    onlyMineAction.value = true
  } else if (['S0', 'S5', 'S7'].includes(st)) {
    stage.value = st
  } else if (st === 'S6') {
    stage.value = 'all'
    subStatus.value = 'S6'
  } else if (st === 'in_use') {
    stage.value = 'active'
    subStatus.value = 'in_use'
  } else if (['S1', 'S2', 'S3', 'S4'].includes(st)) {
    stage.value = 'active'
    subStatus.value = st
  }
}

applyRouteQuery(route.query)

watch(() => route.fullPath, (_, previous) => {
  if (route.path !== '/ledger') return
  const beforeScope = scope.value
  applyRouteQuery(route.query)
  // 从其他页签进入时 useRefresh 会按新范围取数。
  if (previous.split('?')[0] === '/ledger' && scope.value !== beforeScope) load()
})

const currentYear = String(new Date().getFullYear())
function shortDate(dateStr) {
  if (!dateStr) return '—'
  if (dateStr.startsWith(`${currentYear}-`)) return dateStr.slice(5)
  return dateStr
}

function buildDueBrief(row) {
  if (!row?.due_date) return { text: '—', tone: 'muted' }
  if (['S6', 'S7', 'VOID'].includes(row.status)) {
    return { text: shortDate(row.due_date), tone: 'muted' }
  }
  const d = row.days_to_due
  if (typeof d === 'number' && !Number.isNaN(d)) {
    if (d < 0) return { text: `超期 ${Math.abs(d)} 天`, tone: 'danger' }
    if (d === 0) return { text: '今日到期', tone: 'warning' }
    if (d <= 7) return { text: `${shortDate(row.due_date)} · 剩${d}天`, tone: 'warning' }
    return { text: shortDate(row.due_date), tone: 'normal' }
  }
  return { text: shortDate(row.due_date), tone: row.overdue ? 'danger' : 'normal' }
}

function buildDotStatus(row) {
  if (row.locked) return { label: '已锁定', tone: 'danger' }
  if (row.status === 'VOID') return { label: '已作废', tone: 'muted' }
  if (row.status === 'S5') return { label: '超期未结案', tone: 'danger' }
  if (row.status === 'S0') {
    if (row.erp_cancel_status === 'B') return { label: '金蝶已作废', tone: 'danger' }
    if (row.erp_approved === false) return { label: '金蝶未审核', tone: 'warning' }
    return { label: '待签收', tone: 'warning' }
  }
  if (row.pending_transfer) {
    return {
      label: row.actions?.confirm_transfer ? '待确认转交' : '转交待确认',
      tone: 'warning'
    }
  }
  if ((row.lab_pending_count || 0) > 0) return { label: '待填实验', tone: 'warning' }
  if (row.status === 'S6') return { label: '退库待核销', tone: 'orange' }
  if (row.status === 'S7') return { label: '已结案', tone: 'success' }
  if (row.status === 'S3') return { label: row.out_dest ? '外出中' : 'WIP 暂存', tone: 'indigo' }
  if (row.status === 'S1') return { label: '未使用', tone: 'primary' }
  if (row.status === 'S4') return { label: '已转交', tone: 'primary' }
  return { label: row.status_name || '使用中', tone: 'primary' }
}

const enrichedRows = computed(() => {
  const user = store.user
  return rawRows.value.map(r => ({
    ...r,
    _flow: describeLineFlow(r, user, hasPerm),
    _dueBrief: buildDueBrief(r),
    _dotStatus: buildDotStatus(r),
    _stage: stageKeyOf(r)
  }))
})

const counts = computed(() => {
  const c = { S0: 0, in_use: 0, S5: 0, S6: 0, S7: 0, active: 0, all: enrichedRows.value.length }
  for (const r of enrichedRows.value) {
    if (hasActiveBalance(r)) c.active += 1
    if (r._stage === 'S0') c.S0 += 1
    else if (r._stage === 'in_use') c.in_use += 1
    else if (r._stage === 'S5') c.S5 += 1
    else if (r._stage === 'S6') c.S6 += 1
    else if (r._stage === 'S7') c.S7 += 1
  }
  return c
})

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

const activeFacetCount = computed(() => {
  let n = 0
  if (projectFilter.value) n += 1
  if (scope.value === 'visible' && holderFilter.value) n += 1
  if (subStatus.value) n += 1
  if (onlyMineAction.value) n += 1
  if (sortBy.value !== 'priority') n += 1
  return n
})

const hasActiveLocalFilter = computed(() => Boolean(activeFacetCount.value > 0 || q.value.trim()))

function subStatusLabel(key) {
  if (key === 'in_use') return '在制流转'
  if (key === 'S6') return '退库待核销'
  return subStatusOptions.find(x => x.key === key)?.label || key
}

const filteredRows = computed(() => {
  let list = enrichedRows.value
  if (subStatus.value === 'S6') {
    list = list.filter(r => r._stage === 'S6')
  } else if (stage.value === 'active') {
    list = list.filter(hasActiveBalance)
  } else if (stage.value !== 'all') {
    list = list.filter(r => r._stage === stage.value)
  }

  if (onlyMineAction.value) {
    list = list.filter(r => r._flow.needsMyAction)
  }

  if (subStatus.value === 'in_use') {
    list = list.filter(r => r._stage === 'in_use')
  } else if (subStatus.value === 'due_soon') {
    list = list.filter(r => !['S5', 'S6', 'S7', 'VOID'].includes(r.status) && typeof r.days_to_due === 'number' && r.days_to_due >= 0 && r.days_to_due <= 7)
  } else if (subStatus.value && subStatus.value !== 'S6') {
    list = list.filter(r => r.status === subStatus.value)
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

  const sorted = [...list]
  if (sortBy.value === 'due') {
    sorted.sort((a, b) => {
      const da = typeof a.days_to_due === 'number' ? a.days_to_due : 9999
      const db = typeof b.days_to_due === 'number' ? b.days_to_due : 9999
      return da !== db ? da - db : compareLedgerRows(a, b)
    })
  } else if (sortBy.value === 'amount') {
    sorted.sort((a, b) => (Number(b.balance_amount) || 0) - (Number(a.balance_amount) || 0))
  } else {
    sorted.sort(compareLedgerRows)
  }
  return sorted
})

const pagedRows = computed(() => {
  const start = (page.value - 1) * pageSize.value
  return filteredRows.value.slice(start, start + pageSize.value)
})

const filteredBalanceAmount = computed(() =>
  filteredRows.value.reduce((sum, r) => sum + (Number(r.balance_amount) || 0), 0)
)

watch([stage, scope, subStatus, onlyMineAction, projectFilter, holderFilter, q, sortBy, pageSize], () => {
  page.value = 1
})

const emptyHint = computed(() => {
  if (hasActiveLocalFilter.value) {
    return { title: '没有匹配的领用台账', sub: '可清空筛选或搜索条件后重试' }
  }
  if (scope.value === 'mine' && counts.value.all === 0) {
    return { title: '您名下暂无领用台账', sub: '可切换查看「可见范围」中的团队台账，或发起新的领料申请' }
  }
  const map = {
    S0: { title: '当前没有待签收的领用行', sub: '领料对账员在「出入库作业 → 出库配单」绑定金蝶领料单后将出现在此处' },
    S5: { title: '当前没有超期未结案的物料', sub: '继续保持按期登记使用或退库结案' },
    S7: { title: '暂无已结案的历史台账', sub: '结存归零且单据齐全的物料会自动归档至此' }
  }
  return map[stage.value] || { title: '暂无符合条件的领用台账', sub: '提交领料申请并经审核配单后将生成领用台账' }
})

function rowClassName({ row }) {
  if (row.locked || row.status === 'S5') return 'row-critical'
  if (row._flow.needsMyAction) return 'row-mine'
  return ''
}

function selectStage(key) {
  if (key === 'S6') {
    stage.value = 'all'
    subStatus.value = 'S6'
    return
  }
  stage.value = key
  if (subStatus.value === 'S6' || (key !== 'active' && key !== 'all' && subStatus.value)) {
    subStatus.value = ''
  }
}

function switchScope(val) {
  if (scope.value === val) return
  scope.value = val
  if (val === 'mine') holderFilter.value = ''
  load()
}

function resetFacetFilters() {
  projectFilter.value = ''
  holderFilter.value = ''
  subStatus.value = ''
  onlyMineAction.value = false
  sortBy.value = 'priority'
}

function resetLocalFilters() {
  resetFacetFilters()
  q.value = ''
  filterPopOpen.value = false
}

async function copyCode(code) {
  try {
    await navigator.clipboard.writeText(code)
    ElMessage.success(`已复制物料码 ${code}`)
  } catch {
    ElMessage.info(code)
  }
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
  refreshCounts()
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
    return router.push(act?.route || '/returns?view=pending')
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
  if (key === 'unbind') return unbindLine(row)
  if (key === 'delete') {
    return deleteSingleLine(row)
  }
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
/* 一体化极净通栏主画布（零卡片套娃，首屏空间全量留给数据表） */
.ledger-shell {
  flex: 1;
  min-height: 0;
  min-width: 0;
  height: 100%;
  width: 100%;
  display: flex;
  flex-direction: column;
  background: var(--surface);
  border: 1px solid var(--line);
  border-radius: var(--radius);
  overflow: hidden;
}

/* 1. 极薄顶行（48px） */
.ls-head {
  flex: none;
  min-height: 48px;
  padding: 0 18px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  border-bottom: 1px solid #eef1f5;
  background: var(--surface);
}
.ls-head-left {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}
.ls-title {
  margin: 0;
  font-size: 16px;
  font-weight: 600;
  color: #111827;
  line-height: 1.3;
  white-space: nowrap;
}

.scope-seg {
  display: inline-flex;
  padding: 2px;
  border-radius: 7px;
  background: #f3f4f6;
}
.seg-btn {
  height: 24px;
  padding: 0 10px;
  border: 0;
  border-radius: 5px;
  background: transparent;
  color: #6b7280;
  font: inherit;
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
  transition: background .14s, color .14s, box-shadow .14s;
  white-space: nowrap;
}
.seg-btn:hover { color: #111827; }
.seg-btn.on {
  background: #ffffff;
  color: #111827;
  font-weight: 600;
  box-shadow: 0 1px 2px rgba(15, 23, 42, .08);
}

.icon-help-btn,
.icon-btn {
  width: 28px;
  height: 28px;
  padding: 0;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: #9ca3af;
  display: grid;
  place-items: center;
  cursor: pointer;
  transition: background .14s, color .14s;
}
.icon-help-btn:hover,
.icon-btn:hover {
  background: #f3f4f6;
  color: var(--brand);
}
.icon-btn:disabled { opacity: .5; cursor: not-allowed; }

.ls-head-right {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}
.ghost-btn {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 28px;
  padding: 0 10px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: #374151;
  font: inherit;
  font-size: 12.5px;
  font-weight: 500;
  cursor: pointer;
  transition: background .14s, color .14s;
}
.ghost-btn:hover {
  background: #f3f4f6;
  color: #111827;
}

/* 2. 轻量下划线视图栏 + 搜索 + 筛选按钮行（44px） */
.ls-bar {
  flex: none;
  padding: 0 18px;
  min-height: 44px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  border-bottom: 1px solid #eef1f5;
  background: #fcfcfd;
}
.view-tabs {
  display: flex;
  align-items: center;
  gap: 4px;
  height: 44px;
  margin-bottom: -1px;
  overflow-x: auto;
  scrollbar-width: none;
}
.view-tabs::-webkit-scrollbar { display: none; }

.view-tab {
  position: relative;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 100%;
  padding: 0 11px;
  border: 0;
  background: transparent;
  color: #6b7280;
  font: inherit;
  font-size: 13px;
  font-weight: 500;
  white-space: nowrap;
  cursor: pointer;
  transition: color .14s;
}
.view-tab:hover { color: #111827; }
.view-tab.on {
  color: var(--brand);
  font-weight: 600;
}
.view-tab.on::after {
  content: '';
  position: absolute;
  left: 10px;
  right: 10px;
  bottom: 0;
  height: 2px;
  border-radius: 2px;
  background: var(--brand);
}
.vt-cnt {
  font-size: 12px;
  color: #9ca3af;
  font-weight: 500;
}
.vt-cnt.danger { color: #dc2626; font-weight: 600; }
.view-tab.on .vt-cnt { color: var(--brand); }

.bar-tools {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 0;
  flex-shrink: 0;
}
.search-inp {
  width: 224px;
}
.filter-btn {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 28px;
  padding: 0 10px;
  border: 1px solid #dde3ec;
  border-radius: 6px;
  background: #ffffff;
  color: #4b5563;
  font: inherit;
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
  transition: border-color .14s, background .14s, color .14s;
}
.filter-btn:hover {
  border-color: #b5c2d4;
  color: #111827;
}
.filter-btn.active {
  border-color: #93c5fd;
  background: #eef5ff;
  color: var(--brand);
  font-weight: 600;
}

/* 激活条件标签带 */
.active-chips-bar {
  flex: none;
  padding: 6px 18px;
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  border-bottom: 1px solid #eef1f5;
  background: #f9fafb;
  font-size: 12px;
}
.ac-label { color: #9ca3af; margin-right: 2px; }
.ac-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 22px;
  padding: 0 8px;
  border-radius: 4px;
  background: #eef2f7;
  color: #374151;
}
.ac-chip.primary {
  background: #eef5ff;
  color: var(--brand);
}
.ac-chip button {
  border: 0;
  background: none;
  padding: 0;
  color: inherit;
  opacity: .7;
  font: inherit;
  cursor: pointer;
  line-height: 1;
}
.ac-chip button:hover { opacity: 1; }
.ac-clear {
  border: 0;
  background: none;
  padding: 0 4px;
  color: var(--brand);
  font: inherit;
  font-size: 12px;
  cursor: pointer;
}
.ac-clear:hover { text-decoration: underline; }

/* 外部受让待认领内嵌条 */
.ext-strip {
  flex: none;
  background: #fffdf6;
  border-bottom: 1px solid #f3dfb8;
  padding: 8px 18px;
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
.ext-title { font-size: 12.5px; color: #111827; }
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
.ext-table-box {
  margin-top: 8px;
  border: 1px solid #f0e1c2;
  border-radius: 6px;
  overflow: hidden;
}

/* 批量操作内嵌条 */
.batch-strip {
  flex: none;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 7px 18px;
  background: #f0f6ff;
  border-bottom: 1px solid #cfe0fb;
  font-size: 12.5px;
  color: #111827;
}
.batch-strip .grow { flex: 1; }

/* 3. 极净单行数据表 */
.ls-table-wrap {
  flex: 1;
  min-height: 0;
  overflow: hidden;
}
.ledger-table {
  --el-table-header-bg-color: #fafbfc;
  --el-table-header-text-color: #6b7280;
  --el-table-row-hover-bg-color: #f8fafd;
  --el-table-border-color: #f1f3f6;
}
.ledger-table :deep(th.el-table__cell) {
  padding: 8px 0;
  font-size: 12px;
  font-weight: 500;
}
.ledger-table :deep(td.el-table__cell) {
  padding: 9px 0;
}
.ledger-table :deep(.el-table__inner-wrapper::before) {
  display: none;
}
.ledger-table :deep(.row-critical td) {
  background: #fffbfb;
}
.ledger-table :deep(.row-mine td:first-child) {
  box-shadow: inset 2px 0 0 var(--brand);
}
.ledger-table :deep(.row-critical td:first-child) {
  box-shadow: inset 2px 0 0 #dc2626;
}

.code-cell {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  min-width: 0;
}
.code-link {
  color: #374151;
  font-size: 12.5px;
  font-weight: 500;
  text-decoration: none;
}
.code-link:hover {
  color: var(--brand);
  text-decoration: underline;
}
.copy-mini {
  border: 0;
  background: none;
  padding: 2px;
  color: #9ca3af;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  opacity: 0;
  transition: opacity .12s, color .12s;
}
.ledger-table :deep(tr:hover) .copy-mini { opacity: 1; }
.copy-mini:hover { color: var(--brand); }

.mat-line {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  white-space: nowrap;
}
.mat-name {
  font-size: 13px;
  font-weight: 500;
  color: #111827;
  flex-shrink: 0;
  max-width: 60%;
  overflow: hidden;
  text-overflow: ellipsis;
}
.mat-spec {
  font-size: 12px;
  color: #9ca3af;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
}
.micro-tag {
  flex: none;
  font-size: 11px;
  line-height: 18px;
  padding: 0 5px;
  border-radius: 4px;
  background: #f3f4f6;
  color: #4b5563;
}
.micro-tag.danger {
  background: #fee2e2;
  color: #b91c1c;
  font-weight: 600;
}

.proj-txt {
  font-size: 12.5px;
  color: #4b5563;
}
.holder-txt {
  font-size: 12.5px;
  color: #374151;
}

.qty-inline {
  font-size: 12.5px;
  white-space: nowrap;
}
.qty-inline b {
  font-weight: 600;
  color: #111827;
}
.qty-inline b.zero {
  color: #9ca3af;
  font-weight: 500;
}
.qty-dim {
  color: #9ca3af;
  font-size: 12px;
}

.bal-tip-content {
  line-height: 1.65;
  font-size: 12px;
}
.bal-tip-foot {
  margin-top: 4px;
  padding-top: 4px;
  border-top: 1px solid rgba(255, 255, 255, .15);
  font-weight: 600;
}

.due-inline {
  font-size: 12.5px;
  white-space: nowrap;
}
.due-danger { color: #dc2626; font-weight: 600; }
.due-warning { color: #b45309; font-weight: 500; }
.due-normal { color: #6b7280; }
.due-muted { color: #9ca3af; }

/* 业界标准圆点状态 */
.status-dot-cell {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12.5px;
  font-weight: 500;
  white-space: nowrap;
}
.st-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  flex: none;
}
.st-primary { color: #1e40af; }
.st-primary .st-dot { background: #1b65d4; }
.st-warning { color: #92400e; }
.st-warning .st-dot { background: #d97706; }
.st-orange { color: #9a3412; }
.st-orange .st-dot { background: #ea580c; }
.st-danger { color: #b91c1c; }
.st-danger .st-dot { background: #dc2626; }
.st-indigo { color: #4338ca; }
.st-indigo .st-dot { background: #6366f1; }
.st-success { color: #166534; }
.st-success .st-dot { background: #16a34a; }
.st-muted { color: #6b7280; }
.st-muted .st-dot { background: #9ca3af; }

.st-tip {
  max-width: 260px;
  font-size: 12px;
  line-height: 1.5;
}
.st-tip-owner {
  font-weight: 600;
  margin-bottom: 2px;
}

/* 清爽文字链操作列 */
.op-cell {
  display: inline-flex;
  align-items: center;
  justify-content: flex-end;
  gap: 6px;
}
.op-link {
  border: 0;
  background: none;
  padding: 2px 4px;
  font: inherit;
  font-size: 12.5px;
  font-weight: 500;
  cursor: pointer;
  white-space: nowrap;
}
.op-link:hover { text-decoration: underline; }
.op-primary { color: var(--brand); }
.op-danger { color: #dc2626; }
.op-warning { color: #b45309; }
.op-default,
.op-muted { color: #6b7280; }
.op-default:hover,
.op-muted:hover { color: #111827; }

.more-ic-btn {
  width: 24px;
  height: 24px;
  padding: 0;
  border: 0;
  border-radius: 5px;
  background: transparent;
  color: #9ca3af;
  display: grid;
  place-items: center;
  cursor: pointer;
  transition: background .12s, color .12s;
}
.more-ic-btn:hover {
  background: #f3f4f6;
  color: #374151;
}

/* 智能空态 */
.empty-box {
  padding: 52px 16px;
  text-align: center;
}
.empty-ic {
  width: 40px;
  height: 40px;
  border-radius: 50%;
  background: #f3f4f6;
  color: #9ca3af;
  display: grid;
  place-items: center;
  margin: 0 auto 12px;
}
.empty-title {
  font-size: 14px;
  font-weight: 600;
  color: #111827;
}
.empty-sub {
  font-size: 12.5px;
  color: #6b7280;
  margin-top: 4px;
}
.empty-acts {
  margin-top: 14px;
  display: flex;
  justify-content: center;
  flex-wrap: wrap;
  gap: 8px;
}

/* 4. 极薄底栏 */
.ls-foot {
  flex: none;
  min-height: 38px;
  padding: 6px 18px;
  border-top: 1px solid #eef1f5;
  background: #fafbfc;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  font-size: 12px;
  color: #6b7280;
}
.foot-stat b { color: #111827; font-weight: 600; }
.foot-sep { margin: 0 6px; color: #cbd5e1; }
.foot-hint { color: #9ca3af; }

/* 筛选弹窗 */
.fp-body {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.fp-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 13px;
  color: #111827;
}
.fp-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.fp-field label {
  font-size: 12px;
  color: #6b7280;
}
.fp-check {
  padding-top: 2px;
}
.fp-foot {
  display: flex;
  justify-content: flex-end;
  padding-top: 2px;
}

/* 流程速查浮层 */
.fg-wrap { display: flex; flex-direction: column; gap: 10px; }
.fg-head { display: flex; flex-direction: column; gap: 3px; padding-bottom: 8px; border-bottom: 1px solid var(--line); }
.fg-head b { font-size: 14px; color: #111827; }
.fg-steps {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 6px;
}
.fg-step {
  padding: 7px 8px;
  border-radius: 6px;
  background: #f9fafb;
  border: 1px solid #eef0f3;
  text-align: center;
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.fg-step b { font-size: 12px; color: #111827; }
.fg-step span { font-size: 11.5px; color: #6b7280; }
.fg-list { display: flex; flex-direction: column; gap: 7px; }
.fg-row {
  display: grid;
  grid-template-columns: 155px 96px minmax(0, 1fr);
  gap: 8px;
  align-items: start;
  font-size: 12px;
  line-height: 1.5;
  padding-bottom: 6px;
  border-bottom: 1px dashed var(--line-soft);
}
.fg-row:last-child { border-bottom: 0; padding-bottom: 0; }
.fg-when { font-weight: 600; color: #111827; }
.fg-detail { color: #475569; }

@media (max-width: 960px) {
  .ls-head, .ls-bar, .ls-foot { padding-left: 12px; padding-right: 12px; }
  .search-inp { width: 175px; }
}
</style>
<style>
.danger-item { color: #c0392b !important; }
</style>
