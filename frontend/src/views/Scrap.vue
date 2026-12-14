<template>
  <div>
    <div v-if="!embedded" class="page-head">
      <div class="head-title">
        <h2>报废批次核销</h2>
        <span class="sub">整件报废先贴标入箱，每周按箱号生成批次清单，统一开具金蝶报废出库单核销（残料不走此流程）</span>
      </div>
    </div>

    <div class="filter-bar">
      <template v-if="hasPerm('disposal:allocate')">
        <el-input
          v-model="fetchNo"
          size="small"
          placeholder="输入金蝶报废单号从金蝶取回，如 QTRK… 或 QTCK…"
          style="width: 280px"
          @keyup.enter="fetchDoc"
        />
        <el-button size="small" :loading="fetching" :disabled="!fetchNo.trim()" @click="fetchDoc">
          <el-icon><Download /></el-icon>从金蝶取报废单
        </el-button>
      </template>
      <span class="grow" />
      <el-checkbox v-if="hasPerm('disposal:allocate')" v-model="hideHistorySrc" size="small">隐藏历史源单</el-checkbox>
      <el-button size="small" :loading="loading" @click="load"><el-icon><Refresh /></el-icon>刷新</el-button>
      <el-button v-if="hasPerm('scrap:build')" size="small" type="primary" @click="build">
        <el-icon><Box /></el-icon>生成本周批次
      </el-button>
    </div>

    <!-- 1. 报废批次列表（主操作区置顶） -->
    <div class="table-card" v-loading="loading">
      <div class="pane-head">
        <span class="pane-title">报废批次清单 <span class="count-pill">{{ batches.length }}</span></span>
        <span class="muted">展开批次查看包含的整件报废明细；核销后实物交仓可在「实物收货确认」页签登记</span>
      </div>
      <el-table :data="batches" row-key="id" empty-text="暂无报废批次">
        <el-table-column type="expand">
          <template #default="{ row }">
            <div class="expand-wrap">
              <div class="expand-title"><span>批次明细（{{ row.items.length }} 项）</span></div>
              <el-table :data="row.items" size="small" border>
                <el-table-column label="物料码" width="145">
                  <template #default="{ row: it }"><span class="mono">{{ it.code }}</span></template>
                </el-table-column>
                <el-table-column prop="material" label="物料名称" min-width="150" />
                <el-table-column label="来源领料单" width="160">
                  <template #default="{ row: it }"><span class="mono muted">{{ it.source_doc || '—' }}</span></template>
                </el-table-column>
                <el-table-column label="报废原因" width="140">
                  <template #default="{ row: it }">{{ dictName('SCRAP_REASON', it.reason) || it.reason || '—' }}</template>
                </el-table-column>
                <el-table-column label="数量" width="100" align="right">
                  <template #default="{ row: it }"><b class="num">{{ it.qty }}</b></template>
                </el-table-column>
              </el-table>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="批次号" width="175">
          <template #default="{ row }"><span class="mono">{{ row.no }}</span></template>
        </el-table-column>
        <el-table-column prop="box" label="报废箱号" width="100" />
        <el-table-column prop="week" label="所属周" width="100" />
        <el-table-column label="明细概况" min-width="200">
          <template #default="{ row }">
            <div class="cell-stack">
              <span class="cell-main">共 {{ row.items.length }} 项</span>
              <span v-if="row.items.length" class="cell-sub">
                {{ row.items[0].material }} × {{ row.items[0].qty }}<template v-if="row.items.length > 1"> 等 {{ row.items.length }} 项</template>
              </span>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="关联报废单" width="165">
          <template #default="{ row }">
            <span v-if="row.erp_doc_no" class="mono">{{ row.erp_doc_no }}</span>
            <span v-else class="muted">未关联</span>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="150">
          <template #default="{ row }">
            <div class="tag-group">
              <el-tag v-if="row.status === 'BOUND'" type="success" size="small">已核销</el-tag>
              <el-tag v-else-if="row.erp_doc_no" type="warning" size="small">部分核销</el-tag>
              <el-tag v-else type="info" size="small">待开单</el-tag>
              <el-tag v-if="row.received" type="success" size="small" effect="plain">实物已交仓</el-tag>
            </div>
          </template>
        </el-table-column>
        <el-table-column v-if="hasPerm('disposal:allocate')" label="挂单核销" width="290" fixed="right">
          <template #default="{ row }">
            <div v-if="row.status !== 'BOUND'">
              <div class="bind-row">
                <el-select v-model="pick[row.id]" filterable placeholder="选报废出库单" size="small" style="width: 195px">
                  <el-option
                    v-for="d in visibleDocs"
                    :key="d.id"
                    :value="d.id"
                    :label="d.no"
                  >
                    <div style="display: flex; align-items: center; justify-content: space-between; gap: 6px">
                      <span class="mono">{{ d.no }}</span>
                      <span v-if="d.src_bill_nos?.length" class="muted" style="font-size: 11px">源:{{ d.src_bill_nos[0] }}</span>
                      <el-tag v-if="d.history_source_only" size="small" type="info" effect="plain">历史</el-tag>
                    </div>
                  </el-option>
                </el-select>
                <el-button size="small" type="primary" :disabled="!pick[row.id]" @click="bind(row)">核销</el-button>
              </div>
              <div v-if="row.suggested_docs?.length" class="sug-row">
                <span class="muted">同源推荐：</span>
                <el-button
                  v-for="sd in row.suggested_docs.slice(0, 2)"
                  :key="sd.id"
                  size="small"
                  link
                  type="success"
                  class="mono"
                  @click="pick[row.id] = sd.id"
                >{{ sd.no }}<template v-if="!sd.erp_approved">(未审)</template></el-button>
              </div>
            </div>
            <span v-else class="muted">已核销完结</span>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <!-- 2. 待入批次的整件报废 -->
    <div class="table-card">
      <div class="pane-head">
        <span class="pane-title">待入批次的整件报废 <span class="count-pill warn">{{ pending.length }}</span></span>
      </div>
      <el-table :data="pending" size="small" empty-text="当前没有待入批次的整件报废">
        <el-table-column label="物料码" width="135">
          <template #default="{ row }"><router-link :to="`/line/${row.line_id}`" class="mono">{{ row.code }}</router-link></template>
        </el-table-column>
        <el-table-column label="物料编码" width="135">
          <template #default="{ row }"><span class="mono">{{ row.material_code }}</span></template>
        </el-table-column>
        <el-table-column prop="material" label="物料名称" min-width="150" show-overflow-tooltip />
        <el-table-column label="待核销数量" width="110" align="right">
          <template #default="{ row }"><b class="num">{{ row.rest }}</b> {{ row.unit }}</template>
        </el-table-column>
        <el-table-column prop="box" label="报废箱号" width="100" />
        <el-table-column prop="holder" label="判废人" width="90" />
        <el-table-column label="来源领料单" width="160" show-overflow-tooltip>
          <template #default="{ row }"><span class="mono muted">{{ row.source_doc || '—' }}</span></template>
        </el-table-column>
        <el-table-column label="登记时间" width="155">
          <template #default="{ row }"><span class="muted num">{{ row.created_at }}</span></template>
        </el-table-column>
      </el-table>
    </div>
  </div>
</template>

<script setup>
import { computed, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { api } from '../api'
import { hasPerm } from '../store'
import { dictName } from '../utils'
import { useRefresh } from '../useRefresh'

defineProps({ embedded: Boolean })
const emit = defineEmits(['changed'])

const loading = ref(false)
const pending = ref([])
const batches = ref([])
const docs = ref([])
const hideHistorySrc = ref(true)
const pick = reactive({})
const fetchNo = ref('')
const fetching = ref(false)

const visibleDocs = computed(() =>
  hideHistorySrc.value ? docs.value.filter(d => !d.history_source_only) : docs.value
)

async function fetchDoc() {
  fetching.value = true
  try {
    const d = await api.post('/api/erp/docs/fetch', { no: fetchNo.value.trim(), doc_type: 'BF' })
    if (!d.erp_approved) ElMessage.warning(`${d.no} 在金蝶尚未审核或已作废，审核生效后才能核销`)
    else ElMessage.success(`已取回 ${d.no}，请在批次列表中选择核销`)
    fetchNo.value = ''
    await load()
    emit('changed')
  } finally { fetching.value = false }
}

async function load() {
  loading.value = true
  try {
    pending.value = await api.get('/api/scrap/pending')
    batches.value = await api.get('/api/scrap/batches')
    if (hasPerm('disposal:allocate')) docs.value = await api.get('/api/erp/docs?doc_type=BF')
  } finally { loading.value = false }
}

async function build() {
  const r = await api.post('/api/scrap/batches/build')
  ElMessage.success(r.created.length ? `已生成 ${r.created.join('、')}` : '没有新的待处置报废')
  load()
}

async function bind(row) {
  const r = await api.post(`/api/scrap/batches/${row.id}/bind?erp_doc_id=${pick[row.id]}`)
  const rest = Number(r.batch_rest || 0)
  if (rest > 0) ElMessage.warning(`报废单不够摊，批次还剩 ${r.batch_rest} 未核销，请再挂一张报废单`)
  else ElMessage[r.leftover.length ? 'warning' : 'success'](r.leftover.length ? '已核销，有未摊完数量进入对账差异' : '已核销')
  await load()
  emit('changed')
}

useRefresh(load)
</script>

<style scoped>
.pane-head {
  display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap;
  padding: 12px 16px; border-bottom: 1px solid var(--line-soft);
}
.pane-title { display: inline-flex; align-items: center; gap: 8px; font-weight: 700; font-size: 14.5px; }
.bind-row { display: flex; align-items: center; gap: 6px; }
.sug-row { display: flex; align-items: center; flex-wrap: wrap; gap: 4px; margin-top: 4px; font-size: 11.5px; }
</style>
