<script setup>
import { computed, onActivated, onBeforeUnmount, onDeactivated, onMounted, ref, shallowRef, watch } from 'vue'
import { Box, RefreshLeft, Link } from '@element-plus/icons-vue'
import { hasPerm } from '../../store'
import { businessId } from '../../todoLink'
import { erpLink, linkTagType } from '../../utils/reconMaterials'
import { isIssue, materialColor, materialMark, qtyDiff, returnWarning, sourceLabel } from '../../utils/reconCompare'
import ReconMaterialMark from './ReconMaterialMark.vue'

const props = defineProps({
  row: { type: Object, required: true },
  items: { type: Array, required: true },
  groups: { type: Array, required: true },
  activeIndex: Number,
  filtered: Boolean,
  folded: { type: Set, required: true },
  totals: Object
})
const emit = defineEmits(['select', 'toggle', 'open-material'])
const hasFolded = computed(() => props.groups.some(doc => props.folded.has(doc.doc_id)))
const different = diff => diff != null && diff !== '0'
const quantity = value => value == null || value === '' ? '—' : value
const refKey = r => r.doc_id + '-' + r.line_no
const issueCount = computed(() => props.items.filter(({ material }) => isIssue(material)).length)
const entryCount = computed(() => props.items.reduce((sum, { material }) => sum + (material.in_refs?.length || 0), 0))
const missing = computed(() => {
  const linked = new Set(props.groups.flatMap(doc => doc.lines.map(line => line.ref)))
  return props.items.flatMap(({ material, index }) => (material.in_refs || [])
    .filter(r => !linked.has(r)).map(r => ({ material, index, r })))
})
function statusText(m) {
  if (!m.in_out_doc) return '无出库行'
  if (m.status === 'UNALLOCATED') return '待核销'
  if (m.status === 'IN_USE') return '在制'
  return m.status_name || '待核实'
}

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
      const id = businessId(r.doc_id)
      if (!units.has(id)) units.set(id, new Set())
      units.get(id).add(m.unit?.trim())
    }
  }
  return props.groups.map(doc => {
    const set = units.get(businessId(doc.doc_id))
    return { doc, rows: doc.lines.map(describeLine), unit: set?.size === 1 ? [...set][0] : null }
  })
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
    starts.set(Number(node.dataset.materialIndex), {
      left: rect.left - bounds.left, right: rect.right - bounds.left, y: rect.top + rect.height / 2 - bounds.top
    })
  }
  const next = []
  for (const node of flow.value.querySelectorAll('[data-end]')) {
    const index = Number(node.dataset.end)
    const start = starts.get(index)
    if (!start) continue
    const { left, right, y } = start
    const rect = node.getBoundingClientRect()
    const u = rect.left - bounds.left
    const v = rect.top + rect.height / 2 - bounds.top
    // 上下排列时从列表外侧连线，避开编码和数量。
    const stacked = u < right - 1
    const x = stacked ? left : right
    const rail = Math.max(3, left - 26 + (index % 4) * 6)
    const bend = (u - x) * 0.48
    next.push({
      index, x, y, u, v, key: node.dataset.key,
      alert: !stacked && node.classList.contains('alert'),
      dashed: node.classList.contains('ambiguous'),
      path: stacked
        ? `M${x},${y} H${rail+4} Q${rail},${y} ${rail},${y+4} V${v-4} Q${rail},${v} ${rail+4},${v} H${u}`
        : `M${x},${y} C${x + bend},${y} ${u - bend},${v} ${u},${v}`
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
    for (const node of flow.value.querySelectorAll('[data-material-index], [data-end], .bill-head, .bill-totals, .col-head, .bank-title')) {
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
watch([() => props.items, bills, () => Array.from(props.folded)], () => {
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
          <strong><el-icon><Box /></el-icon>出库单 <code>{{ row.erp_doc_no }}</code></strong>
          <span>{{ items.length }} 种物料</span>
        </div>
        <div class="columns col-head">
          <span>物料编码</span><span>物料名称</span><span class="num">出库数量</span>
          <span class="num extra">耗用</span><span class="result">状态</span>
        </div>
        <div class="outnodes">
          <button v-for="{ material: m, index } in items" :key="index" type="button" class="outnode columns"
            :data-material-index="index" :aria-pressed="index === activeIndex"
            :aria-label="[materialMark(index), m.material_code, m.material_name,
              m.in_out_doc ? '出库 ' + quantity(m.out_qty) + (m.unit || '') : '无出库行', m.status_name].join('，')"
            :style="{ '--track': materialColor(index) }" :title="m.status_name"
            :class="[emphasis(index), { alert: isIssue(m) }]"
            @pointerenter="point($event, index)" @pointerleave="hover = null"
            @focus="focus = index" @blur="focus = null" @click="select(index)">
            <span class="identity">
              <ReconMaterialMark :index="index" :active="index === activeIndex" />
              <code>{{ m.material_code || '—' }}</code>
            </span>
            <span class="mat-name">{{ m.material_name || '未填写名称' }}</span>
            <b class="num">
              {{ m.in_out_doc ? quantity(m.out_qty) : '—' }}
              <small v-if="!totals">{{ m.unit || '单位未填' }}</small>
            </b>
            <span class="num extra">{{ quantity(m.consumed_qty) }}</span>
            <span class="result"><span class="tag" :class="{ using: m.status === 'IN_USE' }">{{ statusText(m) }}</span></span>
          </button>
        </div>
        <div class="columns foot">
          <span>{{ filtered ? '筛选小计' : '出库合计' }}</span>
          <b class="num">{{ quantity(totals?.outgoing) }}</b>
          <b class="num extra">{{ quantity(totals?.consumed) }}</b>
          <span class="result" :class="{ bad: issueCount }">{{ issueCount }} 种异常</span>
        </div>
      </div>
      <div class="middle" aria-hidden="true"><el-icon><Connection /></el-icon></div>
      <div class="bank incoming">
        <div class="bank-title">
          <strong><el-icon><RefreshLeft /></el-icon>关联退库单 · {{ bills.length }} 张</strong>
          <span>{{ entryCount }} 条分录</span>
        </div>
        <div class="columns col-head">
          <span>物料编码</span><span>物料名称</span><span class="num">计入数量</span>
          <span class="num">核销</span><span class="result">核查</span>
        </div>
        <div class="returns">
          <div v-for="{ doc, rows, unit } in bills" :key="doc.doc_id" class="bill">
            <div class="bill-head">
              <button type="button" class="bill-toggle" :aria-expanded="!folded.has(doc.doc_id)"
                :aria-label="(folded.has(doc.doc_id) ? '展开' : '收起') + '退库单 ' + doc.doc_no + '，' + (doc.link_status_name || '待核实')"
                @click="emit('toggle', doc.doc_id)">
                <el-icon><ArrowRight v-if="folded.has(doc.doc_id)" /><ArrowDown v-else /></el-icon>
                <code>{{ doc.doc_no }}</code>
                <span class="date">{{ doc.doc_date }}</span>
                <el-tag v-if="doc.link_status_name" size="small" effect="plain" :type="linkTagType(doc.link_status)">
                  {{ doc.link_status_name }}
                </el-tag>
                <span class="count">{{ rows.length }} 行</span>
              </button>
              <router-link v-if="hasPerm('erp:view')" :to="erpLink(doc.doc_no)" :aria-label="'查看退库原单 ' + doc.doc_no"
                title="查看退库原单"><el-icon><Link /></el-icon></router-link>
            </div>
            <div v-if="folded.has(doc.doc_id)" class="bill-totals">
              <span v-if="!unit">请按行核对单位</span>
              <template v-else>
                <span>{{ filtered ? '筛选前小计' : '退库单小计' }}（{{ unit }}）</span>
                <span>计入 <b>{{ quantity(doc.qty) }}</b></span>
                <span>核销 <b>{{ quantity(doc.allocated_qty) }}</b></span>
                <span :class="{ bad: +doc.unallocated_qty > 0 }">待核销 <b>{{ quantity(doc.unallocated_qty) }}</b></span>
              </template>
            </div>
            <template v-else>
              <button v-for="{ line, source, ambiguous, warning, diff } in rows" :key="line.ref.line_no"
                type="button" class="retrow columns" :data-end="line.index" :data-key="refKey(line.ref)"
                :style="{ '--track': materialColor(line.index) }"
                :class="[emphasis(line.index), { alert: warning, ambiguous }]"
                :title="doc.doc_no + ' 第 ' + line.ref.line_no + ' 行 · ' + source + ' · 查看详情'"
                :aria-label="[doc.doc_no + ' 第 ' + line.ref.line_no + ' 行', materialMark(line.index),
                  line.material.material_code, line.material.material_name, '计入 ' + quantity(line.ref.qty) + (line.material.unit || ''),
                  '核销 ' + quantity(line.ref.allocated_qty), source, warning || '一致', '查看详情'].join('，')"
                @pointerenter="point($event, line.index)" @pointerleave="hover = null"
                @focus="focus = line.index" @blur="focus = null" @click="openLine(doc, line, $event.currentTarget)">
                <span class="identity">
                  <ReconMaterialMark :index="line.index" :active="line.index === activeIndex" />
                  <code>{{ line.material.material_code || '—' }}</code>
                </span>
                <span class="mat-name">{{ line.material.material_name || '未填写名称' }}</span>
                <b class="num">
                  {{ quantity(line.ref.qty) }}
                  <small v-if="!totals">{{ line.material.unit || '单位未填' }}</small>
                </b>
                <b class="num" :class="{ bad: different(diff) }">{{ quantity(line.ref.allocated_qty) }}</b>
                <span class="result"><span class="tag">{{ warning || '✓ 一致' }}</span></span>
              </button>
              <div v-if="!rows.length" class="empty">暂无退库分录</div>
            </template>
          </div>
          <!-- 只有分录没有单头时仅能核对物料，不能借用同号单据打开详情。 -->
          <button v-for="{ material: m, index, r } in missing" :key="refKey(r)" type="button"
            class="columns missing ambiguous alert" :data-end="index" :data-key="refKey(r)"
            :style="{ '--track': materialColor(index) }" :class="emphasis(index)" :aria-pressed="index === activeIndex"
            @pointerenter="point($event, index)" @pointerleave="hover = null"
            @focus="focus = index" @blur="focus = null" @click="select(index)">
            <span class="identity">
              <ReconMaterialMark :index="index" :active="index === activeIndex" />
              <code>{{ m.material_code || '—' }}</code>
            </span>
            <span class="mat-name">{{ m.material_name || '未填写名称' }}<small>{{ r.doc_no }} 第 {{ r.line_no }} 行</small></span>
            <b class="num">{{ quantity(r.qty) }}<small v-if="!totals">{{ m.unit || '单位未填' }}</small></b>
            <b class="num">{{ quantity(r.allocated_qty) }}</b>
            <span class="result"><span class="tag">单头缺失</span></span>
          </button>
          <div v-if="!bills.length && !missing.length" class="empty">{{ filtered ? '所选物料无关联退库行' : '暂无关联退库单' }}</div>
        </div>
        <div class="columns foot">
          <span>{{ filtered ? '筛选小计' : '退库合计' }}</span>
          <b class="num">{{ quantity(totals?.incoming) }}</b>
          <b class="num allocated">{{ quantity(totals?.allocated) }}</b>
          <span class="result" :class="{ bad: different(totals?.diff) }">
            {{ totals?.diff == null ? '—' : '差 ' + totals.diff + ' ' + totals.unit }}
          </span>
        </div>
      </div>
    </div>
    <div class="legend">
      <span><b>A</b>同字母为同一物料</span><span><b class="notice">!</b>异常分录</span>
      <span class="dashes">未定位到唯一出库行</span>
      <span class="formula">{{ hasFolded ? '合计包含已收起的分录' : '退库差额 = 计入本单 − 本单核销' }}</span>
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
  grid-template-columns: 42.5% 10.5% 47%;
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

.bank, .outnodes { display: flex; flex-direction: column; min-width: 0; }
.bank {
  --pad: 9px;
  border: 1px solid #dae3ee;
  border-radius: 6px;
  overflow: hidden;
}
.outgoing { --columns: minmax(0, 1.08fr) minmax(0, 1fr) 15% 12% 17%; }
.incoming { --columns: minmax(0, 1.12fr) minmax(0, 1fr) 14% 11% 17%; }
.outnodes, .returns { flex: 1; }
.middle { text-align: center; color: #7588a3; padding-top: 10px; font-size: 17px; }
.bank-title, .bank-title strong, .bill-head, .bill-toggle, .bill-totals, .identity, .legend {
  display: flex;
  align-items: center;
  gap: 5px 8px;
}
.bank-title, .bill-toggle, .bill-totals, .legend { flex-wrap: wrap; color: var(--sub); font-size: 12px; }
.bank-title { min-height: 37px; padding: 8px var(--pad); background: #edf5ff; }
.incoming .bank-title { background: #f3effd; }
.bank-title strong { color: #155bbd; font-size: 13px; gap: 5px; }
.incoming strong, .bill-toggle code, .bill-toggle .el-icon, .bill-head a { color: var(--return); }
.bank-title > span, .bill-toggle .el-tag { margin-left: auto; }
code { font: 600 13px/1.4 Consolas, Menlo, monospace; }
button {
  background: transparent;
  color: inherit;
  border: 0;
  cursor: pointer;
  font: inherit;
  text-align: left;
  overflow-wrap: anywhere;
}
button:focus-visible, a:focus-visible { outline: 2px solid var(--brand); outline-offset: -2px; }
.columns {
  display: grid;
  grid-template-columns: var(--columns);
  width: 100%;
  align-items: center;
  gap: 5px;
  padding: 6px var(--pad);
  border-top: 1px solid #e8edf4;
  line-height: 1.4;
}
.columns > *, .identity code { min-width: 0; }
.col-head, .foot { color: var(--sub); background: #f7f9fc; font-size: 12px; }
.col-head > :first-child { padding-left: 28px; }
.num, .result { text-align: right; }
.num { font-variant-numeric: tabular-nums; }
b.num { font-size: 14px; font-weight: 600; }
button.columns { min-height: 40px; }
.outnode { flex: 1 0 auto; }
.identity { gap: 5px; }
.identity code { font-weight: 500; }
small { display: block; color: var(--sub); font-weight: 400; font-size: 11px; }
.result { font-size: 12px; }
.tag {
  display: inline-block;
  padding: 1px 5px;
  line-height: 1.6;
  border-radius: 4px;
  color: #087364;
  background: #e9f8f2;
}
.tag.using { color: #476580; background: #edf2f8; }
.columns.alert { background: #fffaf5; }
.columns.alert .tag { color: var(--issue); background: #ffe9d6; font-weight: 600; }
.bad { color: var(--issue); }
.columns.current { background: #edf5ff; box-shadow: inset 3px 0 var(--track); }
.current .identity code { color: var(--track); font-weight: 600; }
.current .mat-name { font-weight: 600; }
.columns.highlighted:not(.current) { background: #f2f7ff; outline: 1px dashed var(--track); outline-offset: -1px; }
.bill-head { background: #f8f6fe; border-top: 1px solid #e6e2f4; gap: 0; }
.bill-head:hover, .bill-head:has([aria-expanded=false]) { background: #f0ecfc; }
.bill-toggle { flex: 1; min-width: 0; padding: 7px var(--pad); }
.bill-head a { display: grid; place-items: center; width: 28px; min-height: 32px; font-size: 15px; }
.bill-head a:hover { color: var(--brand); }
.bill-totals { padding: 7px var(--pad); justify-content: space-between; background: #fdfcff; }
.empty { text-align: center; padding: 18px 6px; color: var(--sub); }
.foot { border-color: #dae3ee; min-height: 33px; font-weight: 500; color: var(--ink); }
.foot > :first-child { grid-column: span 2; }
.foot .num { font-size: 13px; }
.legend { padding-top: 9px; gap: 5px 14px; }
.legend span { display: inline-flex; align-items: center; gap: 6px; }
.legend b { width: 16px; text-align: center; font: bold 12px/16px Arial, sans-serif; color: var(--brand); background: var(--brand-soft); border-radius: 3px; }
.legend .notice { color: white; background: var(--issue); border-radius: 50%; }
.legend .dashes::before { content: ''; width: 16px; border-top: 2px dashed; }
.formula { margin-left: auto; }
@container (max-width: 930px) {
  .flow { grid-template-columns: 42% 9% 49%; }
  .outgoing { --columns: minmax(0, 1.12fr) minmax(0, 1fr) 55px 65px; }
  .extra { display: none; }
  .incoming { --columns: minmax(0, 1.15fr) minmax(0, 1fr) 53px 36px 62px; }
  .bank { --pad: 6px; }
  .columns { gap: 3px; }
  .tag { padding-inline: 3px; }
  .identity code { font-size: 12px; }
  .bill-toggle { gap: 4px 6px; }
  .identity :deep(.material-mark) { min-width: 20px; height: 21px; font-size: 12px; }
  .col-head > :first-child { padding-left: 25px; }
}
@container (max-width: 629px) {
  .flow { display: flex; flex-direction: column; gap: 12px; padding-left: 30px; }
  .middle { display: none; }
  .formula { margin-left: 0; }
}
@container (max-width: 365px) {
  .flow { padding-left: 26px; }
  .bank { --pad: 4px; }
  .columns { gap: 2px; }
  .incoming { --columns: minmax(0, 1.2fr) minmax(0, 1fr) 46px 26px 51px; }
  .tag, .col-head { font-size: 11px; }
  .tag { padding-inline: 2px; }
  .date { display: none; }
}
@container (max-width: 315px) {
  .outgoing, .incoming { --columns: minmax(0, 1.1fr) minmax(0, 1fr) 52px; }
  .col-head .result, .col-head .num:nth-child(4) { display: none; }
  .incoming button .num:nth-child(4), .foot .allocated { grid-column: 3; grid-row: 2; font-size: 12px; }
  .incoming button .num:nth-child(4)::before, .foot .allocated::before { content: '核销 '; font-weight: 400; color: var(--sub); }
  .columns .result { grid-column: 1 / 3; grid-row: 2; text-align: left; padding-left: 25px; }
  .foot .result { padding-left: 0; }
}
@media (pointer: coarse) {
  button.columns, .bill-toggle { min-height: 44px; }
}
</style>
