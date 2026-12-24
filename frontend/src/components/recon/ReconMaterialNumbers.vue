<template>
  <div class="ld-pane" :class="{ inline }">
    <div v-if="!orphan && related.length > 1" ref="switchList" class="ld-switch" role="group" aria-label="切换退库分录">
      <button v-for="entry in related" :key="entry.key || entry.ref.doc_id + '-' + entry.ref.line_no" type="button"
        :aria-pressed="entry.ref === current" :disabled="!entry.doc" @click="emit('select', entry)">
        <code>{{ entry.ref.doc_no }}</code> 第 {{ entry.ref.line_no }} 行
        <span v-if="!entry.doc">（单头缺失）</span>
      </button>
    </div>
    <div :class="{ 'ld-paper': !orphan }" aria-live="polite">
      <div class="ld-head">
        <b v-if="!inline">本次退库</b>
        <router-link v-if="hasPerm('erp:view')" :to="erpLink(doc.doc_no)"><code>{{ doc.doc_no }}</code></router-link>
        <code v-else>{{ doc.doc_no }}</code>
        <b v-if="inline">退库行 {{ current.line_no }}</b>
        <span v-else>第 {{ current.line_no }} 行</span>
        <span :class="{ 'ld-end': inline }">{{ doc.doc_date }}</span>
        <el-tag v-if="!inline" class="ld-end" size="small" effect="plain" :type="linkTagType(doc.link_status)">
          {{ orphan ? '' : '单据 · ' }}{{ doc.link_status_name }}
        </el-tag>
      </div>
      <div class="ld-current">
        <div v-if="!orphan || (current.doc_line_qty != null && current.doc_line_qty !== current.qty)">
          <span>原单行量</span><b>{{ current.doc_line_qty ?? '—' }}</b> {{ material.unit }}
        </div>
        <div><span>{{ creditedLabel }}</span><b>{{ current.qty ?? '—' }}</b> {{ material.unit }}</div>
        <div>
          <span>{{ allocatedLabel }}</span>
          <b :class="{ 'ld-warn': !orphan && qtyDiff(current.qty, current.allocated_qty) !== '0' }">
            {{ current.allocated_qty ?? '—' }}
          </b> {{ material.unit }}
        </div>
        <div v-if="orphan" class="ld-orphan-source">
          <span>行源单号</span>
          <code :class="{ 'ld-danger': !current.src_matched }">{{ current.src_bill_no || '未填源单号' }}</code>
        </div>
      </div>
      <div v-if="!orphan" class="ld-head">
        行源单号
        <code :class="{ 'ld-warn': !current.src_matched }">{{ current.src_bill_no || '未填源单号' }}</code>
        <span v-if="source !== warning">{{ source }}</span>
        <div :class="inline ? 'ld-statuses' : 'ld-end'">
          <span v-if="inline" class="ld-result" :class="{ 'is-warning': doc.link_status !== 'MATCH' }">
            单据 · {{ doc.link_status_name || '待核实' }}
          </span>
          <span class="ld-result" :class="{ 'is-warning': warning }">本行 · {{ warning || '一致' }}</span>
        </div>
      </div>
    </div>
    <template v-if="!orphan">
      <div class="ld-head">
        <b>当前物料合计</b>
        <template v-if="!inline">
          <router-link v-if="hasPerm('erp:view')" :to="erpLink(row.erp_doc_no)"><code>{{ row.erp_doc_no }}</code></router-link>
          <code v-else>{{ row.erp_doc_no }}</code>
        </template>
        <span>{{ material.unit ? '单位（' + material.unit + '）' : '单位未填' }}</span>
        <el-tag class="ld-end" size="small" :type="checkTagType(material.status)">{{ material.status_name }}</el-tag>
      </div>
      <div class="ld-metrics">
        <div v-for="[key, label] in metrics" :key="key">
          <span>{{ label }}</span>
          <b :class="{
            'ld-warn': key === 'in_qty' && (inline ? qtyDiff(material.in_qty, material.allocated_qty) !== '0' : material.status === 'UNALLOCATED'),
            'ld-danger': key === 'out_minus_in' && +material.out_minus_in < 0
          }">{{ key === 'out_qty' && !material.in_out_doc ? '—' : material[key] ?? '—' }}</b>
          <small v-if="key === 'out_qty' && material.out_line_nos?.length">
            出库行 {{ material.out_line_nos.map(n => '#' + n).join('、') }}
          </small>
          <small v-if="key === 'consumed_qty' && +material.loss_qty > 0">含损耗 {{ material.loss_qty }}</small>
          <small v-if="key === 'reg_return_qty' && +material.reg_return_qty > 0">
            良品 {{ material.reg_good_return_qty || 0 }} · 报废 {{ material.reg_scrap_return_qty || 0 }}
          </small>
          <small v-if="key === 'in_qty'">{{ related.length }} 条退库记录</small>
        </div>
      </div>
      <div v-if="related.length > 1" class="ld-totals">
        <span>{{ related.length }} 笔退库合计</span>
        <span>计入 {{ totalText('qty', material.in_qty) }}</span>
        <span>核销 {{ totalText('allocated_qty', material.allocated_qty) }}</span>
      </div>
    </template>
    <p v-else class="ld-alert">这张退库单没有对应的出库单，无法核对出库量与结存。</p>
  </div>
</template>

<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { hasPerm } from '../../store'
import { checkTagType, erpLink, linkTagType, qtyColumns } from '../../utils/reconMaterials'
import { qtyDiff, qtySum, returnWarning, sourceLabel } from '../../utils/reconCompare'

const props = defineProps({
  row: { type: Object, required: true },
  doc: { type: Object, required: true },
  material: { type: Object, required: true },
  current: { type: Object, required: true },
  related: { type: Array, required: true },
  inline: Boolean
})
const emit = defineEmits(['select'])
const source = computed(() => sourceLabel(props.material, props.current))
const warning = computed(() => returnWarning(props.material, props.current))
const orphan = computed(() => props.row.doc_type === 'TL')
const creditedLabel = computed(() => orphan.value ? '退库量' : '计入本单')
const allocatedLabel = computed(() => orphan.value ? '已核销' : '本单核销')
const metrics = qtyColumns.flatMap(col => col[0] === 'in_qty'
  ? [['in_qty', '计入本单'], ['allocated_qty', '本单核销']] : [col])

// 合计沿用对账快照。只在分录不多且能验证相等时展示完整算式。
function totalText(key, total) {
  if (props.related.length <= 5) {
    const values = props.related.map(({ ref }) => ref[key])
    if (qtyDiff(qtySum(values), total) === '0') return values.join(' + ') + ' = ' + total
  }
  return total ?? '—'
}

const switchList = ref(null)
function reveal() {
  const list = switchList.value
  const target = list?.querySelector('[aria-pressed="true"]')
  if (target) list.scrollTop = target.offsetTop - (list.clientHeight - target.offsetHeight) / 2
}
onMounted(reveal)
watch(() => props.current, reveal, { flush: 'post' })
defineExpose({ reveal })
</script>

<style scoped>
.ld-pane { padding: 21px 0 23px; min-height: 270px; }
.ld-head { display: flex; align-items: center; flex-wrap: wrap; gap: 4px 12px; color: var(--ink2); }
.ld-head b { font-size: 14px; font-weight: 600; color: var(--ink); }
.ld-head .ld-end { margin-left: auto; }
.ld-switch { display: flex; flex-wrap: wrap; gap: 6px; position: relative; max-height: 112px; overflow: auto; margin-bottom: 12px; }
.ld-switch button { max-width: 100%; padding: 6px 9px; border-radius: 5px; border: 1px solid var(--line); background: white; color: var(--ink); font: inherit; overflow-wrap: anywhere; cursor: pointer; }
.ld-switch button:disabled { color: var(--ink2); cursor: not-allowed; }
.ld-switch button:hover:enabled, .ld-switch button[aria-pressed="true"] { background: #edf5ff; border-color: #387eef; color: #145bbf; }
.ld-switch button[aria-pressed="true"] { font-weight: 600; }
.ld-switch button:focus-visible { outline: 2px solid #145bbf; outline-offset: -2px; }
.ld-current { display: grid; grid-template-columns: repeat(auto-fit,minmax(154px,1fr)); gap: 12px; background: #f4f8fe; padding: 13px 16px; margin: 11px 0 21px; border: 1px solid #dfeafa; border-radius: 7px; }
.ld-current > div { display: flex; flex-wrap: wrap; align-items: baseline; gap: 5px; color: #425671; }
.ld-current > div > span { margin-right: 5px; color: #526780; }
.ld-current > div > b { font-size: 18px; font-weight: 600; color: #162c4c; }
.ld-current code { color: #203852; font-size: 14px; }
.ld-paper { background: #f2effc; padding: 13px 16px; margin-bottom: 20px; border-radius: 7px; }
.ld-paper .ld-head code { color: #6046ac; font-weight: 600; }
.ld-paper .ld-current { padding: 0; margin: 10px 0; background: none; border: none; grid-template-columns: repeat(3,minmax(0,1fr)); }
.ld-paper .ld-current > div { grid-column: auto; }
.ld-paper .ld-current > div > span { width: 100%; }
.ld-result { padding: 2px 7px; border-radius: 4px; font-size: 12px; color: #087567; background: #e8f7f3; }
.ld-result.is-warning { background: #fff3e7; color: #ac4108; }
.ld-paper .ld-head .ld-warn, .ld-paper .ld-current .ld-warn { color: #ac4108; }
.ld-metrics { display: grid; grid-template-columns: repeat(7,minmax(0,1fr)); row-gap: 16px; margin: 15px 0 0; }
.ld-metrics > div { padding-inline: 15px 4px; border-left: 1px solid #e6ecf5; display: grid; gap: 1px; align-content: start; }
.ld-metrics > div:first-child { border: none; padding-left: 0; }
.ld-metrics span { color: #62738b; }
.ld-metrics b { font-size: 22px; font-weight: 600; color: #192f4b; }
.ld-metrics small { display: block; color: #64748b; font-size: 12px; }
.ld-metrics b.ld-warn { color: #ac5b04; }
.ld-totals { display: flex; flex-wrap: wrap; gap: 4px 18px; color: #526780; font-size: 12px; margin-top: 14px; }
.ld-alert { margin-top: 24px; padding: 14px 16px; color: #9b4732; background: #fff6f0; border-radius: 6px; }
.ld-current .ld-danger, .ld-metrics b.ld-danger { color: var(--bad); }
@media (max-width: 765px) {
  .ld-metrics { grid-template-columns: repeat(4,minmax(0,1fr)); }
  .ld-metrics > div:nth-child(5) { border: none; padding-left: 0; }
  .ld-current { grid-template-columns: repeat(2,minmax(0,1fr)); }
}

@media (max-width: 570px) {
  .ld-head { gap: 6px 10px; }
  .ld-current > div { gap: 2px 4px; }
  .ld-current { padding: 9px; gap: 8px 4px; }
  .ld-current > .ld-orphan-source { grid-column: 1/-1; }
  .ld-current > div > b { font-size: 16px; }
  .ld-head .ld-end { margin-left: 0; }
  .ld-paper { padding: 10px; }
  .ld-paper .ld-current { gap: 5px; }
  .ld-paper .ld-current > div > span { margin-right: 0; font-size: 12px; }
  .ld-metrics > div { padding-left: 8px; }
  .ld-metrics span { font-size: 12px; }
  .ld-metrics b { font-size: 18px; }
  .ld-pane { padding: 14px 0 18px; }
}
.inline { padding: 0; min-height: 0; font-size: 12px; }
.inline code { font: 12px Consolas, Menlo, monospace; }
.inline .ld-switch { gap: 5px; margin-bottom: 10px; }
.inline .ld-switch button { flex: 1 1 136px; padding: 6px 4px; }
.inline .ld-head { gap: 5px 7px; }
.inline .ld-head b { font-size: 13px; }
.inline .ld-paper { padding: 12px; margin-bottom: 16px; }
.inline .ld-paper .ld-head code { font-size: 13px; }
.inline .ld-current > div { gap: 2px 4px; }
.ld-statuses { display: flex; flex-wrap: wrap; justify-content: space-between; gap: 5px; width: 100%; padding-top: 9px; margin-top: 4px; border-top: 1px solid #dcd4f2; }
.inline .ld-metrics { grid-template-columns: repeat(4,minmax(0,1fr)); row-gap: 12px; margin: 12px 0; }
.inline .ld-metrics > div { padding-left: 10px; }
.inline .ld-metrics > div:nth-child(4n + 1) { padding-left: 0; border: 0; }
.inline .ld-metrics b { font-size: 18px; }
.inline .ld-totals { padding: 8px; border-radius: 5px; background: #f6f8fc; margin-top: 0; gap: 5px 12px; }
@container (max-width: 380px) {
  .inline .ld-paper { padding: 9px; }
  .inline .ld-metrics > div { padding-left: 6px; }
  .inline .ld-current { gap: 4px; }
}
</style>
