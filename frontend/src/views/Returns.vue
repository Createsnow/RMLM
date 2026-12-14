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
            <div style="display: flex; gap: 8px; align-items: center">
              <el-button
                v-if="hasPerm('disposal:allocate') && matchedPendingRows.length"
                size="small"
                type="success"
                plain
                @click="selectMatched"
              >勾选同源退库 ({{ matchedPendingRows.length }})</el-button>
              <el-button size="small" @click="load"><el-icon><Refresh /></el-icon>刷新</el-button>
            </div>
          </div>
          <el-table ref="pendingTableRef" :data="rows" empty-text="当前没有待分摊的退库登记" @selection-change="v => (sel = v)">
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
            <el-table-column label="来源领料单" width="185" show-overflow-tooltip>
              <template #default="{ row }">
                <div class="cell-stack">
                  <span class="mono muted">{{ row.source_doc || '—' }}<template v-if="row.source_line_no"> #{{ row.source_line_no }}</template></span>
                  <el-tag v-if="isRowMatched(row)" size="small" type="success" effect="plain" style="width: fit-content; margin-top: 2px">同源匹配</el-tag>
                </div>
              </template>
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
            先在金蝶合并开具退料入库单，输入单号取回（或前往「金蝶单据 → 退废单据」手工录入 / 导入）。
          </div>

          <div class="fetch-row">
            <el-input v-model="fetchNo" placeholder="金蝶退料单号，如 QTRK…" @keyup.enter="fetchDoc" />
            <el-button :loading="fetching" :disabled="!fetchNo.trim()" @click="fetchDoc">从金蝶取单</el-button>
          </div>

          <div style="display: flex; align-items: center; justify-content: space-between; margin-top: 10px">
            <span class="muted" style="font-size: 12px">系统将优先匹配同源领料单的退库记录</span>
            <el-checkbox v-model="hideHistorySrc" size="small">隐藏历史源单</el-checkbox>
          </div>

          <el-select v-model="docId" filterable clearable placeholder="选择退料入库单（TL）" style="width: 100%; margin-top: 6px">
            <el-option
              v-for="d in visibleDocs"
              :key="d.id"
              :value="d.id"
              :label="`${d.no} · ${d.doc_date}（${d.lines.length} 行）`"
            >
              <div class="opt-row">
                <span class="mono">{{ d.no }}</span>
                <span class="muted">{{ d.doc_date }} · {{ d.lines.length }} 行<template v-if="d.src_bill_nos?.length"> · 源:{{ d.src_bill_nos[0] }}</template></span>
                <el-tag v-if="d.history_source_only" size="small" type="info" effect="plain">历史源单</el-tag>
                <el-tag v-else-if="!d.erp_approved" size="small" type="warning" effect="plain">未审</el-tag>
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
              <el-tag v-if="selectedDoc.history_source_only" type="info" size="small" effect="plain">历史源单</el-tag>
              <span class="grow" />
              <span class="muted">{{ selectedDoc.doc_date }}</span>
            </div>
            <el-table :data="selectedDoc.lines" size="small" border style="margin-top: 6px">
              <el-table-column prop="line_no" label="行" width="44" align="center" />
              <el-table-column label="物料" min-width="115" show-overflow-tooltip>
                <template #default="{ row: l }">
                  <div class="cell-stack">
                    <span class="cell-main">{{ l.material }}</span>
                    <span class="cell-sub mono">{{ l.material_code }}</span>
                  </div>
                </template>
              </el-table-column>
              <el-table-column label="源领料单" min-width="115" show-overflow-tooltip>
                <template #default="{ row: l }">
                  <span v-if="l.src_bill_no" class="mono">{{ l.src_bill_no }}<template v-if="l.src_line_no"> #{{ l.src_line_no }}</template></span>
                  <span v-else class="muted">—</span>
                </template>
              </el-table-column>
              <el-table-column label="待摊 / 总量" width="95" align="right">
                <template #default="{ row: l }"><b class="num">{{ l.unallocated_qty ?? l.qty }}</b> / {{ l.qty }}</template>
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
            :title="`已生成 ${result.allocations} 条分摊${result.source_matched ? `（其中同源匹配 ${result.source_matched} 条）` : ''}${result.cross_doc ? '（跨单匹配）' : ''}${result.leftover.length ? '；未摊完：' + result.leftover.map(x => '第' + x.line_no + '行 ' + x.unallocated).join('，') + '，已进对账差异' : ''}`"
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

const pendingTableRef = ref(null)
const loading = ref(false)
const allocating = ref(false)
const rows = ref([])
const sel = ref([])
const docs = ref([])
const docId = ref(null)
const hideHistorySrc = ref(true)
const result = ref(null)
const fetchNo = ref('')
const fetching = ref(false)

const visibleDocs = computed(() =>
  hideHistorySrc.value ? docs.value.filter(d => !d.history_source_only) : docs.value
)
const selectedDoc = computed(() => docs.value.find(d => d.id === docId.value) || null)
const selSum = computed(() => +sel.value.reduce((a, r) => a + +r.rest, 0).toFixed(3))

function isRowMatched(row) {
  if (!selectedDoc.value) return false
  return (selectedDoc.value.lines || []).some(l => {
    if (l.material_code !== row.material_code || Number(l.unallocated_qty ?? l.qty) <= 0) return false
    if (l.src_entry_id && row.source_erp_entry_id && Number(l.src_entry_id) === Number(row.source_erp_entry_id)) return true
    return Boolean(l.src_bill_no && row.source_doc && l.src_bill_no === row.source_doc)
  })
}

const matchedPendingRows = computed(() => rows.value.filter(isRowMatched))

function selectMatched() {
  if (!pendingTableRef.value) return
  pendingTableRef.value.clearSelection()
  for (const r of matchedPendingRows.value) {
    pendingTableRef.value.toggleRowSelection(r, true)
  }
}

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
