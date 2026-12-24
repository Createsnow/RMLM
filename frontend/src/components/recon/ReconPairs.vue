<template>
  <div class="pairs" role="region" aria-label="按物料逐行对照" @click.stop>
    <div class="p-group p-head">
      <div class="p-mat">
        <strong class="p-out">出库与领用</strong><strong class="p-ledger">中台台账</strong>
        <span>物料编码</span><span>物料名称</span><span>出库</span><span>绑定</span>
        <span>耗用</span><span title="登记退库">登记</span><span>结存</span>
      </div>
      <div class="p-return">
        <strong>退库与本单核销</strong>
        <span>{{ compact ? '退库笔数' : '退库单 / 行' }}</span>
        <span>计入</span><span>核销</span><span title="计入本单 − 本单核销">差额</span><span>核对结论</span>
      </div>
    </div>
    <div v-for="{ material: m, index, count, lines, showIssue } in pairs" :key="index"
      class="p-group" :class="{ current: index === activeIndex }" :style="{ '--track': materialColor(index) }">
      <button type="button" class="p-mat" :data-material-index="index"
        :aria-pressed="index === activeIndex" @click="emit('select', index)"
        :title="outLabel(m) + ' · ' + (m.status_name || '待核实')">
        <span class="pid">
          <ReconMaterialMark :index="index" :active="index === activeIndex" />
          <code>{{ m.material_code || '—' }}</code>
        </span>
        <span>
          {{ m.material_name || '未填写名称' }}
          <small v-if="m.out_line_nos?.length > 1 || !m.in_out_doc">{{ outLabel(m) }}</small>
          <small v-if="showIssue" class="bad">{{ m.status_name || '物料异常' }}</small>
        </span>
        <b>{{ m.in_out_doc ? quantity(m.out_qty) : '—' }}<small v-if="!unit">{{ m.unit || '单位未填' }}</small></b>
        <span :class="{ bad: different(qtyDiff(m.out_qty, m.bound_qty)) }">{{ quantity(m.bound_qty) }}</span>
        <span>{{ quantity(m.consumed_qty) }}</span>
        <span :class="{ bad: different(qtyDiff(m.reg_return_qty, m.allocated_qty)) }">{{ quantity(m.reg_return_qty) }}</span>
        <span>{{ quantity(m.balance_qty) }}</span>
      </button>
      <div class="p-col">
        <button v-for="entry in lines" :key="entry.key || 'basis'" type="button" class="p-return"
          :disabled="!!entry.ref && !entry.doc" :class="{ 'p-warn': entry.issue }"
          :title="entry.title" @click="open(entry, index, $event.currentTarget)">
          <span class="p-doc">
            <template v-if="entry.ref">
              <code>{{ entry.doc?.doc_no || entry.ref.doc_no || '退库单' }}</code>
              <small> / {{ quantity(entry.ref.line_no) }}</small>
            </template>
            <template v-else>{{ count ? count + ' 笔退库' : '无退库行' }}</template>
          </span>
          <b>{{ count ? quantity(entry.qty) : '—' }}<small v-if="!unit && count">{{ m.unit || '单位未填' }}</small></b>
          <span>{{ count ? quantity(entry.allocated) : '—' }}</span>
          <b :class="{ bad: count && different(entry.delta) }">{{ count ? quantity(entry.delta) : '—' }}</b>
          <span><span class="tag" :class="{ using: !entry.ref && m.status === 'IN_USE' }">{{ entry.label }}</span></span>
        </button>
      </div>
    </div>
    <div v-if="!pairs.length" class="empty">当前筛选条件下暂无物料</div>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { isIssue, materialColor, pairRows, qtyDiff, returnCheck, sourceLabel } from '../../utils/reconCompare'
import ReconMaterialMark from './ReconMaterialMark.vue'

const props = defineProps({
  items: { type: Array, required: true },
  groups: { type: Array, required: true },
  activeIndex: Number,
  compact: Boolean,
  unit: String
})
const emit = defineEmits(['select', 'open-material', 'open-basis'])
const quantity = value => value == null || value === '' ? '—' : value
const different = delta => delta != null && delta !== '0'
const shortStatus = { IN_USE: '在制', MATCHED: '一致', UNALLOCATED: '待核销' }
function outLabel(m) {
  if (!m.in_out_doc) return '无对应出库'
  const lines = m.out_line_nos || []
  return (lines.length > 1 ? '同料合计 · ' : '') + '出库行 ' + (lines.join('、') || '—')
}

// 分录逐行核查，汇总和无退库时才取物料结论。有差额时仍优先提示来源、审核等问题。
function describe(m, entry) {
  if (!entry.ref) return {
    ...entry, label: shortStatus[m.status] || m.status_name || '待核实',
    issue: isIssue(m), title: '查看核对依据 · ' + (m.status_name || '待核实')
  }
  const { label, warning } = returnCheck(m, entry.ref)
  const missing = !entry.doc
  const pending = label === '数量差异' && !entry.delta.startsWith('-')
  const source = sourceLabel(m, entry.ref) + ' · 原行量 ' + quantity(entry.ref.doc_line_qty)
  return {
    ...entry, issue: missing || !!warning,
    label: missing ? '单头缺失' : pending ? '待核销' : warning || '一致',
    title: (missing ? '单头缺失' : '查看退库分录') + ' · ' + source + (warning ? ' · ' + warning : '')
  }
}
const pairs = computed(() => pairRows(props.items, props.groups, props.compact).map(pair => {
  const lines = pair.lines.map(entry => describe(pair.material, entry))
  // 出库未绑定等异常可能没有异常退库分录，不能让整行只显示“一致”。
  const showIssue = isIssue(pair.material) && !lines.some(entry => entry.issue)
  return { ...pair, lines, showIssue }
}))

function open({ doc, line, ref }, index, trigger) {
  if (doc) emit('open-material', { doc, line, trigger })
  else if (!ref) emit('open-basis', { index, trigger })
}
</script>

<style scoped>
.pairs {
  container-type: inline-size;
  border: 1px solid var(--line);
  border-radius: 6px;
  overflow: hidden;
  color: var(--ink);
  font-size: 12px;
  line-height: 1.45;
  font-variant-numeric: tabular-nums;
  overflow-wrap: anywhere;
}
.p-group { display: grid; grid-template-columns: minmax(0,52fr) minmax(0,48fr); background: var(--surface); }
.p-group + .p-group { border-top: 1px solid var(--line); }
.p-group.current { background: color-mix(in srgb,var(--track) 8%,var(--surface)); box-shadow: inset 3px 0 var(--track); }
button { padding: 0; border: 0; color: inherit; background: none; font: inherit; cursor: pointer; overflow-wrap: anywhere; }
button:disabled { cursor: default; }
button:enabled:hover { background: #edf5ff; }
button:focus-visible { outline: 2px solid var(--brand); outline-offset: -2px; }
.p-mat, .p-return { display: grid; align-items: center; min-width: 0; width: 100%; min-height: 40px; font-size: 13px; text-align: right; }
.p-mat { grid-template-columns: minmax(81px,1.45fr) minmax(61px,1.17fr) repeat(5,minmax(32px,.63fr)); }
.p-col { display: flex; flex-direction: column; }
.p-return { flex: 1 0 auto; grid-template-columns: minmax(99px,1.75fr) repeat(3,minmax(32px,.67fr)) minmax(65px,1.2fr); border-left: 1px solid var(--line); }
.p-return + .p-return { border-top: 1px solid #e7edf5; }
:is(.p-mat,.p-return) > :is(span,b) { min-width: 0; padding: 5px 6px; }
.p-mat > span:nth-of-type(-n+2), .p-return > span:first-of-type { text-align: left; }
.p-head { background: #f7f9fc; color: #516681; }
.p-head :is(.p-mat,.p-return) { font-size: 12px; }
.p-head strong { grid-column: span 5; padding: 7px 0; text-align: center; background: #f2effc; color: #6046ac; }
.p-head .p-out { grid-column: span 4; background: #edf5ff; color: #145bbf; }
.p-head .p-ledger { grid-column: span 3; background: #e8f7f3; color: #087567; }
.p-head .p-mat span:first-of-type { padding-left: 33px; }
.pid { display: flex; align-items: center; gap: 5px; }
code { min-width: 0; font: 500 1em/1.4 Consolas, Menlo, monospace; }
.current .pid code { font-weight: 600; color: var(--track); }
small { font-size: 12px; font-weight: 400; color: #516681; }
.p-mat small, .p-return b small { display: block; }
.p-doc { color: #145bbf; }
button:disabled .p-doc { color: #516681; }
.tag { display: inline-block; padding: 1px 4px; border-radius: 4px; font-size: 12px; color: #087567; background: #e8f7f3; }
.tag.using { background: #edf5ff; color: #145bbf; }
.p-warn { background: #fff3e78c; }
.p-warn .tag { color: #ac4108; background: #fff0df; }
.bad { color: #ac4108; font-weight: 600; }
.empty { text-align: center; padding: 14px; color: #516681; }
@container (max-width: 850px) {
  :is(.p-mat,.p-return) > :is(span,b) { padding-inline: 4px; }
  .p-head .p-mat span:first-of-type { padding-left: 26px; }
  .p-mat, .p-return { font-size: 12px; }
  .pid :deep(.material-mark) { min-width: 19px; height: 20px; font-size: 11px; }
  .pid { gap: 3px; }
  .tag { font-size: 11.5px; padding-inline: 3px; }
}
@container (max-width: 665px) {
  .p-group { grid-template-columns: minmax(0,1fr); }
  .p-group + .p-group { border-top-width: 2px; }
  .p-return { border-left: 0; border-top: 1px solid #e7edf5; grid-template-columns: minmax(96px,1.9fr) repeat(3,minmax(29px,.65fr)) minmax(59px,1fr); }
  .p-mat { grid-template-columns: minmax(73px,1.55fr) minmax(56px,1.05fr) repeat(5,minmax(25px,.62fr)); }
  .p-head strong { display: none; }
  .p-head .p-mat { background: #edf5ff; color: #145bbf; min-height: 32px; }
  .p-head .p-return { background: #f2effc; color: #6046ac; min-height: 32px; }
}
@container (max-width: 370px) {
  :is(.p-mat,.p-return) > :is(span,b) { padding-inline: 2px; }
  .p-head :is(.p-mat,.p-return), code, small { font-size: 11px; }
}
@container (max-width: 270px) {
  .p-mat { grid-template-columns: minmax(0,1.55fr) minmax(0,1.05fr) repeat(5,minmax(0,.62fr)); }
  .p-return { grid-template-columns: minmax(0,1.9fr) repeat(3,minmax(0,.65fr)) minmax(0,1.3fr); }
  .p-head .p-mat span:first-of-type { padding-left: 2px; }
  .pid { flex-direction: column; }
}
</style>
