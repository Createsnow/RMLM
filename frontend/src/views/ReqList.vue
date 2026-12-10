<template>
  <div>
    <div class="page-head">
      <h2 v-if="!mobile">领料申请</h2>
      <span v-if="!mobile" class="sub">查看审核与开单进度；未开单的申请可修改或删除</span>
      <span class="grow" />
      <el-button type="primary" @click="router.push(`${prefix}/apply`)">
        <el-icon><Plus /></el-icon>新建申请
      </el-button>
    </div>

    <el-tabs v-model="scope" class="page-tabs" @tab-change="onScopeChange">
      <el-tab-pane label="我的申请" name="mine" />
      <el-tab-pane label="可见范围" name="all" />
    </el-tabs>

    <div class="toolbar">
      <el-radio-group v-model="status" size="small" @change="onStatusChange">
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
        placeholder="申请号 / 项目 / 客户代码 / 使用人 / 备注"
        clearable
        :style="{ width: mobile ? '100%' : '240px' }"
        @change="load"
        @clear="load"
      />
    </div>

    <div v-if="!mobile && selectedReqs.length" class="batch-bar">
      <span>已选择 <b>{{ selectedReqs.length }}</b> 条申请</span>
      <span class="grow" />
      <el-button size="small" @click="clearSelection">取消选择</el-button>
      <el-button type="danger" size="small" :loading="batchDeleting" @click="batchRemove">批量删除所选申请</el-button>
    </div>

    <div v-if="!mobile" class="card" style="padding: 0">
      <el-table
        ref="tableRef"
        v-loading="loading"
        :data="filteredRows"
        row-key="id"
        empty-text="暂无领料申请"
        style="cursor: pointer"
        @row-click="openDetail"
        @selection-change="onSelectionChange"
      >
        <el-table-column type="selection" width="40" :selectable="row => !!row.can_delete" />
        <el-table-column label="申请号" width="165">
          <template #default="{ row }"><span class="mono">{{ row.no }}</span></template>
        </el-table-column>
        <el-table-column label="状态" width="145">
          <template #default="{ row }">
            <el-tag :type="REQ_STATUS[row.status]?.[1] || 'info'" size="small">{{ REQ_STATUS[row.status]?.[0] || row.status }}</el-tag>
            <div v-if="row.has_lines && row.issue_done" class="muted" style="margin-top: 2px">
              已开单<template v-if="row.bound_docs?.length"> · {{ row.bound_docs.length }} 单</template>
            </div>
            <div v-else-if="row.has_lines && !row.issue_done" class="partial-tip" style="margin-top: 2px">
              部分已开 {{ row.issued_item_count ?? 0 }}/{{ row.total_item_count ?? row.items.length }}<template v-if="row.bound_docs?.length"> · {{ row.bound_docs.length }} 单</template>
            </div>
            <div v-else-if="row.issue_claimed_by && row.status === 'APPROVED'" class="muted" style="margin-top: 2px">{{ row.issue_claimed_by }} 开单中</div>
          </template>
        </el-table-column>
        <el-table-column prop="user" label="使用人" width="85" />
        <el-table-column label="项目" width="145" show-overflow-tooltip>
          <template #default="{ row }">
            <div>{{ row.project }}</div>
            <div v-if="row.project_name" class="muted">{{ row.project_name }}</div>
          </template>
        </el-table-column>
        <el-table-column label="客户代码" width="95" show-overflow-tooltip>
          <template #default="{ row }">{{ row.customer_code || '—' }}</template>
        </el-table-column>
        <el-table-column label="原因" width="110" show-overflow-tooltip>
          <template #default="{ row }">{{ dictName('REASON', row.reason_code) }}</template>
        </el-table-column>
        <el-table-column prop="remark" label="备注" min-width="140" show-overflow-tooltip />
        <el-table-column label="物料" min-width="160" show-overflow-tooltip>
          <template #default="{ row }">{{ row.items.map(i => `${i.material}×${i.qty}`).join('，') }}</template>
        </el-table-column>
        <el-table-column label="标记" width="85">
          <template #default="{ row }">
            <el-tag v-if="row.long_cycle" size="small" class="flag">长周期</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="approver" label="审核人" width="85" />
        <el-table-column prop="created_at" label="提交时间" width="155" />
        <el-table-column label="操作" width="210" fixed="right">
          <template #default="{ row }">
            <el-button v-if="row.can_edit" size="small" link type="primary" @click.stop="openEdit(row)">{{ row.status === 'PENDING' ? '修改' : '重提' }}</el-button>
            <el-button size="small" link @click.stop="copyRow(row)">复制</el-button>
            <el-button v-if="row.can_cancel" size="small" link type="warning" @click.stop="doCancel(row)">撤回</el-button>
            <el-button v-if="row.can_delete" size="small" link type="danger" @click.stop="doDelete(row)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <div v-else v-loading="loading">
      <div v-for="row in filteredRows" :key="row.id" class="m-card" @click="openDetail(row)">
        <div class="m-head">
          <span class="mono">{{ row.no }}</span>
          <el-tag :type="REQ_STATUS[row.status][1]" size="small">{{ REQ_STATUS[row.status][0] }}</el-tag>
          <el-tag v-if="row.long_cycle" size="small">长周期</el-tag>
          <el-tag v-if="row.has_lines && row.issue_done" size="small" type="info" effect="plain">
            已开单{{ row.bound_docs?.length ? ` · ${row.bound_docs.length}单` : '' }}
          </el-tag>
          <el-tag v-else-if="row.has_lines && !row.issue_done" size="small" type="warning" effect="plain">
            部分已开 {{ row.issued_item_count ?? 0 }}/{{ row.total_item_count ?? row.items.length }}
          </el-tag>
        </div>
        <div class="m-line">
          <b>{{ row.user }}</b> · {{ row.project }}<span v-if="row.customer_code"> · 客户 {{ row.customer_code }}</span> · {{ dictName('REASON', row.reason_code) }}
        </div>
        <div class="muted">{{ row.items.map(i => `${i.material}×${i.qty}${i.unit}`).join('，') }}</div>
        <div class="muted">{{ row.remark }}</div>
        <div class="m-foot">
          <span class="muted">审核人 {{ row.approver }} · {{ row.created_at }}</span>
          <div class="m-ops" @click.stop>
            <el-button v-if="row.can_edit" size="small" link type="primary" @click="openEdit(row)">{{ row.status === 'PENDING' ? '修改' : '重提' }}</el-button>
            <el-button size="small" link @click="copyRow(row)">复制</el-button>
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
import { computed, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  batchDeleteRequisitions,
  cancelRequisition,
  deleteRequisition,
  listRequisitions
} from '../apis/requisitions'
import ReqEditDialog from '../components/ReqEditDialog.vue'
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
const scope = ref(VALID_SCOPES.includes(initScope) ? initScope : 'mine')
const status = ref(VALID_STATUSES.includes(route.query.status) ? route.query.status : '')
const q = ref('')
const rows = ref([])
const loading = ref(false)
const tableRef = ref(null)
const selectedReqs = ref([])
const batchDeleting = ref(false)
const editOpen = ref(false)
const editingReq = ref(null)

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

function onSelectionChange(list) {
  selectedReqs.value = list || []
}

function closeDeletedDetailTabs(ids) {
  if (mobile.value) return
  const detailTab = findTab('/req/:id')
  if (detailTab && ids.some(id => detailTab.fullPath === `/req/${id}`)) {
    closeTab('/req/:id', '')
  }
}

async function load() {
  loading.value = true
  try {
    rows.value = await listRequisitions({ scope: scope.value, q: q.value })
    clearSelection()
  } finally {
    loading.value = false
  }
}

function onScopeChange() {
  clearSelection()
  load()
}

function onStatusChange() {
  clearSelection()
}

function openDetail(row) {
  router.push(`${prefix.value}/req/${row.id}`)
}

function copyRow(row) {
  router.push(`${prefix.value}/apply?copy=${row.id}`)
}

function openEdit(row) {
  editingReq.value = row
  editOpen.value = true
}

function onEdited() {
  load()
}

async function doCancel(row) {
  const tip = row.status === 'APPROVED' && row.has_lines
    ? `确定撤回申请 ${row.no} 的未开单部分？已生成的领用行不受影响。`
    : `确定撤回申请 ${row.no}？`
  try {
    await ElMessageBox.confirm(tip, '撤回申请', { type: 'warning', confirmButtonText: '确认撤回' })
  } catch {
    return
  }
  await cancelRequisition(row.id)
  ElMessage.success('已撤回')
  load()
}

async function doDelete(row) {
  const extra = row.status === 'APPROVED' ? '该申请虽已审核通过但尚未开单，' : ''
  try {
    await ElMessageBox.confirm(
      `确认删除申请「${row.no}」？${extra}删除后无法恢复。`,
      '删除申请',
      { type: 'warning', confirmButtonText: '确认删除' }
    )
  } catch {
    return
  }
  await deleteRequisition(row.id)
  closeDeletedDetailTabs([row.id])
  ElMessage.success('已删除')
  load()
}

async function batchRemove() {
  const targets = selectedReqs.value.filter(r => r.can_delete)
  if (!targets.length) return
  try {
    await ElMessageBox.confirm(
      `确认批量删除已勾选的 ${targets.length} 条领料申请？删除后无法恢复；已开单或无权操作的申请会自动跳过。`,
      '批量删除申请',
      { type: 'warning', confirmButtonText: '确认删除' }
    )
  } catch {
    return
  }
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
      message: `已删除 ${r.deleted} 条申请${skipHint}`
    })
    clearSelection()
    load()
  } finally {
    batchDeleting.value = false
  }
}

useRefresh(load)
</script>

<style scoped>
.toolbar {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 12px;
}
.toolbar .grow { flex: 1; }
.batch-bar {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 14px;
  margin-bottom: 10px;
  background: #f0f6ff;
  border: 1px solid #c9dffb;
  border-radius: 8px;
  font-size: 13px;
}
.batch-bar .grow { flex: 1; }
.m-card {
  background: #fff;
  border: 1px solid var(--line);
  border-radius: 10px;
  padding: 12px;
  margin-bottom: 10px;
  cursor: pointer;
}
.m-head {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  margin-bottom: 6px;
}
.m-line { font-size: 13.5px; margin-bottom: 4px; }
.m-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-top: 8px;
  padding-top: 8px;
  border-top: 1px solid var(--line);
}
.m-ops { display: flex; gap: 4px; flex: none; }
.partial-tip { font-size: 12px; color: #b46a00; font-weight: 600; }
</style>
