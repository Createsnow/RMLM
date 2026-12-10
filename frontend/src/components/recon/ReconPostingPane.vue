<template>
  <div class="posting-pane">
    <div class="card toolbar">
      <el-date-picker
        v-model="month"
        type="month"
        value-format="YYYY-MM"
        clearable
        placeholder="全部月份"
        style="width: 135px"
        @change="onPeriodChange"
      />
      <el-select v-model="docType" clearable placeholder="全部类型" style="width: 130px" @change="load">
        <el-option v-for="(n, k) in POSTING_DOC_TYPES" :key="k" :value="k" :label="n" />
      </el-select>
      <el-input
        v-model="q"
        clearable
        placeholder="单据号 / 备注"
        style="width: 180px"
        @change="load"
      />
      <el-button :loading="loading" @click="load">
        <el-icon><Refresh /></el-icon>刷新
      </el-button>
      <span class="grow" />
      <template v-if="mode === 'pending' && hasPerm('erp:post')">
        <el-button
          type="primary"
          :disabled="!selectedIds.length"
          :loading="batchBusy"
          @click="confirmBatch"
        >批量确认过账{{ selectedIds.length ? ` (${selectedIds.length})` : '' }}</el-button>
      </template>
      <span class="muted">共 {{ rows.length }} 张单据</span>
    </div>

    <div class="muted pane-hint">
      <template v-if="mode === 'pending'">
        仅展示金蝶已审核且未作废、尚未确认过账的业务单据；确认过账后将转入「已过账单据」页签展示，月末关账前须全部确认。
      </template>
      <template v-else>
        展示本系统对账专员已确认过账的单据台账；未关账月份支持撤回过账，关账后自动锁定不可修改。
      </template>
    </div>

    <div class="card" style="padding: 0" v-loading="loading">
      <el-table
        ref="tableRef"
        :data="rows"
        row-key="id"
        size="small"
        :empty-text="mode === 'pending' ? '暂无待确认过账的已审核单据' : '暂无已过账单据'"
        @selection-change="onSelChange"
      >
        <el-table-column type="expand">
          <template #default="{ row }">
            <el-table :data="row.lines" size="small" style="margin: 0 20px">
              <el-table-column prop="line_no" label="行" width="50" />
              <el-table-column label="物料">
                <template #default="{ row: l }">{{ l.material_code }} {{ l.material }}</template>
              </el-table-column>
              <el-table-column label="数量" width="100">
                <template #default="{ row: l }">{{ l.qty }} {{ l.unit }}</template>
              </el-table-column>
              <el-table-column prop="unit_price" label="单价" width="90" />
              <el-table-column prop="project_code" label="项目号" width="120" />
              <el-table-column label="领用行" width="140">
                <template #default="{ row: l }"><span class="mono">{{ l.bound_line || '' }}</span></template>
              </el-table-column>
            </el-table>
          </template>
        </el-table-column>
        <el-table-column
          v-if="mode === 'pending' && hasPerm('erp:post')"
          type="selection"
          width="44"
        />
        <el-table-column prop="no" label="单据号" width="175">
          <template #default="{ row }"><span class="mono">{{ row.no }}</span></template>
        </el-table-column>
        <el-table-column label="类型" width="95">
          <template #default="{ row }">{{ DOC_TYPES[row.doc_type] || row.doc_type }}</template>
        </el-table-column>
        <el-table-column label="金蝶单据类型" min-width="140" show-overflow-tooltip>
          <template #default="{ row }">{{ row.erp_bill_type || '—' }}</template>
        </el-table-column>
        <el-table-column prop="doc_date" label="单据日期" width="105" />
        <el-table-column label="金蝶状态" width="115">
          <template #default="{ row }">
            <el-tag v-if="row.erp_cancel_status === 'B'" type="danger" size="small">已作废</el-tag>
            <el-tag
              v-else-if="row.erp_doc_status"
              :type="row.erp_doc_status === 'C' ? 'success' : 'warning'"
              size="small"
            >{{ row.erp_doc_status_name || row.erp_doc_status }}</el-tag>
            <span v-else class="muted">—</span>
          </template>
        </el-table-column>
        <el-table-column label="对账状态" width="105">
          <template #default="{ row }">
            <el-button
              v-if="row.open_diff_count > 0"
              size="small"
              link
              type="danger"
              @click="emit('open-diffs')"
            >有差异 ({{ row.open_diff_count }})</el-button>
            <el-tag v-else type="success" size="small" effect="plain">已平</el-tag>
          </template>
        </el-table-column>
        <template v-if="mode === 'posted'">
          <el-table-column label="过账确认人" width="95">
            <template #default="{ row }">{{ row.posted_by || '—' }}</template>
          </el-table-column>
          <el-table-column label="过账确认时间" width="155">
            <template #default="{ row }"><span class="muted">{{ row.posted_at || '—' }}</span></template>
          </el-table-column>
        </template>
        <el-table-column prop="remark" label="备注" min-width="140" show-overflow-tooltip />
        <el-table-column v-if="hasPerm('erp:post')" label="操作" width="120" fixed="right">
          <template #default="{ row }">
            <template v-if="mode === 'pending'">
              <el-button
                size="small"
                type="primary"
                :loading="busyId === row.id"
                @click="confirmOne(row)"
              >确认过账</el-button>
            </template>
            <template v-else>
              <el-tag v-if="row.period_closed" type="info" size="small" effect="plain">已关账锁定</el-tag>
              <el-button
                v-else
                size="small"
                text
                type="warning"
                :loading="busyId === row.id"
                @click="revertOne(row)"
              >撤回过账</el-button>
            </template>
          </template>
        </el-table-column>
      </el-table>
    </div>
  </div>
</template>

<script setup>
import { onMounted, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api } from '../../api'
import { hasPerm } from '../../store'
import { DOC_TYPES } from '../../utils'

const props = defineProps({
  mode: { type: String, required: true }, // 'pending' | 'posted'
  period: { type: String, default: '' },
  refreshKey: { type: Number, default: 0 }
})
const emit = defineEmits(['update:period', 'changed', 'open-diffs'])

const POSTING_DOC_TYPES = {
  LL: DOC_TYPES.LL,
  AB: DOC_TYPES.AB,
  TL: DOC_TYPES.TL,
  BF: DOC_TYPES.BF
}

const tableRef = ref(null)
const rows = ref([])
const loading = ref(false)
const busyId = ref(null)
const batchBusy = ref(false)
const selectedIds = ref([])
const month = ref(props.period || '')
const docType = ref('')
const q = ref('')

watch(
  () => props.period,
  val => {
    const next = val || ''
    if (next !== month.value) {
      month.value = next
      load()
    }
  }
)

watch(
  () => props.refreshKey,
  () => {
    load()
  }
)

function onPeriodChange(val) {
  const next = val || ''
  emit('update:period', next)
  load()
}

function onSelChange(sel) {
  selectedIds.value = (sel || []).map(r => r.id)
}

async function load() {
  loading.value = true
  try {
    const params = new URLSearchParams()
    params.set('exclude_tz', 'true')
    if (props.mode === 'pending') {
      params.set('erp_approved', '1')
      params.set('posted', '0')
    } else {
      params.set('posted', '1')
    }
    if (month.value) params.set('period', month.value)
    if (docType.value) params.set('doc_type', docType.value)
    if (q.value.trim()) params.set('q', q.value.trim())
    rows.value = await api.get(`/api/erp/docs?${params.toString()}`)
    selectedIds.value = []
    tableRef.value?.clearSelection?.()
  } finally {
    loading.value = false
  }
}

async function confirmOne(row) {
  busyId.value = row.id
  try {
    await api.post(`/api/erp/docs/${row.id}/posted?posted=true`)
    ElMessage.success(`单据 ${row.no} 已确认过账，已转入「已过账单据」`)
    await load()
    emit('changed')
  } finally {
    busyId.value = null
  }
}

async function confirmBatch() {
  if (!selectedIds.value.length || batchBusy.value) return
  try {
    await ElMessageBox.confirm(
      `确认将已选的 ${selectedIds.value.length} 张单据标记为「已过账」？确认后单据将转入「已过账单据」页签展示。`,
      '批量确认过账',
      { type: 'info' }
    )
  } catch {
    return
  }
  batchBusy.value = true
  try {
    const r = await api.post('/api/erp/docs/posted-batch', { doc_ids: selectedIds.value, posted: true })
    ElMessage.success(`已批量确认过账 ${r.count} 张单据，已转入「已过账单据」`)
    await load()
    emit('changed')
  } finally {
    batchBusy.value = false
  }
}

async function revertOne(row) {
  try {
    await ElMessageBox.confirm(
      `确认撤回单据 ${row.no} 的过账状态？撤回后单据将退回「待过账单据」，重新确认前该月将无法关账。`,
      '撤回过账',
      { type: 'warning' }
    )
  } catch {
    return
  }
  busyId.value = row.id
  try {
    await api.post(`/api/erp/docs/${row.id}/posted?posted=false`)
    ElMessage.success(`单据 ${row.no} 已撤回过账，退回「待过账单据」`)
    await load()
    emit('changed')
  } finally {
    busyId.value = null
  }
}

onMounted(load)
</script>

<style scoped>
.toolbar {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  padding: 10px 14px;
}
.toolbar .grow { flex: 1; }
.pane-hint {
  margin: 0 2px 10px;
  font-size: 12.5px;
}
</style>
