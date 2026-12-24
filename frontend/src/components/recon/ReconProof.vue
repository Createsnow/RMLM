<template>
  <div class="proof-body" @click.stop>
    <div aria-live="polite">
      <ReconMaterialFields outbound />
      <ReconMaterialFields :line="item" outbound active />
      <div class="meta">
        <span v-if="material.out_line_nos?.length">出库行 {{ material.out_line_nos.join('、') }}</span>
        <span v-else>{{ material.in_out_doc ? '出库行 —' : '无出库行' }}</span>
        <span>{{ entries.length ? '退库 ' + entries.length + ' 行' : '无退库行' }}</span>
        <span>单位（{{ material.unit || '—' }}）</span>
      </div>
    </div>
    <div class="amounts" aria-label="当前物料合计">
      <span v-for="[key, label] in amountFields" :key="key"
        :class="{ warnnum: (key === 'in_qty' || key === 'allocated_qty') && returnDiff !== '0' }">
        {{ label }}<b>{{ quantity(material[key]) }}</b>
      </span>
    </div>

    <div class="basis">
      <div class="checks">
        <span v-if="material.spec">{{ material.spec }}</span>
        <span v-for="[key, label] in checks" :key="key" :class="{ bad: material[key] === false, ok: material[key] === true }">
          {{ label }} {{ material[key] == null ? '—' : material[key] ? '✓' : '×' }}
        </span>
        <el-tag size="small" :type="checkTagType(material.status)">{{ material.status_name }}</el-tag>
      </div>
      <div v-for="(pair, i) in quantities" :key="pair.left" class="proof-row">
        <span>{{ pair.left }} / {{ pair.right }}</span>
        <span v-if="i === 0 && !material.in_out_doc" class="bad">缺少同编码出库行</span>
        <span v-else :class="pair.diff === '0' ? 'ok' : 'bad'">
          {{ quantity(pair.a) }} {{ pair.diff === null ? '/' : pair.diff === '0' ? '=' : '≠' }}
          {{ quantity(pair.b) }} {{ material.unit }}
          <template v-if="pair.diff === null"> · 待核实</template>
        </span>
      </div>
      <div class="proof-row">
        <span>绑定 − 耗用 − 登记退库</span>
        <span>{{ quantity(material.bound_qty) }} − {{ quantity(material.consumed_qty) }} − {{ quantity(material.reg_return_qty) }}
          = {{ quantity(material.balance_qty) }} {{ material.unit }}</span>
      </div>

      <button v-for="entry in entries" :key="entry.key" type="button" class="evidence"
        :disabled="!entry.doc" :title="entry.warning" @click="openEntry(entry, $event)">
        <code>{{ entry.doc?.doc_no || entry.ref.doc_no || '退库单' }}</code>
        <span>第 {{ entry.ref.line_no }} 行</span>
        <span>原行 {{ quantity(entry.ref.doc_line_qty) }}</span>
        <span>计入 {{ quantity(entry.ref.qty) }}</span>
        <span>核销 {{ quantity(entry.ref.allocated_qty) }}</span>
        <el-icon v-if="entry.doc"><ArrowRight /></el-icon>
        <span v-else class="bad">单头缺失</span>
      </button>
    </div>

    <div v-if="isIssue(material)" class="explanation" role="status">
      <el-icon><Warning /></el-icon>
      <span><b v-if="issue.label">{{ issue.label }}　</b>{{ issue.text }}</span>
      <button v-if="issue.entry" type="button" @click="openEntry(issue.entry, $event)">
        查看异常行 <el-icon><ArrowRight /></el-icon>
      </button>
    </div>

    <details v-if="material.out_line_nos?.length && row.erp_doc_id" ref="source" @toggle="onToggle">
      <summary>出库原始分录 · {{ row.erp_doc_no }}</summary>
      <div v-if="busy || (!lines && !failed)">正在读取出库单…</div>
      <p v-else-if="failed">出库原单暂时无法读取，请重新展开重试。</p>
      <template v-else>
        <div v-for="line in original" :key="line.line_no" class="original">
          <code>#{{ line.line_no }}</code>
          <span>{{ line.material }} · {{ line.material_code }}</span>
          <b>出库 {{ line.qty }} {{ line.unit }}</b>
          <span v-if="line.bound_line">绑定 {{ line.bound_line }}</span>
        </div>
        <p v-if="original.length !== material.out_line_nos.length || qtyDiff(qtySum(original.map(l => l.qty)), material.out_qty) !== '0'">
          当前原单与对账快照不一致，请刷新后复核。
        </p>
        <p v-else-if="original.length > 1">同料多行按合计核对。未明确来源行的退库数量不拆分到各出库行。</p>
      </template>
    </details>
    <details>
      <summary>单据溯源</summary>
      <ReconMaterialTrace class="sources" :row="row" :material="material" />
      <div v-for="{ key, doc, ref, warning } in entries" :key="key" class="source-links">
        <router-link v-if="doc && canViewErp" :to="erpLink(doc.doc_no)"><code>{{ doc.doc_no }}</code> ↗</router-link>
        <code v-else>{{ doc?.doc_no || ref.doc_no || '退库单' }}</code>
        <span>第 {{ ref.line_no }} 行</span>
        <span>{{ ref.doc_date || doc?.doc_date }}</span>
        <span :class="{ bad: ref.src_matched === false }">
          行源单号
          <router-link v-if="ref.src_bill_no && canViewErp" :to="erpLink(ref.src_bill_no)">
            <code>{{ ref.src_bill_no }}</code> ↗
          </router-link>
          <code v-else>{{ ref.src_bill_no || '未填写' }}</code>
        </span>
        <span>{{ sourceLabel(material, ref) }}</span>
        <span :class="warning ? 'bad' : 'ok'">{{ warning || '一致' }}</span>
      </div>
    </details>
    <div v-if="hasPerm('recon:view') || action" class="actions">
      <router-link v-if="hasPerm('recon:view')" :to="materialPage">查看整单物料 ↗</router-link>
      <router-link v-if="action" :to="action.to">{{ action.label }} ↗</router-link>
    </div>
  </div>
</template>

<script setup>
import { computed, ref, shallowRef, watch } from 'vue'
import { api } from '../../api'
import { hasPerm } from '../../store'
import { explainMaterial, isIssue, issueRef, quantityChecks, qtyDiff, qtySum, returnCheck, returnEntries, sourceLabel } from '../../utils/reconCompare'
import { checkTagType, erpLink, materialAction, materialLocation } from '../../utils/reconMaterials'
import ReconMaterialFields from './ReconMaterialFields.vue'
import ReconMaterialTrace from './ReconMaterialTrace.vue'

const props = defineProps({
  material: { type: Object, required: true },
  index: { type: Number, required: true },
  groups: { type: Array, required: true },
  row: { type: Object, required: true }
})
const emit = defineEmits(['open-material'])
const item = computed(() => ({ material: props.material, index: props.index }))
const amountFields = [
  ['bound_qty', '绑定领用'], ['consumed_qty', '中台耗用'], ['reg_return_qty', '登记退库'],
  ['in_qty', '计入合计'], ['allocated_qty', '本单核销'], ['balance_qty', '中台结存']
]
const quantity = value => value == null || value === '' ? '—' : value
const returnDiff = computed(() => qtyDiff(props.material.in_qty, props.material.allocated_qty))
const checks = [['src_ok', '源单'], ['mat_ok', '物料'], ['qty_ok', '数量']]
const quantities = computed(() => quantityChecks(props.material))
const canViewErp = computed(() => hasPerm('erp:view'))
const action = computed(() => materialAction(props.row, props.material, hasPerm))
const materialPage = computed(() => materialLocation(props.row.id, 'all', item.value))

// 只按原物料下标和原分录引用定位。缺少单头的快照保留数量，不借用同号单据。
const entries = computed(() => returnEntries([item.value], props.groups)
  .map(entry => ({
    ...entry, warning: entry.doc ? returnCheck(props.material, entry.ref).warning : '单头缺失'
  })))
const issue = computed(() => {
  const ref = issueRef(props.material)
  const text = explainMaterial(props.material, ref)
  if (!ref) return { text }
  const { label } = returnCheck(props.material, ref)
  const entry = entries.value.find(item => item.doc && item.ref === ref)
  return { text, label, entry }
})
function openEntry({ doc, line }, event) {
  if (doc) emit('open-material', { row: props.row, doc, line, trigger: event.currentTarget })
}

const source = ref(null)
const lines = shallowRef(null)
const original = computed(() => (lines.value || []).filter(line =>
  line.material_code === props.material.material_code && props.material.out_line_nos?.includes(line.line_no)))
const busy = ref(false)
const failed = ref(false)

// 只有主动查看原始行时才读金蝶原单。单据刷新时，不能用旧请求覆盖新结果。
async function loadOriginal() {
  const row = props.row
  if (lines.value || busy.value || !row.erp_doc_id) return
  busy.value = true
  failed.value = false
  try {
    const result = await api.get('/api/erp/docs?doc_id=' + encodeURIComponent(row.erp_doc_id), { silent: true })
    if (row !== props.row) return
    const doc = (Array.isArray(result) ? result : result.items || []).find(d => d.id === row.erp_doc_id && d.no === row.erp_doc_no)
    lines.value = doc?.lines || null
    failed.value = !lines.value
  } catch {
    if (row === props.row) failed.value = true
  } finally {
    if (row === props.row) busy.value = false
  }
}
function onToggle(event) {
  if (event.target.open) loadOriginal()
}
watch(() => props.row, () => {
  lines.value = null
  busy.value = false
  failed.value = false
  if (source.value?.open) loadOriginal()
}, { flush: 'post' })
</script>

<style scoped>
.proof-body {
  container-type: inline-size; min-width: 0; color: #516681; font-size: 12px; line-height: 1.5;
  font-variant-numeric: tabular-nums; overflow-wrap: anywhere;
}
.meta, .checks, .proof-row, .original, .source-links, .actions {
  display: flex; align-items: center; flex-wrap: wrap; gap: 4px 8px;
}
.meta { margin: 5px 0 12px; }
.meta span + span::before { content: '·'; margin-right: 8px; }
button {
  display: inline-flex; align-items: center; gap: 4px; padding: 0; background: transparent;
  border: 0; cursor: pointer; font: inherit; color: var(--brand); text-align: left; overflow-wrap: anywhere;
}
button:focus-visible, summary:focus-visible { outline: 2px solid var(--brand); outline-offset: -2px; }
button:disabled { color: inherit; cursor: default; }
code { font: 12px Consolas, Menlo, monospace; }
.amounts {
  display: grid; grid-template-columns: repeat(3, minmax(0, 1fr));
  overflow: hidden; border: 1px solid #d8e1ed; border-radius: 5px;
}
.amounts span { display: grid; align-content: start; gap: 2px; padding: 7px 11px; background: #f5f8fc; }
.amounts span:not(:nth-child(3n+1)) { border-left: 1px solid #e8edf5; }
.amounts span:nth-child(n+4) { border-top: 1px solid var(--line); }
.amounts b { color: var(--ink); font-size: 16px; line-height: 1.3; font-weight: 600; }
.amounts .warnnum { background: #fff3e7; color: #ac4108; }
.amounts .warnnum b { color: inherit; }
.amounts span:last-child { background: #e8f7f3; color: #087567; }
.basis { padding: 10px 5px 0; margin-bottom: 9px; }
.checks .el-tag { margin-left: auto; }
.proof-row { justify-content: space-between; gap: 3px; margin-top: 4px; padding: 4px 0; border-top: 1px solid var(--line-soft); }
.proof-row > :last-child { margin-left: auto; text-align: right; }
.ok { color: #087567; }
.bad, .bad a { color: #ac4108; }
.evidence {
  display: flex; width: 100%; flex-wrap: wrap; gap: 3px 7px; padding: 6px 8px;
  color: var(--ink); background: #f5f8fc; border-bottom: 1px solid var(--line);
}
.evidence:enabled:hover { background: var(--brand-soft); }
.evidence:enabled code, .evidence .el-icon { color: #145bbf; font-weight: 600; }
.evidence .el-icon { margin-left: auto; }
.explanation {
  display: flex; flex-wrap: wrap; align-items: center; gap: 7px; margin-bottom: 10px;
  background: #fff3e7; color: #ac4108;
  padding: 8px 10px; border-radius: 6px; border-left: 3px solid #db641d;
}
.explanation > .el-icon { flex: none; font-size: 15px; }
.explanation > span { flex: 1 1 79%; }
.explanation button { margin-left: auto; padding: 2px 5px; color: inherit; font-weight: 600; }
.explanation button:hover { text-decoration: underline; }
details { padding: 9px 0; border-top: 1px solid var(--line); }
summary { cursor: pointer; color: #145bbf; font-weight: 500; }
details[open] summary { margin-bottom: 7px; }
.original, .source-links { margin-top: 6px; padding: 6px 8px; background: var(--surface-sub); }
details p { margin: 7px 0 0; }
.sources { grid-template-columns: auto minmax(0, 1fr); gap: 6px 12px; }
.sources :deep(dt) { color: var(--ink2); }
.actions { border-top: 1px solid var(--line); padding-top: 9px; }
@container (max-width: 330px) {
  .amounts span { padding-inline: 6px; }
  .amounts b { font-size: 15px; }
  .basis { padding-inline: 0; }
  .evidence { padding-inline: 5px; column-gap: 5px; }
}
@media (pointer: coarse) {
  .explanation button, .evidence { min-height: 40px; }
}
</style>
