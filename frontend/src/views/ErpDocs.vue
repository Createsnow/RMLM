<template>
  <div>
    <div class="page-head">
      <h2>ERP 单据</h2>
      <span class="sub">金蝶只读镜像：同步保留全部单据状态，可任意绑定；仅金蝶已审核且未作废单据参与对账，是否过账由对账专员核对后手动确认</span>
      <span class="grow" />
      <el-select v-model="type" clearable placeholder="全部类型" style="width: 125px" @change="load">
        <el-option v-for="(n, k) in DOC_TYPES" :key="k" :value="k" :label="n" />
      </el-select>
      <el-select v-model="erpStatus" clearable placeholder="金蝶状态" style="width: 115px" @change="load">
        <el-option v-for="(n, k) in ERP_STATUS_NAMES" :key="k" :value="k" :label="`${k} ${n}`" />
      </el-select>
      <el-select v-model="postedFilter" clearable placeholder="对账过账" style="width: 110px" @change="load">
        <el-option value="1" label="已过账" />
        <el-option value="0" label="未过账" />
      </el-select>
      <el-input v-model="q" placeholder="单据号 / 备注" clearable style="width: 165px" @change="load" />
      <template v-if="hasPerm('erp:manage')">
        <el-dropdown split-button :disabled="syncing" @click="syncK3(false)" @command="syncK3(true)">
          {{ syncing ? '同步中…' : '从金蝶同步领料单' }}
          <template #dropdown><el-dropdown-menu><el-dropdown-item command="full">全量同步（忽略增量水位，较慢）</el-dropdown-item></el-dropdown-menu></template>
        </el-dropdown>
        <el-button type="primary" @click="openNew"><el-icon><Plus /></el-icon>录入单据</el-button>
        <el-upload :show-file-list="false" :http-request="doImport" accept=".xlsx"><el-button><el-icon><Upload /></el-icon>Excel 导入</el-button></el-upload>
      </template>
    </div>
    <div v-if="sync.configured && hasPerm('erp:manage')" class="card sync-bar">
      <span>金蝶自动同步：</span>
      <el-tag v-if="!sync.scheduler" type="danger" size="small">定时任务未启动（.env RMLM_SCHEDULER=0）</el-tag>
      <el-tag v-else-if="sync.auto?.enabled" type="success" size="small">每 {{ intervalText(sync.auto.interval) }}</el-tag>
      <el-tag v-else type="info" size="small">已关闭</el-tag>
      <span class="muted">最近同步 {{ sync.last_run_at || '尚未同步' }}</span>
      <span v-if="sync.scheduler && sync.auto?.next_run_at" class="muted">下次约 {{ sync.auto.next_run_at }} 后</span>
      <span v-if="!sync.last_run_at && sync.start_date" class="muted">首次同步从 {{ sync.start_date }} 起</span>
      <span class="grow" />
      <el-button v-if="hasPerm('sys:sync_settings')" size="small" @click="openAuto">自动同步设置</el-button>
    </div>

    <div v-if="filters" class="card filter-card">
      <div class="filter-head">
        <span class="filter-title">当前单据筛选字段与生效值</span>
        <el-tag :type="sync.configured ? 'success' : 'info'" size="small" effect="plain">
          {{ sync.configured ? '已接入金蝶' : '未配置金蝶（手工 / 导入）' }}
        </el-tag>
        <span class="muted">展示当前列表查询条件与金蝶拉单实际生效的筛选字段和值</span>
        <span class="grow" />
        <el-button size="small" link type="primary" @click="showFilters = !showFilters">
          {{ showFilters ? '收起' : '展开' }}
        </el-button>
      </div>
      <div v-show="showFilters" class="filter-body">
        <div class="filter-sec">
          <div class="filter-sec-title">1. 本页列表筛选（<span class="mono">GET /api/erp/docs</span>）</div>
          <div class="filter-chips">
            <span class="fchip">
              <span class="mono fkey">doc_type</span>（单据类型）：
              <b>{{ type ? `${type} ${DOC_TYPES[type] || ''}` : '全部' }}</b>
              <span class="muted"> · 可选值：{{ pageTypeOptions }}</span>
            </span>
            <span class="fchip">
              <span class="mono fkey">erp_doc_status</span>（金蝶状态）：
              <b>{{ erpStatus ? `${erpStatus} ${ERP_STATUS_NAMES[erpStatus] || ''}` : '全部' }}</b>
            </span>
            <span class="fchip">
              <span class="mono fkey">posted</span>（对账过账）：
              <b>{{ postedFilter === '1' ? '已过账' : postedFilter === '0' ? '未过账' : '全部' }}</b>
            </span>
            <span class="fchip">
              <span class="mono fkey">q</span>（关键字 · 匹配 <span class="mono">no</span> 单据号 / <span class="mono">remark</span> 备注）：
              <b>{{ q.trim() || '不限' }}</b>
            </span>
            <span class="fchip">
              排序与上限：<span class="mono">{{ filters.page_query?.order || 'id DESC' }}</span>，最多 <b>{{ filters.page_query?.limit || 300 }}</b> 条（当前显示 <b>{{ rows.length }}</b> 条）
            </span>
          </div>
        </div>

        <div class="filter-sec">
          <div class="filter-sec-title">2. 金蝶批量拉取领料单（<span class="mono">LL</span> · <span class="mono">ExecuteBillQuery</span>）</div>
          <el-table :data="filters.k3_batch?.fields || []" size="small" border>
            <el-table-column label="筛选字段" width="270">
              <template #default="{ row }"><span class="mono">{{ row.field }}</span></template>
            </el-table-column>
            <el-table-column prop="label" label="含义" width="95" />
            <el-table-column label="当前生效值">
              <template #default="{ row }">
                <template v-if="Array.isArray(row.value) && row.value.length">
                  <el-tag v-for="v in row.value" :key="v" size="small" effect="plain" style="margin: 0 6px 2px 0">{{ v }}</el-tag>
                  <div class="muted">{{ row.display }}</div>
                </template>
                <span v-else>{{ row.display }}</span>
              </template>
            </el-table-column>
          </el-table>
          <div v-if="filters.k3_batch?.filter_string" class="filter-expr">
            <span class="muted">实际 FilterString：</span>
            <code class="mono">{{ filters.k3_batch.filter_string }}</code>
            <el-button size="small" link type="primary" @click="copyExpr(filters.k3_batch.filter_string)">复制</el-button>
          </div>
        </div>

        <div class="filter-sec">
          <div class="filter-sec-title">3. 金蝶按单号取单（<span class="mono">TL</span> 退料 / <span class="mono">BF</span> 报废）及其他类型</div>
          <div class="filter-chips">
            <span v-for="item in filters.k3_fetch_one?.fields || []" :key="item.field" class="fchip">
              <span class="mono fkey">{{ item.field }}</span>（{{ item.label }}）：{{ item.display }}
            </span>
            <span class="fchip muted">
              <span class="mono">AB</span>（A 转 B 单）、<span class="mono">TZ</span>（调整单）一期不从金蝶自动拉取，支持手工录入或 Excel 导入。
            </span>
          </div>
        </div>
      </div>
    </div>

    <div class="card" style="padding: 0">
      <el-table :data="rows" row-key="id">
        <el-table-column type="expand"><template #default="{ row }">
          <el-table :data="row.lines" size="small" style="margin: 0 20px">
            <el-table-column prop="line_no" label="行" width="50" />
            <el-table-column label="物料"><template #default="{ row: l }">{{ l.material_code }} {{ l.material }}</template></el-table-column>
            <el-table-column label="数量" width="100"><template #default="{ row: l }">{{ l.qty }} {{ l.unit }}</template></el-table-column>
            <el-table-column prop="unit_price" label="单价" width="90" />
            <el-table-column prop="project_code" label="项目号" width="120" />
            <el-table-column v-if="row.doc_type === 'TZ'" prop="ref_line_no" label="原单行" width="70" />
            <el-table-column label="领用行" width="120"><template #default="{ row: l }"><span class="mono">{{ l.bound_line || '' }}</span></template></el-table-column>
          </el-table>
        </template></el-table-column>
        <el-table-column prop="no" label="单据号" width="175" />
        <el-table-column label="类型" width="95"><template #default="{ row }">{{ DOC_TYPES[row.doc_type] }}</template></el-table-column>
        <el-table-column label="金蝶单据类型" min-width="145" show-overflow-tooltip>
          <template #default="{ row }">{{ row.erp_bill_type || '—' }}</template>
        </el-table-column>
        <el-table-column prop="doc_date" label="日期" width="105" />
        <el-table-column label="金蝶状态 / 作废" width="145">
          <template #default="{ row }">
            <template v-if="row.erp_doc_status || row.erp_cancel_status">
              <el-tag v-if="row.erp_doc_status" :type="erpStatusTag(row.erp_doc_status)" size="small">
                {{ row.erp_doc_status_name || row.erp_doc_status }}
              </el-tag>
              <el-tag v-if="row.erp_cancel_status === 'B'" type="danger" size="small" style="margin-left: 4px">已作废</el-tag>
              <span v-else-if="row.erp_cancel_status === 'A'" class="muted" style="margin-left: 4px">未作废</span>
            </template>
            <span v-else class="muted">—</span>
          </template>
        </el-table-column>
        <el-table-column label="对账过账" width="85">
          <template #default="{ row }">
            <el-tag :type="row.posted ? 'success' : 'info'" size="small">{{ row.posted ? '已过账' : '未过账' }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="金蝶修改时间" width="155">
          <template #default="{ row }"><span class="muted">{{ row.erp_modified_at || '—' }}</span></template>
        </el-table-column>
        <el-table-column prop="remark" label="备注" min-width="140" show-overflow-tooltip />
        <el-table-column label="原单" width="130"><template #default="{ row }">{{ row.ref_doc_no || '' }}</template></el-table-column>
        <el-table-column label="状态 / 操作" width="230" fixed="right"><template #default="{ row }">
          <el-tooltip
            v-if="hasPerm('erp:post')"
            :disabled="row.posted || canConfirmPost(row)"
            content="金蝶尚未审核或已作废，不能确认过账"
            placement="top"
          >
            <span>
              <el-button
                size="small"
                text
                :type="row.posted ? 'warning' : 'primary'"
                :disabled="!row.posted && !canConfirmPost(row)"
                @click="togglePosted(row)"
              >{{ row.posted ? '改为未过账' : '确认过账' }}</el-button>
            </span>
          </el-tooltip>
          <template v-if="row.doc_type === 'TZ'">
            <el-tag v-if="row.finance_approved" type="success" size="small">复核已审</el-tag>
            <el-button v-else-if="hasPerm('erp:finance_approve')" size="small" type="primary" @click="finApprove(row)">调整单复核</el-button>
            <span v-else class="muted">待复核</span>
          </template>
          <template v-if="['TL','BF'].includes(row.doc_type)">
            <el-tag v-if="row.received" type="success" size="small">实物已接收</el-tag>
            <el-button v-else-if="hasPerm('wh:receive')" size="small" type="primary" :disabled="!row.erp_approved" @click="receive(row)">确认实物</el-button>
            <span v-else class="muted">待实物确认</span>
          </template>
        </template></el-table-column>
      </el-table>
    </div>
    <div class="muted">Excel 列：单据号 | 类型(LL/AB/TL/BF/TZ) | 日期 | 已过账(是/否) | 备注 | 原单号 | 行号 | 物料编码 | 数量 | 单价 | 项目号 | 原单行号（每行一条明细，同单据号自动合并）</div>

    <el-dialog v-model="dlg" title="录入金蝶单据" width="720px">
      <el-form label-width="90px">
        <el-row :gutter="10">
          <el-col :span="12"><el-form-item label="单据号" required><el-input v-model="f.no" /></el-form-item></el-col>
          <el-col :span="12"><el-form-item label="类型" required>
            <el-select v-model="f.doc_type" style="width: 100%"><el-option v-for="(n, k) in DOC_TYPES" :key="k" :value="k" :label="n" /></el-select>
          </el-form-item></el-col>
          <el-col :span="12"><el-form-item label="日期"><el-date-picker v-model="f.doc_date" value-format="YYYY-MM-DD" style="width: 100%" /></el-form-item></el-col>
          <el-col :span="12"><el-form-item label="金蝶状态">
            <el-select v-model="f.erp_doc_status" style="width: 100%">
              <el-option v-for="(n, k) in ERP_STATUS_NAMES" :key="k" :value="k" :label="`${k} ${n}`" />
            </el-select>
          </el-form-item></el-col>
          <el-col v-if="hasPerm('erp:post')" :span="12"><el-form-item label="对账过账"><el-switch v-model="f.posted" /></el-form-item></el-col>
          <el-col :span="24"><el-form-item label="备注"><el-input v-model="f.remark" placeholder="领料单请填中台申请号，如 REQ-20261102-0001" /></el-form-item></el-col>
          <el-col v-if="f.doc_type === 'TZ'" :span="24"><el-form-item label="被调整原单" required><el-input v-model="f.ref_doc_no" /></el-form-item></el-col>
        </el-row>
        <el-table :data="f.lines" size="small">
          <el-table-column label="行" width="50"><template #default="{ $index }">{{ $index + 1 }}</template></el-table-column>
          <el-table-column label="物料编码"><template #default="{ row }"><el-input v-model="row.material_code" size="small" /></template></el-table-column>
          <el-table-column label="数量" width="110"><template #default="{ row }"><el-input v-model="row.qty" size="small" /></template></el-table-column>
          <el-table-column label="单价" width="100"><template #default="{ row }"><el-input v-model="row.unit_price" size="small" /></template></el-table-column>
          <el-table-column label="项目号" width="120"><template #default="{ row }"><el-input v-model="row.project_code" size="small" /></template></el-table-column>
          <el-table-column v-if="f.doc_type === 'TZ'" label="原单行" width="80"><template #default="{ row }"><el-input v-model="row.ref_line_no" size="small" /></template></el-table-column>
        </el-table>
        <el-button size="small" style="margin-top: 6px" @click="f.lines.push({ material_code: '', qty: '' })">加一行</el-button>
      </el-form>
      <template #footer><el-button type="primary" @click="save">保存</el-button></template>
    </el-dialog>

    <el-dialog v-model="autoDlg" title="金蝶领料单自动同步设置" width="460px">
      <el-form label-width="90px">
        <el-form-item label="自动同步"><el-switch v-model="auto.enabled" active-text="开启" inactive-text="关闭" /></el-form-item>
        <el-form-item label="同步间隔">
          <el-select v-model="auto.interval" :disabled="!auto.enabled" style="width: 100%">
            <el-option v-for="m in sync.auto?.options || []" :key="m" :value="m" :label="`每 ${intervalText(m)}`" />
          </el-select>
        </el-form-item>
      </el-form>
      <div class="muted">按上次同步（含手动同步）时间加间隔，在之后的第一次定时巡检（每 15 分钟一次）时拉取；关闭后只能手动同步。
        首次同步只拉 .env 里 K3_SYNC_START_DATE（默认今天往前 3 个月）之后的单据。</div>
      <template #footer><el-button type="primary" @click="saveAuto">保存</el-button></template>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api } from '../api'
import { hasPerm } from '../store'
import { DOC_TYPES, copyText, today } from '../utils'
import { useRefresh } from '../useRefresh'

const ERP_STATUS_NAMES = { Z: '暂存', A: '创建', B: '审核中', C: '已审核', D: '重新审核' }
const rows = ref([])
const type = ref('')
const erpStatus = ref('')
const postedFilter = ref('')
const q = ref('')
const dlg = ref(false)
const f = reactive({})
const syncing = ref(false)
const sync = ref({ configured: false })
const showFilters = ref(true)
const autoDlg = ref(false)
const auto = reactive({ enabled: true, interval: 15 })
const filters = computed(() => sync.value?.filters || null)
const pageTypeOptions = computed(() => (filters.value?.page_query?.fields?.find(x => x.field === 'doc_type')?.options || Object.keys(DOC_TYPES))
  .map(k => `${k} ${DOC_TYPES[k] || ''}`.trim()).join(' / '))
function erpStatusTag(code) {
  if (code === 'C') return 'success'
  if (code === 'B' || code === 'D') return 'warning'
  return 'info'
}
function canConfirmPost(row) {
  if (row.erp_doc_status || row.erp_cancel_status || row.source === 'API') return !!row.erp_approved
  return true
}
function intervalText(m) { return m % 60 ? `${m} 分钟` : `${m / 60} 小时` }
async function loadSync() { sync.value = await api.get('/api/erp/docs/sync/status') }
async function copyExpr(expr) {
  if (await copyText(expr)) ElMessage.success('已复制 FilterString 表达式')
  else ElMessage.warning('复制失败，请手动选中复制')
}
function openAuto() { Object.assign(auto, { enabled: sync.value.auto.enabled, interval: sync.value.auto.interval }); autoDlg.value = true }
async function saveAuto() {
  sync.value = await api.put('/api/erp/docs/sync/settings', { enabled: auto.enabled, interval: auto.interval })
  ElMessage.success('已保存')
  autoDlg.value = false
}
async function syncK3(full) {
  if (full) {
    try {
      await ElMessageBox.confirm('全量同步会忽略增量水位，从金蝶重新拉取起始日期（.env 的 K3_SYNC_START_DATE，默认今天往前 3 个月）之后的研发领料单（研发测试、客供领料其他出库单），用于新增单据类型或补漏，耗时较长。继续？', '全量同步', { type: 'warning' })
    } catch { return }
  }
  syncing.value = true
  try {
    const r = await api.post(`/api/erp/docs/sync${full ? '?full=true' : ''}`)
    ElMessage[r.errors?.length ? 'warning' : 'success'](`金蝶领料单：取回 ${r.fetched}，新增 ${r.created}，更新 ${r.updated}，自动生成领用行 ${r.auto_bound}${r.materials_created ? `，自动补齐物料 ${r.materials_created}` : ''}${r.errors?.length ? `，跳过 ${r.errors.length} 张（已派待办）` : ''}`)
    load()
    loadSync()
  } finally { syncing.value = false }
}
async function load() {
  const params = new URLSearchParams()
  if (type.value) params.set('doc_type', type.value)
  if (erpStatus.value) params.set('erp_doc_status', erpStatus.value)
  if (postedFilter.value) params.set('posted', postedFilter.value)
  if (q.value) params.set('q', q.value)
  rows.value = await api.get(`/api/erp/docs?${params.toString()}`)
}
function openNew() {
  Object.assign(f, {
    no: '', doc_type: 'LL', doc_date: today(), posted: false,
    erp_doc_status: 'C', erp_cancel_status: 'A',
    remark: '', ref_doc_no: '', lines: [{ material_code: '', qty: '' }]
  })
  dlg.value = true
}
async function save() {
  const body = { ...f, ref_doc_no: f.ref_doc_no || null, lines: f.lines.filter(l => l.material_code).map((l, i) => ({
    line_no: i + 1, material_code: l.material_code, qty: +l.qty, unit_price: l.unit_price ? +l.unit_price : null,
    project_code: l.project_code || null, ref_line_no: l.ref_line_no ? +l.ref_line_no : null })) }
  await api.post('/api/erp/docs', body)
  ElMessage.success('已保存')
  dlg.value = false
  load()
}
async function doImport({ file }) { const r = await api.upload('/api/erp/docs/import', file); ElMessage.success(`已导入 ${r.count} 张单据`); load() }
async function togglePosted(row) { await api.post(`/api/erp/docs/${row.id}/posted?posted=${!row.posted}`); load() }
async function finApprove(row) { await api.post(`/api/erp/docs/${row.id}/finance-approve`); ElMessage.success('已审核'); load() }
async function receive(row) { await api.post(`/api/erp/docs/${row.id}/receive`); ElMessage.success('已确认'); load() }
useRefresh(() => { load(); loadSync() })
</script>

<style scoped>
.sync-bar { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; padding: 10px 16px; font-size: 13px; }
.sync-bar .grow, .filter-head .grow { flex: 1; }
.filter-card { padding: 12px 16px; font-size: 13px; }
.filter-head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.filter-title { font-weight: 700; font-size: 14px; }
.filter-body { margin-top: 12px; display: flex; flex-direction: column; gap: 12px; }
.filter-sec-title { font-weight: 600; margin-bottom: 6px; color: var(--ink); }
.filter-chips { display: flex; flex-wrap: wrap; gap: 8px; }
.fchip { background: #f6f8fb; border: 1px solid var(--line); border-radius: 6px; padding: 5px 10px; line-height: 1.5; }
.fkey { font-weight: 600; color: var(--brand); }
.filter-expr { margin-top: 8px; padding: 6px 10px; background: #f6f8fb; border: 1px dashed var(--line); border-radius: 6px; display: flex; align-items: center; gap: 6px; flex-wrap: wrap; word-break: break-all; }
</style>
