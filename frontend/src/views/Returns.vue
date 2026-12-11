<template>
  <div>
    <div v-if="!embedded" class="page-head">
      <div class="head-title">
        <h2>退库分摊</h2>
        <span class="sub">多对多分摊：一张退料单可摊到多行领料，一行领料也可分多次退；同一行按先领先退自动核销</span>
      </div>
    </div>

    <el-row :gutter="14">
      <el-col :md="15" :xs="24">
        <div class="table-card" v-loading="loading">
          <div class="pane-head">
            <span class="pane-title">待分摊退库登记 <span class="count-pill">{{ rows.length }}</span></span>
            <el-button size="small" @click="load"><el-icon><Refresh /></el-icon>刷新</el-button>
          </div>
          <el-table :data="rows" empty-text="当前没有待分摊的退库登记" @selection-change="v => (sel = v)">
            <el-table-column v-if="hasPerm('disposal:allocate')" type="selection" width="42" />
            <el-table-column label="物料码" width="135">
              <template #default="{ row }">
                <router-link :to="`/line/${row.line_id}`" class="mono">{{ row.code }}</router-link>
              </template>
            </el-table-column>
            <el-table-column label="物料编码" width="130">
              <template #default="{ row }"><span class="mono">{{ row.material_code }}</span></template>
            </el-table-column>
            <el-table-column prop="material" label="物料名称" min-width="140" show-overflow-tooltip />
            <el-table-column label="登记退库" width="95" align="right">
              <template #default="{ row }"><span class="num">{{ row.qty }} {{ row.unit }}</span></template>
            </el-table-column>
            <el-table-column label="待摊数量" width="95" align="right">
              <template #default="{ row }"><b class="num" style="color: var(--brand)">{{ row.rest }}</b> {{ row.unit }}</template>
            </el-table-column>
            <el-table-column prop="holder" label="持有人" width="82" />
            <el-table-column label="来源领料单" width="155" show-overflow-tooltip>
              <template #default="{ row }"><span class="mono muted">{{ row.source_doc || '—' }}</span></template>
            </el-table-column>
            <el-table-column label="登记时间" width="145">
              <template #default="{ row }"><span class="muted num">{{ row.created_at }}</span></template>
            </el-table-column>
          </el-table>
        </div>
      </el-col>

      <el-col v-if="hasPerm('disposal:allocate')" :md="9" :xs="24">
        <div class="card">
          <div class="section-head">
            <h3>匹配金蝶退料单</h3>
          </div>
          <div class="muted" style="margin-bottom: 10px">
            先在金蝶合并开具退料入库单，输入单号取回（或前往「ERP 单据 → 退单数据」手工录入 / 导入）。
          </div>

          <div class="fetch-row">
            <el-input v-model="fetchNo" placeholder="金蝶退料单号，如 QTRK…" @keyup.enter="fetchDoc" />
            <el-button :loading="fetching" :disabled="!fetchNo.trim()" @click="fetchDoc">从金蝶取单</el-button>
          </div>

          <el-select v-model="docId" filterable clearable placeholder="选择退料入库单（TL）" style="width: 100%; margin-top: 10px">
            <el-option
              v-for="d in docs"
              :key="d.id"
              :value="d.id"
              :label="`${d.no} · ${d.doc_date}（${d.lines.length} 行）`"
            >
              <div class="opt-row">
                <span class="mono">{{ d.no }}</span>
                <span class="muted">{{ d.doc_date }} · {{ d.lines.length }} 行</span>
                <el-tag v-if="!d.erp_approved" size="small" type="warning" effect="plain">未审</el-tag>
              </div>
            </el-option>
          </el-select>

          <!-- 选中退料单明细预览 -->
          <div v-if="selectedDoc" class="doc-preview">
            <div class="dp-head">
              <span class="mono"><b>{{ selectedDoc.no }}</b></span>
              <el-tag :type="selectedDoc.erp_approved ? 'success' : 'warning'" size="small" effect="plain">
                {{ selectedDoc.erp_approved ? '金蝶已审核' : (selectedDoc.erp_doc_status_name || '未审核') }}
              </el-tag>
              <span class="grow" />
              <span class="muted">{{ selectedDoc.doc_date }}</span>
            </div>
            <el-table :data="selectedDoc.lines" size="small" border style="margin-top: 6px">
              <el-table-column prop="line_no" label="行" width="44" align="center" />
              <el-table-column label="物料" min-width="120" show-overflow-tooltip>
                <template #default="{ row: l }">
                  <div class="cell-stack">
                    <span class="cell-main">{{ l.material }}</span>
                    <span class="cell-sub mono">{{ l.material_code }}</span>
                  </div>
                </template>
              </el-table-column>
              <el-table-column label="单据数量" width="90" align="right">
                <template #default="{ row: l }"><b class="num">{{ l.qty }}</b> {{ l.unit }}</template>
              </el-table-column>
            </el-table>
          </div>

          <div class="metric-strip" style="margin: 12px 0">
            <div class="metric-cell">
              <div class="mk">已选退库条数</div>
              <div class="mv">{{ sel.length }}</div>
            </div>
            <div class="metric-cell primary">
              <div class="mk">合计待摊数量</div>
              <div class="mv">{{ selSum }}</div>
            </div>
          </div>

          <el-button type="primary" :loading="allocating" :disabled="!docId || !sel.length" style="width: 100%" @click="allocate">
            按物料分摊核销
          </el-button>

          <el-alert
            v-if="result"
            :type="result.leftover.length ? 'warning' : 'success'"
            :closable="false"
            style="margin-top: 10px"
            :title="`已生成 ${result.allocations} 条分摊${result.cross_doc ? '（跨单匹配）' : ''}${result.leftover.length ? '；未摊完：' + result.leftover.map(x => '第' + x.line_no + '行 ' + x.unallocated).join('，') + '，已进对账差异' : ''}`"
          />
        </div>
      </el-col>
    </el-row>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { api } from '../api'
import { hasPerm } from '../store'
import { useRefresh } from '../useRefresh'

defineProps({ embedded: Boolean })
const emit = defineEmits(['changed'])

const loading = ref(false)
const allocating = ref(false)
const rows = ref([])
const sel = ref([])
const docs = ref([])
const docId = ref(null)
const result = ref(null)
const fetchNo = ref('')
const fetching = ref(false)

const selectedDoc = computed(() => docs.value.find(d => d.id === docId.value) || null)
const selSum = computed(() => +sel.value.reduce((a, r) => a + +r.rest, 0).toFixed(3))

async function fetchDoc() {
  fetching.value = true
  try {
    const d = await api.post('/api/erp/docs/fetch', { no: fetchNo.value.trim(), doc_type: 'TL' })
    if (!d.erp_approved) ElMessage.warning(`${d.no} 在金蝶尚未审核或已作废，审核生效后才能分摊`)
    else ElMessage.success(`已取回 ${d.no}`)
    await load()
    docId.value = d.id
    fetchNo.value = ''
    emit('changed')
  } finally { fetching.value = false }
}

async function load() {
  loading.value = true
  try {
    rows.value = await api.get('/api/returns/pending')
    if (hasPerm('disposal:allocate')) docs.value = await api.get('/api/erp/docs?doc_type=TL')
  } finally { loading.value = false }
}

async function allocate() {
  allocating.value = true
  try {
    result.value = await api.post('/api/returns/allocate', {
      erp_doc_id: docId.value,
      event_ids: sel.value.map(r => r.event_id)
    })
    ElMessage.success('分摊核销完成')
    await load()
    emit('changed')
  } finally { allocating.value = false }
}

useRefresh(load)
</script>

<style scoped>
.pane-head {
  display: flex; align-items: center; justify-content: space-between;
  padding: 12px 16px; border-bottom: 1px solid var(--line-soft);
}
.pane-title { display: inline-flex; align-items: center; gap: 8px; font-weight: 700; font-size: 14.5px; }
.fetch-row { display: flex; gap: 8px; }
.opt-row { display: flex; align-items: center; justify-content: space-between; gap: 8px; width: 100%; }
.doc-preview {
  margin-top: 10px; padding: 10px; background: var(--surface-sub);
  border: 1px solid var(--line-soft); border-radius: 8px;
}
.dp-head { display: flex; align-items: center; gap: 8px; font-size: 13px; }
.dp-head .grow { flex: 1; }
</style>
