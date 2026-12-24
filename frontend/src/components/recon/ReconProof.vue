<template>
  <div class="proof" @click.stop>
    <div class="proof-title" aria-live="polite">
      <span class="proof-label">
        <template v-if="material.out_line_nos?.length">出库行 {{ material.out_line_nos.join('、') }}</template>
        <template v-else>{{ material.in_out_doc ? '出库行 —' : '无出库行' }}</template>
      </span>
      <span class="sku">
        <ReconMaterialMark :index="index" active />
        <code>{{ material.material_code || '—' }}</code>
      </span>
      <strong>{{ material.material_name || '未填写名称' }}</strong>
      <span class="out-qty">
        {{ material.out_line_nos?.length > 1 ? '合计出库' : '出库' }}
        <b>{{ material.in_out_doc ? quantity(material.out_qty) : '—' }}</b> {{ material.unit }}
      </span>
      <span class="count">{{ material.in_refs?.length ? '退库 ' + material.in_refs.length + ' 行' : '无退库行' }}</span>
      <button type="button" class="toggle" :aria-expanded="basisOpen" @click="basisOpen = !basisOpen">
        核对依据 <el-icon><ArrowDown v-if="basisOpen" /><ArrowRight v-else /></el-icon>
      </button>
    </div>
    <div class="amounts" aria-label="当前物料合计">
      <span v-for="[key, label] in amountFields" :key="key"
        :class="{ warnnum: (key === 'in_qty' || key === 'allocated_qty') && returnDiff !== '0' }">
        {{ label }}<b>{{ quantity(material[key]) }}</b>
      </span>
    </div>

    <div v-if="basisOpen" class="basis">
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
          <template v-else-if="pair.diff !== '0'"> · 相差 {{ pair.diff.replace(/^-/, '') }} {{ material.unit }}</template>
        </span>
      </div>
      <div class="proof-row">
        <span>绑定 − 耗用 − 登记退库</span>
        <span>{{ quantity(material.bound_qty) }} − {{ quantity(material.consumed_qty) }} − {{ quantity(material.reg_return_qty) }}
          = {{ quantity(material.balance_qty) }} {{ material.unit }}</span>
      </div>

      <div v-for="entry in entries" :key="entry.ref.doc_id + '-' + entry.ref.line_no" class="return">
        <button type="button" class="evidence" :disabled="!entry.doc" @click="openEntry(entry, $event)">
          <code>{{ entry.doc?.doc_no || entry.ref.doc_no || '退库单' }}</code>
          <span>第 {{ entry.ref.line_no }} 行</span>
          <span>{{ entry.ref.doc_date || entry.doc?.doc_date }}</span>
          <span>原行 {{ quantity(entry.ref.doc_line_qty) }}</span>
          <span>计入 {{ quantity(entry.ref.qty) }}</span>
          <span>核销 {{ quantity(entry.ref.allocated_qty) }}</span>
          <span :class="entry.warning ? 'bad' : 'ok'">{{ entry.warning || '一致' }}</span>
          <el-icon v-if="entry.doc"><ArrowRight /></el-icon>
        </button>
        <div class="source-links">
          <span :class="{ bad: entry.ref.src_matched === false }">
            行源单号
            <router-link v-if="entry.ref.src_bill_no && canViewErp" :to="erpLink(entry.ref.src_bill_no)">
              <code>{{ entry.ref.src_bill_no }}</code> ↗
            </router-link>
            <code v-else>{{ entry.ref.src_bill_no || '未填写' }}</code>
          </span>
          <span>{{ sourceLabel(material, entry.ref) }}</span>
          <router-link v-if="entry.doc && canViewErp" :to="erpLink(entry.doc.doc_no)">查看退库原单 ↗</router-link>
        </div>
      </div>
      <div v-if="!entries.length" class="empty">该物料暂无关联退库分录</div>

      <details v-if="material.out_line_nos?.length && row.erp_doc_id" ref="source" @toggle="onToggle">
        <summary>查看出库原始分录 · {{ row.erp_doc_no }} · {{ material.out_line_nos.length }} 行</summary>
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
      </details>
      <div v-if="hasPerm('recon:view') || action" class="actions">
        <router-link v-if="hasPerm('recon:view')" :to="materialPage">查看整单物料 ↗</router-link>
        <router-link v-if="action" :to="action.to">{{ action.label }} ↗</router-link>
      </div>
    </div>

    <div v-if="isIssue(material)" class="explanation" role="status">
      <el-icon><Warning /></el-icon>
      <span><b v-if="issue.label">{{ issue.label }}　</b>{{ issue.text }}</span>
      <button v-if="issue.entry" type="button" @click="openEntry(issue.entry, $event)">
        查看异常行 <el-icon><ArrowRight /></el-icon>
      </button>
    </div>
  </div>
</template>

<script setup>
import { computed, ref, shallowRef, watch } from 'vue'
import { api } from '../../api'
import { hasPerm } from '../../store'
import { explainMaterial, isIssue, issueRef, quantityChecks, qtyDiff, qtySum, returnCheck, sourceLabel } from '../../utils/reconCompare'
import { checkTagType, erpLink, materialAction, materialLocation } from '../../utils/reconMaterials'
import ReconMaterialMark from './ReconMaterialMark.vue'
import ReconMaterialTrace from './ReconMaterialTrace.vue'

const props = defineProps({
  material: { type: Object, required: true },
  index: { type: Number, required: true },
  groups: { type: Array, required: true },
  row: { type: Object, required: true }
})
const emit = defineEmits(['open-material'])
const basisOpen = ref(false)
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
const materialPage = computed(() => materialLocation(props.row.id, 'all', { material: props.material, index: props.index }))

// 只按原物料下标和原分录引用定位。缺少单头的快照保留数量，不借用同号单据。
const entries = computed(() => {
  const linked = new Map()
  for (const doc of props.groups) {
    for (const line of doc.lines) {
      if (line.index === props.index) linked.set(line.ref, { doc, line })
    }
  }
  return (props.material.in_refs || []).map(ref => {
    const entry = linked.get(ref)
    const warning = entry ? returnCheck(props.material, ref).warning : '单头缺失'
    return { ref, ...entry, warning }
  })
})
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
.proof {
  container-type: inline-size; color: #516681; font-size: 12px; line-height: 1.5;
  border-top: 1px solid var(--line); padding-top: 10px;
  font-variant-numeric: tabular-nums; overflow-wrap: anywhere;
}
.proof-title, .checks, .proof-row, .original, .source-links, .actions {
  display: flex; align-items: center; flex-wrap: wrap; gap: 6px 12px;
}
button {
  display: inline-flex; align-items: center; gap: 4px; padding: 0; background: transparent;
  border: 0; cursor: pointer; font: inherit; color: var(--brand); text-align: left;
}
button:focus-visible, summary:focus-visible { outline: 2px solid var(--brand); outline-offset: -2px; }
button:disabled { color: inherit; cursor: default; }
.proof-title { margin-bottom: 9px; }
.proof-label { border-right: 1px solid #d8e1ed; padding-right: 10px; font-weight: 600; }
.sku { display: inline-flex; align-items: center; gap: 6px; }
code { font: 13px Consolas, Menlo, monospace; }
.sku code, .proof-title strong { font-size: 13px; color: var(--ink); font-weight: 600; }
.out-qty b { color: var(--ink); font-size: 15px; }
.count { color: #145bbf; background: #edf5ff; padding: 1px 6px; border-radius: 4px; }
.toggle { margin-left: auto; font-weight: 500; }
.amounts {
  display: grid; grid-template-columns: repeat(6, minmax(0, 1fr));
  overflow: hidden; border: 1px solid #d8e1ed; border-radius: 5px;
}
.amounts span { display: grid; gap: 2px; padding: 7px 11px; background: #f5f8fc; }
.amounts span + span { border-left: 1px solid #e8edf5; }
.amounts b { color: var(--ink); font-size: 16px; line-height: 1.3; font-weight: 600; }
.amounts .warnnum { background: #fff3e7; color: #ac4108; }
.amounts .warnnum b { color: inherit; }
.amounts span:last-child { background: #e8f7f3; color: #087567; }
.basis { padding: 10px 5px 0; }
.checks .el-tag { margin-left: auto; }
.proof-row { justify-content: space-between; margin-top: 4px; padding: 4px 0; border-top: 1px solid var(--line-soft); }
.ok { color: #087567; }
.bad, .bad a { color: #ac4108; }
.return {
  display: flex; align-items: center; flex-wrap: wrap; background: #f5f8fc; border-bottom: 1px solid var(--line);
}
.evidence { flex: 1 1 520px; flex-wrap: wrap; gap: 4px 14px; padding: 7px 8px; color: var(--ink); }
.evidence:enabled:hover { background: var(--brand-soft); }
.evidence:enabled code, .evidence .el-icon { color: #145bbf; font-weight: 600; }
.evidence .el-icon { margin-left: auto; }
.source-links { padding: 6px 8px; }
.empty, .original { padding: 6px 10px; background: var(--surface-sub); }
details { margin: 10px 0; }
summary { cursor: pointer; color: var(--brand); width: fit-content; }
.original { margin-top: 6px; }
details p { margin: 7px 0 0; }
.sources { grid-template-columns: auto minmax(0, 1fr) auto minmax(0, 1fr); gap: 6px 12px; padding-top: 10px; }
.sources :deep(dt) { color: var(--ink2); }
.actions { border-top: 1px solid var(--line); padding-top: 9px; }
.explanation {
  display: flex; flex-wrap: wrap; align-items: center; gap: 7px; margin-top: 9px; font-size: 13px;
  background: #fff3e7; color: #ac4108;
  padding: 8px 10px; border-radius: 6px; border-left: 3px solid #db641d;
}
.explanation > .el-icon { flex: none; font-size: 16px; }
.explanation > span { flex: 1 1 min(300px, 80%); }
.explanation button { margin-left: auto; padding: 2px 5px; color: inherit; font-size: 12px; font-weight: 600; }
.explanation button:hover, .toggle:hover { text-decoration: underline; }
@container (max-width: 630px) {
  .proof-title, .evidence, .source-links { gap: 5px 9px; }
  .sources { grid-template-columns: auto minmax(0, 1fr); }
}
@container (max-width: 510px) {
  .amounts { grid-template-columns: repeat(3, minmax(0, 1fr)); }
  .amounts span { padding-inline: 7px; }
  .amounts span:nth-child(n+4) { border-top: 1px solid var(--line); }
  .amounts span:nth-child(4) { border-left: none; }
  .proof-label { border: none; padding: 0; }
  .explanation { font-size: 12px; }
  .basis { padding-inline: 0; }
}
@media (pointer: coarse) {
  .toggle, .explanation button, .evidence { min-height: 40px; }
}
</style>
