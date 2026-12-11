<template>
  <div>
    <div class="page-head">
      <div class="head-title">
        <h2>统计报表</h2>
        <span class="sub">按您的可见数据范围统计周报挂账、项目在制、损耗观察、月/季度清单、双轨抽查与一期验收指标</span>
      </div>
      <div class="head-actions">
        <el-button size="small" :loading="loading" @click="load">
          <el-icon v-if="!loading"><Refresh /></el-icon>刷新
        </el-button>
      </div>
    </div>

    <el-tabs v-model="tab" class="page-tabs" @tab-change="load">
      <!-- 1. 周报挂账 -->
      <el-tab-pane label="周报挂账" name="weekly">
        <div v-if="weekly" v-loading="loading">
          <div class="kpis">
            <div
              v-for="(label, k) in W"
              :key="k"
              class="kpi clickable"
              :class="{ active: weeklyKey === k, bad: weekly[k]?.length && ['overdue', 'level3'].includes(k), a: weekly[k]?.length && !['overdue', 'level3'].includes(k) }"
              @click="weeklyKey = k"
            >
              <div class="l">{{ label }}</div>
              <div class="v">{{ weekly[k]?.length ?? 0 }}</div>
              <div class="s">{{ weeklyKey === k ? '当前查看' : '点击切换明细' }}</div>
            </div>
          </div>

          <div class="table-card">
            <div class="pane-head">
              <span class="pane-title">
                {{ W[weeklyKey] }}
                <span class="count-pill" :class="{ danger: weekly[weeklyKey]?.length && ['overdue', 'level3'].includes(weeklyKey) }">
                  {{ weekly[weeklyKey]?.length ?? 0 }}
                </span>
              </span>
            </div>

            <el-table
              v-if="weeklyKey !== 'level3'"
              :data="weekly[weeklyKey] || []"
              size="small"
              style="cursor: pointer"
              empty-text="该项暂无挂账记录"
              @row-click="r => $router.push(`/line/${r.id}`)"
            >
              <el-table-column label="物料码" width="140">
                <template #default="{ row }"><span class="mono">{{ row.code }}</span></template>
              </el-table-column>
              <el-table-column prop="material" label="物料名称" min-width="180" show-overflow-tooltip />
              <el-table-column label="项目" width="130">
                <template #default="{ row }"><span class="mono">{{ row.project }}</span></template>
              </el-table-column>
              <el-table-column prop="holder" label="持有人" width="90" />
              <el-table-column label="当前结存" width="110" align="right">
                <template #default="{ row }"><b class="num">{{ row.balance }}</b> {{ row.unit }}</template>
              </el-table-column>
              <el-table-column v-if="weeklyKey === 'lab_pending'" label="送实验时间" width="160">
                <template #default="{ row }"><span class="muted num">{{ row.sent_at }}</span></template>
              </el-table-column>
              <el-table-column v-else label="预计归还日" width="120">
                <template #default="{ row }"><span class="num">{{ row.due_date }}</span></template>
              </el-table-column>
            </el-table>

            <el-table v-else :data="weekly.level3 || []" size="small" empty-text="当前没有三级挂账事项">
              <el-table-column prop="title" label="挂账事项" min-width="260" />
              <el-table-column prop="owner" label="责任人" width="100" />
              <el-table-column label="产生时间" width="165">
                <template #default="{ row }"><span class="muted num">{{ row.created_at }}</span></template>
              </el-table-column>
            </el-table>
          </div>
        </div>
      </el-tab-pane>

      <!-- 2. 项目视图 -->
      <el-tab-pane label="项目视图" name="projects">
        <div class="table-card" v-loading="loading">
          <el-table :data="projects" empty-text="暂无项目领用汇总">
            <el-table-column label="项目编码" width="145">
              <template #default="{ row }"><span class="mono">{{ row.project }}</span></template>
            </el-table-column>
            <el-table-column prop="name" label="项目名称" min-width="180" show-overflow-tooltip />
            <el-table-column label="状态" width="90" align="center">
              <template #default="{ row }">
                <el-tag :type="row.closed ? 'info' : 'success'" size="small" effect="plain">
                  {{ row.closed ? '已结项' : '进行中' }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column label="领用行数" width="90" align="right">
              <template #default="{ row }"><span class="num">{{ row.lines }}</span></template>
            </el-table-column>
            <el-table-column label="在制行数" width="90" align="right">
              <template #default="{ row }"><b class="num" :style="{ color: row.active ? 'var(--brand)' : '' }">{{ row.active }}</b></template>
            </el-table-column>
            <el-table-column label="领用金额" width="125" align="right">
              <template #default="{ row }"><span class="num">{{ fmtMoney(row.issued_amount) }}</span></template>
            </el-table-column>
            <el-table-column label="耗用金额（含损耗）" width="150" align="right">
              <template #default="{ row }"><span class="num">{{ fmtMoney(row.consumed_amount) }}</span></template>
            </el-table-column>
            <el-table-column label="当前结存金额" width="130" align="right">
              <template #default="{ row }"><b class="num">{{ fmtMoney(row.balance_amount) }}</b></template>
            </el-table-column>
          </el-table>
        </div>
      </el-tab-pane>

      <!-- 3. 损耗观察 -->
      <el-tab-pane label="损耗" name="loss">
        <el-row v-if="loss" :gutter="14" v-loading="loading">
          <el-col v-for="(t, k) in { by_user: '按人员统计', by_material: '按物料统计' }" :key="k" :md="12" :xs="24">
            <div class="table-card">
              <div class="pane-head">
                <span class="pane-title">{{ t }} <span class="count-pill">{{ loss[k]?.length || 0 }}</span></span>
                <span class="muted">只观察，不拦截</span>
              </div>
              <el-table :data="loss[k]" size="small" empty-text="暂无损耗数据">
                <el-table-column prop="name" label="名称" min-width="140" show-overflow-tooltip />
                <el-table-column label="领用总量" width="95" align="right">
                  <template #default="{ row }"><span class="num">{{ row.issued }}</span></template>
                </el-table-column>
                <el-table-column label="损耗总量" width="95" align="right">
                  <template #default="{ row }"><span class="num">{{ row.loss }}</span></template>
                </el-table-column>
                <el-table-column label="损耗率" width="95" align="right">
                  <template #default="{ row }">
                    <b class="num">{{ row.rate ?? '—' }}{{ row.rate != null ? '%' : '' }}</b>
                  </template>
                </el-table-column>
              </el-table>
            </div>
          </el-col>
        </el-row>
      </el-tab-pane>

      <!-- 4. 月度清单 -->
      <el-tab-pane v-if="hasPerm('report:monthly')" label="月度清单" name="monthly">
        <div class="filter-bar">
          <span class="muted">统计月份</span>
          <el-date-picker v-model="period" type="month" value-format="YYYY-MM" size="small" @change="load" />
        </div>
        <div v-if="monthly" v-loading="loading">
          <div class="table-card">
            <div class="pane-head">
              <span class="pane-title">R06「其他」原因申请 <span class="count-pill">{{ monthly.r06.length }}</span></span>
              <span class="muted">月度复盘逐条清理</span>
            </div>
            <el-table :data="monthly.r06" size="small" empty-text="本月无 R06 其他原因申请">
              <el-table-column label="申请号" width="175"><template #default="{ row }"><span class="mono">{{ row.no }}</span></template></el-table-column>
              <el-table-column prop="user" label="使用人" width="95" />
              <el-table-column prop="remark" label="原因说明" min-width="220" show-overflow-tooltip />
              <el-table-column label="提交时间" width="160"><template #default="{ row }"><span class="muted num">{{ row.created_at }}</span></template></el-table-column>
            </el-table>
          </div>
          <div class="table-card">
            <div class="pane-head">
              <span class="pane-title">自领自开抽查 <span class="count-pill">{{ monthly.self_issue.length }}</span></span>
              <span class="muted">月度抽查核验</span>
            </div>
            <el-table :data="monthly.self_issue" size="small" empty-text="本月无自领自开记录">
              <el-table-column label="物料码" width="180"><template #default="{ row }"><span class="mono">{{ row.code }}</span></template></el-table-column>
              <el-table-column prop="user" label="领料专员" width="120" />
              <el-table-column label="开单时间"><template #default="{ row }"><span class="muted num">{{ row.created_at }}</span></template></el-table-column>
            </el-table>
          </div>
        </div>
      </el-tab-pane>

      <!-- 5. 季度清单 -->
      <el-tab-pane label="季度清单" name="quarterly">
        <div v-if="quarterly" v-loading="loading">
          <div class="table-card">
            <div class="pane-head">
              <span class="pane-title">{{ quarterly.quarter }} 盘点抽样 <span class="count-pill">{{ quarterly.stocktake_sample.length }}</span></span>
              <span class="muted">每项目抽 20% 在制行（至少 1 行）；差异不追责但须修正数据并记录原因</span>
            </div>
            <el-table :data="quarterly.stocktake_sample" size="small" empty-text="本季暂无抽样行">
              <el-table-column label="项目" width="150"><template #default="{ row }"><span class="mono">{{ row.project }}</span></template></el-table-column>
              <el-table-column label="物料码" width="170"><template #default="{ row }"><span class="mono">{{ row.code }}</span></template></el-table-column>
              <el-table-column label="系统结存" width="120" align="right"><template #default="{ row }"><b class="num">{{ row.balance }}</b></template></el-table-column>
              <el-table-column label="实盘数量" width="140"><template #default><span class="muted">____________</span></template></el-table-column>
            </el-table>
          </div>
          <div class="table-card">
            <div class="pane-head">
              <span class="pane-title">字典使用复盘 <span class="count-pill">{{ quarterly.dict_review.length }}</span></span>
              <span class="muted">整季零使用或使用率 &lt; 1% 的枚举建议合并或停用</span>
            </div>
            <el-table :data="quarterly.dict_review" size="small">
              <el-table-column label="字典" width="125"><template #default="{ row }">{{ DICT_NAMES[row.dict_type] || row.dict_type }}</template></el-table-column>
              <el-table-column label="编码" width="85"><template #default="{ row }"><span class="mono">{{ row.code }}</span></template></el-table-column>
              <el-table-column prop="name" label="名称" min-width="150" />
              <el-table-column label="本季使用" width="100" align="right"><template #default="{ row }"><span class="num">{{ row.count }}</span></template></el-table-column>
              <el-table-column label="使用率" width="100" align="right"><template #default="{ row }"><span class="num">{{ row.pct ?? '—' }}{{ row.pct != null ? '%' : '' }}</span></template></el-table-column>
              <el-table-column label="复盘建议" width="140"><template #default="{ row }"><el-tag v-if="row.suggest" type="warning" size="small" effect="plain">建议合并 / 停用</el-tag><span v-else class="muted">正常</span></template></el-table-column>
            </el-table>
          </div>
        </div>
      </el-tab-pane>

      <!-- 6. 双轨抽查 -->
      <el-tab-pane v-if="hasPerm('parallel:view')" label="双轨抽查" name="parallel">
        <div v-if="par" v-loading="loading">
          <div class="filter-bar">
            <el-date-picker v-model="weekDate" type="week" size="small" format="YYYY [第] ww [周]" value-format="YYYY-MM-DD" @change="loadPar" />
            <span class="muted">每周从当周签收行抽取 {{ par.summary.sample_size }} 单与旧表比对，连续两周一致率 ≥ {{ par.summary.target }}% 满足退出条件</span>
            <span class="grow" />
            <el-tag :type="par.summary.exit_ok ? 'success' : 'info'" size="small">
              {{ par.summary.exit_ok ? '已满足退出条件' : '未满足退出条件' }}
            </el-tag>
            <el-button v-if="hasPerm('parallel:manage') && !par.rows.length" size="small" type="primary" @click="samplePar">
              抽取 {{ par.week }} 样本
            </el-button>
          </div>

          <div class="table-card">
            <div class="pane-head">
              <span class="pane-title">{{ par.week }} 抽查样本 <span class="count-pill">{{ par.rows.length }}</span></span>
            </div>
            <el-table :data="par.rows" size="small" empty-text="本周尚未抽样">
              <el-table-column label="物料码" width="135">
                <template #default="{ row }"><router-link :to="`/line/${row.line_id}`" class="mono">{{ row.code }}</router-link></template>
              </el-table-column>
              <el-table-column label="物料编码" width="130">
                <template #default="{ row }"><span class="mono">{{ row.material_code }}</span></template>
              </el-table-column>
              <el-table-column prop="material" label="物料名称" min-width="150" show-overflow-tooltip />
              <el-table-column label="数量" width="95" align="right">
                <template #default="{ row }"><span class="num">{{ row.qty }} {{ row.unit }}</span></template>
              </el-table-column>
              <el-table-column label="项目" width="115">
                <template #default="{ row }"><span class="mono">{{ row.project }}</span></template>
              </el-table-column>
              <el-table-column prop="user" label="使用人" width="84" />
              <el-table-column label="差异备注" min-width="140" show-overflow-tooltip>
                <template #default="{ row }"><span class="muted">{{ row.note || '—' }}</span></template>
              </el-table-column>
              <el-table-column label="与旧表比对" width="160" fixed="right" align="center">
                <template #default="{ row }">
                  <el-radio-group v-if="hasPerm('parallel:manage')" v-model="row.result" size="small" @change="v => markPar(row, v)">
                    <el-radio-button value="MATCH">一致</el-radio-button>
                    <el-radio-button value="DIFF">不一致</el-radio-button>
                  </el-radio-group>
                  <el-tag v-else size="small" :type="row.result === 'MATCH' ? 'success' : row.result === 'DIFF' ? 'danger' : 'info'">
                    {{ { MATCH: '一致', DIFF: '不一致' }[row.result] || '未比对' }}
                  </el-tag>
                </template>
              </el-table-column>
            </el-table>
          </div>

          <div class="table-card">
            <div class="pane-head"><span class="pane-title">各周一致率汇总</span></div>
            <el-table :data="par.summary.weeks" size="small">
              <el-table-column prop="week" label="周次" width="115" />
              <el-table-column label="样本数" width="85" align="right"><template #default="{ row }"><span class="num">{{ row.sampled }}</span></template></el-table-column>
              <el-table-column label="已比对" width="85" align="right"><template #default="{ row }"><span class="num">{{ row.checked }}</span></template></el-table-column>
              <el-table-column label="一致数" width="85" align="right"><template #default="{ row }"><span class="num">{{ row.match }}</span></template></el-table-column>
              <el-table-column label="一致率" width="100" align="right">
                <template #default="{ row }">
                  <b class="num" :style="{ color: row.rate == null ? '' : row.pass ? '#1c7f47' : '#c0392b' }">{{ row.rate ?? '—' }}{{ row.rate != null ? '%' : '' }}</b>
                </template>
              </el-table-column>
              <el-table-column label="状态" width="100">
                <template #default="{ row }">
                  <el-tag size="small" :type="!row.done ? 'info' : row.pass ? 'success' : 'danger'" effect="plain">
                    {{ !row.done ? '比对中' : row.pass ? '达标' : '未达标' }}
                  </el-tag>
                </template>
              </el-table-column>
            </el-table>
          </div>
        </div>
      </el-tab-pane>

      <!-- 7. 验收指标 -->
      <el-tab-pane label="验收指标" name="metrics">
        <template v-if="dash">
          <div class="kpis">
            <div class="kpi" :class="dash.gate.passed ? 'ok' : 'bad'">
              <div class="l">一期三项门槛</div>
              <div class="v">{{ dash.gate.passed ? '已达标' : '未达标' }}</div>
              <div class="s">项目关联、码绑定、代录率</div>
            </div>
            <div class="kpi b">
              <div class="l">审核 24 小时完成率</div>
              <div class="v">{{ pct(dash.observe.approve_24h_rate) }}</div>
              <div class="s">观察指标</div>
            </div>
            <div class="kpi a">
              <div class="l">综合损耗率</div>
              <div class="v">{{ pct(dash.observe.loss_rate) }}</div>
              <div class="s">只观察，不拦截</div>
            </div>
          </div>

          <div class="table-card">
            <div class="pane-head">
              <span class="pane-title">一期验收六个核心指标</span>
              <el-tag :type="dash.gate.passed ? 'success' : 'danger'" size="small">
                三项门槛{{ dash.gate.passed ? '已达标' : '未达标' }}
              </el-tag>
            </div>
            <el-table :data="metricRows" size="small">
              <el-table-column prop="name" label="指标名称" width="180" />
              <el-table-column label="类别" width="90" align="center">
                <template #default="{ row }">
                  <el-tag :type="row.gate ? 'danger' : 'info'" size="small" effect="plain">{{ row.gate ? '门槛' : '观察' }}</el-tag>
                </template>
              </el-table-column>
              <el-table-column prop="target" label="验收目标" width="115" />
              <el-table-column label="当前值" width="105" align="right">
                <template #default="{ row }">
                  <b class="num" :style="{ color: row.v == null ? '' : row.ok ? '#1c7f47' : '#c0392b' }">
                    {{ row.v ?? '—' }}{{ row.v != null ? '%' : '' }}
                  </b>
                </template>
              </el-table-column>
              <el-table-column prop="how" label="取数口径说明" min-width="240" />
            </el-table>
          </div>

          <div class="card">
            <h3>领用行状态分布</h3>
            <div class="metric-strip">
              <div v-for="(n, k) in dash.status" :key="k" class="metric-cell">
                <div class="mk">
                  <el-tag :type="STATUS_TYPE[k]" size="small" effect="plain">{{ statusName(k) }}</el-tag>
                </div>
                <div class="mv">{{ n }}</div>
              </div>
            </div>
          </div>
        </template>
      </el-tab-pane>
    </el-tabs>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api } from '../api'
import { hasPerm } from '../store'
import { STATUS_TYPE, dictName, fmtMoney } from '../utils'
import { useRefresh } from '../useRefresh'

const W = {
  overdue: '超期未结案',
  hold_30d: '暂存超 30 天',
  doc_pending: '待单据处置',
  lab_pending: 'D02 结论超 30 天',
  level3: '三级挂账'
}
const route = useRoute()
const TABS = ['weekly', 'projects', 'loss', 'monthly', 'quarterly', 'parallel', 'metrics']
const tab = ref(TABS.includes(route.query.tab) ? route.query.tab : 'weekly')
const weeklyKey = ref('overdue')
const loading = ref(false)

const dash = ref(null)
const statusName = k => k === 'VOID' ? '已作废' : (dictName('LINE_STATUS', k).replace(/^S\d /, '') || k)
const pct = v => v == null ? '—' : `${v}%`
const metricRows = computed(() => {
  const g = dash.value.gate, o = dash.value.observe
  const row = (name, gate, target, v, ok, how) => ({ name, gate, target, v, ok: v == null || ok, how })
  return [
    row('项目关联率', true, '100%', g.project_link_rate, g.project_link_rate === 100, '领用行项目命中 ERP 项目档案的占比'),
    row('码绑定率', true, '≥ 95%', g.code_bind_rate, g.code_bind_rate >= 95, '已绑仓储条码的行 / 已签收行'),
    row('代录率（签收除外）', true, '< 10%', g.proxy_rate, g.proxy_rate < 10, '经手人 ≠ 持有人的事件占比'),
    row('对账差异关闭率', false, '月末 100%', o.recon_close_rate, o.recon_close_rate === 100, '对账差异中已平的占比'),
    row('报废单据覆盖率', false, '≥ 95%', o.scrap_doc_rate, o.scrap_doc_rate >= 95, '已挂 ERP 报废单的整件报废 / 已判废'),
    row('超期挂账清理率', false, '首季 ≥ 80%', o.overdue_clear_rate, o.overdue_clear_rate >= 80, '本季清理行数 / 季初挂账行数')
  ]
})

const weekly = ref(null)
const projects = ref([])
const loss = ref(null)
const monthly = ref(null)
const quarterly = ref(null)
const d = new Date(); d.setMonth(d.getMonth() - 1)
const period = ref(`${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`)
const DICT_NAMES = { DEST: '去向', REASON: '领料原因', LOSS_REASON: '损耗原因', SCRAP_REASON: '报废原因', RECON_REASON: '差异原因码' }
const par = ref(null)
const weekDate = ref(null)

function isoWeek(dateStr) {
  const dt = dateStr ? new Date(dateStr) : new Date()
  const t = new Date(Date.UTC(dt.getFullYear(), dt.getMonth(), dt.getDate()))
  const day = t.getUTCDay() || 7
  t.setUTCDate(t.getUTCDate() + 4 - day)
  const y = t.getUTCFullYear()
  const w = Math.ceil(((t - Date.UTC(y, 0, 1)) / 86400000 + 1) / 7)
  return `${y}-W${String(w).padStart(2, '0')}`
}
async function loadPar() { par.value = await api.get(`/api/parallel?week=${isoWeek(weekDate.value)}`) }
async function samplePar() {
  par.value = await api.post(`/api/parallel/sample?week=${par.value.week}`)
  ElMessage.success(`已抽取 ${par.value.rows.length} 单`)
}
async function markPar(row, v) {
  let note = null
  if (v === 'DIFF') {
    try { note = (await ElMessageBox.prompt('写明与旧表差在哪里（数量、项目、持有人等）', '不一致')).value } catch { row.result = null; return }
  }
  try {
    Object.assign(row, await api.post(`/api/parallel/${row.id}`, { result: v, note }))
  } catch { row.result = null; return }
  par.value.summary = (await api.get(`/api/parallel?week=${par.value.week}`)).summary
}

async function load() {
  loading.value = true
  try {
    if (tab.value === 'weekly') weekly.value = await api.get('/api/reports/weekly')
    if (tab.value === 'projects') projects.value = await api.get('/api/reports/projects')
    if (tab.value === 'loss') loss.value = await api.get('/api/reports/loss')
    if (tab.value === 'monthly') monthly.value = await api.get(`/api/reports/monthly?period=${period.value}`)
    if (tab.value === 'quarterly') quarterly.value = await api.get('/api/reports/quarterly')
    if (tab.value === 'parallel') await loadPar()
    if (tab.value === 'metrics') dash.value = await api.get('/api/reports/dashboard')
  } finally { loading.value = false }
}
useRefresh(load)
</script>

<style scoped>
.kpi.clickable { cursor: pointer; transition: border-color .15s, box-shadow .15s; }
.kpi.clickable:hover { border-color: #b5cef2; }
.kpi.clickable.active { border-color: var(--brand); box-shadow: 0 0 0 2px rgba(27, 101, 212, .12); }
.pane-head {
  display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap;
  padding: 12px 16px; border-bottom: 1px solid var(--line-soft);
}
.pane-title { display: inline-flex; align-items: center; gap: 8px; font-weight: 700; font-size: 14.5px; }
</style>
