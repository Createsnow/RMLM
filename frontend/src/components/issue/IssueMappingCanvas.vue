<script setup>
import { computed, onActivated, onBeforeUnmount, onDeactivated, onMounted, ref, shallowRef, watch } from 'vue'
import { fmtQty, fromMilli, toMilli } from '../../disposalFlow'
import { groupOptionsByDoc, lineImpact, outstanding } from './matching'

const COLORS = ['#1b65d4', '#0d8a6a', '#7c4dff', '#d97706', '#0284c7', '#be185d', '#0f766e', '#6d28d9']

const props = defineProps({
  req: { type: Object, required: true },
  options: { type: Array, default: () => [] },
  selected: { type: Array, default: () => [] },
  review: { type: Object, required: true },
  locked: Boolean,
  canPick: Boolean,
  onlyLeft: Boolean,
  canRestore: Boolean
})

const emit = defineEmits([
  'toggle-line',
  'toggle-doc',
  'remove-doc',
  'set-target',
  'choose',
  'copy',
  'restore'
])

const board = ref(null)
const wiresSvg = ref(null)
const edges = shallowRef([])
const hoverItem = ref(null)
const hoverLine = ref(null)
const pinnedItem = ref(null)

const itemMeta = computed(() => {
  const map = new Map()
  props.req.items.forEach((item, index) => {
    map.set(item.id, {
      item,
      position: index + 1,
      color: COLORS[index % COLORS.length]
    })
  })
  return map
})

const shownItems = computed(() => {
  const rows = props.req.items.map((item, index) => ({
    item,
    position: index + 1,
    color: COLORS[index % COLORS.length]
  }))
  return props.onlyLeft ? rows.filter(({ item }) => outstanding(item)) : rows
})

const targetsByCode = computed(() => {
  const map = new Map()
  props.req.items.forEach((item, index) => {
    if (!outstanding(item)) return
    if (!map.has(item.material_code)) map.set(item.material_code, [])
    map.get(item.material_code).push({ item, position: index + 1 })
  })
  return map
})

const selectedLineIds = computed(() => new Set(props.selected.map(pair => pair.erp_line_id)))
const docGroups = computed(() => groupOptionsByDoc(props.options))
const focusItem = computed(() => hoverItem.value ?? pinnedItem.value)

const overflowItems = computed(() => {
  const set = new Set()
  for (const item of props.req.items) {
    if (!outstanding(item)) continue
    const planned = props.review.totals.get(item.id) || 0
    if (planned > toMilli(item.remaining_qty)) set.add(item.id)
  }
  return set
})

const plannedOf = item => props.review.totals.get(item.id) || 0

const tableSummary = computed(() => {
  let histDone = 0
  let nowFull = 0
  let stillGap = 0
  let over = 0
  for (const item of props.req.items) {
    if (!outstanding(item)) {
      histDone++
      continue
    }
    const rem = toMilli(item.remaining_qty)
    const planned = plannedOf(item)
    if (planned > rem) over++
    else if (planned === rem) nowFull++
    else stillGap++
  }
  return { total: props.req.items.length, histDone, nowFull, stillGap, over }
})

function isDocAllSelected(doc) {
  return doc.lines.length > 0 && doc.lines.every(line => selectedLineIds.value.has(line.erp_line_id))
}

function docSelectedCount(doc) {
  return doc.lines.filter(line => selectedLineIds.value.has(line.erp_line_id)).length
}

function docHasMultiTarget(doc) {
  return doc.lines.some(line => (targetsByCode.value.get(line.material_code)?.length || 0) > 1)
}

function lineMaterialName(pair) {
  return pair.material || itemMeta.value.get(pair.req_item_id)?.item.material || ''
}

function lineSpec(pair) {
  return pair.spec || itemMeta.value.get(pair.req_item_id)?.item.spec || ''
}

function lineUnit(pair) {
  return pair.unit || itemMeta.value.get(pair.req_item_id)?.item.unit || ''
}

function impactOf(pair) {
  return lineImpact(props.req, props.review, selectedLineIds.value, pair)
}

function pillWidth(text) {
  let width = 14
  for (const ch of String(text || '')) {
    width += ch.charCodeAt(0) > 127 ? 11.5 : 6.8
  }
  return Math.max(38, Math.round(width))
}

function pinItem(itemId, event) {
  if (event.target.closest('button, a, input, select') || window.getSelection()?.toString()) return
  pinnedItem.value = pinnedItem.value === itemId ? null : itemId
}

function onLineRowClick(pair, event) {
  if (props.locked) return
  if (event.target.closest('input, select, option, button, a') || window.getSelection()?.toString()) return
  emit('toggle-line', pair, !selectedLineIds.value.has(pair.erp_line_id))
}

function onPointerEnterItem(event, itemId) {
  if (event.pointerType !== 'touch') hoverItem.value = itemId
}

function onPointerEnterLine(event, pair) {
  if (event.pointerType !== 'touch') {
    hoverLine.value = pair.erp_line_id
    hoverItem.value = pair.req_item_id
  }
}

function clearHover() {
  hoverItem.value = null
  hoverLine.value = null
}

function lineEmph(pair) {
  return focusItem.value === pair.req_item_id || hoverLine.value === pair.erp_line_id
}

function lineDimmed(pair) {
  return (focusItem.value !== null && focusItem.value !== pair.req_item_id) ||
    (hoverLine.value !== null && hoverLine.value !== pair.erp_line_id)
}

const orderedEdges = computed(() => {
  const low = []
  const mid = []
  const high = []
  for (const edge of edges.value) {
    const emph = focusItem.value === edge.itemId || hoverLine.value === edge.lineId
    const dim = (focusItem.value !== null && focusItem.value !== edge.itemId) ||
      (hoverLine.value !== null && hoverLine.value !== edge.lineId)
    const entry = { ...edge, emph, dim }
    if (emph) high.push(entry)
    else if (edge.checked) mid.push(entry)
    else low.push(entry)
  }
  return low.concat(mid, high)
})

let observer = null
let frame = 0
let active = false

function measure() {
  frame = 0
  const root = board.value
  const svg = wiresSvg.value
  if (!root || !svg || !svg.clientWidth) {
    edges.value = []
    return
  }
  const bounds = root.getBoundingClientRect()
  const starts = new Map()
  for (const el of root.querySelectorAll('[data-item-slot]')) {
    const id = Number(el.dataset.itemSlot)
    const rect = el.getBoundingClientRect()
    const meta = itemMeta.value.get(id)
    starts.set(id, {
      x: rect.right - bounds.left,
      y: rect.top + rect.height / 2 - bounds.top,
      color: meta?.color || '#1b65d4'
    })
  }
  const next = []
  for (const el of root.querySelectorAll('[data-erp-line]')) {
    const lineId = Number(el.dataset.erpLine)
    const itemId = Number(el.dataset.targetItem)
    const start = starts.get(itemId)
    if (!start) continue
    const rect = el.getBoundingClientRect()
    const x2 = rect.left - bounds.left
    const y2 = rect.top + rect.height / 2 - bounds.top
    if (x2 <= start.x + 14) continue
    const bend = (x2 - start.x) * 0.45
    const checked = selectedLineIds.value.has(lineId)
    const over = checked && overflowItems.value.has(itemId)
    const qtyLabel = el.dataset.qtyLabel || ''
    const label = over ? `! ${qtyLabel}` : qtyLabel
    next.push({
      key: `${itemId}-${lineId}`,
      itemId,
      lineId,
      x1: start.x,
      y1: start.y,
      x2,
      y2,
      midX: (start.x + x2) / 2,
      midY: (start.y + y2) / 2,
      color: over ? '#c43f33' : start.color,
      checked,
      over,
      label,
      pw: pillWidth(label),
      path: `M${start.x},${start.y} C${start.x + bend},${start.y} ${x2 - bend},${y2} ${x2},${y2}`
    })
  }
  edges.value = next
}

function schedule() {
  if (active && !frame) frame = requestAnimationFrame(measure)
}

function observe() {
  if (!active || !board.value) return
  observer?.disconnect()
  if (observer) {
    observer.observe(board.value)
    for (const node of board.value.querySelectorAll('[data-item-slot], [data-erp-line], .tbl-card')) {
      observer.observe(node)
    }
  }
  schedule()
}

function start() {
  if (active) return
  active = true
  if (typeof ResizeObserver !== 'undefined') observer = new ResizeObserver(schedule)
  else window.addEventListener('resize', schedule)
  observe()
}

function stop() {
  active = false
  observer?.disconnect()
  window.removeEventListener('resize', schedule)
  cancelAnimationFrame(frame)
  frame = 0
  clearHover()
}

onMounted(start)
onActivated(start)
onDeactivated(stop)
onBeforeUnmount(stop)

watch(() => props.req.id, () => {
  pinnedItem.value = null
  clearHover()
})

watch(
  [shownItems, docGroups, () => props.selected, overflowItems],
  () => { observe() },
  { flush: 'post' }
)
</script>

<template>
  <div class="mapping-wrap">
    <div ref="board" class="mapping-board">
      <svg ref="wiresSvg" class="mapping-wires" aria-hidden="true">
        <g v-for="edge in orderedEdges" :key="edge.key" class="wire" :style="{ color: edge.color }"
          :class="{ emph: edge.emph, dimmed: edge.dim, unchecked: !edge.checked }">
          <path :d="edge.path" class="halo" />
          <path :d="edge.path" class="stroke" :stroke-dasharray="edge.checked ? null : '4 4'" />
          <circle :cx="edge.x1" :cy="edge.y1" :r="edge.emph ? 4 : 3" />
          <circle :cx="edge.x2" :cy="edge.y2" :r="edge.emph ? 4 : 3" />
          <g v-if="(edge.checked || edge.emph) && edge.label"
            class="wire-pill" :transform="`translate(${edge.midX} ${edge.midY})`">
            <rect :x="-edge.pw / 2" y="-10" :width="edge.pw" height="20" rx="10"
              :fill="edge.over ? '#c43f33' : edge.checked ? edge.color : '#ffffff'"
              :stroke="edge.color" stroke-width="1.35" />
            <text y="4" text-anchor="middle"
              :fill="edge.checked || edge.over ? '#ffffff' : edge.color">
              {{ edge.label }}
            </text>
          </g>
        </g>
      </svg>

      <!-- 左表：申请物料对齐四柱账表 -->
      <div class="col">
        <div class="col-caption">
          <b>① 申请物料表</b>
          <span>点击行可锁定高亮路径</span>
        </div>

        <div class="tbl-card">
          <div class="tbl-thead m-grid">
            <span>物料编码 / 名称与规格</span>
            <span class="num-h">申请</span>
            <span class="num-h">已开</span>
            <span class="num-h">本次</span>
            <span class="num-h">剩余</span>
          </div>

          <div v-if="!shownItems.length" class="tbl-empty">当前筛选下没有未开齐物料</div>
          <div v-else>
            <div v-for="{ item, position, color } in shownItems" :key="item.id"
              :data-item-slot="item.id"
              class="m-row m-grid"
              :style="{ '--node-color': color }"
              :class="{
                done: !outstanding(item),
                over: overflowItems.has(item.id),
                emph: focusItem === item.id,
                dimmed: focusItem !== null && focusItem !== item.id
              }"
              @pointerenter="onPointerEnterItem($event, item.id)"
              @pointerleave="clearHover"
              @click="pinItem(item.id, $event)">
              <div class="m-id">
                <span class="m-dot" :style="{ background: color }"></span>
                <div class="m-info">
                  <div class="m-r1">
                    <span class="seq-lbl">序号{{ position }}</span>
                    <button type="button" class="code-btn mono truncate" title="复制物料编码"
                      @click.stop="emit('copy', item.material_code)">
                      {{ item.material_code }}
                    </button>
                    <span class="unit-lbl">({{ item.unit }})</span>
                  </div>
                  <div class="m-r2 truncate" :title="[item.material, item.spec].filter(Boolean).join(' · ')">
                    {{ item.material }}<template v-if="item.spec"> · {{ item.spec }}</template>
                  </div>
                </div>
              </div>

              <span class="num mono">{{ fmtQty(item.qty) }}</span>
              <span class="num sub mono">{{ fmtQty(item.issued_qty) }}</span>
              <span class="num mono" :class="{
                bad: overflowItems.has(item.id),
                plus: !overflowItems.has(item.id) && plannedOf(item) > 0,
                sub: !plannedOf(item)
              }">
                {{ plannedOf(item) ? '+' + fromMilli(plannedOf(item)) : '—' }}
              </span>
              <span v-if="!outstanding(item)" class="rem-pill done">已齐</span>
              <span v-else-if="overflowItems.has(item.id)" class="rem-pill over">
                超 {{ fromMilli(plannedOf(item) - toMilli(item.remaining_qty)) }}
              </span>
              <span v-else-if="plannedOf(item) === toMilli(item.remaining_qty)" class="rem-pill ok">0 ✓</span>
              <span v-else class="rem-pill gap">
                欠 {{ fromMilli(toMilli(item.remaining_qty) - plannedOf(item)) }}
              </span>
            </div>
          </div>

          <footer class="tbl-tfoot">
            <span>共 <b>{{ tableSummary.total }}</b> 项物料</span>
            <div class="tfoot-stats">
              <span v-if="tableSummary.histDone">已开齐 {{ tableSummary.histDone }}</span>
              <span v-if="tableSummary.nowFull" class="st-ok">本次齐 {{ tableSummary.nowFull }}</span>
              <span v-if="tableSummary.stillGap" class="st-warn">仍欠 {{ tableSummary.stillGap }}</span>
              <span v-if="tableSummary.over" class="st-bad">超量 {{ tableSummary.over }}</span>
            </div>
          </footer>
        </div>
      </div>

      <!-- 中缝留白：供带数量气泡的流线穿越 -->
      <div class="gutter" aria-hidden="true"></div>

      <!-- 右表：已加入出库单（逐单对齐子表） -->
      <div class="col">
        <div class="col-caption">
          <b>② 已加入出库单（{{ docGroups.length }} 张）</b>
          <button v-if="canRestore && !locked" type="button" class="link restore-link" @click="emit('restore')">
            恢复备注匹配
          </button>
          <span v-else>点击行勾选 / 取消绑定</span>
        </div>

        <div v-if="!docGroups.length" class="empty-docs">
          <strong>{{ locked ? '暂无备注匹配出库单' : '还没有添加出库单' }}</strong>
          <p>{{ locked ? '接单后可从右侧抽屉选择或同步出库单' : '从右侧抽屉选择匹配单据，或按单号实时同步' }}</p>
          <div class="empty-ops">
            <button v-if="canRestore && !locked" type="button" class="btn" @click="emit('restore')">恢复备注匹配</button>
            <button v-if="!locked && canPick" type="button" class="btn add-doc-btn" @click="emit('choose', '')">
              <el-icon><Plus /></el-icon>添加出库单
            </button>
          </div>
        </div>

        <article v-for="doc in docGroups" :key="doc.erp_doc_id" class="tbl-card"
          :class="{ unapp: !doc.erp_approved, 'has-multi': docHasMultiTarget(doc) }">
          <header class="doc-bar">
            <input type="checkbox" :disabled="locked" :checked="isDocAllSelected(doc)"
              :title="isDocAllSelected(doc) ? '取消全选本单' : '全选本单匹配行'"
              @change="emit('toggle-doc', doc)" />
            <button type="button" class="doc-no mono" title="复制出库单号" @click="emit('copy', doc.erp_doc_no)">
              {{ doc.erp_doc_no }}
            </button>
            <span class="audit-dot" :class="{ warn: !doc.erp_approved }">
              <i></i>{{ doc.erp_approved ? '已审核' : doc.erp_doc_status_name }}
            </span>
            <span class="pill" :class="docSelectedCount(doc) === doc.lines.length ? 'ok' : docSelectedCount(doc) ? 'blue' : 'muted'">
              已选 {{ docSelectedCount(doc) }}/{{ doc.lines.length }} 行
            </span>
            <span class="spacer"></span>
            <span v-if="doc.erp_doc_date" class="doc-date mono" :title="doc.erp_doc_date">
              {{ doc.erp_doc_date.slice(5) }}
            </span>
            <button v-if="!locked" type="button" class="doc-x" title="移出此单" aria-label="移出此单"
              @click="emit('remove-doc', doc.erp_doc_id)">
              <el-icon :size="13"><Close /></el-icon>
            </button>
          </header>

          <div class="tbl-thead e-grid">
            <span></span>
            <span>出库行 / 物料编码与规格</span>
            <span>对应项</span>
            <span class="num-h">本行量</span>
            <span class="num-h">绑后状态</span>
          </div>

          <div>
            <div v-for="pair in doc.lines" :key="pair.erp_line_id"
              :data-erp-line="pair.erp_line_id"
              :data-target-item="pair.req_item_id"
              :data-qty-label="`${fmtQty(pair.qty)}${lineUnit(pair)}`"
              class="e-row e-grid"
              :style="{ '--node-color': itemMeta.get(pair.req_item_id)?.color || '#1b65d4' }"
              :class="{
                checked: selectedLineIds.has(pair.erp_line_id),
                over: selectedLineIds.has(pair.erp_line_id) && overflowItems.has(pair.req_item_id),
                locked,
                emph: lineEmph(pair),
                dimmed: lineDimmed(pair)
              }"
              @pointerenter="onPointerEnterLine($event, pair)"
              @pointerleave="clearHover"
              @click="onLineRowClick(pair, $event)">
              <input type="checkbox" :disabled="locked"
                :checked="selectedLineIds.has(pair.erp_line_id)"
                :aria-label="`${doc.erp_doc_no} 行${pair.erp_line_no} ${pair.material_code}`"
                @change="emit('toggle-line', pair, $event.target.checked)" />

              <div class="e-info">
                <div class="e-r1">
                  <span class="seq-sub mono">行{{ pair.erp_line_no ?? '—' }}</span>
                  <b class="mono e-code truncate" :title="pair.material_code">{{ pair.material_code }}</b>
                  <span v-if="pair.is_shared" class="pill warn" title="该出库行同时匹配其他待开申请，请核对后手动勾选">共用</span>
                </div>
                <div class="e-r2 truncate" :title="[lineMaterialName(pair), lineSpec(pair)].filter(Boolean).join(' · ')">
                  {{ lineMaterialName(pair) }}<template v-if="lineSpec(pair)"> · {{ lineSpec(pair) }}</template>
                </div>
              </div>

              <div class="e-target">
                <select v-if="(targetsByCode.get(pair.material_code)?.length || 0) > 1"
                  class="target-select" :disabled="locked" :value="pair.req_item_id"
                  @change="emit('set-target', { pair, itemId: Number($event.target.value) })">
                  <option v-for="t in targetsByCode.get(pair.material_code)" :key="t.item.id" :value="t.item.id">
                    序号{{ t.position }} (欠{{ fmtQty(t.item.remaining_qty) }})
                  </option>
                </select>
                <span v-else class="seq-badge"
                  :style="{ background: itemMeta.get(pair.req_item_id)?.color || '#1b65d4' }">
                  序号{{ itemMeta.get(pair.req_item_id)?.position || '?' }}
                </span>
              </div>

              <span class="num mono" :class="{
                bad: selectedLineIds.has(pair.erp_line_id) && overflowItems.has(pair.req_item_id),
                plus: selectedLineIds.has(pair.erp_line_id) && !overflowItems.has(pair.req_item_id)
              }">
                {{ fmtQty(pair.qty) }} {{ lineUnit(pair) }}
              </span>

              <span class="imp-pill" :class="impactOf(pair).tone">{{ impactOf(pair).text }}</span>
            </div>
          </div>

          <div v-if="doc.erp_remark" class="doc-remark truncate" :title="doc.erp_remark">
            备注：{{ doc.erp_remark }}
          </div>
        </article>
      </div>
    </div>
  </div>
</template>

<style scoped>
.mapping-wrap {
  container-type: inline-size;
}
.mapping-board {
  position: relative;
  isolation: isolate;
  display: grid;
  grid-template-columns: minmax(290px, 47%) minmax(60px, 8%) minmax(290px, 45%);
  align-items: start;
}
.mapping-wires {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  pointer-events: none;
  z-index: 2;
  overflow: visible;
}
.wire { transition: opacity .13s; }
.wire.dimmed { opacity: .14; }
.wire .halo { fill: none; stroke: #fff; stroke-width: 5.5; opacity: .9; }
.wire .stroke { fill: none; stroke: currentColor; stroke-width: 2.1; opacity: .92; }
.wire.unchecked .stroke { stroke-width: 1.35; opacity: .42; }
.wire.emph .stroke { stroke-width: 3; opacity: 1; }
.wire circle { fill: currentColor; }
.wire-pill text {
  font: 700 11.5px Consolas, "SFMono-Regular", Menlo, sans-serif;
}

.col {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-width: 0;
}
.col-caption {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 0 2px;
  font-size: 12px;
  color: var(--muted);
}
.col-caption b {
  color: var(--ink);
  font-size: 12.5px;
}
.restore-link {
  font-size: 12px;
}

.tbl-card {
  border: 1px solid #dfe7f2;
  border-radius: 11px;
  background: #fff;
  overflow: hidden;
}
.tbl-card.unapp {
  border-color: #f0c97a;
}
.tbl-thead {
  display: grid;
  align-items: center;
  gap: 6px;
  padding: 7px 11px;
  font-size: 12px;
  font-weight: 600;
  color: var(--muted);
  background: #f6f9fd;
  border-bottom: 1px solid var(--line);
}
.m-grid {
  grid-template-columns: minmax(0, 1fr) 46px 46px 54px 68px;
}
.e-grid {
  grid-template-columns: 18px minmax(0, 1fr) 54px 64px 74px;
}
.tbl-card.has-multi .e-grid {
  grid-template-columns: 18px minmax(0, 1fr) 104px 62px 72px;
}
.num-h {
  text-align: right;
  white-space: nowrap;
}
.tbl-empty {
  padding: 28px 14px;
  text-align: center;
  color: var(--muted);
  font-size: 12.5px;
}

/* 左表：申请物料行 */
.m-row {
  display: grid;
  align-items: center;
  gap: 6px;
  padding: 9px 11px;
  border-top: 1px solid #eef2f8;
  cursor: pointer;
  transition: background .12s, opacity .13s, box-shadow .13s;
}
.m-row:first-child { border-top: 0; }
.m-row:hover { background: #f8fbff; }
.m-row.done { opacity: .66; }
.m-row.over { background: #fff7f7; }
.m-row.emph {
  box-shadow: inset 3px 0 0 var(--node-color, var(--blue));
  background: #f3f8ff;
}
.m-row.dimmed { opacity: .36; }

.m-id {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}
.m-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  flex: none;
}
.m-info {
  flex: 1;
  min-width: 0;
}
.m-r1 {
  display: flex;
  align-items: center;
  gap: 5px;
  min-width: 0;
}
.seq-lbl {
  font-size: 11px;
  font-weight: 600;
  line-height: 18px;
  padding: 0 5px;
  border-radius: 4px;
  background: #eef3fa;
  color: #465b75;
  flex: none;
}
.code-btn {
  font-size: 12.5px;
  font-weight: 700;
  color: var(--ink);
  min-width: 0;
}
.code-btn:hover {
  color: var(--blue);
  text-decoration: underline;
}
.unit-lbl {
  font-size: 11.5px;
  color: #7c8da3;
  flex: none;
}
.m-r2 {
  font-size: 12px;
  color: var(--muted);
  margin-top: 2px;
}

.num {
  font-size: 13px;
  font-weight: 600;
  color: var(--ink);
  text-align: right;
  white-space: nowrap;
}
.num.sub { color: #7a8ba2; font-weight: 500; }
.num.plus { color: var(--blue); font-weight: 700; }
.num.bad { color: #c43f33; font-weight: 700; }

.rem-pill {
  display: inline-flex;
  align-items: center;
  justify-content: flex-end;
  justify-self: end;
  font-size: 11.5px;
  font-weight: 600;
  line-height: 20px;
  padding: 0 6px;
  border-radius: 5px;
  white-space: nowrap;
}
.rem-pill.ok { background: #e6f6ef; color: #0c7a52; }
.rem-pill.gap { background: #fff4e0; color: #ad5a00; }
.rem-pill.over { background: #c43f33; color: #fff; }
.rem-pill.done { background: #f0f3f8; color: #76889e; }

.tbl-tfoot {
  padding: 7px 11px;
  border-top: 1px solid var(--line);
  background: #f8fafd;
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
  font-size: 12px;
  color: var(--muted);
}
.tbl-tfoot b { color: var(--ink); }
.tfoot-stats {
  display: inline-flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}
.st-ok { color: #0c7a52; font-weight: 600; }
.st-warn { color: #ad5a00; font-weight: 600; }
.st-bad { color: #c43f33; font-weight: 700; }

/* 右表：出库单卡与子表 */
.empty-docs {
  border: 1.5px dashed #cfdbe9;
  border-radius: 11px;
  padding: 36px 18px;
  text-align: center;
  background: #fafcfe;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 6px;
}
.empty-docs strong { font-size: 14px; color: var(--ink); }
.empty-docs p { margin: 0; font-size: 12px; color: var(--muted); }
.empty-ops { margin-top: 8px; display: flex; flex-wrap: wrap; justify-content: center; gap: 8px; }
.add-doc-btn {
  background: #edf4ff;
  border-color: #bfd8fd;
  color: var(--blue);
  font-weight: 600;
}

.doc-bar {
  padding: 8px 11px;
  background: #f6f9fd;
  border-bottom: 1px solid var(--line);
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 7px;
}
.tbl-card.unapp .doc-bar { background: #fffbf1; }
.doc-no {
  font-size: 13px;
  font-weight: 700;
  color: var(--ink);
}
.doc-no:hover { color: var(--blue); }
.audit-dot {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 11.5px;
  color: var(--ok);
}
.audit-dot i {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: currentColor;
}
.audit-dot.warn { color: var(--warn); }
.doc-date { font-size: 11.5px; color: #7e8fa5; }
.doc-x {
  width: 22px;
  height: 22px;
  border-radius: 6px;
  color: #7c8da3;
}
.doc-x:hover {
  background: #feecec;
  color: #c43f33;
}

.e-row {
  display: grid;
  align-items: center;
  gap: 6px;
  padding: 8px 11px;
  border-top: 1px solid #eef2f8;
  cursor: pointer;
  transition: background .12s, opacity .13s, box-shadow .13s;
}
.e-row:first-child { border-top: 0; }
.e-row.locked { cursor: default; }
.e-row:not(.locked):hover { background: #f6faff; }
.e-row.checked { background: #eef5ff; }
.e-row.over { background: #fff4f3; }
.e-row.emph {
  box-shadow: inset 3px 0 0 var(--node-color, var(--blue));
  background: #e9f2ff;
}
.e-row.dimmed { opacity: .36; }

.e-info { min-width: 0; }
.e-r1 {
  display: flex;
  align-items: center;
  gap: 5px;
  min-width: 0;
}
.seq-sub {
  font-size: 11px;
  color: #7e8fa5;
  flex: none;
}
.e-code {
  font-size: 12.5px;
  font-weight: 700;
  color: var(--ink);
  min-width: 0;
}
.e-r2 {
  font-size: 11.5px;
  color: var(--muted);
  margin-top: 2px;
}

.e-target { min-width: 0; }
.seq-badge {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  height: 20px;
  padding: 0 6px;
  border-radius: 5px;
  font-size: 11.5px;
  font-weight: 700;
  color: #fff;
  white-space: nowrap;
}
.target-select {
  height: 24px;
  width: 100%;
  padding: 0 5px;
  border-radius: 5px;
  border: 1px solid #cbd7e7;
  background: #fff;
  font-size: 11.5px;
  color: var(--ink);
}

.imp-pill, .pill {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 11.5px;
  font-weight: 500;
  line-height: 20px;
  padding: 0 6px;
  border-radius: 5px;
  white-space: nowrap;
}
.imp-pill { justify-self: end; }
.imp-pill.blue, .pill.blue { background: #edf4ff; color: var(--blue); }
.imp-pill.ok, .pill.ok { background: #e6f6ef; color: #0c7a52; font-weight: 600; }
.imp-pill.warn, .pill.warn { background: #fff4e0; color: #ad5a00; }
.imp-pill.bad, .pill.bad { background: #feeceb; color: #c43f33; font-weight: 600; }
.imp-pill.muted, .pill.muted { background: #f1f4f9; color: var(--muted); }

.doc-remark {
  padding: 6px 11px;
  border-top: 1px solid #eef2f8;
  background: #fafcfe;
  font-size: 11.5px;
  color: #71839a;
}

@container (max-width: 780px) {
  .mapping-board {
    display: flex;
    flex-direction: column;
    gap: 14px;
  }
  .mapping-wires, .gutter { display: none; }
}
@container (max-width: 480px) {
  .m-grid { grid-template-columns: minmax(0, 1fr) 38px 38px 46px 56px; }
  .e-grid, .tbl-card.has-multi .e-grid { grid-template-columns: 18px minmax(0, 1fr) 52px 54px 64px; }
}
</style>
