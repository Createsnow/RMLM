<template>
  <div>
    <div v-if="!embedded" class="page-head">
      <div class="head-title">
        <h2>冲销复核</h2>
        <span class="sub">冲销经复核通过后生效。有关账复核权限的发起人可自行复核。</span>
      </div>
    </div>

    <div class="rev-guide">
      <el-icon><InfoFilled /></el-icon>
      <div class="rev-instructions">
        <div>具备冲销发起或关账复核权限的人员可在「物料详情 → 事件流水」发起冲销。<b>复核需要关账复核权限，发起人具备该权限时也可复核。</b></div>
        <div>可冲销误登的耗用、良品退库、报废退库和未发生后续业务的拆分。存在待复核冲销时，无法完成当月总关账。</div>
      </div>
      <el-button size="small" link type="primary" @click="router.push('/ledger')">前往领用台账查找物料 ›</el-button>
    </div>

    <div class="filter-bar">
      <template v-if="eventId !== null">
        <el-tag size="small">待办定位</el-tag>
        <b v-if="rows.length">待复核冲销 #{{ eventId }}</b>
        <el-button size="small" @click="router.replace('/recon?tab=reversals')">查看列表</el-button>
        <el-button size="small" link type="primary" @click="router.push('/todos')">返回我的待办</el-button>
      </template>
      <el-radio-group v-else v-model="status" size="small" @change="load">
        <el-radio-button value="PENDING">待复核</el-radio-button>
        <el-radio-button value="EFFECTIVE">已生效</el-radio-button>
        <el-radio-button value="REJECTED">已驳回</el-radio-button>
      </el-radio-group>
      <el-button size="small" :loading="loading" @click="load">
        <el-icon v-if="!loading"><Refresh /></el-icon>刷新
      </el-button>
      <span class="grow" />
      <span class="count-hint">共 <b>{{ rows.length }}</b> 条冲销记录</span>
    </div>

    <div class="table-card" v-loading="loading">
      <el-table
        :data="rows"
        :row-class-name="({ row }) => row.id === eventId ? 'todo-focus' : ''"
        size="small"
        :empty-text="eventId !== null ? '该冲销已处理或当前不可见，请返回我的待办刷新' : '当前状态下暂无冲销记录'"
      >
        <el-table-column label="冲销单号" width="92" align="center">
          <template #default="{ row }"><span class="mono">#{{ row.id }}</span></template>
        </el-table-column>
        <el-table-column label="物料码" width="140">
          <template #default="{ row }">
            <router-link :to="`/line/${row.line_id}`" class="mono">{{ row.code }}</router-link>
          </template>
        </el-table-column>
        <el-table-column label="原事件号" width="88" align="center">
          <template #default="{ row }"><span class="mono muted">#{{ row.target?.id }}</span></template>
        </el-table-column>
        <el-table-column label="原事件类型" width="110">
          <template #default="{ row }">
            <el-tag size="small" effect="plain" type="info">{{ ETYPE_NAMES[row.target?.etype] || row.target?.etype }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="冲销数量" width="95" align="right">
          <template #default="{ row }"><b class="num">{{ row.target?.qty }}</b></template>
        </el-table-column>
        <el-table-column label="原发生时间" width="150">
          <template #default="{ row }"><span class="muted num">{{ row.target?.at || '—' }}</span></template>
        </el-table-column>
        <el-table-column prop="reason" label="冲销原因" min-width="160" show-overflow-tooltip />
        <el-table-column label="发起人" width="112">
          <template #default="{ row }">
            <div>{{ row.operator }}</div>
            <el-tag v-if="canSelfReviewReversal(row, canReview, store.user?.id)" size="small" type="warning">可自行复核</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="发起时间" width="150">
          <template #default="{ row }"><span class="muted num">{{ row.created_at }}</span></template>
        </el-table-column>
        <el-table-column
          v-if="canReview || (status !== 'EFFECTIVE' && isAdmin())"
          label="操作"
          :width="status === 'PENDING' && isAdmin() ? 190 : 145"
          fixed="right"
          align="center"
        >
          <template #default="{ row }">
            <template v-if="canReview">
              <span v-if="!canReviewReversal(row, canReview)" class="muted">当前不可复核</span>
              <template v-else>
                <el-button size="small" type="primary" :loading="busyId === row.id" @click="decide(row, true)">通过</el-button>
                <el-button size="small" plain :loading="busyId === row.id" @click="decide(row, false)">驳回</el-button>
              </template>
            </template>
            <el-button v-if="status !== 'EFFECTIVE' && isAdmin()" size="small" link type="danger" :loading="busyId === row.id" @click="removeReversal(row)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
    </div>
  </div>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api } from '../api'
import { deleteReversal } from '../apis/requisitions'
import { hasPerm, isAdmin, store } from '../store'
import { canReviewReversal, canSelfReviewReversal } from '../reviewIdentity'
import { businessId } from '../todoLink'
import { useRefresh } from '../useRefresh'

const props = defineProps({
  embedded: Boolean,
  refreshKey: { type: Number, default: 0 }
})
const emit = defineEmits(['changed'])
const router = useRouter()
const entry = useRoute().query

const ETYPE_NAMES = {
  CONSUME: '耗用 / 损耗',
  RETURN: '良品退库',
  SCRAP: '报废退库',
  SPLIT_OUT: '拆分换码'
}

const loading = ref(false)
const busyId = ref(null)
const rows = ref([])
const status = ref('PENDING')
const eventId = ref(null)
let loadSeq = 0
const canReview = computed(() => status.value === 'PENDING' && hasPerm('recon:close'))

watch(() => props.refreshKey, () => { load() })

async function load() {
  const seq = ++loadSeq
  loading.value = true
  try {
    const items = await api.get(`/api/reversals?status=${status.value}`)
    if (seq !== loadSeq) return
    rows.value = eventId.value === null ? items : items.filter(row => row.id === eventId.value)
  } finally {
    if (seq === loadSeq) loading.value = false
  }
}

async function decide(row, approve) {
  if (!canReviewReversal(row, canReview.value)) return
  busyId.value = row.id
  try {
    await api.post(`/api/reversals/${row.id}/decide`, { approve })
    ElMessage.success(approve ? '冲销已复核生效并重新对账' : '已驳回冲销')
    await load()
    emit('changed')
  } finally { busyId.value = null }
}

async function removeReversal(row) {
  try {
    await ElMessageBox.confirm(
      `确认作为系统管理员删除冲销记录 #${row.id}（物料 ${row.code}）并清理关联待办？删除后无法恢复。`,
      '删除冲销任务',
      { type: 'warning', confirmButtonText: '确认删除' }
    )
  } catch { return }
  busyId.value = row.id
  try {
    await deleteReversal(row.id)
    ElMessage.success('已删除冲销任务')
    await load()
    emit('changed')
  } finally { busyId.value = null }
}

useRefresh(() => {
  if (entry.tab === 'reversals' && entry.event !== undefined) {
    eventId.value = businessId(entry.event) ?? 0
    status.value = 'PENDING'
    rows.value = []
  }
  return load()
})
</script>

<style scoped>
:deep(.el-table .todo-focus > .el-table__cell) {
  background: var(--brand-soft);
}

.rev-guide {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  padding: 9px 14px;
  margin-bottom: 10px;
  border-radius: var(--radius);
  background: #f4f8ff;
  border: 1px solid #d7e5fb;
  color: #274c77;
  font-size: 12.5px;
}
.rev-instructions { flex: 1 1 460px; line-height: 1.6; }
</style>
