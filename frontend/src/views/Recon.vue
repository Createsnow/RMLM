<template>
  <div>
    <div class="page-head">
      <div class="head-title">
        <h2>对账关账</h2>
        <span class="sub">锚点 = 单据号 + 行号 + 数量；差额归零、无待复核冲销且当月已审核单据全部确认过账后方可关账（每月 3 日前完成上月关账）</span>
      </div>
      <div class="head-actions">
        <el-button v-if="hasPerm('recon:run')" type="primary" plain :loading="running" @click="run">
          <el-icon v-if="!running"><Refresh /></el-icon>立即对账
        </el-button>
      </div>
    </div>

    <div v-if="sum" class="kpis">
      <div class="kpi g">
        <div class="l">已平单据</div>
        <div class="v">{{ sum.balanced }}</div>
        <div class="s">ERP 与明细完全一致（共 {{ sum.docs }} 张已审核单据<template v-if="sum.history_src_docs"> · 另 {{ sum.history_src_docs }} 张历史源单免计差异</template>）</div>
      </div>
      <div class="kpi clickable" :class="{ bad: sum.diff_docs }" @click="tab = 'diffs'">
        <div class="l">差异单据</div>
        <div class="v">{{ sum.diff_docs }}</div>
        <div class="s">需认领处理{{ sum.no_doc_diffs ? ` · 另有 ${sum.no_doc_diffs} 条无单差异` : '' }}</div>
      </div>
      <div class="kpi clickable" :class="sum.unposted_docs ? 'bad' : 'ok'" @click="tab = 'unposted'">
        <div class="l">待过账单据</div>
        <div class="v">{{ sum.unposted_docs ?? 0 }}</div>
        <div class="s">已过账 {{ sum.posted_docs ?? 0 }} 张 · 关账前须全部确认</div>
      </div>
      <div class="kpi clickable" :class="sum.pending_tz ? 'a' : 'ok'" @click="tab = 'adjust'">
        <div class="l">待复核调整单</div>
        <div class="v">{{ sum.pending_tz ?? 0 }}</div>
        <div class="s">ERP 侧差错调整单，复核后生效</div>
      </div>
      <div class="kpi" :class="sum.diff_rate == null ? '' : sum.diff_rate < sum.target ? 'ok' : 'bad'">
        <div class="l">差异率</div>
        <div class="v">{{ sum.diff_rate ?? '—' }}{{ sum.diff_rate != null ? '%' : '' }}</div>
        <div class="s">目标 &lt; {{ sum.target }}%</div>
      </div>
    </div>

    <!-- 按月末处理先后排列：对账差异 → 冲销 → 调整单复核 → 待过账单据 → 已过账单据 → 月末关账 -->
    <el-tabs v-model="tab" class="page-tabs">
      <el-tab-pane name="diffs">
        <template #label>
          <span class="tab-lbl">对账差异 <span v-if="sum?.open_diffs" class="tab-badge bad">{{ sum.open_diffs }}</span></span>
        </template>
        <div class="filter-bar">
          <el-radio-group v-model="state" size="small" @change="load">
            <el-radio-button value="">全部</el-radio-button>
            <el-radio-button value="OPEN">待认领</el-radio-button>
            <el-radio-button value="CLAIMED">处理中</el-radio-button>
            <el-radio-button value="RESOLVED">已平</el-radio-button>
          </el-radio-group>
          <span class="grow" />
          <span class="count-hint">共 <b>{{ diffs.length }}</b> 条差异记录</span>
        </div>
        <div class="table-card">
          <el-table :data="diffs" size="small" empty-text="当前筛选条件下暂无对账差异">
            <el-table-column prop="period" label="月份" width="84" />
            <el-table-column prop="kind_name" label="差异类型" width="150" show-overflow-tooltip />
            <el-table-column label="ERP 单据号" width="185">
              <template #default="{ row }">
                <div class="cell-stack">
                  <span class="mono">{{ row.erp_doc_no || '—' }}</span>
                  <span v-if="row.src_bill_no" class="cell-sub mono">源单：{{ row.src_bill_no }}<template v-if="row.src_line_no"> #{{ row.src_line_no }}</template></span>
                </div>
              </template>
            </el-table-column>
            <el-table-column label="行号" width="62" align="center">
              <template #default="{ row }">{{ row.erp_line_no ? `#${row.erp_line_no}` : '—' }}</template>
            </el-table-column>
            <el-table-column prop="material" label="物料" min-width="135" show-overflow-tooltip>
              <template #default="{ row }">{{ row.material || '—' }}</template>
            </el-table-column>
            <el-table-column label="ERP 数量" width="90" align="right">
              <template #default="{ row }"><span class="num">{{ row.erp_qty }}</span></template>
            </el-table-column>
            <el-table-column label="中台明细" width="90" align="right">
              <template #default="{ row }"><span class="num">{{ row.detail_qty }}</span></template>
            </el-table-column>
            <el-table-column label="差额" width="85" align="right">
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
            <el-table-column label="消差归因" min-width="175" show-overflow-tooltip>
              <template #default="{ row }">
                <div v-if="row.reason_code" class="cell-stack">
                  <span>{{ dictName('RECON_REASON', row.reason_code) }}</span>
                  <span class="cell-sub">{{ METHODS[row.method] || row.method }}<template v-if="row.method_ref"> · {{ row.method_ref }}</template></span>
                </div>
                <span v-else class="muted">{{ row.note || '—' }}</span>
              </template>
            </el-table-column>
            <el-table-column label="状态" width="84">
              <template #default="{ row }">
                <el-tag v-if="row.state === 'RESOLVED'" type="success" size="small">已平</el-tag>
                <el-tag v-else-if="row.state === 'CLAIMED'" type="warning" size="small">处理中</el-tag>
                <el-tag v-else type="danger" size="small" effect="plain">待认领</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="操作" width="165" fixed="right">
              <template #default="{ row }">
                <div class="op-row">
                  <router-link v-if="row.line_id" :to="`/line/${row.line_id}`" class="op-link">明细</router-link>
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

      <el-tab-pane v-if="hasPerm('reversal:view')" label="冲销" name="reversals">
        <Reversals embedded />
      </el-tab-pane>

      <el-tab-pane name="adjust">
        <template #label>
          <span class="tab-lbl">调整单复核 <span v-if="sum?.pending_tz" class="tab-badge warn">{{ sum.pending_tz }}</span></span>
        </template>
        <ReconAdjustPane :refresh-key="postingRefreshKey" @changed="onPostingChanged" />
      </el-tab-pane>

      <el-tab-pane :label="`待过账单据${sum?.unposted_docs ? ` (${sum.unposted_docs})` : ''}`" name="unposted">
        <ReconPostingPane
          mode="pending"
          v-model:period="postingPeriod"
          :refresh-key="postingRefreshKey"
          @changed="onPostingChanged"
          @open-diffs="tab = 'diffs'"
        />
      </el-tab-pane>

      <el-tab-pane :label="`已过账单据${sum?.posted_docs ? ` (${sum.posted_docs})` : ''}`" name="posted">
        <ReconPostingPane
          mode="posted"
          v-model:period="postedPeriod"
          :refresh-key="postingRefreshKey"
          @changed="onPostingChanged"
          @open-diffs="tab = 'diffs'"
        />
      </el-tab-pane>

      <el-tab-pane label="月末关账" name="close">
        <div class="hint-foot" style="margin: 0 2px 10px">
          关账前须当月及之前差异全平、无待复核冲销、且已审核单据全部确认过账；关账后该月单据与过账状态自动硬锁。
        </div>
        <div class="table-card">
          <el-table :data="periods" size="small">
            <el-table-column prop="period" label="会计月份" width="110" />
            <el-table-column label="未平差异" width="110" align="right">
              <template #default="{ row }">
                <b class="num" :style="{ color: row.open_diffs ? '#c0392b' : '#1c7f47' }">{{ row.open_diffs }}</b>
              </template>
            </el-table-column>
            <el-table-column label="待过账单据" width="140" align="right">
              <template #default="{ row }">
                <el-button
                  v-if="row.unposted_docs"
                  size="small"
                  link
                  type="danger"
                  @click="jumpUnposted(row.period)"
                ><b>{{ row.unposted_docs }}</b> 张（去确认）</el-button>
                <b v-else class="num" style="color: #1c7f47">0</b>
              </template>
            </el-table-column>
            <el-table-column label="已过账单据" width="110" align="right">
              <template #default="{ row }"><span class="num muted">{{ row.posted_docs ?? 0 }}</span></template>
            </el-table-column>
            <el-table-column label="关账状态" width="110">
              <template #default="{ row }">
                <el-tag v-if="row.closed" type="success" size="small">已关账</el-tag>
                <el-tag v-else type="info" size="small" effect="plain">未关账</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="关账时间" min-width="160">
              <template #default="{ row }"><span class="muted num">{{ row.closed_at || '—' }}</span></template>
            </el-table-column>
            <el-table-column label="操作" width="110" fixed="right" align="center">
              <template #default="{ row }">
                <el-button v-if="!row.closed && hasPerm('recon:close')" size="small" type="primary" @click="close(row.period)">关账</el-button>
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
import { reactive, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api } from '../api'
import { adminBypassesSod, hasPerm, store } from '../store'
import { dictName, dictOptions } from '../utils'
import { useRefresh } from '../useRefresh'
import ReconAdjustPane from '../components/recon/ReconAdjustPane.vue'
import ReconPostingPane from '../components/recon/ReconPostingPane.vue'
import Reversals from './Reversals.vue'

const route = useRoute()
const TABS = ['diffs', 'reversals', 'adjust', 'unposted', 'posted', 'close']
function pickTab(raw) {
  return TABS.includes(raw) && (raw !== 'reversals' || hasPerm('reversal:view')) ? raw : 'diffs'
}
const tab = ref(pickTab(route.query.tab))
watch(() => route.query.tab, v => { if (v) tab.value = pickTab(v) })

const METHODS = { REVERSAL: '冲销', ADJUST: '调整单', BIND: '补登', ALLOC: '重新分摊' }
const periods = ref([])
const sum = ref(null)
const diffs = ref([])
const state = ref('')
const running = ref(false)
const dlg = ref(false)
const cur = ref(null)
const rf = reactive({ reason_code: '', method: 'BIND', ref: '', note: '' })
const postingPeriod = ref('')
const postedPeriod = ref('')
const postingRefreshKey = ref(0)

async function load() {
  periods.value = await api.get('/api/recon/periods')
  diffs.value = await api.get(`/api/recon/diffs?state=${state.value}`)
  sum.value = await api.get('/api/recon/summary')
  postingRefreshKey.value += 1
}
async function onPostingChanged() {
  periods.value = await api.get('/api/recon/periods')
  diffs.value = await api.get(`/api/recon/diffs?state=${state.value}`)
  sum.value = await api.get('/api/recon/summary')
  postingRefreshKey.value += 1
}
function jumpUnposted(period) {
  postingPeriod.value = period
  tab.value = 'unposted'
}
async function run() {
  running.value = true
  try {
    const r = await api.post('/api/recon/run')
    ElMessage.success(`已核对 ${r.checked} 项，新增差异 ${r.opened}`)
    await load()
  } finally { running.value = false }
}
async function claim(row) { await api.post(`/api/recon/diffs/${row.id}/claim`); ElMessage.success('已认领'); load() }
function openResolve(row) { cur.value = row; Object.assign(rf, { reason_code: '', method: 'BIND', ref: '', note: '' }); dlg.value = true }
async function resolve() { await api.post(`/api/recon/diffs/${cur.value.id}/resolve`, rf); ElMessage.success('差异已关闭'); dlg.value = false; load() }
async function close(p) {
  await ElMessageBox.confirm(`确认关闭 ${p}？关账后该月不能再录单、不能改过账状态、不能冲销。`, '月末关账', { type: 'warning' })
  await api.post(`/api/recon/close/${p}`)
  ElMessage.success('已关账')
  load()
}
useRefresh(load)
</script>

<style scoped>
.kpi.clickable { cursor: pointer; transition: border-color .15s, box-shadow .15s; }
.kpi.clickable:hover { border-color: #b5cef2; box-shadow: 0 3px 10px rgba(27, 101, 212, .08); }
.tab-lbl { display: inline-flex; align-items: center; gap: 6px; }
.tab-badge {
  display: inline-flex; align-items: center; justify-content: center;
  min-width: 18px; height: 18px; padding: 0 5px; border-radius: 9px;
  font-size: 11px; font-weight: 700;
}
.tab-badge.bad { background: #fee2e2; color: #c0392b; }
.tab-badge.warn { background: #fef3c7; color: #b46a00; }
.op-row { display: inline-flex; align-items: center; gap: 8px; }
.op-link { font-size: 12px; color: var(--brand); }
</style>
