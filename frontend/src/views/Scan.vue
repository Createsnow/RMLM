<template>
  <div>
    <div class="page-head" :class="{ 'mobile-guide': mobile }">
      <div class="head-title">
        <div class="head-row">
          <h2 v-if="!mobile">{{ t('menu.scan.name') }}</h2>
          <el-popover placement="bottom-start" :width="mobile ? '90vw' : '480px'" trigger="click">
            <template #reference>
              <button type="button" class="guide-trigger">
                <el-icon :size="14"><QuestionFilled /></el-icon>
                <span>支持扫哪些码？</span>
              </button>
            </template>
            <div style="font-size: 12.5px; line-height: 1.65; color: var(--ink2)">
              <div><b style="color: var(--ink)">① 物料码 / 仓储条码</b>：签收时扫实物条码自动绑定「单、行、物」；已签收物料扫码直达详情登记流向。</div>
              <div><b style="color: var(--ink)">② 金蝶 ERP 单据号</b>：{{ t('scan.guide') }}</div>
              <div><b style="color: var(--ink)">③ 申请号 / 库位码</b>：申请号直达申请详情；库位码列出该库位全部在制物料。</div>
            </div>
          </el-popover>
        </div>
        <span v-if="!mobile" class="sub">扫物料码 / ERP 单据号 / 库位码 / 仓储条码，或从下方直接点选待签收领料单</span>
      </div>
    </div>
    <div class="card">
      <ScanInput :placeholder="mobile ? t('scan.shortInput') : '扫描或输入仓储码 / ERP 单据号 / 库位码 / 申请号'" @scan="onScan" />
    </div>

    <div v-if="!res" v-loading="pendingLoading || scanning" class="card">
      <div class="section-head">
        <h3>我当前待签收的领料单 <span class="count-pill warn">{{ pendingSignDocs.length }}</span></h3>
        <span class="muted">{{ t('scan.pendingHint') }}</span>
      </div>
      <div v-if="pendingFailed" class="muted">
        {{ t('scan.refreshFailed') }}
        <el-button link type="primary" @click="loadPendingSign">{{ t('scan.retry') }}</el-button>
      </div>
      <div v-else-if="!pendingSignDocs.length && !pendingLoading" class="muted">{{ t('scan.empty') }}</div>
      <div v-else class="sign-doc-list">
        <div v-for="d in pendingSignDocs" :key="d.docNo" class="item" @click="onScan(d.docNo)">
          <div class="grow-min">
            <div style="display: flex; align-items: center; gap: 8px; flex-wrap: wrap">
              <span class="mono" style="font-weight: 700; color: var(--ink)">{{ d.docNo }}</span>
              <el-tag v-if="d.lines.length > d.mismatches" size="small" type="warning" effect="plain">待签 {{ d.lines.length - d.mismatches }} 行</el-tag>
              <el-tag v-if="d.mismatches" size="small" type="danger" effect="plain">待核对 {{ d.mismatches }} 行</el-tag>
              <el-tag v-if="!d.approved" size="small" type="info" effect="plain">金蝶未审</el-tag>
            </div>
            <div class="muted" style="margin-top: 3px">
              {{ d.lines[0].material }} × {{ d.lines[0].qty }} {{ d.lines[0].unit }}<template v-if="d.lines.length > 1"> 等 {{ d.lines.length }} 项</template>
            </div>
          </div>
          <el-button size="small" type="primary" plain @click.stop="onScan(d.docNo)">{{ t(d.approved && d.lines.length > d.mismatches ? 'scan.open' : 'scan.view') }} ›</el-button>
        </div>
      </div>
    </div>

    <div v-if="res?.kind === 'doc'" v-loading="scanning" class="card sign-doc">
      <div class="section-head">
        <h3>{{ DOC_TYPES[res.doc.doc_type] || res.doc.doc_type }} <span class="mono">{{ res.doc.no }}</span></h3>
        <el-tag :type="res.doc.erp_approved ? 'success' : 'warning'" size="small">{{ res.doc.erp_approved ? '金蝶已审核' : '金蝶未审核/已作废，不能签收' }}</el-tag>
        <el-tag v-if="signable.length" type="primary" size="small">{{ t('scan.pending', { count: signable.length }) }}</el-tag>
        <el-button class="to-list" link type="primary" @click="backToList">
          <el-icon><ArrowLeft /></el-icon>{{ t('scan.pendingList') }}
        </el-button>
      </div>
      <div v-if="receiptCount" class="receipt" role="status">
        <el-icon><CircleCheck /></el-icon>
        {{ t('scan.success', { count: receiptCount }) }} ·
        {{ signable.length ? t('scan.remaining', { count: signable.length }) : t('scan.complete') }}
      </div>
      <div v-if="multi" class="batch-bar">
        <el-checkbox :model-value="selected.length === signable.length" :indeterminate="selected.length > 0 && selected.length < signable.length"
          :disabled="scanning" @change="selectAll">{{ t('scan.all') }}</el-checkbox>
        <span aria-live="polite">{{ t('scan.selected', { count: selected.length, total: signable.length }) }}</span>
        <el-button type="primary" :disabled="!selected.length || scanning" @click="openBatch">{{ t('scan.batch') }}</el-button>
      </div>
      <div v-for="r in res.rows" :key="r.line_no" class="doc-row">
        <!-- 一张出库明细可能对应多条领用行，合计与实际勾选数量分别展示。 -->
        <div v-if="r.lines.length !== 1 || +r.qty !== +r.lines[0].qty || r.lines[0].sign_mismatch" class="rh">
          <b><template v-if="r.lines[0]?.sign_mismatch">金蝶 </template>{{ t('scan.line', { number: r.line_no }) }}</b> {{ r.material_code }} {{ r.material }} · {{ r.qty }} {{ r.unit }}
        </div>
        <div v-if="!r.lines.length" class="muted">没有可见的领用行</div>
        <div v-for="l in r.lines" :key="l.id" class="sign-line" :class="{ picked: selectedIds.includes(l.id) }">
          <div class="line-body" :class="{ selectable: multi && l.can_sign }" @click="toggleLine(l)">
            <input v-if="multi" v-model="selectedIds" type="checkbox" :value="l.id" :disabled="!l.can_sign || scanning"
              :aria-label="`${t('scan.line', { number: r.line_no })} ${r.material} ${l.code}`" @click.stop />
            <div class="grow-min">
              <div class="line-title">
                <span class="muted">{{ t('scan.line', { number: r.line_no }) }}</span>
                <b>{{ l.sign_mismatch ? l.material : r.material }}</b><b>{{ l.qty }} {{ l.unit }}</b>
              </div>
              <div class="line-meta muted">
                <span class="mono">{{ l.sign_mismatch ? l.material_code : r.material_code }}</span>
                <router-link :to="`${p}/line/${l.id}`" class="mono" @click.stop>{{ l.code }}</router-link>
                <span>{{ l.holder }}</span>
                <span v-if="!mobile || l.signed">{{ t('scan.balance', { qty: l.balance, unit: l.unit }) }}</span>
                <span v-if="l.signed && l.status === 'S1'">{{ l.status_name }}</span>
              </div>
              <div v-if="l.sign_mismatch" class="line-meta sign-warning">{{ l.sign_mismatch }}</div>
            </div>
          </div>
          <div class="line-actions">
            <el-tag v-if="l.locked" type="danger" size="small">{{ t('scan.locked') }}</el-tag>
            <el-tag v-else-if="l.sign_mismatch" type="danger" size="small">待核对</el-tag>
            <el-tag v-else-if="l.signed && l.status === 'S1'" type="success" size="small">{{ t('scan.signed') }}</el-tag>
            <el-tag v-else :type="STATUS_TYPE[l.status]" size="small">{{ l.status_name }}</el-tag>
            <el-button v-if="l.can_sign" size="small" type="primary" plain :disabled="!res.doc.erp_approved || scanning" @click="openSign(l)">{{ t('scan.single') }}</el-button>
            <el-button v-else size="small" @click="$router.push(`${p}/line/${l.id}`)">{{ t('scan.view') }}</el-button>
          </div>
        </div>
      </div>
      <div v-if="res.hidden" class="muted">另有 {{ res.hidden }} 行不在您的查看范围内。</div>
    </div>

    <div v-if="res && res.kind === 'wms'" class="card">
      <h3>仓储条码 <span class="mono">{{ res.code }}</span> <el-tag size="small" :type="res.wms.status === 'OUTBOUND' ? 'success' : 'warning'">{{ res.wms.status_name }}</el-tag></h3>
      <div class="muted" style="margin-bottom: 10px">
        {{ res.wms.material_code }} {{ res.wms.material || '' }} · {{ res.wms.qty }} {{ res.wms.unit || '' }}{{ res.wms.out_doc_no ? ` · 出库单 ${res.wms.out_doc_no}` : '' }}
      </div>
      <div v-for="l in res.candidates" :key="l.id" class="item">
        <div class="grow-min">
          <router-link :to="`${p}/line/${l.id}`" class="mono">{{ l.code }}</router-link>
          <span class="muted"> · {{ l.project }} · 本行 {{ l.qty }} {{ l.unit }}</span>
          <el-tag v-if="!l.qty_match" type="info" size="small" style="margin-left: 6px">本行还需扫其他码</el-tag>
        </div>
        <el-button size="small" type="primary" @click="openSign(l, res.code)">用此码签收</el-button>
      </div>
      <el-empty v-if="!res.candidates.length" :description="res.wms.status === 'OUTBOUND' ? '您名下没有待签收的同物料行' : '该码在仓储系统中不是已出库状态，不能签收'" :image-size="50" />
    </div>

    <div v-if="res && res.kind === 'location'" class="card">
      <h3>{{ res.location.name }} <span class="mono muted">{{ res.location.code }}</span>（在制 {{ res.lines.length }} 行）</h3>
      <div v-for="l in res.lines" :key="l.id" class="item" @click="$router.push(`${p}/line/${l.id}`)">
        <div class="grow-min"><b>{{ l.material }}</b> <span class="mono muted">{{ l.code }}</span><div class="muted">{{ l.project }} · {{ l.holder }}</div></div>
        <span class="num">{{ l.balance }} {{ l.unit }}</span>
      </div>
      <el-empty v-if="!res.lines.length" description="该位置没有在制物料" :image-size="50" />
    </div>

    <ScanBatchDialog v-if="batch" :lines="batch.lines" :doc-no="batch.docNo" :needs-codes="batch.needsCodes"
      :mobile="mobile" @close="batch = null" @signed="onSigned" />

    <div v-if="history.length" class="card">
      <div class="muted">最近扫描：<span v-for="h in history" :key="h" class="mono hist" @click="onScan(h)">{{ h }}</span></div>
    </div>

  </div>
</template>

<script setup>
import { computed, inject, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { api } from '../api'
import { t } from '../i18n'
import { store } from '../store'
import { useRefresh } from '../useRefresh'
import { DOC_TYPES, STATUS_TYPE } from '../utils'
import { selectedLines, signableLines } from '../scanBatch'
import ScanBatchDialog from '../components/ScanBatchDialog.vue'
import ScanInput from '../components/ScanInput.vue'

const route = useRoute()
const router = useRouter()
const mobile = computed(() => route.path.startsWith('/m'))
const p = computed(() => mobile.value ? '/m' : '')
const res = ref(null)
const history = ref([])
const mineLines = ref([])

const pendingSignDocs = computed(() => {
  const byDoc = new Map()
  for (const l of mineLines.value) {
    if (l.signed || l.voided || !l.erp_doc_no) continue
    if (!byDoc.has(l.erp_doc_no)) {
      byDoc.set(l.erp_doc_no, { docNo: l.erp_doc_no, approved: l.erp_approved !== false, lines: [], mismatches: 0 })
    }
    const g = byDoc.get(l.erp_doc_no)
    g.lines.push(l)
    if (l.sign_mismatch) g.mismatches++
    if (l.erp_approved === false) g.approved = false
  }
  return [...byDoc.values()]
})

const pendingLoading = ref(false)
const pendingFailed = ref(false)
const scanning = ref(false)
const receiptCount = ref(0)
const selectedIds = ref([])
const signable = computed(() => signableLines(res.value))
const multi = computed(() => signable.value.length > 1)
const selected = computed(() => selectedLines(signable.value, selectedIds.value))
const batch = ref(null)
const refreshCounts = inject('refreshTodoCounts', async () => {
  // 手机端的底栏直接读取 store，没有电脑端的定时刷新。
  try { store.counts = await api.get('/api/todos/count', { silent: true }) } catch { /* 下次加载时再刷新 */ }
})

let pendingRequest = 0
async function loadPendingSign() {
  const id = ++pendingRequest
  pendingLoading.value = true
  pendingFailed.value = false
  try {
    const lines = await api.get('/api/lines?scope=mine', { silent: true })
    if (id === pendingRequest) mineLines.value = lines
  } catch {
    if (id === pendingRequest) pendingFailed.value = true
  } finally {
    if (id === pendingRequest) pendingLoading.value = false
  }
}

let scanRequest = 0
function backToList() {
  ++scanRequest
  scanning.value = false
  selectedIds.value = []
  receiptCount.value = 0
  res.value = null
  loadPendingSign()
}

// 连续扫单时只采纳最后一次结果。切换单据或签收后，不沿用之前勾选的行。
async function onScan(code, signed = 0) {
  if (batch.value) return
  const id = ++scanRequest
  scanning.value = true
  selectedIds.value = []
  receiptCount.value = 0
  history.value = [code, ...history.value.filter(h => h !== code)].slice(0, 5)
  try {
    const r = await api.get(`/api/scan/${encodeURIComponent(code)}`)
    if (id !== scanRequest) return
    if (r.kind === 'line') return router.push(`${p.value}/line/${r.line_id}`)
    if (r.kind === 'req') return router.push(`${p.value}/req/${r.req_id}`)
    res.value = r
    receiptCount.value = signed
  } catch (err) {
    if (id !== scanRequest) return
    if (!err.status) ElMessage.error(t('scan.refreshFailed'))
    // 签收已成功但明细刷新失败时，不能继续操作过期的待签行。
    if (signed) backToList()
  } finally {
    if (id === scanRequest) scanning.value = false
  }
}

useRefresh(() => {
  if (res.value?.kind === 'doc') onScan(res.value.doc.no)
  else if (!res.value) loadPendingSign()
}, () => {
  if (route.query.code) onScan(String(route.query.code))
  else loadPendingSign()
})

function selectAll(checked) {
  selectedIds.value = checked ? signable.value.map(l => l.id) : []
}
function toggleLine(line) {
  if (!multi.value || !line.can_sign || scanning.value) return
  const ids = selectedIds.value
  selectedIds.value = ids.includes(line.id) ? ids.filter(id => id !== line.id) : [...ids, line.id]
}
function openBatch() {
  if (scanning.value || !multi.value || !selected.value.length || batch.value) return
  batch.value = { lines: selected.value, docNo: res.value.doc.no, needsCodes: res.value.sign_needs_codes }
}
function onSigned(count) {
  const { docNo } = batch.value
  batch.value = null
  ElMessage.success(t('scan.success', { count }))
  refreshCounts()
  onScan(docNo, count)
}

function openSign(l, code = '') {
  // 签收统一在物料详情里做：可连续扫多个仓储条码（一码一行）
  router.push(`${p.value}/line/${l.id}?` + (code ? `sign_code=${encodeURIComponent(code)}` : 'sign=1'))
}
</script>

<style scoped>
.mobile-guide { justify-content: flex-end; margin-bottom: 8px; }
.sign-doc .section-head { justify-content: flex-start; gap: 6px 8px; }
.sign-doc .section-head h3 { flex-wrap: wrap; overflow-wrap: anywhere; }
.to-list, .batch-bar .el-button { margin-left: auto; }
.batch-bar { padding: 8px 12px; gap: 12px; }
.batch-bar .el-checkbox { margin: 0; }
.receipt { display: flex; align-items: center; gap: 6px; margin-bottom: 12px; padding: 9px 11px;
  font-size: 13px; color: var(--ok); background: #eef8f1; border-radius: 6px; }
.doc-row + .doc-row, .sign-line + .sign-line { margin-top: 8px; }
.sign-line, .line-body, .line-actions, .line-title, .line-meta { display: flex; align-items: center; gap: 12px; }
.sign-line { min-height: 68px; padding: 0 12px; border: 1px solid var(--line); border-radius: 8px; }
.sign-line.picked { background: #f5f9ff; border-color: #8bbafa; }
.line-body { flex: 1; min-width: 0; padding: 11px 0; overflow-wrap: anywhere; }
.line-body.selectable, .line-body input:enabled { cursor: pointer; }
.line-body input { width: 16px; height: 16px; margin: 0; flex: none; accent-color: var(--brand); }
.line-title, .line-meta { flex-wrap: wrap; gap: 3px 10px; }
.line-title { font-size: 14px; }
.line-meta { margin-top: 4px; }
.sign-warning { color: var(--bad); font-size: 13px; }
.line-actions { flex-shrink: 0; }
.line-actions .el-button { min-width: 72px; height: 28px; }
@media (max-width: 820px) {
  .sign-doc .section-head h3 { font-size: 14px; }
  .batch-bar { padding: 6px 8px; gap: 6px; font-size: 12px; }
  .batch-bar .el-button { padding: 0 10px; height: 36px; }
  .sign-line { gap: 6px; padding: 0 8px; }
  .line-body { gap: 8px; }
  .line-title { font-size: 13px; }
  .line-title, .line-meta { gap: 3px 6px; }
  .line-title .muted { color: var(--brand); }
  .line-actions { flex-direction: column; gap: 2px; padding: 8px 0 4px; }
  .line-actions .el-button { padding: 0 4px; min-width: 56px; min-height: 36px; }
}
.rh { font-size: 13px; margin-bottom: 6px; }
.item { display: flex; align-items: center; gap: 8px; padding: 8px 10px; border: 1px solid var(--line); border-radius: 8px; margin-bottom: 6px; cursor: pointer; }
.grow-min { flex: 1; min-width: 0; font-size: 13px; }
.hist { margin-left: 8px; cursor: pointer; color: var(--brand); }
.sign-doc .mono { overflow-wrap: anywhere; }
.guide-trigger {
  display: inline-flex; align-items: center; gap: 5px; padding: 3px 10px; border-radius: 999px;
  border: 1px solid #d5e4fa; background: var(--brand-soft); color: var(--brand); font-size: 12px; font-weight: 600; cursor: pointer;
}
.guide-trigger:hover { background: #e1eeff; }
.sign-doc-list { display: flex; flex-direction: column; gap: 6px; }
</style>
