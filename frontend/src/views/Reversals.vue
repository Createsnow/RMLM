<template>
  <div>
    <div v-if="!embedded" class="page-head">
      <div class="head-title">
        <h2>冲销复核</h2>
        <span class="sub">领料对账员在物料详情的事件流水上发起，系统管理员（IT）复核后生效；发起人与复核人须为不同人员</span>
      </div>
    </div>

    <div class="rev-guide">
      <el-icon><InfoFilled /></el-icon>
      <span>中台侧误登（耗用、良品退库、报废退库、未发生后续业务的拆分）请在对应「物料详情 → 事件流水」发起冲销，待复核冲销会阻断当月总关账。</span>
      <span class="grow" />
      <el-button size="small" link type="primary" @click="router.push('/ledger')">前往领用台账查找物料 ›</el-button>
    </div>

    <div class="filter-bar">
      <el-radio-group v-model="status" size="small" @change="load">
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
      <el-table :data="rows" size="small" empty-text="当前状态下暂无冲销记录">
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
        <el-table-column prop="operator" label="发起人" width="88" />
        <el-table-column label="发起时间" width="150">
          <template #default="{ row }"><span class="muted num">{{ row.created_at }}</span></template>
        </el-table-column>
        <el-table-column
          v-if="(status === 'PENDING' && hasPerm('reversal:review')) || (status !== 'EFFECTIVE' && isAdmin())"
          label="操作"
          :width="status === 'PENDING' && isAdmin() ? 190 : 145"
          fixed="right"
          align="center"
        >
          <template #default="{ row }">
            <el-button v-if="status === 'PENDING' && hasPerm('reversal:review')" size="small" type="primary" :loading="busyId === row.id" @click="decide(row, true)">通过</el-button>
            <el-button v-if="status === 'PENDING' && hasPerm('reversal:review')" size="small" plain :loading="busyId === row.id" @click="decide(row, false)">驳回</el-button>
            <el-button v-if="status !== 'EFFECTIVE' && isAdmin()" size="small" link type="danger" :loading="busyId === row.id" @click="removeReversal(row)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
    </div>
  </div>
</template>

<script setup>
import { ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api } from '../api'
import { deleteReversal } from '../apis/requisitions'
import { hasPerm, isAdmin } from '../store'
import { useRefresh } from '../useRefresh'

const props = defineProps({
  embedded: Boolean,
  refreshKey: { type: Number, default: 0 }
})
const emit = defineEmits(['changed'])
const router = useRouter()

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

watch(() => props.refreshKey, () => { load() })

async function load() {
  loading.value = true
  try {
    rows.value = await api.get(`/api/reversals?status=${status.value}`)
  } finally { loading.value = false }
}

async function decide(row, approve) {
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

useRefresh(load)
</script>

<style scoped>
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
.rev-guide .grow { flex: 1; }
</style>
