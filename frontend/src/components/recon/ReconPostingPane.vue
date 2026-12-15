<template>
  <div class="posting-pane">
    <div class="filter-bar">
      <el-radio-group :model-value="mode" size="small" @update:model-value="onModeChange">
        <el-radio-button value="pending">
          待过账<template v-if="pendingCount != null"> ({{ pendingCount }})</template>
        </el-radio-button>
        <el-radio-button value="posted">
          已过账<template v-if="postedCount != null"> ({{ postedCount }})</template>
        </el-radio-button>
      </el-radio-group>
      <el-date-picker
        v-model="month"
        type="month"
        value-format="YYYY-MM"
        clearable
        size="small"
        placeholder="全部月份"
        style="width: 132px"
        @change="onPeriodChange"
      />
      <el-select v-model="docType" clearable size="small" placeholder="全部类型" style="width: 126px" @change="load">
        <el-option v-for="(n, k) in POSTING_DOC_TYPES" :key="k" :value="k" :label="n" />
      </el-select>
      <el-input
        v-model="q"
        clearable
        size="small"
        placeholder="单据号 / 备注"
        style="width: 185px"
        @change="load"
        @clear="load"
      >
        <template #prefix><el-icon><Search /></el-icon></template>
      </el-input>
      <el-button size="small" :loading="loading" @click="load">
        <el-icon v-if="!loading"><Refresh /></el-icon>刷新
      </el-button>
      <span class="grow" />
      <el-button
        v-if="mode === 'pending' && hasPerm('erp:post')"
        size="small"
        type="primary"
        :disabled="!selectedIds.length"
        :loading="batchBusy"
        @click="confirmBatch"
      >批量确认过账{{ selectedIds.length ? ` (${selectedIds.length})` : '' }}</el-button>
      <span class="count-hint">共 <b>{{ rows.length }}</b> 张单据</span>
    </div>

    <div class="hint-foot" style="margin: 0 2px 10px">
      <template v-if="mode === 'pending'">
        仅展示金蝶已审核且未作废、纳入当期对账的未过账业务单据（历史源单免计）；确认过账后转入「已过账」，月末关账前须全部确认。
      </template>
      <template v-else>
        展示对账专员已确认过账的单据台账；未关账月份支持撤回过账，关账后自动锁定不可修改。
      </template>
    </div>

    <div class="table-card" v-loading="loading">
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
            <div class="expand-wrap">
              <div class="expand-title"><span>单据明细（{{ row.lines.length }} 行）</span></div>
              <el-table :data="row.lines" size="small" border>
                <el-table-column prop="line_no" label="行号" width="60" align="center" />
                <el-table-column label="物料编码" width="145">
                  <template #default="{ row: l }"><span class="mono">{{ l.material_code }}</span></template>
                </el-table-column>
                <el-table-column prop="material" label="物料名称" min-width="145" show-overflow-tooltip />
                <el-table-column label="规格型号" min-width="140" show-overflow-tooltip>
                  <template #default="{ row: l }"><span class="muted">{{ l.spec || '—' }}</span></template>
                </el-table-column>
                <el-table-column label="数量" width="100" align="right">
                  <template #default="{ row: l }"><b class="num">{{ l.qty }}</b> {{ l.unit }}</template>
                </el-table-column>
                <el-table-column label="单价" width="90" align="right">
                  <template #default="{ row: l }"><span class="num">{{ l.unit_price ?? '—' }}</span></template>
                </el-table-column>
                <el-table-column label="项目号" width="115">
                  <template #default="{ row: l }"><span class="mono">{{ l.project_code || '—' }}</span></template>
                </el-table-column>
                <el-table-column label="绑定领用行" min-width="135">
                  <template #default="{ row: l }">
                    <span v-if="l.bound_line" class="mono">{{ l.bound_line }}</span>
                    <span v-else class="muted">—</span>
                  </template>
                </el-table-column>
              </el-table>
            </div>
          </template>
        </el-table-column>
        <el-table-column v-if="mode === 'pending' && hasPerm('erp:post')" type="selection" width="42" />
        <el-table-column label="单据号" width="175">
          <template #default="{ row }">
            <el-button
              v-if="hasPerm('erp:view')"
              size="small"
              link
              type="primary"
              class="mono"
              @click="router.push({ path: '/erp', query: { q: row.no } })"
            >{{ row.no }}</el-button>
            <span v-else class="mono">{{ row.no }}</span>
          </template>
        </el-table-column>
        <el-table-column label="单据类型" width="105">
          <template #default="{ row }">
            <el-tag size="small" effect="plain" type="info">{{ DOC_TYPES[row.doc_type] || row.doc_type }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="金蝶单据类型" min-width="140" show-overflow-tooltip>
          <template #default="{ row }">{{ row.erp_bill_type || '—' }}</template>
        </el-table-column>
        <el-table-column prop="doc_date" label="单据日期" width="105" />
        <el-table-column label="金蝶状态" width="100">
          <template #default="{ row }">
            <el-tag v-if="row.erp_cancel_status === 'B'" type="danger" size="small">已作废</el-tag>
            <el-tag v-else-if="row.erp_doc_status" :type="row.erp_doc_status === 'C' ? 'success' : 'warning'" size="small">
              {{ row.erp_doc_status_name || row.erp_doc_status }}
            </el-tag>
            <span v-else class="muted">—</span>
          </template>
        </el-table-column>
        <el-table-column label="对账状态" width="105">
          <template #default="{ row }">
            <el-button v-if="row.open_diff_count > 0" size="small" link type="danger" @click="emit('open-diffs', row.no)">
              有差异 ({{ row.open_diff_count }})
            </el-button>
            <el-tag v-else type="success" size="small" effect="plain">已平</el-tag>
          </template>
        </el-table-column>
        <template v-if="mode === 'posted'">
          <el-table-column label="过账确认人" width="95">
            <template #default="{ row }">{{ row.posted_by || '—' }}</template>
          </el-table-column>
          <el-table-column label="过账确认时间" width="155">
            <template #default="{ row }"><span class="muted num">{{ row.posted_at || '—' }}</span></template>
          </el-table-column>
        </template>
        <el-table-column prop="remark" label="备注" min-width="140" show-overflow-tooltip>
          <template #default="{ row }">{{ row.remark || '—' }}</template>
        </el-table-column>
        <el-table-column v-if="hasPerm('erp:post')" label="操作" width="115" fixed="right" align="center">
          <template #default="{ row }">
            <template v-if="mode === 'pending'">
              <el-button size="small" type="primary" :loading="busyId === row.id" @click="confirmOne(row)">确认过账</el-button>
            </template>
            <template v-else>
              <el-tag v-if="row.period_closed" type="info" size="small" effect="plain">已关账锁</el-tag>
              <el-button v-else size="small" link type="warning" :loading="busyId === row.id" @click="revertOne(row)">撤回过账</el-button>
            </template>
          </template>
        </el-table-column>
      </el-table>
    </div>
  </div>
</template>

<script setup>
import { onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api } from '../../api'
import { hasPerm } from '../../store'
import { DOC_TYPES } from '../../utils'

const props = defineProps({
  mode: { type: String, default: 'pending' },
  period: { type: String, default: '' },
  pendingCount: { type: Number, default: null },
  postedCount: { type: Number, default: null },
  refreshKey: { type: Number, default: 0 }
})
const emit = defineEmits(['update:mode', 'update:period', 'changed', 'open-diffs'])
const router = useRouter()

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

watch(() => props.period, val => {
  const next = val || ''
  if (next !== month.value) {
    month.value = next
    load()
  }
})
watch(() => props.mode, () => { load() })
watch(() => props.refreshKey, () => { load() })

function onModeChange(val) {
  emit('update:mode', val)
}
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
      params.set('exclude_history_src', 'true')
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
    ElMessage.success(`单据 ${row.no} 已确认过账`)
    await load()
    emit('changed')
  } finally { busyId.value = null }
}

async function confirmBatch() {
  if (!selectedIds.value.length || batchBusy.value) return
  try {
    await ElMessageBox.confirm(
      `确认将已选的 ${selectedIds.value.length} 张单据标记为「已过账」？`,
      '批量确认过账',
      { type: 'info' }
    )
  } catch { return }
  batchBusy.value = true
  try {
    const r = await api.post('/api/erp/docs/posted-batch', { doc_ids: selectedIds.value, posted: true })
    ElMessage.success(`已批量确认过账 ${r.count} 张单据`)
    await load()
    emit('changed')
  } finally { batchBusy.value = false }
}

async function revertOne(row) {
  try {
    await ElMessageBox.confirm(
      `确认撤回单据 ${row.no} 的过账状态？撤回后单据将退回「待过账」，重新确认前该月将无法关账。`,
      '撤回过账',
      { type: 'warning' }
    )
  } catch { return }
  busyId.value = row.id
  try {
    await api.post(`/api/erp/docs/${row.id}/posted?posted=false`)
    ElMessage.success(`单据 ${row.no} 已撤回过账`)
    await load()
    emit('changed')
  } finally { busyId.value = null }
}

onMounted(load)
</script>
