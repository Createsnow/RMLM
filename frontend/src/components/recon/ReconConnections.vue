<script setup>
import { computed, onActivated, onBeforeUnmount, onDeactivated, onMounted, ref, shallowRef, watch } from 'vue'
import { hasPerm } from '../../store'
import { erpLink, linkTagType } from '../../utils/reconMaterials'
import { isIssue, qtyDiff, sourceLabel } from '../../utils/reconCompare'

const props = defineProps({
  row: { type: Object, required: true },
  items: { type: Array, required: true },
  groups: { type: Array, required: true },
  activeIndex: Number
})
const emit = defineEmits(['select', 'review', 'open-material'])
const filtered = computed(() => props.items.length < props.row.materials.length)
const different = diff => diff !== null && diff !== '0'
const quantity = value => value == null || value === '' ? '—' : value
const refKey = r => r.doc_id + '-' + r.line_no
const missing = computed(() => {
  const linked = new Set(props.groups.flatMap(doc => doc.lines.map(line => refKey(line.ref))))
  return props.items.flatMap(({ material, index }) => {
    const refs = material.in_refs || []
    if (!refs.length) return [{ material, index, key: 'missing-' + index }]
    // 缺单头的快照仅展示分录，不借用别的退库单打开详情。
    return refs.filter(r => !linked.has(refKey(r))).map(r => ({ material, index, r, key: refKey(r) }))
  })
})
const outputs = computed(() => props.items.map(({ material: m, index }) => ({
  m, index,
  lines: m.out_line_nos || [],
  issue: isIssue(m),
  bindingDiff: qtyDiff(m.out_qty, m.bound_qty),
  returnDiff: qtyDiff(m.in_qty, m.allocated_qty)
})))

// 退库分录的计入量与核销到本单的量可比较。跨单时不能用原单行量计算本单差额。
function describeLine(line) {
  const { material, ref } = line
  const source = sourceLabel(material, ref)
  const diff = qtyDiff(ref.qty, ref.allocated_qty)
  const ambiguous = !material.in_out_doc || !ref.src_matched || material.out_line_nos?.length !== 1
  let warning = ''
  if (ref.erp_approved === false) warning = '未审/作废'
  else if (!material.in_out_doc || !ref.src_matched) warning = source
  else if (diff === null) warning = '数量缺失'
  else if (different(diff)) warning = '差 ' + diff
  return { line, source, ambiguous, warning, diff }
}
const bills = computed(() => {
  // 单头使用接口对本出库单的完整汇总。筛选后仍按全量分录判断单位。
  const units = new Map()
  for (const m of props.row.materials) {
    for (const r of m.in_refs || []) {
      if (!units.has(r.doc_id)) units.set(r.doc_id, new Set())
      units.get(r.doc_id).add(m.unit?.trim())
    }
  }
  return props.groups.map(doc => ({
    doc, rows: doc.lines.map(describeLine), mixed: units.get(doc.doc_id)?.size > 1
  }))
})

const hover = ref(null)
const focus = ref(null)
const preview = computed(() => hover.value ?? focus.value)
const highlight = computed(() => preview.value ?? props.activeIndex)
function emphasis(index) {
  return {
    current: index === props.activeIndex,
    highlighted: index === highlight.value,
    dim: preview.value != null && preview.value !== index
  }
}
function point(event, index) {
  if (event.pointerType !== 'touch') hover.value = index
}
function select(index) {
  if (!window.getSelection()?.toString()) emit('select', index)
}
function openLine(doc, line, trigger) {
  emit('select', line.index)
  emit('open-material', { row: props.row, doc, line, trigger })
}

// 按每个物料在原单中的 index 相连，过滤后仍用原下标。同料多行只有合计，不推断逐行分摊。
const flow = ref(null)
const wires = ref(null)
const edges = shallowRef([])
const orderedEdges = computed(() => {
  const normal = [], active = []
  for (const edge of edges.value) {
    if (edge.index === highlight.value) active.push(edge)
    else normal.push(edge)
  }
  return normal.concat(active)
})

let observer
let frame = 0
let mounted = false
function measure() {
  frame = 0
  const svg = wires.value
  if (!svg?.clientWidth) {
    edges.value = []
    return
  }
  const bounds = svg.getBoundingClientRect()
  const starts = new Map()
  for (const node of flow.value.querySelectorAll('[data-material-index]')) {
    const rect = node.getBoundingClientRect()
    starts.set(Number(node.dataset.materialIndex), { x: rect.right - bounds.left, y: rect.top + rect.height / 2 - bounds.top })
  }
  const next = []
  for (const node of flow.value.querySelectorAll('[data-end]')) {
    const index = Number(node.dataset.end)
    const start = starts.get(index)
    if (!start) continue
    const { x, y } = start
    const rect = node.getBoundingClientRect()
    const u = rect.left - bounds.left
    const v = rect.top + rect.height / 2 - bounds.top
    const bend = (u - x) * 0.48
    next.push({
      index, x, y, u, v, key: node.dataset.key,
      alert: node.classList.contains('alert'),
      dashed: node.classList.contains('ambiguous'),
      path: `M${x},${y} C${x + bend},${y} ${u - bend},${v} ${u},${v}`
    })
  }
  edges.value = next
}

function schedule() {
  if (mounted && !frame) frame = requestAnimationFrame(measure)
}
function observe() {
  if (!mounted) return
  observer?.disconnect()
  // 字体、长单号或小数换行可能只改变内部行高，图的总高不一定改变。
  if (observer) {
    observer.observe(flow.value)
    for (const node of flow.value.querySelectorAll('[data-material-index], [data-end], .bill-head, .bank-title')) {
      observer.observe(node)
    }
  }
  schedule()
}
function start() {
  if (mounted) return
  mounted = true
  if (typeof ResizeObserver !== 'undefined') observer = new ResizeObserver(schedule)
  else window.addEventListener('resize', schedule)
  observe()
}
function stop() {
  mounted = false
  observer?.disconnect()
  window.removeEventListener('resize', schedule)
  cancelAnimationFrame(frame)
  frame = 0
  hover.value = focus.value = null
}
onMounted(start)
onActivated(start)
onDeactivated(stop)
onBeforeUnmount(stop)
watch([() => props.items, bills], () => {
  hover.value = focus.value = null
  observe()
}, { flush: 'post' })
</script>

<template>
  <div class="connections" @click.stop>
    <div ref="flow" class="flow">
      <svg ref="wires" class="wires" aria-hidden="true">
        <g v-for="edge in orderedEdges" :key="edge.key" :class="[emphasis(edge.index), { alert: edge.alert }]">
          <path :d="edge.path" class="halo" />
          <path :d="edge.path" :stroke-dasharray="edge.dashed ? '5 4' : null" />
          <circle :cx="edge.x" :cy="edge.y" :r="edge.index === highlight ? 3.8 : 2.6" />
          <circle :cx="edge.u" :cy="edge.v" :r="edge.index === highlight ? 3.8 : 2.6" />
        </g>
      </svg>
      <div class="bank">
        <div class="bank-title">
          <strong>金蝶出库 <code>{{ row.erp_doc_no }}</code></strong>
          <span>{{ items.length }} 种物料</span>
        </div>
        <div class="outnodes">
          <div v-for="{ m, index, lines, issue, bindingDiff, returnDiff } in outputs" :key="index" class="outnode" :data-material-index="index"
            :class="[emphasis(index), { alert: issue, absent: !m.in_out_doc }]"
            @pointerenter="point($event, index)" @pointerleave="hover = null"
            @focusin="focus = index" @focusout="focus = null"
            @click.stop="select(index)">
            <div class="identity">
              <button type="button" class="line-no" :aria-pressed="index === activeIndex"
                :aria-label="'选中物料 ' + (m.material_name || m.material_code || index + 1)" @click.stop="emit('select', index)">
                {{ lines.length ? '#' + lines.join('、#') : m.in_out_doc ? '—' : '无出库行' }}
              </button>
              <div>
                <button type="button" class="review" title="逐料复核" @click.stop="emit('review', index)">
                  {{ m.material_name || '未填写名称' }}
                </button>
                <div class="code">{{ m.material_code }} <span>{{ m.unit }}</span></div>
              </div>
            </div>
            <div class="mini">
              <span>绑定 <b :class="{ bad: m.in_out_doc && different(bindingDiff) }">{{ m.in_out_doc ? quantity(m.bound_qty) : '—' }}</b></span>
              <span>耗用 <b>{{ m.in_out_doc ? quantity(m.consumed_qty) : '—' }}</b></span>
              <span>计入 <b>{{ quantity(m.in_qty) }}</b></span>
              <span>核销 <b :class="{ bad: different(returnDiff) }">{{ quantity(m.allocated_qty) }}</b></span>
            </div>
            <div class="amount">
              <span v-if="m.in_out_doc">{{ lines.length > 1 ? '合计出库' : '出库' }} <b>{{ quantity(m.out_qty) }}</b></span>
              <span v-else>未找到出库物料</span>
              <span :class="issue ? 'bad' : m.status === 'IN_USE' ? 'using' : 'ok'">
                {{ m.status === 'IN_USE' ? '在制 ' + quantity(m.balance_qty) : m.status_name }}
              </span>
            </div>
            <div class="direct">
              <span v-for="r in m.in_refs" :key="refKey(r)">
                {{ r.doc_no }} #{{ r.line_no }} · 计入 {{ quantity(r.qty) }} / 核销 {{ quantity(r.allocated_qty) }}
              </span>
              <span v-if="!m.in_refs?.length">无关联退库行 · 结存 {{ quantity(m.balance_qty) }}</span>
            </div>
          </div>
        </div>
      </div>
      <div class="middle">按物料对应</div>
      <div class="bank">
        <div class="bank-title columns">
          <strong>关联退库单 · {{ bills.length }} 张</strong><span>计入</span><span>核销</span><span>核查</span>
        </div>
        <div v-for="{ doc, rows, mixed } in bills" :key="doc.doc_id" class="bill">
          <div class="bill-head">
            <div class="bill-info">
              <router-link v-if="hasPerm('erp:view')" :to="erpLink(doc.doc_no)" title="查看退库原单" @click.stop>
                <code>{{ doc.doc_no }}</code>
              </router-link>
              <code v-else>{{ doc.doc_no }}</code>
              <span>{{ doc.doc_date }}</span>
              <el-tag size="small" effect="plain" :type="linkTagType(doc.link_status)">{{ doc.link_status_name }}</el-tag>
            </div>
            <div class="bill-totals">
              <span v-if="mixed">含不同单位，按行核对</span>
              <template v-else>
                <span v-if="filtered">筛选前合计</span>
                <span>计入 <b>{{ quantity(doc.qty) }}</b></span>
                <span>核销 <b>{{ quantity(doc.allocated_qty) }}</b></span>
                <span :class="{ bad: +doc.unallocated_qty > 0 }">待核销 <b>{{ quantity(doc.unallocated_qty) }}</b></span>
              </template>
            </div>
          </div>
          <button v-for="{ line, source, ambiguous, warning, diff } in rows" :key="line.ref.line_no"
            type="button" class="retrow columns" :data-end="line.index" :data-key="refKey(line.ref)"
            :class="[emphasis(line.index), { alert: warning, ambiguous }]" aria-haspopup="dialog"
            :title="'查看物料详情 · ' + doc.doc_no + ' #' + line.ref.line_no"
            @pointerenter="point($event, line.index)" @pointerleave="hover = null"
            @focus="focus = line.index" @blur="focus = null" @click.stop="openLine(doc, line, $event.currentTarget)">
            <span class="identity">
              <span class="line-no">#{{ line.ref.line_no }}</span>
              <span class="ret-info">
                <b>{{ line.material.material_name }}</b>
                <span class="code">{{ line.material.material_code }}</span>
                <span>{{ line.material.unit }}</span>
                <span v-if="source !== warning" class="source">{{ source }}</span>
              </span>
            </span>
            <b>{{ quantity(line.ref.qty) }}</b>
            <b :class="{ bad: different(diff) }">{{ quantity(line.ref.allocated_qty) }}</b>
            <span class="result" :class="{ bad: warning }">{{ warning || '✓ 一致' }}</span>
          </button>
        </div>
        <button v-for="{ material: m, index, r, key } in missing" :key="key"
          type="button" class="missing ambiguous" :data-end="index" :data-key="key"
          :class="[emphasis(index), { alert: r || isIssue(m) }]" :aria-pressed="index === activeIndex"
          @pointerenter="point($event, index)" @pointerleave="hover = null"
          @focus="focus = index" @blur="focus = null" @click.stop="emit('select', index)">
          <template v-if="r">
            <span>{{ m.material_name }} · {{ r.doc_no }} #{{ r.line_no }} · 单头缺失</span>
            <span>计入 {{ quantity(r.qty) }} · 核销 {{ quantity(r.allocated_qty) }} {{ m.unit }}</span>
          </template>
          <template v-else>
            <span>{{ m.material_name }} · 无退库行</span>
            <span>耗用 {{ quantity(m.consumed_qty) }} · 结存 {{ quantity(m.balance_qty) }} {{ m.unit }}</span>
          </template>
        </button>
      </div>
    </div>
    <div class="legend">
      <span>选中对应行</span><span>差异行</span><span class="dashes">未定位到唯一出库行</span>
      <span class="formula">退库差额 = 计入本单 − 本单核销</span>
    </div>
  </div>
</template>

<style scoped>
.connections {
  container-type: inline-size;
  color: var(--ink);
  font-size: 13px;
  line-height: 1.5;
  font-variant-numeric: tabular-nums;
  overflow-wrap: anywhere;
  --sub: #536a84;
  --issue: #ba421b;
}
.flow {
  position: relative;
  isolation: isolate;
  display: grid;
  grid-template-columns: 39% 1fr 46%;
  padding: 14px 16px 16px;
  background: var(--surface);
}
.wires { position: absolute; inset: 0; width: 100%; height: 100%; pointer-events: none; z-index: 1; }
.wires g { color: #a7bbd5; stroke-width: 1.55; }
.wires circle { fill: currentColor; }
.wires .alert { color: #e56d26; stroke-width: 2; }
.wires .highlighted { stroke-width: 2.6; }
.wires .highlighted:not(.alert), .wires .highlighted circle:first-of-type { color: #256ae2; }
.wires path { stroke: currentColor; fill: none; }
.wires path.halo { stroke: white; stroke-width: 5; }
.wires .dim { opacity: .24; }
.bank, .outnodes { display: flex; flex-direction: column; min-width: 0; gap: 8px; }
.outnodes { flex: 1; }
.middle { text-align: center; color: var(--sub); font-size: 12px; padding-top: 2px; }
.bank-title, .bill-head, .bill-info, .bill-totals, .ret-info, .legend, .missing {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px 10px;
  font-size: 12px;
  color: var(--sub);
}
.bank-title, .bill-head, .missing { justify-content: space-between; }
.bank-title strong { font-size: 13px; color: var(--ink); text-align: left; }
code { color: var(--brand); font: 600 13px Consolas, Menlo, monospace; }
.code { color: var(--sub); font: 12px/1.5 Consolas, Menlo, monospace; }
.code span { margin-left: 4px; font-family: inherit; }
.connections button { border: 0; padding: 0; color: inherit; background: none; font: inherit; text-align: left; cursor: pointer; }
.connections button:focus-visible { outline: 2px solid var(--brand); outline-offset: -2px; }
.outnode, .bill { border: 1px solid #dce5f1; border-radius: 8px; }
.outnode {
  display: grid;
  flex: 1 0 auto;
  grid-template-columns: minmax(0, 1fr) minmax(112px, 32%) minmax(75px, 22%);
  align-items: center;
  gap: 6px 14px;
  min-height: 65px;
  padding: 8px 12px;
  cursor: pointer;
}
.identity { display: flex; align-items: center; gap: 8px; min-width: 0; text-align: left; }
.identity > * { min-width: 0; }
.identity .line-no {
  flex: none;
  max-width: 36%;
  font-size: 12px;
  text-align: center;
  border: 1px solid #dbe5f1;
  background: var(--surface-sub);
  border-radius: 5px;
  color: #486588;
  padding: 1px 5px;
}
.identity .review { max-width: 100%; font-size: 14px; font-weight: 600; }
.identity button:hover { color: var(--brand); text-decoration: underline; }
.mini { display: grid; grid-template-columns: 1fr 1fr; gap: 2px 12px; font-size: 12px; color: var(--sub); }
.mini span { display: flex; justify-content: space-between; gap: 5px; }
.mini b:not(.bad), .amount b { color: #30445e; }
.amount { display: grid; color: var(--sub); font-size: 12px; text-align: right; }
.amount b { font-size: 17px; }
.ok { color: #047a69; }
.using { color: var(--brand); }
.bad { color: var(--issue); }
.bill { overflow: hidden; }
.bill-head { padding: 6px 12px; background: #f1f6fc; }
.bill-info { gap: 4px 7px; }
.bill-info > code { color: #215695; }
.bill-totals { margin-left: auto; }
.columns, button.columns {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 13% 13% 20%;
  gap: 5px;
  align-items: center;
  text-align: right;
  width: 100%;
  padding-inline: 12px;
}
button.retrow { min-height: 40px; padding-block: 7px; border-top: 1px solid #edf1f6; }
.retrow > b { font-size: 14px; font-weight: 600; }
.ret-info { gap: 1px 7px; }
.ret-info b { color: var(--ink); font-size: 13px; }
.source { padding-left: 6px; border-left: 1px solid #d2deed; }
.result { justify-self: end; font-size: 12px; color: #047a69; background: #e9f8f3; border-radius: 5px; padding: 2px 7px; }
.result.bad { color: var(--issue); background: #fff0e2; }
button.missing { padding: 7px 12px; border: 1px dashed #cbd8e8; border-radius: 7px; background: var(--surface-sub); }
.missing span:last-child { color: var(--sub); font-size: 12px; }
.outnode.alert, button.alert { background: #fffbf6; }
.outnode.absent { border: 1px dashed #da8148; }
.outnode.highlighted, button.highlighted { background: #edf5ff; box-shadow: inset 0 0 0 1px #72a8fa; border-color: transparent; }
.outnode.highlighted.alert, button.highlighted.alert { background: #fff5e8; box-shadow: inset 0 0 0 1px #eeac66; }
.outnode.dim, button.dim { opacity: .55; }
.legend { padding: 8px 16px; gap: 5px 14px; background: #f6f9fc; }
.legend span::before { content: ''; display: inline-block; width: 8px; height: 8px; margin-right: 6px; border-radius: 50%; background: var(--brand); }
.legend span:nth-child(2)::before { background: #d75f1c; }
.legend .dashes::before { width: 16px; height: 4px; border-radius: 0; border-top: 1px dashed; background: transparent; }
.formula { margin-left: auto; }
.legend .formula::before { display: none; }
.direct { display: none; }
@container (max-width: 1190px) {
  .outnode { padding-inline: 8px; column-gap: 8px; }
  .mini { column-gap: 8px; }
  .flow { grid-template-columns: 39% 1fr 49%; padding: 12px; }
  .columns, button.columns { padding-inline: 8px; }
  .bill-head { padding-inline: 8px; }
}
@container (max-width: 1030px) {
  .flow { grid-template-columns: 37% 1fr 53%; }
  .outnode { grid-template-columns: minmax(0, 1fr) minmax(75px, 32%); }
  .mini { display: none; }
  .result { padding: 2px 4px; }
  .amount b { font-size: 15px; }
}
@container (max-width: 740px) {
  .flow { display: flex; flex-direction: column; gap: 12px; padding: 10px; }
  .wires, .middle, .legend .dashes { display: none; }
  .outnodes { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .outnode { grid-template-columns: 1fr; align-content: start; gap: 4px; }
  .identity .review { font-size: 13px; }
  .amount { display: flex; align-items: center; justify-content: space-between; gap: 4px; flex-wrap: wrap; }
  .direct { display: grid; gap: 3px; color: #35567e; font-size: 12px; }
  .bill-totals { margin-left: 0; }
  .legend { padding-inline: 10px; }
}
@container (max-width: 480px) {
  .outnodes { grid-template-columns: 1fr; }
  .columns, button.columns { grid-template-columns: minmax(0, 1fr) 14% 14% 22%; gap: 3px; padding-inline: 6px; }
  .retrow .identity { flex-wrap: wrap; gap: 3px; }
  .retrow .line-no { max-width: 100%; }
  .retrow > b { font-size: 13px; }
  .ret-info { gap: 1px 4px; }
  .bank-title strong { font-size: 12px; }
}
</style>
