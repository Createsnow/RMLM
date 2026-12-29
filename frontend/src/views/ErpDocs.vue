<template>
  <div class="erp-shell">
    <!-- 1. 极薄顶行（48px，对齐领用台账） -->
    <header class="ls-head">
      <div class="ls-head-left">
        <h2 class="ls-title">金蝶单据</h2>

        <el-tooltip
          v-if="sync.configured && hasPerm('erp:manage')"
          placement="bottom"
          :show-after="160"
        >
          <template #content>
            <div class="sync-tip-pop">
              <div>最近同步：{{ sync.last_run_at || '尚未同步' }}</div>
              <div v-if="sync.scheduler && sync.auto?.next_run_at">下次约：{{ sync.auto.next_run_at }}</div>
              <div v-if="!sync.last_run_at && sync.start_date">首次起点：{{ sync.start_date }}</div>
              <div v-if="hasPerm('sys:sync_settings')" class="sync-tip-hint">点击调整自动同步设置</div>
            </div>
          </template>
          <button
            type="button"
            class="sync-pill"
            :class="{
              danger: !sync.scheduler,
              off: sync.scheduler && !sync.auto?.enabled,
              clickable: hasPerm('sys:sync_settings')
            }"
            @click="hasPerm('sys:sync_settings') && openAuto()"
          >
            <i class="sync-dot" />
            <span v-if="!sync.scheduler">定时任务未启动</span>
            <span v-else-if="sync.auto?.enabled">
              自动同步 每 {{ intervalText(sync.auto.interval) }}<template v-if="sync.last_run_at"> · {{ shortSyncTime(sync.last_run_at) }}</template>
            </span>
            <span v-else>
              自动同步已关闭<template v-if="sync.last_run_at"> · {{ shortSyncTime(sync.last_run_at) }}</template>
            </span>
          </button>
        </el-tooltip>

        <el-popover placement="bottom-start" :width="440" trigger="click" popper-class="erp-guide-pop">
          <template #reference>
            <button type="button" class="icon-help-btn" title="金蝶单据底账说明" aria-label="金蝶单据底账说明">
              <el-icon :size="15"><QuestionFilled /></el-icon>
            </button>
          </template>
          <div class="eg-wrap">
            <div class="eg-head">
              <b>金蝶单据只读底账说明</b>
            </div>
            <p class="eg-scope">{{ $t('erp.reconScope') }}</p>
            <div class="eg-notes">
              <div>• <b>查单定位</b>：支持按单据号、源出库单号、物料编码/名称及备注中的申请号检索；点单据行展开物料明细。</div>
              <div>• <b>业务办理</b>：配单请前往「出库配单」，退库核销与收货请前往「退库核销」，月结核对请前往「对账关账」。</div>
            </div>
          </div>
        </el-popover>
      </div>

      <div class="ls-head-right">
        <template v-if="hasPerm('erp:manage')">
          <el-tooltip :disabled="sync.configured" content="未配置金蝶接口，请先配置或使用应急补录" placement="bottom">
            <span class="sync-dd-wrap">
              <el-dropdown
                split-button
                size="small"
                type="primary"
                :disabled="!sync.configured || syncing"
                @click="syncK3(false)"
                @command="onSyncCommand"
              >
                {{ syncing ? '同步中…' : '同步金蝶单据' }}
                <template #dropdown>
                  <el-dropdown-menu>
                    <el-dropdown-item command="range">按时间 / 单号同步</el-dropdown-item>
                    <el-dropdown-item command="full">全量重同步（忽略增量水位，近 3 个月）</el-dropdown-item>
                    <el-dropdown-item v-if="hasPerm('sys:sync_settings')" divided command="auto">
                      自动同步设置
                    </el-dropdown-item>
                  </el-dropdown-menu>
                </template>
              </el-dropdown>
            </span>
          </el-tooltip>

          <el-dropdown trigger="click" placement="bottom-end" @command="onMoreCommand">
            <el-button size="small">
              应急补录<el-icon class="el-icon--right"><ArrowDown /></el-icon>
            </el-button>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item command="new">手工录入单据</el-dropdown-item>
                <el-dropdown-item command="import">Excel 导入（.xlsx）</el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>

          <input
            ref="importInputRef"
            type="file"
            accept=".xlsx"
            style="display: none"
            @change="onImportFilePicked"
          />
        </template>

        <el-tooltip content="刷新" placement="bottom">
          <button
            type="button"
            class="icon-btn"
            :disabled="loading"
            aria-label="刷新金蝶单据"
            @click="loadAll"
          >
            <el-icon :size="14" :class="{ 'is-loading': loading }"><Refresh /></el-icon>
          </button>
        </el-tooltip>
      </div>
    </header>

    <!-- 2. 下划线单据方向视图栏 + 搜索 + 折叠筛选弹窗（44px，对齐领用台账） -->
    <div class="ls-bar">
      <nav class="view-tabs" role="tablist" aria-label="单据方向视图">
        <button
          v-for="pill in visibleTypePills"
          :key="pill.code || 'ALL'"
          type="button"
          class="view-tab"
          :class="{ on: filter.docType === pill.code }"
          @click="selectDocType(pill.code)"
        >
          <span>{{ pill.label }}</span>
          <span class="vt-cnt num">{{ pillCount(pill.code) }}</span>
        </button>
      </nav>

      <div class="bar-tools">
        <el-input
          v-model="filter.q"
          size="small"
          placeholder="搜单据号 / 源单号 / 物料 / 备注"
          clearable
          class="search-inp"
          @input="filter.exact = false"
          @change="onFilterChange"
          @clear="onFilterChange"
        >
          <template #prefix>
            <span v-if="filter.exact" class="exact-prefix">单号</span>
            <el-icon v-else><Search /></el-icon>
          </template>
        </el-input>

        <el-popover
          v-model:visible="filterPopOpen"
          placement="bottom-end"
          :width="296"
          trigger="click"
          popper-class="erp-filter-pop"
        >
          <template #reference>
            <button
              type="button"
              class="filter-btn"
              :class="{ active: activeFacetCount > 0 }"
            >
              <el-icon :size="13"><Filter /></el-icon>
              <span>筛选<template v-if="activeFacetCount"> ({{ activeFacetCount }})</template></span>
            </button>
          </template>

          <div class="fp-body">
            <div class="fp-head">
              <b>筛选条件</b>
              <el-button v-if="activeFacetCount > 0" link size="small" type="primary" @click="resetFacetFilters">重置</el-button>
            </div>

            <div class="fp-field">
              <label>金蝶状态</label>
              <el-select
                v-model="filter.erpStatus"
                clearable
                value-on-clear=""
                :teleported="false"
                placeholder="全部状态"
                size="small"
                style="width: 100%"
                @change="onFilterChange"
              >
                <el-option v-for="(n, k) in ERP_STATUS_NAMES" :key="k" :value="k" :label="`${k} ${n}`" />
                <el-option value="CANCELLED" label="已作废" />
              </el-select>
            </div>

            <div v-if="availableBillTypes.length" class="fp-field">
              <label>金蝶单据类型</label>
              <el-select
                v-model="filter.erpBillType"
                clearable
                filterable
                value-on-clear=""
                :teleported="false"
                placeholder="全部类型"
                size="small"
                style="width: 100%"
                @change="onFilterChange"
              >
                <el-option v-for="bt in availableBillTypes" :key="bt" :value="bt" :label="bt" />
              </el-select>
            </div>

            <div class="fp-field">
              <label>中台状态</label>
              <el-select
                v-model="filter.bizState"
                clearable
                value-on-clear=""
                :teleported="false"
                placeholder="不限状态"
                size="small"
                style="width: 100%"
                @change="onFilterChange"
              >
                <el-option v-for="opt in availableBizStates" :key="opt.value" :value="opt.value" :label="opt.label" />
              </el-select>
            </div>

            <div v-if="filter.docType === 'TL'" class="fp-field">
              <label>源单归属</label>
              <el-select
                v-model="filter.srcScope"
                clearable
                value-on-clear=""
                :teleported="false"
                placeholder="不限来源"
                size="small"
                style="width: 100%"
                @change="onFilterChange"
              >
                <el-option value="MANAGED" label="在管源单" />
                <el-option value="HISTORY" label="历史源单" />
                <el-option value="NONE" label="无源单" />
              </el-select>
            </div>

            <div class="fp-field">
              <label>单据月份</label>
              <el-date-picker
                v-model="filter.period"
                type="month"
                value-format="YYYY-MM"
                clearable
                :teleported="false"
                size="small"
                placeholder="全部月份"
                style="width: 100%"
                @change="onFilterChange"
              />
            </div>

            <div class="fp-foot">
              <el-button size="small" type="primary" @click="filterPopOpen = false">完成</el-button>
            </div>
          </div>
        </el-popover>
      </div>
    </div>

    <!-- 激活条件标签带（仅存在附加条件或待办单据定位时展示） -->
    <div v-if="activeChips.length" class="active-chips-bar">
      <span class="ac-label">筛选条件</span>
      <span
        v-for="chip in activeChips"
        :key="chip.key"
        class="ac-chip"
        :class="{ primary: chip.primary }"
      >
        {{ chip.label }}
        <button type="button" :aria-label="`移除 ${chip.label}`" @click="removeChip(chip.key)">×</button>
      </span>
      <button type="button" class="ac-clear" @click="resetFilters">清除全部</button>
    </div>

    <!-- 3. 轻量控制条（对齐领用台账 layout-bar） -->
    <div class="layout-bar">
      <span class="num">
        {{ pager.total }} 张单据<template v-if="rows.length"> · 本页 {{ pageLineCount }} 条明细行</template>
      </span>
      <span v-if="rows.length" class="open-hint">
        <el-icon><ArrowRight /></el-icon>点单据行展开物料明细
      </span>
      <el-button v-if="rows.length" type="primary" size="small" link @click="toggleAll">
        {{ allExpanded ? '全部收起' : '全部展开' }}{{ totalPages > 1 ? '（本页）' : '' }}
      </el-button>
    </div>

    <!-- 4. 原生极净分组展开主表 -->
    <div ref="tableWrap" v-loading="loading" class="ls-table-wrap">
      <div v-if="!rows.length && !loading" class="empty-box">
        <div class="empty-ic">
          <el-icon :size="20"><Files /></el-icon>
        </div>
        <div class="empty-title">{{ hasActiveFilter ? '没有匹配的金蝶单据' : '暂无金蝶单据' }}</div>
        <div class="empty-sub">
          {{ hasActiveFilter ? '可清空筛选或搜索条件后重试' : '点击右上角「同步金蝶单据」拉取最新单据，或通过应急补录导入' }}
        </div>
        <div v-if="hasActiveFilter" class="empty-acts">
          <el-button size="small" @click="resetFilters">清空筛选条件</el-button>
        </div>
      </div>

      <ErpDocTable
        v-else
        :rows="rows"
        :expanded-ids="expandedIds"
        :all-expanded="allExpanded"
        :can-manage="hasPerm('erp:manage')"
        @toggle="toggleRow"
        @toggle-all="toggleAll"
        @locate-doc="locateDoc"
        @change-status="changeErpStatus"
      />
    </div>

    <!-- 5. 极薄底栏（38px，对齐领用台账） -->
    <footer class="ls-foot">
      <div class="foot-stat num">
        共 <b>{{ pager.total }}</b> 张单据<template v-if="rows.length">，当前展示第 <b>{{ rangeStart }}</b>–<b>{{ rangeEnd }}</b> 条</template>
      </div>
      <div v-if="pager.total > 20" class="foot-right">
        <el-select
          :model-value="pager.pageSize"
          size="small"
          aria-label="每页数量"
          style="width: 108px"
          @change="onPageSizeChange"
        >
          <el-option v-for="size in PAGE_SIZE_OPTIONS" :key="size" :value="size" :label="`${size} 单/页`" />
        </el-select>
        <el-pagination
          :current-page="pager.page"
          :page-size="pager.pageSize"
          :total="pager.total"
          :disabled="loading"
          size="small"
          layout="prev, pager, next"
          background
          @current-change="onPageChange"
        />
      </div>
    </footer>

    <!-- 弹窗 1：应急手工录入金蝶单据 -->
    <el-dialog v-model="dlg" title="手工录入金蝶单据（应急兜底）" width="760px" destroy-on-close>
      <el-form label-width="92px">
        <el-row :gutter="12">
          <el-col :span="12">
            <el-form-item label="单据号" required><el-input v-model="f.no" placeholder="如 QTCK / QTRK" /></el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="单据类型" required>
              <el-select v-model="f.doc_type" style="width: 100%">
                <el-option v-for="opt in MANUAL_DOC_OPTIONS" :key="opt.value" :value="opt.value" :label="opt.label" />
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
              <el-input
                v-model="f.remark"
                :placeholder="f.doc_type === 'LL' || f.doc_type === 'AB' ? '出库单请填中台申请号，如 REQ-20261102-0001' : '选填单据备注'"
              />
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
          <el-table-column v-if="f.doc_type === 'TL'" label="源出库单号" width="150">
            <template #default="{ row }"><el-input v-model="row.src_bill_no" size="small" placeholder="QTCK..." /></template>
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

    <!-- 弹窗 2：按时间 / 单号同步金蝶单据 -->
    <el-dialog v-model="syncDlg" title="按时间 / 单号同步金蝶单据" width="520px" destroy-on-close>
      <el-form label-width="84px">
        <el-form-item label="同步方式">
          <el-radio-group v-model="syncForm.mode" size="small">
            <el-radio-button value="range">按时间范围</el-radio-button>
            <el-radio-button value="bill_nos">按单据号</el-radio-button>
          </el-radio-group>
        </el-form-item>

        <template v-if="syncForm.mode === 'range'">
          <el-form-item label="日期区间" required>
            <el-date-picker
              v-model="syncForm.dateRange"
              type="daterange"
              value-format="YYYY-MM-DD"
              :shortcuts="SYNC_RANGE_SHORTCUTS"
              range-separator="至"
              start-placeholder="起始日期"
              end-placeholder="结束日期"
              style="width: 100%"
            />
          </el-form-item>
          <el-form-item label="时间依据">
            <el-radio-group v-model="syncForm.dateField" size="small">
              <el-radio-button value="FDate">单据日期（推荐）</el-radio-button>
              <el-radio-button value="FModifyDate">金蝶修改时间</el-radio-button>
            </el-radio-group>
          </el-form-item>
        </template>

        <template v-else>
          <el-form-item label="金蝶单号" required>
            <el-input
              v-model="syncForm.billNosText"
              type="textarea"
              :rows="3"
              placeholder="如 QTCK-ADT-26110540、QTRK…&#10;支持多单号，用换行、空格或逗号分隔"
            />
          </el-form-item>
        </template>

        <el-form-item label="单据范围">
          <el-radio-group v-model="syncForm.docScope" size="small">
            <el-radio-button value="ALL">{{ syncForm.mode === 'bill_nos' ? '自动识别' : '全部（出库 + 入库）' }}</el-radio-button>
            <el-radio-button value="OUT">仅其他出库单</el-radio-button>
            <el-radio-button value="IN">仅其他入库单</el-radio-button>
          </el-radio-group>
        </el-form-item>
      </el-form>

      <div class="muted sync-tip">
        <template v-if="syncForm.mode === 'range'">
          拉取所选区间内的全部金蝶单据（不限金蝶单据类型与审核状态）；已有单据自动更新，不影响日常增量水位。
        </template>
        <template v-else>
          按单号精确拉取并自动识别其他出库单 / 其他入库单（不限日期、类型与审核状态）；已有同号单据直接更新。
        </template>
      </div>

      <template #footer>
        <el-button @click="syncDlg = false">取消</el-button>
        <el-button
          type="primary"
          :loading="syncing"
          :disabled="syncForm.mode === 'bill_nos' ? !syncForm.billNosText.trim() : !(syncForm.dateRange?.length === 2)"
          @click="doFlexibleSync"
        >开始同步</el-button>
      </template>
    </el-dialog>

    <!-- 弹窗 3：自动同步设置 -->
    <el-dialog v-model="autoDlg" title="金蝶单据自动同步设置" width="460px">
      <el-form label-width="90px">
        <el-form-item label="自动同步"><el-switch v-model="auto.enabled" active-text="开启" inactive-text="关闭" /></el-form-item>
        <el-form-item label="同步间隔">
          <el-select v-model="auto.interval" :disabled="!auto.enabled" style="width: 100%">
            <el-option v-for="m in sync.auto?.options || []" :key="m" :value="m" :label="`每 ${intervalText(m)}`" />
          </el-select>
        </el-form-item>
      </el-form>
      <div class="muted" style="line-height: 1.65">
        按上次同步时间加间隔，在之后的定时巡检（每 15 分钟一次）时增量拉取其他出库单与其他入库单；关闭后仅手动同步。首次默认拉取近 3 个月（或 K3_SYNC_START_DATE 之后）的单据。
      </div>
      <template #footer>
        <el-button @click="autoDlg = false">取消</el-button>
        <el-button type="primary" @click="saveAuto">保存</el-button>
      </template>
    </el-dialog>

    <!-- 弹窗 4：Excel 应急导入 -->
    <el-dialog v-model="importDlg" title="Excel 应急导入（.xlsx）" width="480px">
      <div style="font-size: 13px; line-height: 1.7">
        <div style="font-weight: 600; margin-bottom: 6px">列顺序（首个工作表，首行为表头）</div>
        <div class="tpl-cols">
          单据号 | 类型(LL/AB/TL) | 日期 | 金蝶已审核(是/否) | 备注 | 源出库单号 | 行号 | 物料编码 | 数量 | 单价 | 项目号
        </div>
        <div class="muted" style="margin-top: 8px">
          每行一条明细，同单据号自动合并；退库与报废统一按其他入库单（TL）导入，建议填写源出库单号以便自动单对单核对。
        </div>
      </div>
      <template #footer>
        <el-button @click="importDlg = false">取消</el-button>
        <el-button type="primary" :loading="importing" @click="triggerImport">选择 .xlsx 导入</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api } from '../api'
import {
  ALL_BIZ_STATES,
  ERP_STATUS_NAMES,
  MANUAL_DOC_OPTIONS,
  activeErpFilterChips,
  countActiveErpFacets,
  filtersFromErpQuery,
  intervalText
} from '../erpDocs'
import { hasPerm } from '../store'
import { today } from '../utils'
import { useRefresh } from '../useRefresh'
import ErpDocTable from '../components/erp/ErpDocTable.vue'

const route = useRoute()

const DEFAULT_PAGE_SIZE = 50
const PAGE_SIZE_OPTIONS = [20, 50, 100, 200, 500]

const summary = reactive({
  total: 0,
  issue: 0,
  return: 0,
  by_type: { LL: 0, AB: 0, TL: 0 },
  bill_types: [],
  bill_types_by_type: { LL: [], AB: [], TL: [] }
})

const filter = reactive(filtersFromErpQuery(route.query))
const filterPopOpen = ref(false)
const pager = reactive({ page: 1, pageSize: DEFAULT_PAGE_SIZE, total: 0 })
const rows = ref([])
const loading = ref(false)
const tableWrap = ref(null)
const importInputRef = ref(null)
const expandedIds = ref(new Set())
let loadSeq = 0

// 方向视图页签：常态展示「全部 / 其他出库单 / 其他入库单」，仅当存在 AB 单据时动态展示「A 转 B」
const visibleTypePills = computed(() => {
  const pills = [
    { code: '', label: '全部' },
    { code: 'LL', label: '其他出库单' },
    { code: 'TL', label: '其他入库单' }
  ]
  if ((summary.by_type?.AB || 0) > 0 || filter.docType === 'AB') {
    pills.push({ code: 'AB', label: 'A 转 B' })
  }
  return pills
})

const availableBillTypes = computed(() => {
  if (filter.docType && Array.isArray(summary.bill_types_by_type?.[filter.docType])) {
    return summary.bill_types_by_type[filter.docType]
  }
  return summary.bill_types || []
})

const availableBizStates = computed(() => {
  if (!filter.docType) return ALL_BIZ_STATES
  return ALL_BIZ_STATES.filter(o => o.types.includes(filter.docType))
})

const activeFacetCount = computed(() => countActiveErpFacets(filter))
const activeChips = computed(() => activeErpFilterChips(filter))
const hasActiveFilter = computed(() =>
  Boolean(filter.docId || filter.docType || activeFacetCount.value > 0 || filter.q.trim())
)

const pageLineCount = computed(() => rows.value.reduce((sum, r) => sum + (r.lines?.length || 0), 0))
const totalPages = computed(() => Math.max(1, Math.ceil(pager.total / pager.pageSize)))
const rangeStart = computed(() => (rows.value.length ? (pager.page - 1) * pager.pageSize + 1 : 0))
const rangeEnd = computed(() => (rows.value.length ? rangeStart.value + rows.value.length - 1 : 0))
const allExpanded = computed(() =>
  rows.value.length > 0 && rows.value.every(row => expandedIds.value.has(row.id))
)

watch(() => route.fullPath, () => {
  if (route.path !== '/erp' || !Object.keys(route.query).length) return
  const next = filtersFromErpQuery(route.query)
  if (Object.keys(next).some(key => filter[key] !== next[key])) {
    Object.assign(filter, next)
    reloadFirstPage()
  }
})

const dlg = ref(false)
const saving = ref(false)
const f = reactive({})

const syncDlg = ref(false)
const syncForm = reactive({
  mode: 'range',
  dateRange: [],
  dateField: 'FDate',
  docScope: 'ALL',
  billNosText: ''
})

const SYNC_RANGE_SHORTCUTS = [
  {
    text: '近 3 个月（默认）',
    value: () => {
      const end = new Date()
      return [new Date(end.getFullYear(), end.getMonth() - 3, end.getDate()), end]
    }
  },
  {
    text: '上个月至今',
    value: () => {
      const end = new Date()
      return [new Date(end.getFullYear(), end.getMonth() - 1, 1), end]
    }
  },
  {
    text: '上个月整月',
    value: () => {
      const now = new Date()
      return [new Date(now.getFullYear(), now.getMonth() - 1, 1), new Date(now.getFullYear(), now.getMonth(), 0)]
    }
  },
  {
    text: '本月',
    value: () => {
      const end = new Date()
      return [new Date(end.getFullYear(), end.getMonth(), 1), end]
    }
  },
  {
    text: '近半年',
    value: () => {
      const end = new Date()
      return [new Date(end.getFullYear(), end.getMonth() - 6, end.getDate()), end]
    }
  }
]

const importDlg = ref(false)
const importing = ref(false)
const syncing = ref(false)
const sync = ref({ configured: false })
const autoDlg = ref(false)
const auto = reactive({ enabled: true, interval: 15 })

function pillCount(code) {
  if (!code) return summary.total
  return summary.by_type?.[code] ?? 0
}

function shortSyncTime(ts) {
  if (!ts) return ''
  const str = String(ts).trim()
  const todayStr = today()
  if (str.startsWith(`${todayStr} `)) return str.slice(11, 16)
  return str.slice(5, 16)
}

function scrollTableTop() {
  tableWrap.value?.scrollTo(0, 0)
}

function fmtIsoDate(d) {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}

function toggleRow(id) {
  const next = new Set(expandedIds.value)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  expandedIds.value = next
}

function toggleAll() {
  expandedIds.value = allExpanded.value ? new Set() : new Set(rows.value.map(r => r.id))
}

async function loadSummary() {
  const s = await api.get('/api/erp/docs/summary')
  Object.assign(summary, s)
  summary.by_type = { LL: 0, AB: 0, TL: 0, ...(s.by_type || {}) }
  summary.bill_types = Array.isArray(s.bill_types) ? s.bill_types : []
  summary.bill_types_by_type = {
    LL: [],
    AB: [],
    TL: [],
    ...(s.bill_types_by_type || {})
  }
}

async function loadSync() {
  sync.value = await api.get('/api/erp/docs/sync/status')
}

async function load() {
  const seq = ++loadSeq
  loading.value = true
  try {
    const params = new URLSearchParams()
    if (filter.docId) params.set('doc_id', filter.docId)
    if (filter.docType) params.set('doc_type', filter.docType)
    if (filter.erpBillType) params.set('erp_bill_type', filter.erpBillType)
    if (filter.erpStatus) params.set('erp_doc_status', filter.erpStatus)
    if (filter.bizState) params.set('biz_state', filter.bizState)
    if (filter.srcScope) params.set('src_scope', filter.srcScope)
    if (filter.period) params.set('period', filter.period)
    if (filter.q.trim()) params.set(filter.exact ? 'exact_no' : 'q', filter.q.trim())
    params.set('page', String(pager.page))
    params.set('page_size', String(pager.pageSize))

    const res = await api.get(`/api/erp/docs?${params.toString()}`)
    if (seq !== loadSeq) return
    const items = Array.isArray(res) ? res : (res.items || [])
    const total = Array.isArray(res) ? items.length : Number(res.total || 0)
    pager.total = total
    if (!items.length && total > 0 && pager.page > 1) {
      pager.page = Math.max(1, Math.ceil(total / pager.pageSize))
      return await load()
    }
    rows.value = items
    if ((filter.exact || filter.docId) && items.length === 1) {
      expandedIds.value = new Set([items[0].id])
    } else {
      const validIds = new Set(items.map(r => r.id))
      const kept = new Set([...expandedIds.value].filter(id => validIds.has(id)))
      expandedIds.value = kept
    }
  } finally {
    if (seq === loadSeq) loading.value = false
  }
}

async function loadAll() {
  await Promise.all([load(), loadSummary(), loadSync()])
}

function selectDocType(code) {
  if (filter.docType === code) return
  filter.docType = code
  if (code !== 'TL') filter.srcScope = ''
  if (filter.erpBillType && !availableBillTypes.value.includes(filter.erpBillType)) {
    filter.erpBillType = ''
  }
  if (filter.bizState && !availableBizStates.value.some(o => o.value === filter.bizState)) {
    filter.bizState = ''
  }
  onFilterChange()
}

function onFilterChange() {
  filter.docId = null
  reloadFirstPage()
}

function reloadFirstPage() {
  pager.page = 1
  expandedIds.value = new Set()
  scrollTableTop()
  load()
}

function resetFacetFilters() {
  filter.erpBillType = ''
  filter.erpStatus = ''
  filter.bizState = ''
  filter.srcScope = ''
  filter.period = ''
  onFilterChange()
}

function removeChip(key) {
  if (key === 'docId') {
    filter.docId = null
  } else {
    filter[key] = ''
  }
  reloadFirstPage()
}

function resetFilters() {
  filterPopOpen.value = false
  locateDoc('')
}

function locateDoc(keyword) {
  Object.assign(filter, filtersFromErpQuery({ q: keyword }))
  onFilterChange()
}

function onPageChange(page) {
  if (pager.page === page) return
  pager.page = page
  expandedIds.value = new Set()
  scrollTableTop()
  load()
}

function onPageSizeChange(size) {
  pager.pageSize = size
  pager.page = 1
  expandedIds.value = new Set()
  scrollTableTop()
  load()
}

function openAuto() {
  Object.assign(auto, {
    enabled: sync.value.auto?.enabled ?? true,
    interval: sync.value.auto?.interval ?? 15
  })
  autoDlg.value = true
}

async function saveAuto() {
  sync.value = await api.put('/api/erp/docs/sync/settings', { enabled: auto.enabled, interval: auto.interval })
  ElMessage.success('已保存')
  autoDlg.value = false
}

function defaultSyncDateRange() {
  const now = new Date()
  const from = sync.value?.default_date_from || fmtIsoDate(new Date(now.getFullYear(), now.getMonth() - 3, now.getDate()))
  const to = sync.value?.default_date_to || fmtIsoDate(now)
  return [from, to]
}

function onSyncCommand(cmd) {
  if (cmd === 'full') syncK3(true)
  else if (cmd === 'range') openSyncDlg('range')
  else if (cmd === 'auto') openAuto()
}

function openSyncDlg(mode = 'range') {
  syncForm.mode = mode
  syncForm.dateField = 'FDate'
  syncForm.docScope = 'ALL'
  syncForm.billNosText = ''
  syncForm.dateRange = defaultSyncDateRange()
  syncDlg.value = true
}

async function syncK3(full) {
  if (full) {
    try {
      await ElMessageBox.confirm(
        `全量重同步会忽略增量水位，从金蝶重新拉取默认起始日期（${sync.value?.default_date_from || '近 3 个月'}）起至今的全部其他出库单与其他入库单，耗时较长。继续？`,
        '全量重同步',
        { type: 'warning' }
      )
    } catch { return }
  }
  syncing.value = true
  try {
    const r = await api.post(`/api/erp/docs/sync${full ? '?full=true' : ''}`)
    ElMessage[r.errors?.length ? 'warning' : 'success'](
      `金蝶单据：取回 ${r.fetched}（出库 ${r.out_fetched ?? r.fetched}${r.ref_out_fetched ? `，补拉源单 ${r.ref_out_fetched}` : ''}，入库 ${r.in_fetched ?? 0}），新增 ${r.created}，更新 ${r.updated}，自动生成领用行 ${r.auto_bound}${r.materials_created ? `，自动补齐物料 ${r.materials_created}` : ''}${r.errors?.length ? `，跳过 ${r.errors.length} 张（已派待办）` : ''}`
    )
    loadAll()
  } finally { syncing.value = false }
}

async function doFlexibleSync() {
  const payload = syncForm.mode === 'bill_nos'
    ? {
        mode: 'bill_nos',
        bill_nos_text: syncForm.billNosText,
        doc_scope: syncForm.docScope,
        all_types: true
      }
    : {
        mode: 'range',
        date_from: syncForm.dateRange?.[0] || null,
        date_to: syncForm.dateRange?.[1] || null,
        date_field: syncForm.dateField,
        doc_scope: syncForm.docScope,
        all_types: true
      }
  syncing.value = true
  try {
    const r = await api.post('/api/erp/docs/sync', payload)
    const nf = r.not_found?.length ? `，未查到 ${r.not_found.length} 张（${r.not_found.slice(0, 3).join('、')}${r.not_found.length > 3 ? '…' : ''}）` : ''
    const errPart = r.errors?.length && !nf ? `，异常 ${r.errors.length} 张` : ''
    ElMessage[r.errors?.length ? 'warning' : 'success'](
      `同步完成：取回 ${r.fetched}（出库 ${r.out_fetched ?? 0}，入库 ${r.in_fetched ?? 0}），新增 ${r.created}，更新 ${r.updated}${r.auto_bound ? `，自动绑定 ${r.auto_bound}` : ''}${r.materials_created ? `，补齐物料 ${r.materials_created}` : ''}${nf}${errPart}`
    )
    syncDlg.value = false
    if (syncForm.mode === 'bill_nos' && r.synced_nos?.length === 1) {
      locateDoc(r.synced_nos[0])
      await Promise.all([loadSummary(), loadSync()])
    } else {
      await loadAll()
    }
  } finally { syncing.value = false }
}

function onMoreCommand(cmd) {
  if (cmd === 'new') openNew()
  else if (cmd === 'import') importDlg.value = true
}

function triggerImport() {
  if (importInputRef.value) {
    importInputRef.value.value = ''
    importInputRef.value.click()
  }
}

async function onImportFilePicked(e) {
  const file = e.target?.files?.[0]
  if (!file) return
  importing.value = true
  try {
    const r = await api.upload('/api/erp/docs/import', file)
    ElMessage.success(`已导入 ${r.count} 张单据`)
    importDlg.value = false
    loadAll()
  } finally { importing.value = false }
}

function openNew() {
  const preset = MANUAL_DOC_OPTIONS.some(o => o.value === filter.docType) ? filter.docType : 'LL'
  Object.assign(f, {
    no: '',
    doc_type: preset,
    doc_date: today(),
    erp_doc_status: 'C',
    erp_cancel_status: 'A',
    remark: '',
    lines: [{ material_code: '', qty: '' }]
  })
  dlg.value = true
}

async function save() {
  saving.value = true
  try {
    const body = {
      ...f,
      lines: f.lines.filter(l => l.material_code).map((l, i) => ({
        line_no: i + 1,
        material_code: l.material_code,
        qty: +l.qty,
        unit_price: l.unit_price ? +l.unit_price : null,
        project_code: l.project_code || null,
        src_bill_no: f.doc_type === 'TL' ? (l.src_bill_no || null) : null
      }))
    }
    await api.post('/api/erp/docs', body)
    ElMessage.success('已保存')
    dlg.value = false
    loadAll()
  } finally { saving.value = false }
}

async function changeErpStatus(row, { s, c }) {
  await api.post(`/api/erp/docs/${row.id}/erp-status`, { erp_doc_status: s, erp_cancel_status: c })
  ElMessage.success('已更新金蝶状态')
  loadAll()
}

useRefresh(loadAll)
</script>

<style scoped>
/* 一体化极净通栏主画布（对齐领用台账 .ledger-shell） */
.erp-shell {
  flex: 1;
  min-height: 0;
  min-width: 0;
  height: 100%;
  width: 100%;
  display: flex;
  flex-direction: column;
  background: var(--surface);
  border: 1px solid var(--line);
  border-radius: var(--radius);
  overflow: hidden;
}

/* 1. 极薄顶行（48px） */
.ls-head {
  flex: none;
  min-height: 48px;
  padding: 6px 18px;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  border-bottom: 1px solid #eef1f5;
  background: var(--surface);
}
.ls-head-left {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
  flex-wrap: wrap;
}
.ls-title {
  margin: 0;
  font-size: 16px;
  font-weight: 600;
  color: #111827;
  line-height: 1.3;
  white-space: nowrap;
}
.sync-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 24px;
  padding: 0 9px;
  border-radius: 999px;
  border: 1px solid #e2e8f0;
  background: #f8fafd;
  color: #475569;
  font: inherit;
  font-size: 12px;
  font-variant-numeric: tabular-nums;
  cursor: default;
  transition: border-color 0.14s, background-color 0.14s, color 0.14s;
}
.sync-pill.clickable {
  cursor: pointer;
}
.sync-pill.clickable:hover {
  border-color: #93c5fd;
  background: #eef5ff;
  color: var(--brand);
}
.sync-pill.danger {
  border-color: #fecaca;
  background: #fef2f2;
  color: #b91c1c;
}
.sync-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: #16a34a;
  flex: none;
}
.sync-pill.off .sync-dot {
  background: #9ca3af;
}
.sync-pill.danger .sync-dot {
  background: #dc2626;
}
.sync-tip-pop {
  font-size: 12px;
  line-height: 1.6;
}
.sync-tip-hint {
  margin-top: 2px;
  opacity: 0.78;
}

.icon-help-btn,
.icon-btn {
  width: 28px;
  height: 28px;
  padding: 0;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: #9ca3af;
  display: grid;
  place-items: center;
  cursor: pointer;
  transition: background 0.14s, color 0.14s;
}
.icon-help-btn:hover,
.icon-btn:hover {
  background: #f3f4f6;
  color: var(--brand);
}
.icon-btn:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.ls-head-right {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.sync-dd-wrap {
  display: inline-flex;
}

/* 2. 下划线视图栏 + 搜索 + 筛选按钮（44px） */
.ls-bar {
  flex: none;
  padding: 0 18px;
  min-height: 44px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  border-bottom: 1px solid #eef1f5;
  background: #fcfcfd;
}
.view-tabs {
  display: flex;
  align-items: center;
  gap: 4px;
  height: 44px;
  margin-bottom: -1px;
  overflow-x: auto;
  scrollbar-width: none;
}
.view-tabs::-webkit-scrollbar {
  display: none;
}
.view-tab {
  position: relative;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 100%;
  padding: 0 11px;
  border: 0;
  background: transparent;
  color: #6b7280;
  font: inherit;
  font-size: 13px;
  font-weight: 500;
  white-space: nowrap;
  cursor: pointer;
  transition: color 0.14s;
}
.view-tab:hover {
  color: #111827;
}
.view-tab.on {
  color: var(--brand);
  font-weight: 600;
}
.view-tab.on::after {
  content: '';
  position: absolute;
  left: 10px;
  right: 10px;
  bottom: 0;
  height: 2px;
  border-radius: 2px;
  background: var(--brand);
}
.vt-cnt {
  font-size: 12px;
  color: #9ca3af;
  font-weight: 500;
}
.view-tab.on .vt-cnt {
  color: var(--brand);
}

.bar-tools {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 0;
  flex-shrink: 0;
}
.search-inp {
  width: 266px;
}
.exact-prefix {
  font-size: 11.5px;
  color: var(--brand);
  font-weight: 600;
}
.filter-btn {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 28px;
  padding: 0 10px;
  border: 1px solid #dde3ec;
  border-radius: 6px;
  background: #ffffff;
  color: #4b5563;
  font: inherit;
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
  transition: border-color 0.14s, background 0.14s, color 0.14s;
}
.filter-btn:hover {
  border-color: #b5c2d4;
  color: #111827;
}
.filter-btn.active {
  border-color: #93c5fd;
  background: #eef5ff;
  color: var(--brand);
  font-weight: 600;
}

/* 激活筛选条件带 */
.active-chips-bar {
  flex: none;
  padding: 6px 18px;
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  border-bottom: 1px solid #eef1f5;
  background: #f9fafb;
  font-size: 12px;
}
.ac-label {
  color: #9ca3af;
  margin-right: 2px;
}
.ac-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 22px;
  padding: 0 8px;
  border-radius: 4px;
  background: #eef2f7;
  color: #374151;
}
.ac-chip.primary {
  background: #eef5ff;
  color: var(--brand);
}
.ac-chip button {
  border: 0;
  background: none;
  padding: 0;
  color: inherit;
  opacity: 0.7;
  font: inherit;
  cursor: pointer;
  line-height: 1;
}
.ac-chip button:hover {
  opacity: 1;
}
.ac-clear {
  border: 0;
  background: none;
  padding: 0 4px;
  color: var(--brand);
  font: inherit;
  font-size: 12px;
  cursor: pointer;
}
.ac-clear:hover {
  text-decoration: underline;
}

/* 3. 轻量控制条 */
.layout-bar {
  flex: none;
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px 12px;
  padding: 8px 18px;
  border-bottom: 1px solid #eef1f5;
  font-size: 12px;
  color: var(--ink2);
}
.layout-bar .el-button {
  margin-left: auto;
}
.open-hint {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  border-left: 1px solid var(--line);
  padding-left: 12px;
  color: #436789;
}

/* 4. 数据区与智能空态 */
.ls-table-wrap {
  flex: 1;
  min-height: 0;
  overflow: auto;
}
.empty-box {
  padding: 52px 16px;
  text-align: center;
}
.empty-ic {
  width: 40px;
  height: 40px;
  border-radius: 50%;
  background: #f3f4f6;
  color: #9ca3af;
  display: grid;
  place-items: center;
  margin: 0 auto 12px;
}
.empty-title {
  font-size: 14px;
  font-weight: 600;
  color: #111827;
}
.empty-sub {
  font-size: 12.5px;
  color: #6b7280;
  margin-top: 4px;
}
.empty-acts {
  margin-top: 14px;
  display: flex;
  justify-content: center;
  gap: 8px;
}

/* 5. 极薄底栏（38px） */
.ls-foot {
  flex: none;
  min-height: 38px;
  padding: 6px 18px;
  border-top: 1px solid #eef1f5;
  background: #fafbfc;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  font-size: 12px;
  color: #6b7280;
}
.foot-stat b {
  color: #111827;
  font-weight: 600;
}
.foot-right {
  display: flex;
  align-items: center;
  gap: 8px;
}

/* 筛选浮层 */
.fp-body {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.fp-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 13px;
  color: #111827;
}
.fp-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.fp-field label {
  font-size: 12px;
  color: #6b7280;
}
.fp-foot {
  display: flex;
  justify-content: flex-end;
  padding-top: 2px;
}

/* 帮助浮层 */
.eg-wrap {
  display: flex;
  flex-direction: column;
  gap: 8px;
  font-size: 12.5px;
  line-height: 1.6;
}
.eg-head {
  padding-bottom: 6px;
  border-bottom: 1px solid var(--line);
  font-size: 13.5px;
  color: #111827;
}
.eg-scope {
  margin: 0;
  color: #334155;
}
.eg-notes {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding-top: 6px;
  border-top: 1px dashed var(--line-soft);
  font-size: 12px;
  color: #64748b;
}

.tpl-cols {
  padding: 8px 10px;
  border-radius: 6px;
  background: var(--surface-sub);
  border: 1px solid var(--line-soft);
  font-size: 12px;
  color: var(--ink);
  line-height: 1.6;
}
.sync-tip {
  font-size: 12px;
  line-height: 1.6;
  padding-left: 84px;
}

@media (max-width: 960px) {
  .ls-head,
  .ls-bar,
  .ls-foot,
  .layout-bar,
  .active-chips-bar {
    padding-left: 12px;
    padding-right: 12px;
  }
  .search-inp {
    width: 220px;
  }
}
</style>
