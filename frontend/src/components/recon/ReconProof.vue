<template>
  <div class="proof" :class="{ standalone: !review }">
    <div v-if="!review" class="proof-title">
      <strong>{{ material.material_name }}</strong>
      <code>{{ material.material_code }}</code>
      <el-tag size="small" :type="checkTagType(material.status)">{{ material.status_name }}</el-tag>
      <span v-for="[key, label] in checks" :key="key" :class="{ bad: !material[key] }">
        {{ label }} {{ material[key] ? '✓' : '×' }}
      </span>
      <el-button size="small" plain type="primary" @click="emit('review')">
        分录与核对依据 <el-icon><ArrowRight /></el-icon>
      </el-button>
    </div>
    <div class="math">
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
      <el-icon><Warning /></el-icon> {{ explainMaterial(material) }}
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
import { explainMaterial, isIssue, quantityChecks, qtyDiff, qtySum } from '../../utils/reconCompare'
import { checkTagType } from '../../utils/reconMaterials'

const props = defineProps({
  material: { type: Object, required: true },
  row: { type: Object, required: true },
  review: Boolean
})
const emit = defineEmits(['review'])
const checks = [['src_ok', '源单'], ['mat_ok', '物料'], ['qty_ok', '数量']]
const quantities = computed(() => quantityChecks(props.material))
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
.proof { container-type: inline-size; color: #526985; font-size: 12px; margin-top: 12px; }
.proof.standalone { border-top: 1px solid var(--line); padding-top: 10px; }
.proof-title, .original { display: flex; align-items: center; flex-wrap: wrap; gap: 5px 10px; }
.proof-title { margin-bottom: 9px; }
.proof-title strong { font-size: 14px; color: var(--ink); }
.proof-title .el-button { margin-left: auto; }
.proof-title span, .ok { color: var(--ok); }
.proof-title span.bad, .bad { color: var(--bad); }
.math { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 8px; }
.math > div { padding: 9px 11px; background: #f5f8fc; border-radius: 7px; }
.math > div > div { display: flex; flex-wrap: wrap; justify-content: space-between; margin-bottom: 5px; }
.math b { font-weight: 500; }
.math strong { color: var(--ink); font-size: 19px; line-height: 1.2; }
.math .mismatch, .explanation { background: #fff5ea; }
.mismatch strong, .explanation { color: #b54708; }
.explanation { display: flex; align-items: center; gap: 7px; margin-top: 8px; font-size: 13px; padding: 9px 12px; border-radius: 6px; }
.explanation .el-icon { flex: none; font-size: 16px; }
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
