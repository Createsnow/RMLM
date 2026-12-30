<template>
  <div>
    <div class="page-head">
      <div v-if="!mobile" class="head-title">
        <h2>领料申请</h2>
        <span class="sub">
          {{ isAdmin()
            ? '查看审核与开单进度；系统管理员可删除流程中任意状态的申请（已开单申请将级联清理领用行、事件与分摊并刷新对账）'
            : '查看审核与开单进度；待审核及撤回、驳回、退单回到提交申请节点的未开单申请均可修改或删除，审核通过后须由领料对账员退单打回再处理' }}
        </span>
      </div>
      <div class="head-actions">
        <el-button v-if="hasPerm('req:create')" type="primary" @click="router.push(`${prefix}/apply`)">
          <el-icon><Plus /></el-icon>新建申请
        </el-button>
      </div>
    </div>

    <el-tabs v-model="scope" class="page-tabs" @tab-change="load">
      <el-tab-pane label="我的申请" name="mine" />
      <el-tab-pane v-if="!store.user?.clearance_only" label="可见范围" name="all" />
    </el-tabs>

    <div class="filter-bar">
      <el-radio-group v-model="status" size="small">
        <el-radio-button value="">全部 ({{ counts.all }})</el-radio-button>
        <el-radio-button value="PENDING">待审核 ({{ counts.PENDING }})</el-radio-button>
        <el-radio-button value="APPROVED">已通过 ({{ counts.APPROVED }})</el-radio-button>
        <el-radio-button value="REJECTED">已驳回 ({{ counts.REJECTED }})</el-radio-button>
        <el-radio-button value="RETURNED">已退单 ({{ counts.RETURNED }})</el-radio-button>
        <el-radio-button value="CANCELLED">已撤回 ({{ counts.CANCELLED }})</el-radio-button>
      </el-radio-group>
      <span class="grow" />
      <el-input
        v-model="q"
        size="small"
        placeholder="申请号 / 项目 / 客户代码 / 使用人 / 备注"
        clearable
        :style="{ width: mobile ? '100%' : '260px' }"
        @change="load"
        @clear="load"
      >
        <template #prefix><el-icon><Search /></el-icon></template>
      </el-input>
    </div>

    <div v-if="!mobile && selectedReqs.length" class="batch-bar">
      <span>已选择 <b>{{ selectedReqs.length }}</b> 条可删除申请</span>
      <span class="grow" />
      <el-button size="small" @click="clearSelection">取消选择</el-button>
      <el-button type="danger" size="small" :loading="batchDeleting" @click="batchRemove">批量删除所选申请</el-button>
    </div>

    <!-- 电脑端「我的申请」统一列主表（默认收起，点击单行展开物料明细），操作和可见范围共用。 -->
    <MyReqGroups
      v-if="!mobile && scope === 'mine'"
      v-model="selectedReqs"
      :rows="filteredRows"
      :loading="loading"
    >
      <template #actions="{ row }">
        <ReqListActions :row="row" v-on="rowActions" />
      </template>
    </MyReqGroups>

    <!-- 电脑端「可见范围」 -->
    <div v-else-if="!mobile" class="table-card">
      <el-table
        ref="tableRef"
        v-loading="loading"
        :data="filteredRows"
        row-key="id"
        empty-text="暂无领料申请"
        style="cursor: pointer"
        @row-click="onRowClick"
        @selection-change="onSelectionChange"
      >
        <el-table-column type="selection" width="42" :selectable="row => !!row.can_delete" />
        <el-table-column type="expand">
          <template #default="{ row }">
            <div class="expand-wrap">
              <div class="expand-title">
                <span>申请物料明细（共 {{ row.items.length }} 项）</span>
                <span class="muted">备注：{{ row.remark || '—' }}</span>
              </div>
              <el-table :data="row.items" size="small" border>
                <el-table-column label="物料编码" width="150">
                  <template #default="{ row: it }"><span class="mono">{{ it.material_code }}</span></template>
                </el-table-column>
                <el-table-column prop="material" label="物料名称" min-width="150" show-overflow-tooltip />
                <el-table-column label="规格型号" min-width="150" show-overflow-tooltip>
                  <template #default="{ row: it }"><span class="muted">{{ it.spec || '—' }}</span></template>
                </el-table-column>
                <el-table-column label="申请数量" width="100" align="right">
                  <template #default="{ row: it }"><span class="num">{{ it.qty }} {{ it.unit }}</span></template>
                </el-table-column>
                <el-table-column label="已开数量" width="100" align="right">
                  <template #default="{ row: it }"><b class="num">{{ it.issued_qty ?? 0 }}</b> {{ it.unit }}</template>
                </el-table-column>
                <el-table-column label="开单状态" width="105" align="center">
                  <template #default="{ row: it }">
                    <el-tag v-if="it.issue_done" size="small" type="success" effect="plain">已开齐</el-tag>
                    <el-tag v-else-if="+(it.issued_qty || 0) > 0" size="small" type="warning" effect="plain">部分已开</el-tag>
                    <span v-else class="muted">未开单</span>
                  </template>
                </el-table-column>
              </el-table>
            </div>
          </template>
        </el-table-column>

        <el-table-column label="申请号" width="168">
          <template #default="{ row }">
            <div class="cell-stack">
              <span class="mono cell-main">{{ row.no }}</span>
              <span v-if="row.long_cycle" class="cell-sub">
                <el-tag size="small" effect="plain">长周期 {{ row.long_cycle_months }}月</el-tag>
              </span>
            </div>
          </template>
        </el-table-column>

        <el-table-column label="审批状态" width="96">
          <template #default="{ row }">
            <el-tag :type="REQ_STATUS[row.status]?.[1] || 'info'" size="small">
              {{ REQ_STATUS[row.status]?.[0] || row.status }}
            </el-tag>
          </template>
        </el-table-column>

        <el-table-column label="开单进度" width="135">
          <template #default="{ row }">
            <template v-if="row.has_lines && row.issue_done">
              <el-tag size="small" type="success" effect="plain">
                已开齐<template v-if="row.bound_docs?.length"> · {{ row.bound_docs.length }}单</template>
              </el-tag>
            </template>
            <template v-else-if="row.has_lines && !row.issue_done">
              <el-tag size="small" type="warning" effect="plain">
                部分 {{ row.issued_item_count ?? 0 }}/{{ row.total_item_count ?? row.items.length }}
              </el-tag>
            </template>
            <template v-else-if="row.issue_claimed_by && row.status === 'APPROVED'">
              <span class="muted">{{ row.issue_claimed_by }} 开单中</span>
            </template>
            <span v-else-if="row.status === 'APPROVED'" class="muted">待专员接单</span>
            <span v-else class="muted">—</span>
            <div v-if="row.unsigned_line_count">
              <router-link
                :to="{ path: '/ledger', query: { scope: 'visible', status: 'S0', q: row.no } }"
                @click.stop
              >待签收 {{ row.unsigned_line_count }} 行 ›</router-link>
            </div>
          </template>
        </el-table-column>

        <el-table-column prop="user" label="使用人" width="84" />

        <el-table-column label="项目" width="150" show-overflow-tooltip>
          <template #default="{ row }">
            <div class="cell-stack">
              <span class="mono cell-main">{{ row.project }}</span>
              <span v-if="row.project_name" class="cell-sub">{{ row.project_name }}</span>
            </div>
          </template>
        </el-table-column>

        <el-table-column label="客户代码" width="95" show-overflow-tooltip>
          <template #default="{ row }"><span class="mono">{{ row.customer_code || '—' }}</span></template>
        </el-table-column>

        <el-table-column label="领料原因" width="115" show-overflow-tooltip>
          <template #default="{ row }">{{ dictName('REASON', row.reason_code) }}</template>
        </el-table-column>

        <el-table-column label="物料汇总" min-width="180">
          <template #default="{ row }">
            <div class="mat-summary">
              <span class="count-pill">{{ row.items.length }} 项</span>
              <span v-if="row.items.length" class="mat-first" :title="row.items.map(i => `${i.material}×${i.qty}${i.unit}`).join('，')">
                {{ row.items[0].material }} × {{ row.items[0].qty }}{{ row.items[0].unit }}
              </span>
            </div>
          </template>
        </el-table-column>

        <el-table-column prop="approver" :label="$t('approval.primary')" width="84" show-overflow-tooltip />

        <el-table-column label="提交时间" width="148">
          <template #default="{ row }"><span class="muted num">{{ row.created_at }}</span></template>
        </el-table-column>

        <el-table-column label="操作" width="215" fixed="right">
          <template #default="{ row }">
            <ReqListActions :row="row" v-on="rowActions" />
          </template>
        </el-table-column>
      </el-table>
    </div>

    <!-- 移动端结构化卡片 -->
    <div v-else v-loading="loading">
      <div v-for="row in filteredRows" :key="row.id" class="m-card" @click="openDetail(row)">
        <div class="m-card-head">
          <span class="mono" style="font-weight: 700">{{ row.no }}</span>
          <div class="tag-group">
            <el-tag :type="REQ_STATUS[row.status]?.[1] || 'info'" size="small">{{ REQ_STATUS[row.status]?.[0] || row.status }}</el-tag>
            <el-tag v-if="row.long_cycle" size="small" effect="plain">长周期</el-tag>
            <el-tag v-if="row.has_lines && row.issue_done" size="small" type="success" effect="plain">已开齐</el-tag>
            <el-tag v-else-if="row.has_lines" size="small" type="warning" effect="plain">部分已开</el-tag>
          </div>
        </div>
        <div class="m-kv-grid">
          <div class="m-kv"><span class="k">使用人</span><span class="v">{{ row.user }}</span></div>
          <div class="m-kv"><span class="k">项目</span><span class="v mono">{{ row.project }}</span></div>
          <div class="m-kv"><span class="k">领料原因</span><span class="v">{{ dictName('REASON', row.reason_code) }}</span></div>
          <div class="m-kv"><span class="k">客户代码</span><span class="v mono">{{ row.customer_code || '—' }}</span></div>
          <div class="m-kv full">
            <span class="k">物料明细（{{ row.items.length }} 项）</span>
            <span class="v">{{ row.items.map(i => `${i.material} × ${i.qty}${i.unit}`).join('；') }}</span>
          </div>
          <div v-if="row.remark" class="m-kv full">
            <span class="k">备注</span>
            <span class="v muted">{{ row.remark }}</span>
          </div>
        </div>
        <div class="m-card-foot">
          <span class="muted">{{ $t('approval.primary') }} {{ row.approver || '—' }} · {{ row.created_at }}</span>
          <div class="tag-group" @click.stop>
            <el-button v-if="row.can_edit" size="small" link type="primary" @click="openEdit(row)">
              {{ row.status === 'PENDING' ? '修改' : '重提' }}
            </el-button>
            <el-button v-if="hasPerm('req:create')" size="small" link @click="copyRow(row)">复制</el-button>
            <el-button v-if="row.can_cancel" size="small" link type="warning" @click="doCancel(row)">撤回</el-button>
            <el-button v-if="row.can_delete" size="small" link type="danger" @click="doDelete(row)">删除</el-button>
          </div>
        </div>
      </div>
      <el-empty v-if="!loading && !filteredRows.length" description="暂无领料申请" :image-size="60" />
    </div>

    <ReqEditDialog v-model="editOpen" :req="editingReq" @saved="onEdited" />
  </div>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  batchDeleteRequisitions,
  cancelRequisition,
  deleteRequisition,
  formatCascadeHint,
  listRequisitions
} from '../apis/requisitions'
import ReqEditDialog from '../components/ReqEditDialog.vue'
import MyReqGroups from '../components/MyReqGroups.vue'
import ReqListActions from '../components/ReqListActions.vue'
import { hasPerm, isAdmin, store } from '../store'
import { closeTab, findTab } from '../tabs'
import { useRefresh } from '../useRefresh'
import { REQ_STATUS, dictName } from '../utils'

const VALID_SCOPES = ['mine', 'all']
const VALID_STATUSES = ['', 'PENDING', 'APPROVED', 'REJECTED', 'RETURNED', 'CANCELLED']

const route = useRoute()
const router = useRouter()
const mobile = computed(() => route.path.startsWith('/m'))
const prefix = computed(() => mobile.value ? '/m' : '')

const initScope = route.query.scope || route.query.tab
const scope = ref(!store.user?.clearance_only && VALID_SCOPES.includes(initScope) ? initScope : 'mine')
const status = ref(VALID_STATUSES.includes(route.query.status) ? route.query.status : '')
const q = ref('')
const rows = ref([])
const loading = ref(false)
const tableRef = ref(null)
const selectedReqs = ref([])
const batchDeleting = ref(false)
const editOpen = ref(false)
const editingReq = ref(null)
const rowActions = { detail: openDetail, copy: copyRow, edit: openEdit, cancel: doCancel, delete: doDelete }

watch(() => route.path, (path, previous) => {
  if (path !== '/reqs' || previous !== '/issue' || !route.query.scope) return
  if (VALID_SCOPES.includes(route.query.scope)) scope.value = route.query.scope
  if (VALID_STATUSES.includes(route.query.status)) status.value = route.query.status
  q.value = ''
})

const counts = computed(() => {
  const c = { all: rows.value.length, PENDING: 0, APPROVED: 0, REJECTED: 0, RETURNED: 0, CANCELLED: 0 }
  for (const r of rows.value) {
    if (c[r.status] !== undefined) c[r.status] += 1
  }
  return c
})

const filteredRows = computed(() =>
  status.value ? rows.value.filter(r => r.status === status.value) : rows.value
)

function clearSelection() {
  tableRef.value?.clearSelection()
  selectedReqs.value = []
}
function onSelectionChange(list) { selectedReqs.value = list || [] }
function closeDeletedDetailTabs(ids) {
  if (mobile.value) return
  const detailTab = findTab('/req/:id')
  if (detailTab && ids.some(id => detailTab.fullPath === `/req/${id}`)) {
    closeTab('/req/:id', '')
  }
}

// 两个范围共用数据源，快速切换时只接收最后一次请求的结果。
let loadId = 0
async function load() {
  if (store.user?.clearance_only) scope.value = 'mine'
  const id = ++loadId
  loading.value = true
  try {
    const result = await listRequisitions({ scope: scope.value, q: q.value })
    if (id !== loadId) return
    rows.value = result
    clearSelection()
  } finally {
    if (id === loadId) loading.value = false
  }
}

// 页签点击和从出库配单返回都可能改变范围，不能沿用原范围的勾选或单据。
watch([scope, status], ([nextScope], [previousScope]) => {
  clearSelection()
  if (!mobile.value && nextScope !== previousScope) rows.value = []
})
function onRowClick(row, column) {
  if (column?.type === 'selection' || column?.type === 'expand') return
  openDetail(row)
}
function openDetail(row) { router.push(`${prefix.value}/req/${row.id}`) }
function copyRow(row) { router.push(`${prefix.value}/apply?copy=${row.id}`) }
function openEdit(row) { editingReq.value = row; editOpen.value = true }
function onEdited() { load() }

async function doCancel(row) {
  try {
    await ElMessageBox.confirm(`确定撤回待审核申请 ${row.no}？`, '撤回申请', { type: 'warning', confirmButtonText: '确认撤回' })
  } catch { return }
  await cancelRequisition(row.id)
  ElMessage.success('已撤回')
  load()
}

async function doDelete(row) {
  let msg = `确认删除申请「${row.no}」？删除后无法恢复。`
  let title = '删除申请'
  if (row.has_lines) {
    const docNos = (row.bound_docs || []).map(d => d.no).filter(Boolean)
    const docHint = docNos.length ? `（关联金蝶单据：${docNos.join('、')}）` : ''
    title = '强制删除已开单申请'
    msg = `申请「${row.no}」已开单生成领用行${docHint}。作为系统管理员强制删除将级联清理其全部领用台账行（含拆分子行）、流转事件、物料码、退库分摊与关联待办且无法恢复！金蝶只读单据镜像将保留并释放原绑定与分摊、自动刷新对账（若关联单据已逐单关账或所在月份已关账，请再次确认风险）。`
  } else if (row.status === 'APPROVED') {
    title = '删除已审核申请'
    msg = `申请「${row.no}」已通过审核${row.issue_claimed_by ? `（当前由 ${row.issue_claimed_by} 开单处理中）` : ''}。确认作为系统管理员直接删除并清理关联待开单待办？删除后无法恢复。`
  }
  try {
    await ElMessageBox.confirm(msg, title, { type: 'warning', confirmButtonText: '确认删除' })
  } catch { return }
  const res = await deleteRequisition(row.id)
  closeDeletedDetailTabs([row.id])
  ElMessage.success(`已删除${formatCascadeHint(res)}`)
  load()
}

async function batchRemove() {
  const targets = selectedReqs.value.filter(r => r.can_delete)
  if (!targets.length) return
  const issuedCount = targets.filter(r => r.has_lines).length
  const approvedCount = targets.filter(r => r.status === 'APPROVED' && !r.has_lines).length
  let msg = `确认批量删除已勾选的 ${targets.length} 条领料申请？删除后无法恢复；已通过审核、已开单或无权操作的申请会自动跳过。`
  if (isAdmin()) {
    if (issuedCount > 0) {
      msg = `确认作为系统管理员批量删除已勾选的 ${targets.length} 条申请（其中 ${issuedCount} 条已开单${approvedCount ? `、${approvedCount} 条已通过待开单` : ''}）？已开单申请将级联删除关联领用台账行（含拆分子行）、流转事件、物料码、退库分摊与待办，保留金蝶单据镜像并释放原绑定与分摊、自动刷新对账（若含已逐单关账或已月末关账单据请谨慎确认）。删除后无法恢复！`
    } else if (approvedCount > 0) {
      msg = `确认作为系统管理员批量删除已勾选的 ${targets.length} 条申请（含 ${approvedCount} 条已通过审核申请）？删除后将清理关联待办且无法恢复。`
    } else {
      msg = `确认批量删除已勾选的 ${targets.length} 条领料申请？删除后无法恢复。`
    }
  }
  try {
    await ElMessageBox.confirm(msg, '批量删除申请', { type: 'warning', confirmButtonText: '确认删除' })
  } catch { return }
  batchDeleting.value = true
  try {
    const ids = targets.map(r => r.id)
    const r = await batchDeleteRequisitions(ids)
    const skippedIds = new Set((r.skipped || []).map(x => x.id))
    closeDeletedDetailTabs(ids.filter(id => !skippedIds.has(id)))
    const skipHint = r.skipped?.length
      ? `，跳过 ${r.skipped.length} 条（${r.skipped.slice(0, 3).map(s => `${s.no}：${s.reason}`).join('；')}${r.skipped.length > 3 ? '…' : ''}）`
      : ''
    ElMessage({
      type: r.skipped?.length ? 'warning' : 'success',
      message: `已删除 ${r.deleted} 条申请${formatCascadeHint(r)}${skipHint}`
    })
    clearSelection()
    load()
  } finally { batchDeleting.value = false }
}

useRefresh(load)
</script>

<style scoped>
.mat-summary { display: flex; align-items: center; gap: 6px; min-width: 0; }
.mat-first { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 13px; color: var(--ink); }
</style>
