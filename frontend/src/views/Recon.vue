<template>
  <div>
    <div class="page-head">
      <h2>对账与关账</h2>
      <span class="sub">锚点 = 单据号 + 行号 + 数量；差额为 0 且当月已审核单据全部确认过账后方可关账（每月 3 日前完成上月关账）</span>
      <span class="grow" />
      <el-button v-if="hasPerm('recon:run')" @click="run"><el-icon><Refresh /></el-icon>立即对账</el-button>
    </div>
    <div v-if="sum" class="kpis">
      <div class="kpi g"><div class="l">已平单据</div><div class="v">{{ sum.balanced }}</div><div class="s">ERP 与明细完全一致（共 {{ sum.docs }} 张已审核单据）</div></div>
      <div class="kpi clickable" :class="{ bad: sum.diff_docs }" @click="tab = 'diffs'"><div class="l">差异单据</div><div class="v">{{ sum.diff_docs }}</div><div class="s">需认领处理{{ sum.no_doc_diffs ? ` · 另有 ${sum.no_doc_diffs} 条无单差异` : '' }}</div></div>
      <div class="kpi clickable" :class="sum.unposted_docs ? 'bad' : 'ok'" @click="tab = 'unposted'"><div class="l">待过账单据</div><div class="v">{{ sum.unposted_docs ?? 0 }}</div><div class="s">已过账 {{ sum.posted_docs ?? 0 }} 张 · 关账前须全部确认</div></div>
      <div class="kpi" :class="sum.diff_rate == null ? '' : sum.diff_rate < sum.target ? 'ok' : 'bad'"><div class="l">差异率</div><div class="v">{{ sum.diff_rate ?? '—' }}{{ sum.diff_rate != null ? '%' : '' }}</div><div class="s">目标 &lt; {{ sum.target }}%</div></div>
    </div>
    <!-- 按月末处理先后排列：差异 → 冲销 → 待过账单据 → 已过账单据 → 月末关账 -->
    <el-tabs v-model="tab" class="page-tabs">
      <el-tab-pane label="对账差异" name="diffs">
        <div class="card">
          <h3>差异清单
            <el-radio-group v-model="state" size="small" style="margin-left: 10px" @change="load">
              <el-radio-button value="">全部</el-radio-button><el-radio-button value="OPEN">待认领</el-radio-button>
              <el-radio-button value="CLAIMED">处理中</el-radio-button><el-radio-button value="RESOLVED">已平</el-radio-button>
            </el-radio-group>
          </h3>
          <el-table :data="diffs" size="small">
            <el-table-column prop="period" label="月份" width="80" />
            <el-table-column prop="kind_name" label="类型" width="150" />
            <el-table-column label="单据 / 行" width="190"><template #default="{ row }">
              {{ row.erp_doc_no || '—' }}<span v-if="row.erp_line_no"> 第 {{ row.erp_line_no }} 行</span>
              <router-link v-if="row.line_id" :to="`/line/${row.line_id}`" style="margin-left: 4px">明细</router-link>
            </template></el-table-column>
            <el-table-column prop="material" label="物料" />
            <el-table-column label="ERP / 明细 / 差额" width="160"><template #default="{ row }">{{ row.erp_qty }} / {{ row.detail_qty }} / <b :style="{ color: +row.diff ? '#c0392b' : '#1c7f47' }">{{ row.diff }}</b></template></el-table-column>
            <el-table-column prop="owner" label="认领人" width="80" />
            <el-table-column label="原因 / 消差" width="190"><template #default="{ row }">
              <span v-if="row.reason_code">{{ dictName('RECON_REASON', row.reason_code) }} · {{ METHODS[row.method] }} {{ row.method_ref || '' }}</span>
              <span v-else class="muted">{{ row.note || '' }}</span>
            </template></el-table-column>
            <el-table-column label="操作" width="150"><template #default="{ row }">
              <template v-if="row.state !== 'RESOLVED'">
                <el-button v-if="!row.claimed_at && hasPerm('recon:claim')" size="small" @click="claim(row)">认领</el-button>
                <el-button v-if="row.claimed_at && hasPerm('recon:resolve') && (row.owner_id !== store.user?.id || adminBypassesSod())" size="small" type="primary" @click="openResolve(row)">关闭差异</el-button>
                <span v-else-if="row.claimed_at" class="muted">待关账复核员 / IT 关闭</span>
                <span v-else-if="!hasPerm('recon:claim')" class="muted">待对账专员认领</span>
              </template>
              <el-tag v-else type="success" size="small">已平</el-tag>
            </template></el-table-column>
          </el-table>
        </div>
      </el-tab-pane>
      <el-tab-pane v-if="hasPerm('reversal:view')" label="冲销" name="reversals">
        <Reversals embedded />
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
        <div class="card">
          <h3>月份 <span class="muted">关账前须当月及之前差异全平、无待复核冲销、且已审核单据全部确认过账；关账后该月单据与过账状态硬锁</span></h3>
          <el-table :data="periods" size="small">
            <el-table-column prop="period" label="月份" width="100" />
            <el-table-column label="差额不为 0 的差异" width="150"><template #default="{ row }"><b :style="{ color: row.open_diffs ? '#c0392b' : '#1c7f47' }">{{ row.open_diffs }}</b></template></el-table-column>
            <el-table-column label="待过账单据" width="140">
              <template #default="{ row }">
                <el-button
                  v-if="row.unposted_docs"
                  size="small"
                  link
                  type="danger"
                  @click="jumpUnposted(row.period)"
                ><b>{{ row.unposted_docs }}</b> 张（去确认）</el-button>
                <b v-else style="color: #1c7f47">0</b>
              </template>
            </el-table-column>
            <el-table-column label="已过账单据" width="110">
              <template #default="{ row }"><span class="muted">{{ row.posted_docs ?? 0 }}</span></template>
            </el-table-column>
            <el-table-column label="状态"><template #default="{ row }">
              <el-tag v-if="row.closed" type="success" size="small">已关账 {{ row.closed_at }}</el-tag>
              <el-button v-else-if="hasPerm('recon:close')" size="small" type="primary" @click="close(row.period)">关账</el-button>
              <span v-else class="muted">未关账</span>
            </template></el-table-column>
          </el-table>
        </div>
      </el-tab-pane>
    </el-tabs>
    <el-dialog v-model="dlg" title="关闭差异" width="520px">
      <el-alert type="info" :closable="false" style="margin-bottom: 10px"
        title="由关账复核员 / 系统管理员关闭对账专员已认领的差异（认领人不能关闭自己认领的）。中台侧差错：对账专员先在明细上发起冲销（系统管理员复核生效），填冲销事件号；ERP 侧差错：开金蝶调整单并经关账复核员复核，填调整单号；漏登用补登，分摊不平用重新分摊。提交后系统重算，差额为 0 才能关闭。" />
      <el-form label-width="90px">
        <el-form-item label="原因码" required>
          <el-select v-model="rf.reason_code" style="width: 100%"><el-option v-for="d in dictOptions('RECON_REASON')" :key="d.code" :value="d.code" :label="`${d.code} ${d.name}`" /></el-select>
        </el-form-item>
        <el-form-item label="消差方式" required>
          <el-radio-group v-model="rf.method"><el-radio-button v-for="(n, k) in METHODS" :key="k" :value="k">{{ n }}</el-radio-button></el-radio-group>
        </el-form-item>
        <el-form-item v-if="rf.method === 'ADJUST' || rf.method === 'REVERSAL'" :label="rf.method === 'ADJUST' ? '调整单号' : '冲销事件号'" required>
          <el-input v-model="rf.ref" />
        </el-form-item>
        <el-form-item label="说明"><el-input v-model="rf.note" /></el-form-item>
      </el-form>
      <template #footer><el-button type="primary" @click="resolve">提交</el-button></template>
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
import ReconPostingPane from '../components/recon/ReconPostingPane.vue'
import Reversals from './Reversals.vue'

const route = useRoute()
const TABS = ['diffs', 'reversals', 'unposted', 'posted', 'close']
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
  sum.value = await api.get('/api/recon/summary')
  postingRefreshKey.value += 1
}
function jumpUnposted(period) {
  postingPeriod.value = period
  tab.value = 'unposted'
}
async function run() { const r = await api.post('/api/recon/run'); ElMessage.success(`已核对 ${r.checked} 项，新增差异 ${r.opened}`); load() }
async function claim(row) { await api.post(`/api/recon/diffs/${row.id}/claim`); load() }
function openResolve(row) { cur.value = row; Object.assign(rf, { reason_code: '', method: 'BIND', ref: '', note: '' }); dlg.value = true }
async function resolve() { await api.post(`/api/recon/diffs/${cur.value.id}/resolve`, rf); ElMessage.success('已平'); dlg.value = false; load() }
async function close(p) { await ElMessageBox.confirm(`确认关闭 ${p}？关账后该月不能再录单、不能改过账状态、不能冲销。`); await api.post(`/api/recon/close/${p}`); ElMessage.success('已关账'); load() }
useRefresh(load)
</script>

<style scoped>
.kpi.clickable { cursor: pointer; }
</style>
