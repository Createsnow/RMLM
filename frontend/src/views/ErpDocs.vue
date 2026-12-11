<template>
  <div>
    <div class="page-head">
      <div class="head-title">
        <h2>ERP 单据</h2>
        <span class="sub">
          金蝶只读单据镜像中心：按开单、退单、调整单分类查看与同步；开单绑定、退废实物收货、调整单复核与单据过账请在对应业务模块处理
        </span>
      </div>
      <div v-if="hasPerm('erp:manage')" class="head-actions">
        <el-dropdown
          v-if="activeTab === 'issue'"
          split-button
          :disabled="syncing"
          @click="syncK3(false)"
          @command="syncK3(true)"
        >
          {{ syncing ? '同步中…' : '从金蝶同步领料单' }}
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item command="full">全量同步（忽略增量水位，较慢）</el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
        <el-button v-if="activeTab === 'return' && sync.configured" @click="openFetchDlg">
          <el-icon><Download /></el-icon>按单号取单
        </el-button>
        <el-upload :show-file-list="false" :http-request="doImport" accept=".xlsx">
          <el-button><el-icon><Upload /></el-icon>Excel 导入</el-button>
        </el-upload>
        <el-popover placement="bottom-end" :width="380" trigger="click">
          <template #reference>
            <el-button circle size="small" title="查看 Excel 导入模板说明">
              <el-icon><QuestionFilled /></el-icon>
            </el-button>
          </template>
          <div style="font-size: 12.5px; line-height: 1.6">
            <div style="font-weight: 600; margin-bottom: 6px">Excel 应急导入列顺序</div>
            <div class="muted">
              单据号 | 类型(LL/AB/TL/BF/TZ) | 日期 | 金蝶已审核(是/否) | 备注 | 原单号 | 行号 | 物料编码 | 数量 | 单价 | 项目号 | 原单行号
            </div>
            <div class="muted" style="margin-top: 6px">
              每行一条明细，同单据号自动合并；导入后默认未过账，由对账专员在「对账与关账」确认过账。
            </div>
          </div>
        </el-popover>
        <el-button type="primary" @click="openNew">
          <el-icon><Plus /></el-icon>录入单据
        </el-button>
      </div>
    </div>

    <!-- 3 页签：开单数据 / 退单数据 / 调整单 -->
    <el-tabs v-model="activeTab" class="page-tabs" @tab-change="onTabChange">
      <el-tab-pane name="issue">
        <template #label>
          <span class="tab-lbl">开单数据 <span class="tab-cnt">{{ summary.issue }}</span></span>
        </template>
      </el-tab-pane>
      <el-tab-pane name="return">
        <template #label>
          <span class="tab-lbl">退单数据 <span class="tab-cnt">{{ summary.return }}</span></span>
        </template>
      </el-tab-pane>
      <el-tab-pane name="adjust">
        <template #label>
          <span class="tab-lbl">调整单 <span class="tab-cnt">{{ summary.adjust }}</span></span>
        </template>
      </el-tab-pane>
    </el-tabs>

    <!-- 金蝶自动同步状态栏（仅开单数据页签展示） -->
    <div v-if="activeTab === 'issue' && sync.configured && hasPerm('erp:manage')" class="sync-bar">
      <span class="sync-label">金蝶自动同步</span>
      <el-tag v-if="!sync.scheduler" type="danger" size="small">定时任务未启动（RMLM_SCHEDULER=0）</el-tag>
      <el-tag v-else-if="sync.auto?.enabled" type="success" size="small">每 {{ intervalText(sync.auto.interval) }}</el-tag>
      <el-tag v-else type="info" size="small">已关闭</el-tag>
      <span class="muted">最近同步：{{ sync.last_run_at || '尚未同步' }}</span>
      <span v-if="sync.scheduler && sync.auto?.next_run_at" class="muted">下次约：{{ sync.auto.next_run_at }}</span>
      <span v-if="!sync.last_run_at && sync.start_date" class="muted">起始日期：{{ sync.start_date }}</span>
      <span class="grow" />
      <el-button v-if="hasPerm('sys:sync_settings')" size="small" @click="openAuto">自动同步设置</el-button>
    </div>

    <!-- 独立筛选工具栏 -->
    <div class="filter-bar">
      <el-radio-group v-if="tabSubTypes.length > 1" v-model="subType" size="small" @change="load">
        <el-radio-button value="">{{ allTypeLabel }}</el-radio-button>
        <el-radio-button v-for="t in tabSubTypes" :key="t.code" :value="t.code">{{ t.label }}</el-radio-button>
      </el-radio-group>
      <el-select v-model="erpStatus" clearable placeholder="金蝶状态" size="small" style="width: 120px" @change="load">
        <el-option v-for="(n, k) in ERP_STATUS_NAMES" :key="k" :value="k" :label="`${k} ${n}`" />
      </el-select>
      <el-select
        v-if="activeTab === 'adjust'"
        v-model="finApproved"
        clearable
        placeholder="复核状态"
        size="small"
        style="width: 115px"
        @change="load"
      >
        <el-option value="0" label="待复核" />
        <el-option value="1" label="复核已审" />
      </el-select>
      <el-input
        v-model="q"
        placeholder="搜索单据号 / 备注"
        clearable
        size="small"
        style="width: 210px"
        @change="load"
        @clear="load"
      >
        <template #prefix><el-icon><Search /></el-icon></template>
      </el-input>
      <el-button size="small" :loading="loading" @click="loadAll">
        <el-icon v-if="!loading"><Refresh /></el-icon>刷新
      </el-button>
      <span class="grow" />
      <span class="count-hint">当前共 <b>{{ rows.length }}</b> 张单据</span>
    </div>

    <!-- 纯单据镜像数据表 -->
    <div class="table-card" v-loading="loading">
      <el-table :data="rows" row-key="id" empty-text="当前页签暂无 ERP 单据">
        <el-table-column type="expand">
          <template #default="{ row }">
            <div class="expand-wrap">
              <div class="expand-title">
                <span>单据明细（{{ row.lines.length }} 行）</span>
                <span v-if="row.erp_modified_at" class="muted">金蝶修改时间：{{ row.erp_modified_at }}</span>
              </div>
              <el-table :data="row.lines" size="small" border>
                <el-table-column prop="line_no" label="行号" width="62" align="center" />
                <el-table-column v-if="row.doc_type === 'TZ'" prop="ref_line_no" label="原单行" width="76" align="center">
                  <template #default="{ row: l }">{{ l.ref_line_no ?? '—' }}</template>
                </el-table-column>
                <el-table-column label="物料编码" width="150">
                  <template #default="{ row: l }"><span class="mono">{{ l.material_code }}</span></template>
                </el-table-column>
                <el-table-column prop="material" label="物料名称" min-width="150" show-overflow-tooltip />
                <el-table-column label="规格型号" min-width="160" show-overflow-tooltip>
                  <template #default="{ row: l }"><span class="muted">{{ l.spec || '—' }}</span></template>
                </el-table-column>
                <el-table-column label="数量" width="105" align="right">
                  <template #default="{ row: l }"><b class="num">{{ l.qty }}</b> {{ l.unit }}</template>
                </el-table-column>
                <el-table-column label="单价" width="95" align="right">
                  <template #default="{ row: l }"><span class="num">{{ l.unit_price ?? '—' }}</span></template>
                </el-table-column>
                <el-table-column label="项目号" width="120" show-overflow-tooltip>
                  <template #default="{ row: l }"><span class="mono">{{ l.project_code || '—' }}</span></template>
                </el-table-column>
                <el-table-column v-if="activeTab === 'issue'" label="已绑领用行" min-width="140">
                  <template #default="{ row: l }">
                    <span v-if="l.bound_line" class="mono">{{ l.bound_line }}</span>
                    <span v-else class="muted">未绑定</span>
                  </template>
                </el-table-column>
              </el-table>
            </div>
          </template>
        </el-table-column>

        <el-table-column label="单据号" width="185">
          <template #default="{ row }"><span class="mono">{{ row.no }}</span></template>
        </el-table-column>

        <el-table-column v-if="activeTab !== 'adjust'" label="单据类型" width="110">
          <template #default="{ row }">
            <el-tag size="small" effect="plain" :type="docTypeTag(row.doc_type)">
              {{ DOC_TYPES[row.doc_type] || row.doc_type }}
            </el-tag>
          </template>
        </el-table-column>

        <el-table-column v-if="activeTab !== 'adjust'" label="金蝶单据类型" min-width="145" show-overflow-tooltip>
          <template #default="{ row }">{{ row.erp_bill_type || '—' }}</template>
        </el-table-column>

        <el-table-column v-if="activeTab === 'adjust'" label="被调整原单" width="175">
          <template #default="{ row }"><span class="mono">{{ row.ref_doc_no || '—' }}</span></template>
        </el-table-column>

        <el-table-column prop="doc_date" label="单据日期" width="110" />

        <el-table-column label="明细" width="76" align="center">
          <template #default="{ row }"><span class="num">{{ row.lines.length }} 行</span></template>
        </el-table-column>

        <el-table-column label="金蝶状态" width="120">
          <template #default="{ row }">
            <div class="tag-group">
              <el-tag v-if="row.erp_cancel_status === 'B'" type="danger" size="small">已作废</el-tag>
              <el-tag v-else-if="row.erp_doc_status" :type="erpStatusTag(row.erp_doc_status)" size="small">
                {{ row.erp_doc_status_name || row.erp_doc_status }}
              </el-tag>
              <span v-else class="muted">—</span>
            </div>
          </template>
        </el-table-column>

        <el-table-column v-if="activeTab === 'return'" label="实物收货" width="100">
          <template #default="{ row }">
            <el-tag v-if="row.received" type="success" size="small" effect="plain">已收货</el-tag>
            <span v-else class="muted">待确认</span>
          </template>
        </el-table-column>

        <el-table-column v-if="activeTab === 'adjust'" label="复核状态" width="105">
          <template #default="{ row }">
            <el-tag v-if="row.finance_approved" type="success" size="small" effect="plain">复核已审</el-tag>
            <el-tag v-else type="warning" size="small" effect="plain">待复核</el-tag>
          </template>
        </el-table-column>

        <el-table-column v-if="activeTab !== 'adjust'" label="过账状态" width="95">
          <template #default="{ row }">
            <el-tag v-if="row.posted" type="success" size="small" effect="plain">已过账</el-tag>
            <span v-else class="muted">未过账</span>
          </template>
        </el-table-column>

        <el-table-column label="来源" width="92">
          <template #default="{ row }">
            <span class="muted">{{ SOURCE_NAMES[row.source] || row.source }}</span>
          </template>
        </el-table-column>

        <el-table-column label="金蝶修改时间" width="155">
          <template #default="{ row }"><span class="muted num">{{ row.erp_modified_at || '—' }}</span></template>
        </el-table-column>

        <el-table-column prop="remark" label="备注" min-width="150" show-overflow-tooltip>
          <template #default="{ row }">{{ row.remark || '—' }}</template>
        </el-table-column>

        <el-table-column v-if="showManualStatusCol" label="镜像维护" width="105" fixed="right" align="center">
          <template #default="{ row }">
            <el-dropdown
              v-if="row.source !== 'API' && !row.period_closed"
              trigger="click"
              @command="cmd => changeErpStatus(row, cmd)"
            >
              <el-button size="small" link type="primary">改金蝶状态</el-button>
              <template #dropdown>
                <el-dropdown-menu>
                  <el-dropdown-item v-for="(n, k) in ERP_STATUS_NAMES" :key="k" :command="{ s: k, c: 'A' }">
                    {{ k }} {{ n }}（未作废）
                  </el-dropdown-item>
                  <el-dropdown-item divided :command="{ s: row.erp_doc_status || 'C', c: 'B' }">
                    标记已作废
                  </el-dropdown-item>
                </el-dropdown-menu>
              </template>
            </el-dropdown>
            <span v-else class="muted">—</span>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <!-- 弹窗：录入金蝶单据 -->
    <el-dialog v-model="dlg" title="录入金蝶单据" width="760px" destroy-on-close>
      <el-form label-width="92px">
        <el-row :gutter="12">
          <el-col :span="12">
            <el-form-item label="单据号" required><el-input v-model="f.no" placeholder="如 QTCK / QTRK / TZ" /></el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="单据类型" required>
              <el-select v-model="f.doc_type" style="width: 100%">
                <el-option v-for="(n, k) in DOC_TYPES" :key="k" :value="k" :label="`${k} ${n}`" />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="单据日期">
              <el-date-picker v-model="f.doc_date" value-format="YYYY-MM-DD" style="width: 100%" />
            </el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="金蝶状态">
              <el-select v-model="f.erp_doc_status" style="width: 100%">
                <el-option v-for="(n, k) in ERP_STATUS_NAMES" :key="k" :value="k" :label="`${k} ${n}`" />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :span="24">
            <el-form-item label="备注">
              <el-input v-model="f.remark" placeholder="领料单请填中台申请号，如 REQ-20261102-0001" />
            </el-form-item>
          </el-col>
          <el-col v-if="f.doc_type === 'TZ'" :span="24">
            <el-form-item label="被调整原单" required>
              <el-input v-model="f.ref_doc_no" placeholder="填写需要调整的原 ERP 单据号" />
            </el-form-item>
          </el-col>
        </el-row>
        <el-table :data="f.lines" size="small" border>
          <el-table-column label="行" width="48" align="center">
            <template #default="{ $index }">{{ $index + 1 }}</template>
          </el-table-column>
          <el-table-column label="物料编码" min-width="150">
            <template #default="{ row }"><el-input v-model="row.material_code" size="small" /></template>
          </el-table-column>
          <el-table-column label="数量" width="110">
            <template #default="{ row }"><el-input v-model="row.qty" size="small" /></template>
          </el-table-column>
          <el-table-column label="单价" width="100">
            <template #default="{ row }"><el-input v-model="row.unit_price" size="small" /></template>
          </el-table-column>
          <el-table-column label="项目号" width="120">
            <template #default="{ row }"><el-input v-model="row.project_code" size="small" /></template>
          </el-table-column>
          <el-table-column v-if="f.doc_type === 'TZ'" label="原单行" width="80">
            <template #default="{ row }"><el-input v-model="row.ref_line_no" size="small" /></template>
          </el-table-column>
          <el-table-column width="54" align="center">
            <template #default="{ $index }">
              <el-button v-if="f.lines.length > 1" size="small" link type="danger" @click="f.lines.splice($index, 1)">删</el-button>
            </template>
          </el-table-column>
        </el-table>
        <el-button size="small" style="margin-top: 8px" @click="f.lines.push({ material_code: '', qty: '' })">
          <el-icon><Plus /></el-icon>加一行
        </el-button>
      </el-form>
      <template #footer>
        <el-button @click="dlg = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="save">保存</el-button>
      </template>
    </el-dialog>

    <!-- 弹窗：按单号从金蝶取回退料 / 报废单 -->
    <el-dialog v-model="fetchDlg" title="按单号从金蝶取单" width="460px" destroy-on-close>
      <el-form label-width="88px">
        <el-form-item label="单据类型" required>
          <el-radio-group v-model="fetchForm.doc_type">
            <el-radio-button value="TL">TL 退料入库单</el-radio-button>
            <el-radio-button value="BF">BF 报废出库单</el-radio-button>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="金蝶单号" required>
          <el-input v-model="fetchForm.no" placeholder="如 QTRK… 或 QTCK…" @keyup.enter="doFetchOne" />
        </el-form-item>
      </el-form>
      <div class="muted">将按输入单号从金蝶拉取并写入单据镜像；已有同号单据时同步更新最新状态与明细。</div>
      <template #footer>
        <el-button @click="fetchDlg = false">取消</el-button>
        <el-button type="primary" :loading="fetching" :disabled="!fetchForm.no.trim()" @click="doFetchOne">取回单据</el-button>
      </template>
    </el-dialog>

    <!-- 弹窗：自动同步设置 -->
    <el-dialog v-model="autoDlg" title="金蝶领料单自动同步设置" width="460px">
      <el-form label-width="90px">
        <el-form-item label="自动同步"><el-switch v-model="auto.enabled" active-text="开启" inactive-text="关闭" /></el-form-item>
        <el-form-item label="同步间隔">
          <el-select v-model="auto.interval" :disabled="!auto.enabled" style="width: 100%">
            <el-option v-for="m in sync.auto?.options || []" :key="m" :value="m" :label="`每 ${intervalText(m)}`" />
          </el-select>
        </el-form-item>
      </el-form>
      <div class="muted">
        按上次同步（含手动同步）时间加间隔，在之后的第一次定时巡检（每 15 分钟一次）时拉取；关闭后只能手动同步。首次同步只拉 .env 里 K3_SYNC_START_DATE（默认今天往前 3 个月）之后的单据。
      </div>
      <template #footer>
        <el-button @click="autoDlg = false">取消</el-button>
        <el-button type="primary" @click="saveAuto">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api } from '../api'
import { hasPerm } from '../store'
import { DOC_TYPES, today } from '../utils'
import { useRefresh } from '../useRefresh'

const route = useRoute()
const VALID_TABS = ['issue', 'return', 'adjust']
const ERP_STATUS_NAMES = { Z: '暂存', A: '创建', B: '审核中', C: '已审核', D: '重新审核' }
const SOURCE_NAMES = { API: '金蝶同步', IMPORT: 'Excel导入', MANUAL: '手工录入' }

const TAB_CONFIG = {
  issue: {
    docTypes: 'LL,AB',
    defaultDocType: 'LL',
    allLabel: '全部开单',
    subTypes: [
      { code: 'LL', label: '领料出库单' },
      { code: 'AB', label: 'A 转 B 单' }
    ]
  },
  return: {
    docTypes: 'TL,BF',
    defaultDocType: 'TL',
    allLabel: '全部退单',
    subTypes: [
      { code: 'TL', label: '退料入库单' },
      { code: 'BF', label: '报废出库单' }
    ]
  },
  adjust: {
    docTypes: 'TZ',
    defaultDocType: 'TZ',
    allLabel: '调整单',
    subTypes: [{ code: 'TZ', label: '调整单' }]
  }
}

const activeTab = ref(VALID_TABS.includes(route.query.tab) ? route.query.tab : 'issue')
watch(() => route.query.tab, v => {
  if (VALID_TABS.includes(v) && v !== activeTab.value) {
    activeTab.value = v
    onTabChange()
  }
})

const summary = reactive({ issue: 0, return: 0, adjust: 0, total: 0 })
const rows = ref([])
const loading = ref(false)
const subType = ref('')
const erpStatus = ref('')
const finApproved = ref('')
const q = ref('')

const dlg = ref(false)
const saving = ref(false)
const f = reactive({})

const fetchDlg = ref(false)
const fetching = ref(false)
const fetchForm = reactive({ doc_type: 'TL', no: '' })

const syncing = ref(false)
const sync = ref({ configured: false })
const autoDlg = ref(false)
const auto = reactive({ enabled: true, interval: 15 })

const tabSubTypes = computed(() => TAB_CONFIG[activeTab.value]?.subTypes || [])
const allTypeLabel = computed(() => TAB_CONFIG[activeTab.value]?.allLabel || '全部')
const showManualStatusCol = computed(() =>
  hasPerm('erp:manage') && rows.value.some(r => r.source !== 'API' && !r.period_closed)
)

function erpStatusTag(code) {
  if (code === 'C') return 'success'
  if (code === 'B' || code === 'D') return 'warning'
  return 'info'
}
function docTypeTag(code) {
  if (code === 'LL') return 'primary'
  if (code === 'AB') return 'info'
  if (code === 'TL') return 'success'
  if (code === 'BF') return 'danger'
  return 'warning'
}
function intervalText(m) { return m % 60 ? `${m} 分钟` : `${m / 60} 小时` }

async function loadSummary() {
  const s = await api.get('/api/erp/docs/summary')
  Object.assign(summary, s)
}
async function loadSync() { sync.value = await api.get('/api/erp/docs/sync/status') }

async function load() {
  loading.value = true
  try {
    const cfg = TAB_CONFIG[activeTab.value]
    const params = new URLSearchParams()
    if (subType.value) params.set('doc_type', subType.value)
    else params.set('doc_types', cfg.docTypes)
    if (erpStatus.value) params.set('erp_doc_status', erpStatus.value)
    if (activeTab.value === 'adjust' && finApproved.value) params.set('finance_approved', finApproved.value)
    if (q.value.trim()) params.set('q', q.value.trim())
    rows.value = await api.get(`/api/erp/docs?${params.toString()}`)
  } finally {
    loading.value = false
  }
}

async function loadAll() {
  await Promise.all([load(), loadSummary(), loadSync()])
}

function onTabChange() {
  subType.value = ''
  finApproved.value = ''
  load()
}

function openAuto() {
  Object.assign(auto, { enabled: sync.value.auto.enabled, interval: sync.value.auto.interval })
  autoDlg.value = true
}
async function saveAuto() {
  sync.value = await api.put('/api/erp/docs/sync/settings', { enabled: auto.enabled, interval: auto.interval })
  ElMessage.success('已保存')
  autoDlg.value = false
}

async function syncK3(full) {
  if (full) {
    try {
      await ElMessageBox.confirm(
        '全量同步会忽略增量水位，从金蝶重新拉取起始日期（.env 的 K3_SYNC_START_DATE，默认今天往前 3 个月）之后的研发领料单（研发测试、客供领料其他出库单），耗时较长。继续？',
        '全量同步',
        { type: 'warning' }
      )
    } catch { return }
  }
  syncing.value = true
  try {
    const r = await api.post(`/api/erp/docs/sync${full ? '?full=true' : ''}`)
    ElMessage[r.errors?.length ? 'warning' : 'success'](
      `金蝶领料单：取回 ${r.fetched}，新增 ${r.created}，更新 ${r.updated}，自动生成领用行 ${r.auto_bound}${r.materials_created ? `，自动补齐物料 ${r.materials_created}` : ''}${r.errors?.length ? `，跳过 ${r.errors.length} 张（已派待办）` : ''}`
    )
    loadAll()
  } finally { syncing.value = false }
}

function openFetchDlg() {
  fetchForm.doc_type = subType.value === 'BF' ? 'BF' : 'TL'
  fetchForm.no = ''
  fetchDlg.value = true
}
async function doFetchOne() {
  fetching.value = true
  try {
    const d = await api.post('/api/erp/docs/fetch', { no: fetchForm.no.trim(), doc_type: fetchForm.doc_type })
    ElMessage.success(`已取回 ${DOC_TYPES[d.doc_type] || d.doc_type} ${d.no}`)
    fetchDlg.value = false
    loadAll()
  } finally { fetching.value = false }
}

function openNew() {
  const cfg = TAB_CONFIG[activeTab.value]
  Object.assign(f, {
    no: '',
    doc_type: subType.value || cfg.defaultDocType,
    doc_date: today(),
    erp_doc_status: 'C',
    erp_cancel_status: 'A',
    remark: '',
    ref_doc_no: '',
    lines: [{ material_code: '', qty: '' }]
  })
  dlg.value = true
}

async function save() {
  saving.value = true
  try {
    const body = {
      ...f,
      ref_doc_no: f.ref_doc_no || null,
      lines: f.lines.filter(l => l.material_code).map((l, i) => ({
        line_no: i + 1,
        material_code: l.material_code,
        qty: +l.qty,
        unit_price: l.unit_price ? +l.unit_price : null,
        project_code: l.project_code || null,
        ref_line_no: l.ref_line_no ? +l.ref_line_no : null
      }))
    }
    await api.post('/api/erp/docs', body)
    ElMessage.success('已保存')
    dlg.value = false
    loadAll()
  } finally { saving.value = false }
}

async function doImport({ file }) {
  const r = await api.upload('/api/erp/docs/import', file)
  ElMessage.success(`已导入 ${r.count} 张单据`)
  loadAll()
}

async function changeErpStatus(row, { s, c }) {
  await api.post(`/api/erp/docs/${row.id}/erp-status`, { erp_doc_status: s, erp_cancel_status: c })
  ElMessage.success('已更新金蝶状态')
  loadAll()
}

useRefresh(loadAll)
</script>

<style scoped>
.tab-lbl { display: inline-flex; align-items: center; gap: 6px; }
.tab-cnt {
  display: inline-flex; align-items: center; justify-content: center;
  min-width: 20px; height: 18px; padding: 0 6px; border-radius: 9px;
  background: #edf2f9; color: var(--ink2); font-size: 11.5px; font-weight: 600;
  font-variant-numeric: tabular-nums;
}
:deep(.is-active) .tab-cnt { background: #dbeafe; color: var(--brand); }

.sync-bar {
  display: flex; align-items: center; gap: 10px; flex-wrap: wrap;
  padding: 10px 14px; margin-bottom: 12px;
  background: #f5f9ff; border: 1px solid #dce8fa; border-radius: var(--radius);
  font-size: 13px;
}
.sync-label { font-weight: 600; color: var(--ink); }
.sync-bar .grow { flex: 1; }
</style>
