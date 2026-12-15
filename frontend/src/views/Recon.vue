<template>
  <div class="recon-page">
    <!-- 极简顶栏 + 对账关账流程速查 + 立即对账 -->
    <header class="page-head">
      <div class="head-title">
        <div class="head-row">
          <h2>对账关账</h2>
          <el-popover placement="bottom-start" :width="600" trigger="click" popper-class="recon-guide-pop">
            <template #reference>
              <button type="button" class="guide-trigger">
                <el-icon :size="14"><QuestionFilled /></el-icon>
                <span>月末关账流程速查</span>
              </button>
            </template>
            <div class="rg-wrap">
              <div class="rg-head">
                <b>对账、消差与月末关账四步闭环</b>
                <span class="muted">锚点 = 单据号 + 行号 + 数量；三道门禁全部归零后方可关账（每月 3 日前关上月）</span>
              </div>
              <div class="rg-list">
                <div v-for="step in RECON_STEPS" :key="step.step" class="rg-item">
                  <div class="rg-top">
                    <span class="rg-badge" :class="`tone-${step.tone}`">{{ step.step }}</span>
                    <span class="rg-title">{{ step.title }}</span>
                  </div>
                  <div class="rg-desc">{{ step.desc }}</div>
                </div>
              </div>
            </div>
          </el-popover>
        </div>
        <span class="sub">按「消差平账 → 复核冲销/调整单 → 确认单据过账 → 月末关账」顺序推进，关账后当月单据与流转自动锁定</span>
      </div>
      <div class="head-actions">
        <el-button v-if="hasPerm('recon:run')" size="small" type="primary" :loading="running" @click="run">
          <el-icon v-if="!running"><Refresh /></el-icon>立即对账
        </el-button>
        <el-button v-if="hasPerm('erp:view')" size="small" @click="router.push('/erp')">
          <el-icon><Files /></el-icon>金蝶单据
        </el-button>
      </div>
    </header>

    <!-- 轻量单行态势条（直观呈现月末关账三道门禁 + 差异率） -->
    <div v-if="sum" class="stat-bar">
      <button type="button" class="stat-item" :class="{ active: tab === 'diffs', danger: sum.open_diffs > 0 }" @click="tab = 'diffs'">
        <span class="st-label">① 未平差异</span>
        <span class="st-val num" :class="sum.open_diffs ? 'bad' : 'g'">{{ sum.open_diffs }}</span>
        <span class="st-note">差异单 {{ sum.diff_docs }} 张{{ sum.no_doc_diffs ? ` · 无单 ${sum.no_doc_diffs} 条` : '' }}</span>
      </button>

      <div class="stat-divider" />

      <button
        v-if="hasPerm('reversal:view')"
        type="button"
        class="stat-item"
        :class="{ active: tab === 'reversals', warn: sum.pending_reversals > 0 }"
        @click="tab = 'reversals'"
      >
        <span class="st-label">② 待复核冲销</span>
        <span class="st-val num" :class="sum.pending_reversals ? 'a' : 'g'">{{ sum.pending_reversals ?? 0 }}</span>
        <span class="st-note">关账前须由 IT 完成复核</span>
      </button>

      <div v-if="hasPerm('reversal:view')" class="stat-divider" />

      <button type="button" class="stat-item" :class="{ active: tab === 'adjust', warn: sum.pending_tz > 0 }" @click="tab = 'adjust'">
        <span class="st-label">待复核调整单</span>
        <span class="st-val num" :class="sum.pending_tz ? 'a' : 'muted-v'">{{ sum.pending_tz ?? 0 }}</span>
        <span class="st-note">ERP 侧差错调整（TZ）</span>
      </button>

      <div class="stat-divider" />

      <button type="button" class="stat-item" :class="{ active: tab === 'posting', danger: sum.unposted_docs > 0 }" @click="openPostingPending('')">
        <span class="st-label">③ 待过账单据</span>
        <span class="st-val num" :class="sum.unposted_docs ? 'bad' : 'g'">{{ sum.unposted_docs ?? 0 }}</span>
        <span class="st-note">已过账 {{ sum.posted_docs ?? 0 }} 张 · 关账必审</span>
      </button>

      <div class="stat-divider" />

      <button type="button" class="stat-item" :class="{ active: tab === 'close' }" @click="tab = 'close'">
        <span class="st-label">差异率 / 关账</span>
        <span class="st-val num" :class="sum.diff_rate == null ? 'muted-v' : sum.diff_rate < sum.target ? 'g' : 'bad'">
          {{ sum.diff_rate ?? '—' }}{{ sum.diff_rate != null ? '%' : '' }}
        </span>
        <span class="st-note">
          已平 {{ sum.balanced }}/{{ sum.docs }} 单（目标 &lt; {{ sum.target }}%）
        </span>
      </button>
    </div>

    <!-- 5 个聚焦页签（按月末作业先后排列，待过账/已过账合并至「单据过账」内切换） -->
    <el-tabs v-model="tab" class="page-tabs">
      <!-- 1. 对账差异 -->
      <el-tab-pane name="diffs">
        <template #label>
          <span class="tab-lbl">对账差异 <span v-if="sum?.open_diffs" class="tab-badge bad">{{ sum.open_diffs }}</span></span>
        </template>

        <div class="filter-bar">
          <el-radio-group v-model="state" size="small" @change="loadDiffs">
            <el-radio-button value="">全部</el-radio-button>
            <el-radio-button value="OPEN">待认领</el-radio-button>
            <el-radio-button value="CLAIMED">处理中</el-radio-button>
            <el-radio-button value="RESOLVED">已平</el-radio-button>
          </el-radio-group>
          <el-date-picker
            v-model="diffPeriod"
            type="month"
            value-format="YYYY-MM"
            clearable
            size="small"
            placeholder="全部月份"
            style="width: 132px"
            @change="loadDiffs"
          />
          <el-input
            v-model="diffQ"
            size="small"
            clearable
            placeholder="搜单据号 / 源单 / 物料 / 认领人"
            style="width: 225px"
          >
            <template #prefix><el-icon><Search /></el-icon></template>
          </el-input>
          <el-button v-if="diffPeriod || diffQ" size="small" link type="primary" @click="resetDiffFilters">重置</el-button>
          <span class="grow" />
          <span class="count-hint">显示 <b>{{ filteredDiffs.length }}</b> 条差异</span>
        </div>

        <div class="table-card">
          <el-table :data="filteredDiffs" size="small" empty-text="当前筛选条件下暂无对账差异">
            <el-table-column prop="period" label="月份" width="84" />
            <el-table-column prop="kind_name" label="差异类型" width="150" show-overflow-tooltip />
            <el-table-column label="ERP 单据号" width="185">
              <template #default="{ row }">
                <div class="cell-stack">
                  <el-button
                    v-if="row.erp_doc_no && hasPerm('erp:view')"
                    size="small"
                    link
                    type="primary"
                    class="mono"
                    style="justify-content: flex-start; padding: 0; height: auto"
                    @click="router.push({ path: '/erp', query: { q: row.erp_doc_no } })"
                  >{{ row.erp_doc_no }}</el-button>
                  <span v-else class="mono">{{ row.erp_doc_no || '—' }}</span>
                  <span v-if="row.src_bill_no" class="cell-sub mono">源单：{{ row.src_bill_no }}<template v-if="row.src_line_no"> #{{ row.src_line_no }}</template></span>
                </div>
              </template>
            </el-table-column>
            <el-table-column label="行号" width="60" align="center">
              <template #default="{ row }">{{ row.erp_line_no ? `#${row.erp_line_no}` : '—' }}</template>
            </el-table-column>
            <el-table-column prop="material" label="物料" min-width="135" show-overflow-tooltip>
              <template #default="{ row }">{{ row.material || '—' }}</template>
            </el-table-column>
            <el-table-column label="ERP / 中台" width="110" align="right">
              <template #default="{ row }">
                <span class="num">{{ row.erp_qty }} / {{ row.detail_qty }}</span>
              </template>
            </el-table-column>
            <el-table-column label="差额" width="82" align="right">
              <template #default="{ row }">
                <b class="num" :style="{ color: +row.diff ? '#c0392b' : '#1c7f47' }">{{ row.diff }}</b>
              </template>
            </el-table-column>
            <el-table-column label="认领人 / 持有人" width="115">
              <template #default="{ row }">
                <div class="cell-stack">
                  <span>{{ row.owner || '—' }}</span>
                  <span v-if="row.holder" class="cell-sub">持有人：{{ row.holder }}</span>
                </div>
              </template>
            </el-table-column>
            <el-table-column label="消差归因" min-width="165" show-overflow-tooltip>
              <template #default="{ row }">
                <div v-if="row.reason_code" class="cell-stack">
                  <span>{{ dictName('RECON_REASON', row.reason_code) }}</span>
                  <span class="cell-sub">{{ METHODS[row.method] || row.method }}<template v-if="row.method_ref"> · {{ row.method_ref }}</template></span>
                </div>
                <span v-else class="muted">{{ row.note || '—' }}</span>
              </template>
            </el-table-column>
            <el-table-column label="状态" width="82">
              <template #default="{ row }">
                <el-tag v-if="row.state === 'RESOLVED'" type="success" size="small">已平</el-tag>
                <el-tag v-else-if="row.state === 'CLAIMED'" type="warning" size="small">处理中</el-tag>
                <el-tag v-else type="danger" size="small" effect="plain">待认领</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="消差与操作" width="235" fixed="right">
              <template #default="{ row }">
                <div class="op-row">
                  <!-- 按差异类型直达消差入口 -->
                  <el-button
                    v-if="row.state !== 'RESOLVED' && fixActionOf(row)"
                    size="small"
                    link
                    type="primary"
                    @click="goFix(row)"
                  >{{ fixActionOf(row).label }}</el-button>
                  <router-link v-else-if="row.line_id" :to="`/line/${row.line_id}`" class="op-link">物料详情</router-link>

                  <template v-if="row.state !== 'RESOLVED'">
                    <el-button v-if="!row.claimed_at && hasPerm('recon:claim')" size="small" type="primary" plain @click="claim(row)">认领</el-button>
                    <el-button
                      v-else-if="row.claimed_at && hasPerm('recon:resolve') && (row.owner_id !== store.user?.id || adminBypassesSod())"
                      size="small"
                      type="primary"
                      @click="openResolve(row)"
                    >关闭差异</el-button>
                    <span v-else-if="row.claimed_at" class="muted">待复核关闭</span>
                    <span v-else-if="!hasPerm('recon:claim')" class="muted">待认领</span>
                  </template>
                </div>
              </template>
            </el-table-column>
          </el-table>
        </div>
      </el-tab-pane>

      <!-- 2. 冲销复核 -->
      <el-tab-pane v-if="hasPerm('reversal:view')" name="reversals">
        <template #label>
          <span class="tab-lbl">冲销复核 <span v-if="sum?.pending_reversals" class="tab-badge warn">{{ sum.pending_reversals }}</span></span>
        </template>
        <Reversals embedded :refresh-key="postingRefreshKey" @changed="onPostingChanged" />
      </el-tab-pane>

      <!-- 3. 调整单复核 -->
      <el-tab-pane name="adjust">
        <template #label>
          <span class="tab-lbl">调整单复核 <span v-if="sum?.pending_tz" class="tab-badge warn">{{ sum.pending_tz }}</span></span>
        </template>
        <ReconAdjustPane ref="adjustRef" :refresh-key="postingRefreshKey" @changed="onPostingChanged" />
      </el-tab-pane>

      <!-- 4. 单据过账（合并原待过账 / 已过账两页签） -->
      <el-tab-pane name="posting">
        <template #label>
          <span class="tab-lbl">单据过账 <span v-if="sum?.unposted_docs" class="tab-badge bad">{{ sum.unposted_docs }}</span></span>
        </template>
        <ReconPostingPane
          v-model:mode="postingMode"
          v-model:period="postingPeriod"
          :pending-count="sum?.unposted_docs ?? null"
          :posted-count="sum?.posted_docs ?? null"
          :refresh-key="postingRefreshKey"
          @changed="onPostingChanged"
          @open-diffs="jumpDiffsByDoc"
        />
      </el-tab-pane>

      <!-- 5. 月末关账（完整呈现三道门禁状态与直达消障） -->
      <el-tab-pane label="月末关账" name="close">
        <div class="hint-foot" style="margin: 0 2px 10px">
          关账强校验三道门禁（当月及之前累计）：① 未平差异为 0、② 待复核冲销为 0、③ 已审核业务单据全部确认过账；仅可关闭已结束的会计月份，关账后当月硬锁。
        </div>
        <div class="table-card">
          <el-table :data="periods" size="small">
            <el-table-column prop="period" label="会计月份" width="110">
              <template #default="{ row }">
                <b class="mono">{{ row.period }}</b>
                <el-tag v-if="row.is_current_or_future" size="small" type="info" effect="plain" style="margin-left: 6px">当月</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="门禁① 未平差异" width="135" align="right">
              <template #default="{ row }">
                <el-button
                  v-if="row.open_diffs"
                  size="small"
                  link
                  type="danger"
                  @click="jumpDiffsByPeriod(row.period)"
                ><b>{{ row.open_diffs }}</b> 条（去消差）</el-button>
                <b v-else class="num" style="color: #1c7f47">0</b>
              </template>
            </el-table-column>
            <el-table-column label="门禁② 待复核冲销" width="145" align="right">
              <template #default="{ row }">
                <el-button
                  v-if="row.pending_reversals"
                  size="small"
                  link
                  type="warning"
                  @click="tab = 'reversals'"
                ><b>{{ row.pending_reversals }}</b> 笔（去复核）</el-button>
                <b v-else class="num" style="color: #1c7f47">0</b>
              </template>
            </el-table-column>
            <el-table-column label="门禁③ 待过账单据" width="145" align="right">
              <template #default="{ row }">
                <el-button
                  v-if="row.unposted_docs"
                  size="small"
                  link
                  type="danger"
                  @click="openPostingPending(row.period)"
                ><b>{{ row.unposted_docs }}</b> 张（去确认）</el-button>
                <b v-else class="num" style="color: #1c7f47">0</b>
              </template>
            </el-table-column>
            <el-table-column label="已过账单据" width="105" align="right">
              <template #default="{ row }"><span class="num muted">{{ row.posted_docs ?? 0 }}</span></template>
            </el-table-column>
            <el-table-column label="关账状态" width="105">
              <template #default="{ row }">
                <el-tag v-if="row.closed" type="success" size="small">已关账</el-tag>
                <el-tag v-else-if="row.is_current_or_future" type="info" size="small" effect="plain">进行中</el-tag>
                <el-tag v-else-if="periodReady(row)" type="primary" size="small" effect="plain">可关账</el-tag>
                <el-tag v-else type="warning" size="small" effect="plain">待清障</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="关账时间" min-width="155">
              <template #default="{ row }"><span class="muted num">{{ row.closed_at || '—' }}</span></template>
            </el-table-column>
            <el-table-column label="操作" width="110" fixed="right" align="center">
              <template #default="{ row }">
                <el-tooltip
                  v-if="!row.closed && hasPerm('recon:close')"
                  :disabled="periodReady(row)"
                  :content="closeBlockedTip(row)"
                  placement="left"
                >
                  <span>
                    <el-button
                      size="small"
                      type="primary"
                      :disabled="!periodReady(row)"
                      @click="close(row.period)"
                    >关账</el-button>
                  </span>
                </el-tooltip>
                <span v-else class="muted">—</span>
              </template>
            </el-table-column>
          </el-table>
        </div>
      </el-tab-pane>
    </el-tabs>

    <el-dialog v-model="dlg" title="关闭差异" width="540px">
      <el-alert
        type="info"
        :closable="false"
        style="margin-bottom: 12px"
        title="由关账复核员 / 系统管理员关闭已认领差异（认领人不能关闭自己认领的）。提交后系统重算，差额为 0 才能关闭。"
      />
      <el-form label-width="96px">
        <el-form-item label="原因码" required>
          <el-select v-model="rf.reason_code" style="width: 100%">
            <el-option v-for="d in dictOptions('RECON_REASON')" :key="d.code" :value="d.code" :label="`${d.code} ${d.name}`" />
          </el-select>
        </el-form-item>
        <el-form-item label="消差方式" required>
          <el-radio-group v-model="rf.method">
            <el-radio-button v-for="(n, k) in METHODS" :key="k" :value="k">{{ n }}</el-radio-button>
          </el-radio-group>
        </el-form-item>
        <el-form-item v-if="rf.method === 'ADJUST' || rf.method === 'REVERSAL'" :label="rf.method === 'ADJUST' ? '调整单号' : '冲销事件号'" required>
          <el-input v-model="rf.ref" />
        </el-form-item>
        <el-form-item label="说明"><el-input v-model="rf.note" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dlg = false">取消</el-button>
        <el-button type="primary" @click="resolve">提交关闭</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api } from '../api'
import { adminBypassesSod, hasPerm, store } from '../store'
import { dictName, dictOptions } from '../utils'
import { useRefresh } from '../useRefresh'
import ReconAdjustPane from '../components/recon/ReconAdjustPane.vue'
import ReconPostingPane from '../components/recon/ReconPostingPane.vue'
import Reversals from './Reversals.vue'

const route = useRoute()
const router = useRouter()

const RECON_STEPS = [
  {
    step: '步骤 ①',
    tone: 'bad',
    title: '对账差异认领与消差',
    desc: '点「立即对账」比对金蝶与中台。对账专员认领差异后，按类型直达对应模块消差（补绑、重新分摊、物料详情发起冲销或录调整单），差额归零后由关账复核员 / 管理员关闭差异。'
  },
  {
    step: '步骤 ②',
    tone: 'warn',
    title: '冲销复核 & 调整单复核',
    desc: '中台冲销由系统管理员（与发起人不同）在「冲销复核」通过生效；ERP 侧差错调整单（TZ）由关账复核员在「调整单复核」通过后自动叠加原单量并重跑对账。'
  },
  {
    step: '步骤 ③',
    tone: 'primary',
    title: '单据过账确认',
    desc: '对账专员在「单据过账」将当月及之前已审核业务单据逐单或批量确认过账（支持未关账月份撤回）。'
  },
  {
    step: '步骤 ④',
    tone: 'ok',
    title: '月末关账硬锁',
    desc: '当月及之前未平差异 = 0、待复核冲销 = 0、待过账单据 = 0 后，由关账复核员在「月末关账」执行关账；关账后该月单据、过账与冲销全面锁定。'
  }
]

const TABS = ['diffs', 'reversals', 'adjust', 'posting', 'close']
const postingMode = ref('pending')
const postingPeriod = ref('')

function pickTab(raw) {
  if (raw === 'unposted') {
    postingMode.value = 'pending'
    return 'posting'
  }
  if (raw === 'posted') {
    postingMode.value = 'posted'
    return 'posting'
  }
  return TABS.includes(raw) && (raw !== 'reversals' || hasPerm('reversal:view')) ? raw : 'diffs'
}

const tab = ref(pickTab(route.query.tab))
watch(() => route.query.tab, v => { if (v) tab.value = pickTab(v) })

const METHODS = { REVERSAL: '冲销', ADJUST: '调整单', BIND: '补登', ALLOC: '重新分摊' }
const adjustRef = ref(null)
const periods = ref([])
const sum = ref(null)
const diffs = ref([])
const state = ref('')
const diffPeriod = ref('')
const diffQ = ref('')
const running = ref(false)
const dlg = ref(false)
const cur = ref(null)
const rf = reactive({ reason_code: '', method: 'BIND', ref: '', note: '' })
const postingRefreshKey = ref(0)

const filteredDiffs = computed(() => {
  const kw = diffQ.value.trim().toLowerCase()
  if (!kw) return diffs.value
  return diffs.value.filter(d =>
    (d.erp_doc_no || '').toLowerCase().includes(kw) ||
    (d.src_bill_no || '').toLowerCase().includes(kw) ||
    (d.material || '').toLowerCase().includes(kw) ||
    (d.owner || '').toLowerCase().includes(kw) ||
    (d.holder || '').toLowerCase().includes(kw) ||
    (d.kind_name || '').toLowerCase().includes(kw)
  )
})

function fixActionOf(row) {
  if (row.kind === 'LL_UNBOUND' || row.kind === 'LL_MISMATCH') {
    return hasPerm('issue:view') ? { label: '去出库配单 ›', kind: 'issue' } : null
  }
  if (row.kind === 'TL_MISMATCH') {
    return hasPerm('disposal:view') ? { label: '去退库核销 ›', kind: 'return' } : null
  }
  if (row.kind === 'BF_MISMATCH') {
    return hasPerm('disposal:view') ? { label: '去报废核销 ›', kind: 'scrap' } : null
  }
  if (row.kind === 'EVT_NO_ERP') {
    if (hasPerm('disposal:view')) return { label: '去退废核销 ›', kind: 'return' }
    if (row.line_id) return { label: '看物料详情 ›', kind: 'line' }
    return null
  }
  if (row.kind === 'ERP_UNPOSTED') {
    return hasPerm('erp:view') ? { label: '查金蝶单据 ›', kind: 'erp' } : null
  }
  return row.line_id ? { label: '看物料详情 ›', kind: 'line' } : null
}

function goFix(row) {
  const act = fixActionOf(row)
  if (!act) return
  if (act.kind === 'issue') {
    router.push({ path: '/warehouse', query: { tab: 'issue', ...(row.erp_doc_no ? { view: 'unbound', q: row.erp_doc_no } : {}) } })
  } else if (act.kind === 'return') {
    router.push({ path: '/warehouse', query: { tab: 'return' } })
  } else if (act.kind === 'scrap') {
    router.push({ path: '/warehouse', query: { tab: 'scrap' } })
  } else if (act.kind === 'erp') {
    router.push({ path: '/erp', query: { q: row.erp_doc_no || '' } })
  } else if (act.kind === 'line' && row.line_id) {
    router.push(`/line/${row.line_id}`)
  }
}

function periodReady(row) {
  if (row.closed || row.is_current_or_future) return false
  // 关账校验当月及之前所有月份累计
  const upto = periods.value.filter(p => p.period <= row.period)
  return upto.every(p => !p.open_diffs && !p.pending_reversals && !p.unposted_docs)
}

function closeBlockedTip(row) {
  if (row.is_current_or_future) return '只能关闭已结束的会计月份'
  const upto = periods.value.filter(p => p.period <= row.period)
  const diffsCnt = upto.reduce((a, p) => a + (p.open_diffs || 0), 0)
  const revCnt = upto.reduce((a, p) => a + (p.pending_reversals || 0), 0)
  const unpostCnt = upto.reduce((a, p) => a + (p.unposted_docs || 0), 0)
  const parts = []
  if (diffsCnt) parts.push(`${diffsCnt} 条未平差异`)
  if (revCnt) parts.push(`${revCnt} 笔待复核冲销`)
  if (unpostCnt) parts.push(`${unpostCnt} 张待过账单据`)
  return parts.length ? `${row.period} 及之前尚有 ${parts.join('、')}，请先清障后再关账` : ''
}

async function loadDiffs() {
  const params = new URLSearchParams()
  if (state.value) params.set('state', state.value)
  if (diffPeriod.value) params.set('period', diffPeriod.value)
  diffs.value = await api.get(`/api/recon/diffs?${params.toString()}`)
}

async function load() {
  const [pList, sObj] = await Promise.all([
    api.get('/api/recon/periods'),
    api.get('/api/recon/summary'),
    loadDiffs()
  ])
  periods.value = pList
  sum.value = sObj
  postingRefreshKey.value += 1
}

async function onPostingChanged() {
  await load()
}

function resetDiffFilters() {
  diffPeriod.value = ''
  diffQ.value = ''
  loadDiffs()
}

function openPostingPending(period) {
  postingMode.value = 'pending'
  postingPeriod.value = period || ''
  tab.value = 'posting'
}

function jumpDiffsByPeriod(period) {
  diffPeriod.value = period
  state.value = ''
  tab.value = 'diffs'
  loadDiffs()
}

function jumpDiffsByDoc(docNo) {
  diffQ.value = docNo || ''
  state.value = ''
  tab.value = 'diffs'
  loadDiffs()
}

async function run() {
  running.value = true
  try {
    const r = await api.post('/api/recon/run')
    ElMessage.success(`已核对 ${r.checked} 项，新增差异 ${r.opened}`)
    await load()
  } finally { running.value = false }
}

async function claim(row) {
  await api.post(`/api/recon/diffs/${row.id}/claim`)
  ElMessage.success('已认领')
  load()
}

function openResolve(row) {
  cur.value = row
  const defaultMethod = (row.kind === 'TL_MISMATCH' || row.kind === 'BF_MISMATCH') ? 'ALLOC' : 'BIND'
  Object.assign(rf, { reason_code: '', method: defaultMethod, ref: '', note: '' })
  dlg.value = true
}

async function resolve() {
  await api.post(`/api/recon/diffs/${cur.value.id}/resolve`, rf)
  ElMessage.success('差异已关闭')
  dlg.value = false
  load()
}

async function close(p) {
  await ElMessageBox.confirm(`确认关闭 ${p}？关账后该月不能再录单、不能改过账状态、不能冲销。`, '月末关账', { type: 'warning' })
  await api.post(`/api/recon/close/${p}`)
  ElMessage.success('已关账')
  load()
}

useRefresh(load)
</script>

<style scoped>
.guide-trigger {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 3px 10px;
  border-radius: 999px;
  border: 1px solid #d5e4fa;
  background: var(--brand-soft);
  color: var(--brand);
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
}
.guide-trigger:hover { background: #e1eeff; }

.rg-wrap { display: flex; flex-direction: column; gap: 10px; }
.rg-head { display: flex; flex-direction: column; gap: 3px; padding-bottom: 8px; border-bottom: 1px solid var(--line-soft); }
.rg-head b { font-size: 14px; color: var(--ink); }
.rg-list { display: flex; flex-direction: column; gap: 8px; }
.rg-item { padding: 8px 10px; border-radius: 8px; background: var(--surface-sub); border: 1px solid var(--line-soft); }
.rg-top { display: flex; align-items: center; gap: 8px; }
.rg-badge { font-size: 11.5px; font-weight: 700; padding: 1px 7px; border-radius: 5px; }
.rg-badge.tone-bad { background: #fee2e2; color: var(--bad); }
.rg-badge.tone-warn { background: #fef3c7; color: var(--warn); }
.rg-badge.tone-primary { background: #e8f1ff; color: var(--brand); }
.rg-badge.tone-ok { background: #e7f6ee; color: var(--ok); }
.rg-title { font-size: 13px; font-weight: 700; color: var(--ink); }
.rg-desc { font-size: 12px; color: var(--ink2); margin-top: 4px; line-height: 1.45; }

.stat-bar {
  display: flex;
  align-items: stretch;
  background: var(--surface);
  border: 1px solid var(--line);
  border-radius: var(--radius);
  margin-bottom: 12px;
  overflow: hidden;
}
.stat-item {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 2px;
  padding: 10px 14px;
  background: transparent;
  border: none;
  cursor: pointer;
  text-align: left;
  transition: background 0.14s;
}
.stat-item:hover { background: var(--surface-sub); }
.stat-item.active { background: #f4f8ff; box-shadow: inset 0 -2px 0 var(--brand); }
.stat-item.danger { background: #fff9f8; }
.stat-item.warn { background: #fffcf5; }
.stat-divider { width: 1px; background: var(--line-soft); margin: 10px 0; }
.st-label { font-size: 12px; color: var(--ink2); font-weight: 500; }
.st-val { font-size: 21px; font-weight: 700; line-height: 1.25; }
.st-val.b { color: var(--brand); }
.st-val.a { color: var(--warn); }
.st-val.g { color: var(--ok); }
.st-val.bad { color: var(--bad); }
.st-val.muted-v { color: var(--ink3); }
.st-note { font-size: 11.5px; color: var(--ink2); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 100%; }

.tab-lbl { display: inline-flex; align-items: center; gap: 6px; }
.tab-badge {
  display: inline-flex; align-items: center; justify-content: center;
  min-width: 18px; height: 18px; padding: 0 5px; border-radius: 9px;
  font-size: 11px; font-weight: 700;
}
.tab-badge.bad { background: #fee2e2; color: #c0392b; }
.tab-badge.warn { background: #fef3c7; color: #b46a00; }
.op-row { display: inline-flex; align-items: center; gap: 8px; flex-wrap: nowrap; }
.op-link { font-size: 12px; color: var(--brand); }

@media (max-width: 960px) {
  .stat-bar { flex-wrap: wrap; }
  .stat-item { flex: 1 1 48%; border-bottom: 1px solid var(--line-soft); }
  .stat-divider { display: none; }
}
</style>
