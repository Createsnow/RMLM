<script setup>
import { computed, onActivated, onBeforeUnmount, onDeactivated, onMounted, ref, shallowRef, watch } from 'vue'
import { Box, RefreshLeft } from '@element-plus/icons-vue'
import { hasPerm } from '../../store'
import { erpLink, linkTagType } from '../../utils/reconMaterials'
import { isIssue, materialColor, materialMark, qtyDiff, returnWarning, sourceLabel } from '../../utils/reconCompare'
import ReconMaterialMark from './ReconMaterialMark.vue'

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
  const diff = qtyDiff(ref.qty, ref.allocated_qty)
  const ambiguous = !material.in_out_doc || !ref.src_matched || material.out_line_nos?.length !== 1
  const source = sourceLabel(material, ref)
  return { line, source, ambiguous, warning: returnWarning(material, ref), diff }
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
// 悬停或键盘焦点只预览连线，已选物料及下方依据保持一致。
function emphasis(index) {
  return {
    current: index === props.activeIndex,
    highlighted: index === preview.value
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
    if (edge.index === props.activeIndex) active.push(edge)
    else normal.push(edge)
  }
  return normal.concat(active)
})
const activeMark = computed(() => materialMark(props.activeIndex))
const markWidth = computed(() => Math.max(18, 9 * activeMark.value.length + 6))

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
        <g v-for="edge in orderedEdges" :key="edge.key" class="wire" :style="{ color: materialColor(edge.index) }"
          :class="[emphasis(edge.index), { alert: edge.alert }]">
          <path :d="edge.path" class="halo" />
          <path :d="edge.path" :stroke-dasharray="edge.dashed ? '5 4' : null" />
          <circle :cx="edge.x" :cy="edge.y" :r="edge.index === activeIndex ? 3.8 : 2.6" />
          <circle :cx="edge.u" :cy="edge.v" :r="edge.index === activeIndex ? 3.8 : 2.6" />
        </g>
        <!-- 标记最后绘制，避免交叉连线遮住字母或异常符号。 -->
        <template v-for="edge in edges" :key="'mark-' + edge.key">
          <g v-if="edge.index === activeIndex && edge.u - edge.x > markWidth + 44" class="wire-mark"
            :style="{ color: materialColor(edge.index) }"
            :transform="'translate(' + (edge.x + edge.u) / 2 + ' ' + (edge.y + edge.v) / 2 + ')'">
            <rect :x="-markWidth / 2" y="-9" :width="markWidth" height="18" rx="5" />
            <text y="4.5">{{ activeMark }}</text>
          </g>
          <g v-if="edge.alert" class="wire-alert" :transform="'translate(' + (edge.u - 14) + ' ' + edge.v + ')'">
            <circle r="8.5" /><text y="4.5">!</text>
          </g>
        </template>
      </svg>
      <div class="bank outgoing">
        <div class="bank-title">
          <strong><el-icon><Box /></el-icon>金蝶出库 <code>{{ row.erp_doc_no }}</code></strong>
          <span>{{ items.length }} 种物料</span>
        </div>
        <div class="outnodes">
          <div v-for="{ m, index, lines, issue, bindingDiff, returnDiff } in outputs" :key="index" class="outnode" :data-material-index="index"
            :style="{ '--track': materialColor(index) }"
            :class="[emphasis(index), { alert: issue, absent: !m.in_out_doc }]"
            @pointerenter="point($event, index)" @pointerleave="hover = null"
            @focusin="focus = index" @focusout="focus = null"
            @click.stop="select(index)">
            <div class="identity">
              <button type="button" class="pick" :aria-pressed="index === activeIndex"
                :aria-label="'选中物料 ' + materialMark(index) + ' ' + (m.material_name || m.material_code || index + 1)"
                @click.stop="emit('select', index)">
                <ReconMaterialMark :index="index" :active="index === activeIndex" />
              </button>
              <div>
                <div class="name-row">
                  <button type="button" class="review" title="逐料复核" @click.stop="emit('review', index)">
                    {{ m.material_name || '未填写名称' }}
                  </button>
                  <span v-if="lines.length" class="line-no">出<span class="long-label">库行</span> {{ lines.join('、') }}</span>
                  <span v-else class="line-no">{{ m.in_out_doc ? '—' : '无出库行' }}</span>
                </div>
                <div class="code">{{ m.material_code }} <span v-if="m.unit">· {{ m.unit }}</span></div>
              </div>
            </div>
            <div class="mini">
              <span>绑定 <b :class="{ bad: m.in_out_doc && different(bindingDiff) }">{{ m.in_out_doc ? quantity(m.bound_qty) : '—' }}</b></span>
              <span>耗用 <b>{{ m.in_out_doc ? quantity(m.consumed_qty) : '—' }}</b></span>
              <span>计入 <b>{{ quantity(m.in_qty) }}</b></span>
              <span>核销 <b :class="{ bad: different(returnDiff) }">{{ quantity(m.allocated_qty) }}</b></span>
            </div>
            <div class="amount">
              <span v-if="m.in_out_doc">{{ lines.length > 1 ? '合计出库' : '出库' }} <b>{{ quantity(m.out_qty) }}</b> {{ m.unit }}</span>
              <span v-else>未找到出库物料</span>
              <span class="status" :class="issue ? 'bad' : m.status === 'IN_USE' ? 'using' : 'ok'">
                {{ m.status === 'IN_USE' ? '在制 ' + quantity(m.balance_qty) + ' ' + (m.unit || '') : m.status_name }}
              </span>
            </div>
            <div class="direct">
              <span v-for="r in m.in_refs" :key="refKey(r)">
                {{ r.doc_no }} 退库行 {{ r.line_no }} · 计入 {{ quantity(r.qty) }} / 核销 {{ quantity(r.allocated_qty) }}
              </span>
              <span v-if="!m.in_refs?.length">无关联退库行 · 结存 {{ quantity(m.balance_qty) }}</span>
            </div>
          </div>
        </div>
      </div>
      <div class="middle">按物料对应</div>
      <div class="bank incoming">
        <div class="bank-title columns">
          <strong><el-icon><RefreshLeft /></el-icon>关联退库单 · {{ bills.length }} 张</strong>
          <span>计入<span class="scope">本单</span></span><span><span class="scope">本单</span>核销</span><span>核查</span>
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
                <span>{{ filtered ? '筛选前小计' : '退库单小计' }}</span>
                <span>计入 <b>{{ quantity(doc.qty) }}</b></span>
                <span>核销 <b>{{ quantity(doc.allocated_qty) }}</b></span>
                <span :class="{ bad: +doc.unallocated_qty > 0 }">待核销 <b>{{ quantity(doc.unallocated_qty) }}</b></span>
              </template>
            </div>
          </div>
          <button v-for="{ line, source, ambiguous, warning, diff } in rows" :key="line.ref.line_no"
            type="button" class="retrow columns" :data-end="line.index" :data-key="refKey(line.ref)"
            :style="{ '--track': materialColor(line.index) }"
            :class="[emphasis(line.index), { alert: warning, ambiguous }]" aria-haspopup="dialog"
            :title="'查看物料详情 · ' + doc.doc_no + ' #' + line.ref.line_no"
            @pointerenter="point($event, line.index)" @pointerleave="hover = null"
            @focus="focus = line.index" @blur="focus = null" @click.stop="openLine(doc, line, $event.currentTarget)">
            <span class="identity">
              <ReconMaterialMark :index="line.index" :active="line.index === activeIndex" />
              <span>
                <span class="name-row">
                  <b>{{ line.material.material_name }}</b>
                  <span class="line-no">退<span class="long-label">库行</span> {{ line.ref.line_no }}</span>
                </span>
                <span class="ret-info">
                  <span class="code">{{ line.material.material_code }} <span v-if="line.material.unit">· {{ line.material.unit }}</span></span>
                  <span v-if="source !== warning" :class="{ bad: line.ref.src_matched === false }">· {{ source }}</span>
                </span>
              </span>
            </span>
            <b>{{ quantity(line.ref.qty) }}</b>
            <b :class="{ bad: different(diff) }">{{ quantity(line.ref.allocated_qty) }}</b>
            <span class="result" :class="{ bad: warning }">{{ warning || '✓ 一致' }}</span>
          </button>
        </div>
        <button v-for="{ material: m, index, r, key } in missing" :key="key"
          type="button" class="missing ambiguous" :data-end="index" :data-key="key"
          :style="{ '--track': materialColor(index) }"
          :class="[emphasis(index), { alert: r || isIssue(m) }]" :aria-pressed="index === activeIndex"
          @pointerenter="point($event, index)" @pointerleave="hover = null"
          @focus="focus = index" @blur="focus = null" @click.stop="emit('select', index)">
          <span class="identity">
            <ReconMaterialMark :index="index" :active="index === activeIndex" />
            <b>{{ m.material_name }}</b>
            <span v-if="r" class="bad">{{ r.doc_no }} 退库行 {{ r.line_no }} · 单头缺失</span>
            <span v-else>无退库行</span>
          </span>
          <span v-if="r">计入 {{ quantity(r.qty) }} · 核销 {{ quantity(r.allocated_qty) }} {{ m.unit }}</span>
          <span v-else>耗用 {{ quantity(m.consumed_qty) }} · 结存 {{ quantity(m.balance_qty) }} {{ m.unit }}</span>
        </button>
      </div>
    </div>
    <div class="legend">
      <span><b>A</b>同字母为同一物料</span><span><b class="notice">!</b>异常分录</span>
      <span class="dashes">未定位到唯一出库行</span>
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
  --sub: #516681;
  --issue: #ac4108;
  --return: #6046ac;
}
.flow {
  position: relative;
  isolation: isolate;
  display: grid;
  grid-template-columns: 39% 1fr 46%;
  background: var(--surface);
}
.wires { position: absolute; inset: 0; width: 100%; height: 100%; pointer-events: none; z-index: 1; }
.wire { opacity: .65; stroke-width: 1.5; }
.wire.alert { opacity: .95; stroke-width: 2; }
.wire.highlighted, .wire.current { opacity: 1; stroke-width: 3; }
.wire circle, .wire-mark text { fill: currentColor; }
.wire path { stroke: currentColor; fill: none; }
.wire path.halo { stroke: var(--surface); stroke-width: 6; }
.wires text { font: 700 13px Arial, sans-serif; text-anchor: middle; }
.wire-mark rect { stroke: currentColor; fill: var(--surface); stroke-width: 1.5; }
.wire-alert circle { fill: var(--issue); stroke: var(--surface); stroke-width: 1.5; }
.wire-alert text { fill: white; }

.bank, .outnodes { display: flex; flex-direction: column; min-width: 0; gap: 8px; }
.outnodes { flex: 1; }
.middle { text-align: center; color: var(--sub); font-size: 12px; padding-top: 9px; }
.bank-title, .bill-head, .bill-info, .bill-totals, .ret-info, .legend, .missing {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px 9px;
  font-size: 12px;
  color: var(--sub);
}
.bank-title, .bill-head, .missing { justify-content: space-between; }
.bank-title { min-height: 36px; padding: 6px 10px; border-radius: 6px; box-shadow: inset 3px 0 currentColor; }
.outgoing .bank-title { color: #145bbf; background: #edf5ff; }
.incoming .bank-title { color: var(--return); background: #f2effc; }
.bank-title strong { display: flex; align-items: center; flex-wrap: wrap; gap: 2px 6px; font-size: 14px; text-align: left; }
code { font: 600 14px Consolas, Menlo, monospace; color: inherit; }
.code { color: var(--sub); font: 12px/1.5 Consolas, Menlo, monospace; }
.code span { font-family: inherit; }
.connections button { border: 0; padding: 0; color: inherit; background: none; font: inherit; text-align: left; cursor: pointer; }
.connections button:focus-visible { outline: 2px solid var(--brand); outline-offset: -2px; }
.outnode, .bill { border: 1px solid #d8e1ed; border-radius: 7px; }
.outnode {
  display: grid;
  flex: 1 0 auto;
  grid-template-columns: minmax(0, 1fr) minmax(117px, 32%) minmax(89px, 21%);
  align-items: center;
  gap: 6px 10px;
  min-height: 65px;
  padding: 9px 11px;
  cursor: pointer;
}
.identity { display: flex; align-items: center; gap: 9px; min-width: 0; text-align: left; }
.identity > :last-child { min-width: 0; }
.identity .pick { flex: none; border-radius: 6px; }
.pick .material-mark { min-width: 26px; height: 26px; font-size: 14px; }
.name-row { display: flex; align-items: center; flex-wrap: wrap; gap: 3px 7px; margin-bottom: 2px; }
.name-row .line-no { font-size: 12px; color: var(--sub); border-left: 1px solid #d8e1ed; padding-left: 6px; line-height: 1.2; }
.identity .review { max-width: 100%; font-size: 14px; font-weight: 600; }
.identity .review:hover { color: var(--brand); text-decoration: underline; }
.mini { display: grid; grid-template-columns: repeat(2,minmax(0,1fr)); gap: 3px 12px; font-size: 12px; color: var(--sub); }
.mini span { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: baseline; gap: 1px 4px; }
.mini b { font-size: 13px; }
.mini b:not(.bad), .amount b { color: var(--ink); }
.amount { display: grid; justify-items: end; gap: 4px; color: var(--sub); font-size: 12px; text-align: right; }
.amount b { font-size: 19px; line-height: 1.15; }
.bad { color: var(--issue); }
.result, .status { padding: 2px 6px; border-radius: 4px; font-size: 12px; }
.result, .status.ok { color: #087567; background: #e8f7f3; }
.status.bad { background: #ffe6cf; }
.status.using { color: var(--brand); background: var(--brand-soft); }
.bill { overflow: hidden; border-color: #dfd8f4; }
.bill-head { padding: 7px 10px; background: #f7f5fd; }
.bill-info { gap: 4px 7px; }
.bill-info code { color: var(--return); }
.bill-info :deep(.el-tag--success) { --el-tag-text-color: #087567; --el-tag-bg-color: #e8f7f3; }
.bill-info :deep(.el-tag--danger), .bill-info :deep(.el-tag--warning) {
  --el-tag-text-color: var(--issue);
  --el-tag-bg-color: #ffead6;
}
.bill-totals { margin-left: auto; gap: 2px 11px; }
.bill-totals b { font-size: 13px; margin-left: 2px; }
.bill-totals span:not(.bad) b { color: var(--ink); }
.columns, button.columns {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 13% 13% 20%;
  gap: 5px;
  align-items: center;
  text-align: right;
  width: 100%;
  padding-inline: 10px;
}
button.retrow { min-height: 53px; padding-block: 6px; border-top: 1px solid #edf1f6; }
.retrow > b { font-size: 15px; font-weight: 600; }
.ret-info { gap: 1px 6px; }
.result { justify-self: end; text-align: center; }
.result.bad { background: #b4490b; color: white; font-weight: 600; }
button.missing { padding: 7px 10px; border: 1px dashed #99b1cc; border-radius: 6px; background: #f5f8fc; color: var(--sub); font-size: 12px; }
.missing .identity { flex-wrap: wrap; }
.missing b { color: var(--ink); font-size: 13px; }

.outnode.alert, button.alert { background: #fff8f1; border-color: #f2c8af; }
.outnode.absent { border: 1px dashed #da8148; }
.outnode.current, button.current {
  border-color: transparent;
  background: color-mix(in srgb, var(--track) 8%, white);
  box-shadow: inset 4px 0 var(--track), inset 0 0 0 1px var(--track);
}
button.current.alert { background: #fff6ec; }
.highlighted:not(.wire, .current, :focus-visible) { outline: 1px dashed var(--track); outline-offset: -2px; }
.legend { padding-top: 9px; gap: 5px 14px; }
.legend span { display: inline-flex; align-items: center; gap: 6px; }
.legend b { width: 16px; text-align: center; font: bold 12px/16px Arial, sans-serif; color: var(--brand); background: var(--brand-soft); border-radius: 3px; }
.legend .notice { color: white; background: var(--issue); border-radius: 50%; }
.legend .dashes::before { content: ''; width: 16px; border-top: 2px dashed; }
.formula { margin-left: auto; }
.direct { display: none; }

@container (max-width: 1190px) {
  .flow { grid-template-columns: 39% 1fr 49%; }
  .outnode { padding-inline: 9px; column-gap: 8px; }
  .mini { column-gap: 8px; }
  .identity { gap: 6px; }
  .name-row { column-gap: 4px; }
  .name-row .line-no { padding-left: 4px; }
}
@container (max-width: 1030px) {
  .flow { grid-template-columns: 40% 1fr 50%; }
  .outnode { grid-template-columns: minmax(0, 1fr) 117px 84px; }
  .bill-head { display: grid; justify-content: stretch; }
  .bill-totals { margin-left: 0; }
  .bill-totals span:first-child { margin-right: auto; }
}
@container (max-width: 949px) {
  .flow { grid-template-columns: 37% 1fr 53%; }
  .outnode { grid-template-columns: minmax(0, 1fr) minmax(84px, 32%); }
  .mini, .long-label { display: none; }
  .result { padding: 2px 4px; }
  .columns, button.columns { grid-template-columns: minmax(0,1fr) 58px 58px 68px; padding-inline: 7px; gap: 3px; }
  .bank-title strong { font-size: 13px; }
}
@container (max-width: 700px) {
  .flow { display: flex; flex-direction: column; gap: 12px; }
  .wires, .middle, .legend .dashes { display: none; }
  .outnodes { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .outnode { grid-template-columns: 1fr; align-content: start; gap: 5px; }
  .identity .review { font-size: 13px; }
  .amount { display: flex; align-items: center; justify-content: space-between; gap: 4px; flex-wrap: wrap; }
  .direct { display: grid; gap: 3px; color: #516681; font-size: 12px; padding-top: 4px; border-top: 1px solid #d8e1ed; }
  .formula { margin-left: 0; }
}
@container (max-width: 500px) {
  .outnodes { grid-template-columns: 1fr; }
  .outnode { grid-template-columns: minmax(0, 1fr) auto; }
  .amount { display: grid; justify-content: end; max-width: 110px; }
  .direct { grid-column: 1 / -1; }
  .columns, button.columns { grid-template-columns: minmax(0, 1fr) 14% 14% 21%; gap: 3px; padding-inline: 5px; }
  .retrow > b, .identity b { font-size: 13px; }
  .ret-info { gap: 1px 4px; }
  .bank-title strong { font-size: 12px; }
  .bank-title .el-icon { display: none; }
  .bill-head { padding-inline: 6px; }
  .bill-totals { column-gap: 6px; }
  .name-row .line-no { padding-left: 0; border: 0; }
}
@container (max-width: 375px) {
  .scope { display: none; }
  .retrow .identity { gap: 4px; align-items: start; }
  .retrow .status, .result { padding-inline: 2px; }
  .legend { column-gap: 8px; }
}
@media (pointer: coarse) {
  .identity .pick, .identity .review, button.missing { min-height: 44px; }
  .identity .pick { min-width: 44px; }
}
</style>
