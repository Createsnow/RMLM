<template>
  <div>
    <div class="page-head">
      <div class="head-title">
        <h2>历史台账</h2>
        <span class="sub">旧台账有效明细一次导入、只读留存，仅用于查询与总量核对；不生成领用行、不进对账差异、不计入验收指标</span>
      </div>
      <div class="head-actions">
        <el-upload v-if="hasPerm('history:import')" :show-file-list="false" accept=".xlsx" :http-request="upload">
          <el-button type="primary"><el-icon><Upload /></el-icon>导入旧台账 Excel</el-button>
        </el-upload>
      </div>
    </div>

    <el-alert
      v-if="last"
      type="success"
      :closable="false"
      style="margin-bottom: 12px"
      :title="`批次 ${last.batch}：导入 ${last.count} 行（跳过无效 ${last.skipped} 行）；去向命中规则 ${last.mapped} 行、未命中 ${last.unmapped} 行；项目号按出库单回填 ${last.backfilled} 行、挂「${virtualProject}」${last.virtual} 行`"
    />

    <el-tabs v-model="tab" class="page-tabs" @tab-change="load">
      <el-tab-pane label="历史明细" name="rows">
        <div class="filter-bar">
          <el-input v-model="q" size="small" placeholder="单号 / 物料 / 领用人" clearable style="width: 210px" @change="load" @clear="load">
            <template #prefix><el-icon><Search /></el-icon></template>
          </el-input>
          <el-select v-model="dest" size="small" clearable placeholder="去向筛选" style="width: 155px" @change="load">
            <el-option value="NONE" label="未命中规则" />
            <el-option v-for="d in dictOptions('DEST')" :key="d.code" :value="d.code" :label="`${d.code} ${d.name}`" />
          </el-select>
          <el-select v-model="batch" size="small" clearable placeholder="导入批次" style="width: 220px" @change="load">
            <el-option v-for="b in batches" :key="b.batch" :value="b.batch" :label="`${b.batch}（${b.count} 行）`" />
          </el-select>
          <span class="grow" />
          <span class="count-hint">共 <b>{{ total }}</b> 行{{ total > rows.length ? `（显示最近 ${rows.length} 行）` : '' }}</span>
        </div>

        <div class="table-card" v-loading="loading">
          <el-table :data="rows" size="small" empty-text="暂无历史台账明细">
            <el-table-column label="领料单号" width="160">
              <template #default="{ row }">
                <el-button
                  v-if="row.doc_no && hasPerm('erp:view')"
                  size="small"
                  link
                  type="primary"
                  class="mono"
                  @click="router.push({ path: '/erp', query: { q: row.doc_no } })"
                >{{ row.doc_no }}</el-button>
                <span v-else class="mono">{{ row.doc_no || '—' }}</span>
              </template>
            </el-table-column>
            <el-table-column label="单据日期" width="102">
              <template #default="{ row }"><span class="num muted">{{ row.doc_date || '—' }}</span></template>
            </el-table-column>
            <el-table-column label="项目" width="130" show-overflow-tooltip>
              <template #default="{ row }">
                <div class="cell-stack">
                  <span class="mono cell-main">{{ row.project_code }}</span>
                  <span class="cell-sub">{{ SRC[row.project_source] || row.project_source }}</span>
                </div>
              </template>
            </el-table-column>
            <el-table-column label="物料编码" width="130">
              <template #default="{ row }"><span class="mono">{{ row.material_code || '—' }}</span></template>
            </el-table-column>
            <el-table-column label="物料名称 / 规格" min-width="165" show-overflow-tooltip>
              <template #default="{ row }">
                <div class="cell-stack">
                  <span class="cell-main">{{ row.material_name || '—' }}</span>
                  <span class="cell-sub">{{ row.spec || '—' }}</span>
                </div>
              </template>
            </el-table-column>
            <el-table-column label="数量" width="90" align="right">
              <template #default="{ row }"><b class="num">{{ row.qty }}</b> {{ row.unit }}</template>
            </el-table-column>
            <el-table-column prop="user_name" label="领用人" width="84" />
            <el-table-column label="原表去向" min-width="120" show-overflow-tooltip>
              <template #default="{ row }"><span class="muted">{{ row.dest_raw || '—' }}</span></template>
            </el-table-column>
            <el-table-column label="归一去向" width="130">
              <template #default="{ row }">
                <el-tag v-if="row.dest_code" size="small" effect="plain">{{ dictName('DEST', row.dest_code) }}</el-tag>
                <el-tag v-else size="small" type="warning" effect="plain">未命中</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="位置 / 持有人" min-width="135" show-overflow-tooltip>
              <template #default="{ row }">
                <div v-if="row.location_text || row.holder_name" class="cell-stack">
                  <span>{{ row.location_text || '未编码位置' }}</span>
                  <span class="cell-sub">{{ row.holder_name || '—' }}</span>
                </div>
                <span v-else class="muted">—</span>
              </template>
            </el-table-column>
            <el-table-column label="关联退废单" min-width="175" show-overflow-tooltip>
              <template #default="{ row }">
                <div v-if="row.linked_dispose_docs?.length" class="tag-group">
                  <el-tag
                    v-for="d in row.linked_dispose_docs"
                    :key="`${d.doc_id}-${d.line_no}`"
                    size="small"
                    effect="plain"
                    :type="d.doc_type === 'BF' ? 'danger' : 'success'"
                    :style="hasPerm('erp:view') ? 'cursor: pointer' : ''"
                    @click="hasPerm('erp:view') && router.push({ path: '/erp', query: { q: d.doc_no } })"
                  >{{ d.doc_no }} ({{ d.qty }})</el-tag>
                </div>
                <span v-else class="muted">—</span>
              </template>
            </el-table-column>
          </el-table>
        </div>
      </el-tab-pane>

      <el-tab-pane label="总量核对" name="check">
        <div v-if="chk" class="kpis" style="grid-template-columns: repeat(3, minmax(0, 1fr))">
          <div class="kpi g"><div class="l">与 ERP 一致</div><div class="v">{{ chk.summary.OK }}</div><div class="s">单号 + 物料汇总数量相等</div></div>
          <div class="kpi" :class="{ bad: chk.summary.DIFF }"><div class="l">数量不一致</div><div class="v">{{ chk.summary.DIFF }}</div><div class="s">旧表与 ERP 单据数量有出入</div></div>
          <div class="kpi"><div class="l">ERP 镜像无此单</div><div class="v">{{ chk.summary.NO_DOC }}</div><div class="s">金蝶单据拉取后再核对</div></div>
        </div>
        <div class="table-card" v-loading="loading">
          <el-table :data="chk?.rows || []" size="small" empty-text="暂无总量核对数据">
            <el-table-column label="单号" width="190">
              <template #default="{ row }">
                <el-button
                  v-if="row.doc_no && hasPerm('erp:view') && row.state !== 'NO_DOC'"
                  size="small"
                  link
                  type="primary"
                  class="mono"
                  @click="router.push({ path: '/erp', query: { q: row.doc_no } })"
                >{{ row.doc_no }}</el-button>
                <span v-else class="mono">{{ row.doc_no }}</span>
              </template>
            </el-table-column>
            <el-table-column label="物料编码"><template #default="{ row }"><span class="mono">{{ row.material_code }}</span></template></el-table-column>
            <el-table-column label="旧表合计" width="110" align="right"><template #default="{ row }"><span class="num">{{ row.history_qty }}</span></template></el-table-column>
            <el-table-column label="ERP 数量" width="110" align="right"><template #default="{ row }"><span class="num">{{ row.erp_qty ?? '—' }}</span></template></el-table-column>
            <el-table-column label="差额" width="100" align="right"><template #default="{ row }"><b class="num" :style="{ color: row.state === 'DIFF' ? '#c0392b' : '' }">{{ row.diff ?? '—' }}</b></template></el-table-column>
            <el-table-column label="结果" width="110" align="center">
              <template #default="{ row }">
                <el-tag size="small" :type="{ OK: 'success', DIFF: 'danger', NO_DOC: 'info' }[row.state]">
                  {{ { OK: '一致', DIFF: '不一致', NO_DOC: '无此单' }[row.state] }}
                </el-tag>
              </template>
            </el-table-column>
          </el-table>
        </div>
      </el-tab-pane>

      <el-tab-pane label="导入格式与转换规则" name="rules">
        <div class="card">
          <h3>Excel 导入表头规范</h3>
          <div class="muted" style="line-height: 1.7">
            第一行为表头，列顺序：<b>{{ columns.join(' | ') }}</b>。每行至少须包含领料单号或物料编码以及领用数量。
          </div>
        </div>
        <div class="table-card">
          <el-table :data="rules" size="small">
            <el-table-column prop="name" label="规则名称" width="160" />
            <el-table-column label="匹配关键词" min-width="220">
              <template #default="{ row }">
                <div v-if="row.keywords?.length" class="tag-group">
                  <el-tag v-for="kw in row.keywords" :key="kw" size="small" type="info" effect="plain">{{ kw }}</el-tag>
                </div>
                <span v-else class="muted">—</span>
              </template>
            </el-table-column>
            <el-table-column label="归一去向" width="140">
              <template #default="{ row }">
                <el-tag v-if="row.dest" size="small" effect="plain">{{ dictName('DEST', row.dest) }}</el-tag>
                <span v-else class="muted">—</span>
              </template>
            </el-table-column>
            <el-table-column prop="handling" label="处理方式" min-width="200" />
          </el-table>
        </div>
      </el-tab-pane>
    </el-tabs>
  </div>
</template>

<script setup>
import { ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { api } from '../api'
import { hasPerm } from '../store'
import { dictName, dictOptions } from '../utils'
import { useRefresh } from '../useRefresh'

const router = useRouter()

const SRC = { SHEET: '原表', ERP: '按出库单回填', VIRTUAL: '未立项' }
const tab = ref('rows')
const loading = ref(false)
const rules = ref([])
const columns = ref([])
const virtualProject = ref('试制-未立项')
const rows = ref([])
const total = ref(0)
const batches = ref([])
const q = ref('')
const dest = ref('')
const batch = ref('')
const chk = ref(null)
const last = ref(null)

async function load() {
  if (tab.value === 'rules') return
  loading.value = true
  try {
    if (tab.value === 'check') {
      chk.value = await api.get(`/api/history/check?batch=${batch.value || ''}`)
      return
    }
    const r = await api.get(`/api/history?q=${encodeURIComponent(q.value)}&dest=${dest.value || ''}&batch=${batch.value || ''}`)
    rows.value = r.rows
    total.value = r.total
    batches.value = r.batches
  } finally { loading.value = false }
}
async function upload({ file }) {
  last.value = await api.upload('/api/history/import', file)
  ElMessage.success(`已导入 ${last.value.count} 行`)
  batch.value = last.value.batch
  tab.value = 'rows'
  load()
}
useRefresh(load, async () => {
  const r = await api.get('/api/history/rules')
  rules.value = r.rules
  columns.value = r.columns
  virtualProject.value = r.virtual_project
  load()
})
</script>
