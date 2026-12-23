<template>
  <div class="proof" :class="{ standalone: !review }">
    <div v-if="!review" class="proof-title" aria-live="polite">
      <b class="scope">当前物料合计</b>
      <ReconMaterialMark :index="index" active />
      <strong>{{ material.material_name }}</strong>
      <code>{{ material.material_code }}</code>
      <el-tag size="small" :type="checkTagType(material.status)">{{ material.status_name }}</el-tag>
      <span v-for="[key, label] in checks" :key="key" :class="{ bad: material[key] === false, ok: material[key] === true }">
        {{ label }} {{ material[key] == null ? '—' : material[key] ? '✓' : '×' }}
      </span>
      <el-button size="small" plain type="primary" @click="emit('review')">
        分录与核对依据 <el-icon><ArrowRight /></el-icon>
      </el-button>
    </div>
    <div class="math" aria-label="当前物料合计">
      <div v-for="(pair, i) in quantities" :key="pair.left" :class="{ mismatch: pair.diff !== '0' }">
        <div>{{ pair.left }} / {{ pair.right }}
          <b v-if="!material.in_out_doc && i === 0" class="bad">无出库行</b>
          <b v-else-if="pair.diff === null" class="bad">待核实</b>
          <b v-else-if="pair.diff !== '0'" class="bad">相差 {{ pair.diff.replace(/^-/, '') }} {{ material.unit }}</b>
          <b v-else class="ok">✓ 一致</b>
        </div>
        <template v-if="!material.in_out_doc && i === 0">缺少同编码出库行</template>
        <template v-else>
          <strong>{{ pair.a ?? '—' }}</strong>
          {{ pair.diff === null ? '/' : pair.diff === '0' ? '=' : '≠' }}
          <strong>{{ pair.b ?? '—' }}</strong> {{ material.unit }}
        </template>
      </div>
      <div>
        <div>绑定 − 耗用 − 登记退库 <b>结存</b></div>
        {{ material.bound_qty ?? '—' }} − {{ material.consumed_qty ?? '—' }} − {{ material.reg_return_qty ?? '—' }}
        = <strong>{{ material.balance_qty ?? '—' }}</strong> {{ material.unit }}
      </div>
    </div>
    <div v-if="isIssue(material)" class="explanation" role="status">
      <el-icon><Warning /></el-icon>
      <span><b v-if="issue.label">{{ issue.label }}　</b>{{ issue.text }}</span>
      <button v-if="issue.entry" type="button" aria-haspopup="dialog"
        @click="emit('open-material', { row, ...issue.entry, trigger: $event.currentTarget })">
        查看异常行 <el-icon><ArrowRight /></el-icon>
      </button>
    </div>
    <details v-if="review && material.out_line_nos?.length && row.erp_doc_id" class="source" @toggle="onToggle">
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
  </div>
</template>

<script setup>
import { computed, ref, shallowRef, watch } from 'vue'
import { api } from '../../api'
import { explainMaterial, isIssue, issueRef, quantityChecks, qtyDiff, qtySum, returnCheck } from '../../utils/reconCompare'
import { checkTagType } from '../../utils/reconMaterials'
import ReconMaterialMark from './ReconMaterialMark.vue'

const props = defineProps({
  material: { type: Object, required: true },
  index: { type: Number, required: true },
  groups: { type: Array, required: true },
  row: { type: Object, required: true },
  review: Boolean
})
const emit = defineEmits(['review', 'open-material'])
const checks = [['src_ok', '源单'], ['mat_ok', '物料'], ['qty_ok', '数量']]
const quantities = computed(() => quantityChecks(props.material))
const issue = computed(() => {
  const ref = issueRef(props.material)
  const text = explainMaterial(props.material, ref)
  if (!ref) return { text }
  const { label } = returnCheck(props.material, ref)
  // 使用原分录引用，缺单头时只显示说明，避免误开同号的其他单据。
  for (const doc of props.groups) {
    const line = doc.lines.find(l => l.index === props.index && l.ref === ref)
    if (line) return { text, label, entry: { doc, line } }
  }
  return { text, label }
})
const lines = shallowRef(null)
const original = computed(() => (lines.value || []).filter(line =>
  line.material_code === props.material.material_code && props.material.out_line_nos?.includes(line.line_no)))
const busy = ref(false)
const failed = ref(false)
const expanded = ref(false)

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
  expanded.value = event.target.open
  if (expanded.value) loadOriginal()
}
watch(() => props.row, () => {
  lines.value = null
  busy.value = false
  if (expanded.value) loadOriginal()
})
</script>

<style scoped>
.proof { container-type: inline-size; color: #516681; font-size: 12px; margin-top: 12px; overflow-wrap: anywhere; }
.proof.standalone { border-top: 1px solid var(--line); padding-top: 10px; }
.proof-title, .original { display: flex; align-items: center; flex-wrap: wrap; gap: 5px 10px; }
.proof-title { margin-bottom: 9px; }
.scope { font-size: 13px; border-right: 1px solid #d8e1ed; padding-right: 10px; }
.proof-title strong { font-size: 15px; color: var(--ink); }
.proof-title code { font: 12px Consolas, Menlo, monospace; }
.proof-title .el-button { margin-left: auto; }
.ok { color: #087567; }
.bad { color: #ac4108; }
.math { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 8px; }
.math > div { padding: 10px; background: #f5f8fc; border-radius: 6px; box-shadow: inset 0 2px #087567; }
.math > div:first-child { box-shadow: inset 0 2px #145bbf; }
.math > div:nth-child(3) { box-shadow: inset 0 2px #6046ac; }
.math > div:last-child { background: #eff9f7; }
.math > div > div { display: flex; flex-wrap: wrap; justify-content: space-between; margin-bottom: 5px; }
.math b { font-weight: 500; }
.math strong { color: var(--ink); font-size: 19px; line-height: 1.2; }
.math > div.mismatch { box-shadow: inset 0 0 0 1px #e4925b; }
.math .mismatch, .explanation { background: #fff3e7; }
.mismatch strong, .explanation { color: #b54708; }
.explanation {
  display: flex; flex-wrap: wrap; align-items: center; gap: 7px; margin-top: 9px; font-size: 13px;
  padding: 8px 10px; border-radius: 6px; border-left: 3px solid #db641d;
}
.explanation > .el-icon { flex: none; font-size: 16px; }
.explanation > span { flex: 1 1 min(300px, 80%); }
.explanation button {
  display: inline-flex; align-items: center; gap: 5px; margin-left: auto; padding: 3px 5px;
  color: inherit; background: none; border: 0; cursor: pointer; font-size: 12px; font-weight: 600;
}
.explanation button:hover { text-decoration: underline; }
.source { margin-top: 12px; }
.source summary { cursor: pointer; color: var(--brand); }
.original { margin-top: 6px; padding: 6px 10px; background: var(--surface-sub); }
.source p { margin: 7px 0 0; }
@container (max-width: 800px) {
  .math { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@container (max-width: 490px) {
  .math > div { padding: 7px; }
  .math strong { font-size: 16px; }
  .proof-title .el-button { margin-left: 0; }
}
</style>
