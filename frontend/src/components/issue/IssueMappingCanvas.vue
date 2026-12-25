<script setup>
import { computed, onActivated, onBeforeUnmount, onDeactivated, onMounted, ref, shallowRef, watch } from 'vue'
import { fmtQty, fromMilli, toMilli } from '../../disposalFlow'
import { groupOptionsByDoc, outstanding } from './matching'

const COLORS = ['#1b65d4', '#0d8a6a', '#7c4dff', '#d97706', '#0284c7', '#be185d', '#0f766e', '#6d28d9']
const LETTERS = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ'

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
const folded = ref(new Set())
const hoverItem = ref(null)
const hoverLine = ref(null)
const pinnedItem = ref(null)

function letterOf(index) {
  if (index < LETTERS.length) return LETTERS[index]
  return LETTERS[index % LETTERS.length] + Math.floor(index / LETTERS.length)
}

function colorOf(index) {
  return COLORS[index % COLORS.length]
}

const itemMeta = computed(() => {
  const map = new Map()
  props.req.items.forEach((item, index) => {
    map.set(item.id, {
      item,
      position: index + 1,
      letter: letterOf(index),
      color: colorOf(index)
    })
  })
  return map
})

const shownItems = computed(() => {
  const rows = props.req.items.map((item, index) => ({
    item,
    position: index + 1,
    letter: letterOf(index),
    color: colorOf(index)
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

function barPercents(item) {
  const total = toMilli(item.qty)
  if (!total) return { issued: 0, planned: 0 }
  const issued = toMilli(item.issued_qty)
  const rem = toMilli(item.remaining_qty)
  const planned = plannedOf(item)
  const issuedPct = Math.min(100, Math.round(issued * 100 / total))
  const plannedPct = Math.min(100 - issuedPct, Math.round(Math.min(planned, rem) * 100 / total))
  return { issued: issuedPct, planned: plannedPct }
}

function isDocAllSelected(doc) {
  return doc.lines.length > 0 && doc.lines.every(line => selectedLineIds.value.has(line.erp_line_id))
}

function docSelectedCount(doc) {
  return doc.lines.filter(line => selectedLineIds.value.has(line.erp_line_id)).length
}

function toggleFold(docId) {
  const next = new Set(folded.value)
  if (next.has(docId)) next.delete(docId)
  else next.add(docId)
  folded.value = next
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
    if (x2 <= start.x + 8) continue
    const bend = (x2 - start.x) * 0.46
    const checked = selectedLineIds.value.has(lineId)
    const over = checked && overflowItems.value.has(itemId)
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
    for (const node of board.value.querySelectorAll('[data-item-slot], [data-erp-line], .erp-doc-card')) {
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
  folded.value = new Set()
  pinnedItem.value = null
  clearHover()
})

watch(
  [shownItems, docGroups, () => props.selected, () => Array.from(folded.value), overflowItems],
  () => { observe() },
  { flush: 'post' }
)
</script>

<template>
  <div class="mapping-wrap">
    <div class="mapping-legend">
      <div class="legend-items">
        <span><i class="swatch-solid"></i>实线 = 本次拟绑</span>
        <span><i class="swatch-dash"></i>虚线 = 候选未选</span>
        <span><i class="swatch-err"></i>红线 = 超出待开量</span>
      </div>
      <span class="legend-tip">悬停或点击物料 / 出库行可高亮映射路径</span>
    </div>

    <div ref="board" class="mapping-board">
      <svg ref="wiresSvg" class="mapping-wires" aria-hidden="true">
        <g v-for="edge in orderedEdges" :key="edge.key" class="wire" :style="{ color: edge.color }"
          :class="{ emph: edge.emph, dimmed: edge.dim, unchecked: !edge.checked }">
          <path :d="edge.path" class="halo" />
          <path :d="edge.path" class="stroke" :stroke-dasharray="edge.checked ? null : '5 4'" />
          <circle :cx="edge.x1" :cy="edge.y1" :r="edge.emph ? 4 : 3" />
          <circle :cx="edge.x2" :cy="edge.y2" :r="edge.emph ? 4 : 3" />
          <g v-if="edge.over" class="wire-alert" :transform="`translate(${edge.midX} ${edge.midY})`">
            <circle r="8.5" /><text y="4">!</text>
          </g>
        </g>
      </svg>

      <!-- 左槽：申请物料 -->
      <div class="bank">
        <div class="bank-head">
          <strong>申请物料槽位 · {{ shownItems.length }} 项</strong>
          <span class="muted">点击锁定聚焦</span>
        </div>

        <div v-if="!shownItems.length" class="bank-empty">当前筛选条件下没有未开齐物料</div>
        <div v-for="{ item, position, letter, color } in shownItems" :key="item.id"
          :data-item-slot="item.id"
          class="mat-slot"
          :style="{ '--node-color': color }"
          :class="{
            over: overflowItems.has(item.id),
            emph: focusItem === item.id,
            dimmed: focusItem !== null && focusItem !== item.id
          }"
          @pointerenter="onPointerEnterItem($event, item.id)"
          @pointerleave="clearHover"
          @click="pinItem(item.id, $event)">
          <div class="mat-head">
            <span class="letter-badge" :style="{ background: color }">{{ letter }}</span>
            <div class="mat-info">
              <div class="mat-title-row">
                <span class="mat-title truncate" :title="item.material">#{{ position }} {{ item.material }}</span>
                <span v-if="!outstanding(item)" class="pill muted"><el-icon><Check /></el-icon>已开齐</span>
                <span v-else-if="overflowItems.has(item.id)" class="pill bad">
                  超出 {{ fromMilli(plannedOf(item) - toMilli(item.remaining_qty)) }} {{ item.unit }}
                </span>
                <span v-else-if="plannedOf(item) === toMilli(item.remaining_qty)" class="pill ok">
                  <el-icon><CircleCheck /></el-icon>本次可开齐
                </span>
                <span v-else-if="plannedOf(item)" class="pill blue">
                  分批 · 剩 {{ fromMilli(toMilli(item.remaining_qty) - plannedOf(item)) }} {{ item.unit }}
                </span>
                <span v-else class="pill muted">待配 {{ fmtQty(item.remaining_qty) }} {{ item.unit }}</span>
              </div>
              <div class="mat-sub">
                <button type="button" class="code-btn mono" title="复制物料编码" @click.stop="emit('copy', item.material_code)">
                  {{ item.material_code }}
                </button>
                <span v-if="item.spec" class="truncate" :title="item.spec">{{ item.spec }}</span>
              </div>
            </div>
          </div>

          <div class="qty-strip">
            <div><small>申请</small><b class="mono">{{ fmtQty(item.qty) }}</b></div>
            <div><small>已开</small><b class="mono">{{ fmtQty(item.issued_qty) }}</b></div>
            <div><small>待开</small><b class="mono">{{ fmtQty(item.remaining_qty) }}</b></div>
            <div>
              <small>本次拟绑</small>
              <b class="mono" :class="{ bad: overflowItems.has(item.id), blue: !overflowItems.has(item.id) && plannedOf(item) > 0, muted: !plannedOf(item) }">
                {{ plannedOf(item) ? '+' + fromMilli(plannedOf(item)) : '0' }} {{ item.unit }}
              </b>
            </div>
          </div>

          <div class="prog-row">
            <div class="stack-bar">
              <i class="seg-issued" :style="{ width: barPercents(item).issued + '%' }"></i>
              <i class="seg-planned" :style="{ width: barPercents(item).planned + '%', background: overflowItems.has(item.id) ? '#c43f33' : color }"></i>
            </div>
            <button v-if="outstanding(item) && !locked && canPick" type="button" class="link pick-btn"
              @click.stop="emit('choose', item.material_code)">
              + 选单
            </button>
          </div>
        </div>
      </div>

      <!-- 中缝 -->
      <div class="gutter" aria-hidden="true">
        <span class="gutter-chip">映射</span>
      </div>

      <!-- 右池：金蝶出库单卡片 -->
      <div class="bank">
        <div class="bank-head">
          <strong>金蝶出库单池 · {{ docGroups.length }} 张</strong>
          <div class="head-ops">
            <button v-if="canRestore && !locked" type="button" class="link" @click="emit('restore')">恢复推荐</button>
            <button v-if="!locked && canPick" type="button" class="link" @click="emit('choose', '')">+ 追加出库单</button>
          </div>
        </div>

        <div v-if="!docGroups.length" class="bank-empty">
          <p>{{ locked ? '当前暂无已匹配的推荐出库单' : '当前暂无已带入的候选出库单' }}</p>
          <div class="empty-ops">
            <button v-if="canRestore && !locked" type="button" class="btn" @click="emit('restore')">恢复备注匹配单据</button>
            <button v-if="!locked && canPick" type="button" class="btn soft-btn" @click="emit('choose', '')">
              <el-icon><Plus /></el-icon>选择或按单号同步出库单
            </button>
          </div>
        </div>

        <article v-for="doc in docGroups" :key="doc.erp_doc_id" class="erp-doc-card"
          :class="{ unapproved: !doc.erp_approved }">
          <header class="doc-head">
            <div class="doc-r1">
              <button type="button" class="fold-btn" :aria-expanded="!folded.has(doc.erp_doc_id)"
                @click="toggleFold(doc.erp_doc_id)">
                <el-icon :size="13"><ArrowRight v-if="folded.has(doc.erp_doc_id)" /><ArrowDown v-else /></el-icon>
              </button>
              <button type="button" class="doc-no mono" title="复制出库单号" @click="emit('copy', doc.erp_doc_no)">
                {{ doc.erp_doc_no }}
              </button>
              <span class="pill" :class="doc.erp_approved ? 'ok' : 'warn'">
                {{ doc.erp_approved ? '已审核' : doc.erp_doc_status_name }}
              </span>
              <span class="pill" :class="doc.is_manual ? 'muted' : 'blue'">
                {{ doc.is_manual ? '手动选单' : '备注匹配' }}
              </span>
              <span class="spacer"></span>
              <button v-if="!locked && doc.lines.length" type="button" class="link" @click="emit('toggle-doc', doc)">
                {{ isDocAllSelected(doc) ? '取消整单' : '全选匹配行' }}
              </button>
              <button v-if="!locked" type="button" class="remove-doc" title="从本次配单移出" aria-label="移出单据"
                @click="emit('remove-doc', doc.erp_doc_id)">
                <el-icon :size="13"><Close /></el-icon>
              </button>
            </div>
            <div class="doc-r2">
              <span class="truncate" :title="doc.erp_remark || '无备注'">{{ doc.erp_remark || '未填写备注' }}</span>
              <span v-if="doc.erp_doc_date" class="mono doc-date">{{ doc.erp_doc_date }}</span>
            </div>
          </header>

          <div v-if="folded.has(doc.erp_doc_id)" class="doc-folded">
            <span>已折叠 {{ doc.lines.length }} 行匹配物料（展开显示连线）</span>
            <strong class="blue">已选 {{ docSelectedCount(doc) }}/{{ doc.lines.length }} 行</strong>
          </div>
          <div v-else class="doc-lines">
            <div v-for="pair in doc.lines" :key="pair.erp_line_id"
              :data-erp-line="pair.erp_line_id"
              :data-target-item="pair.req_item_id"
              class="erp-line-row"
              :style="{ '--node-color': itemMeta.get(pair.req_item_id)?.color || '#1b65d4' }"
              :class="{
                checked: selectedLineIds.has(pair.erp_line_id),
                locked,
                emph: lineEmph(pair),
                dimmed: lineDimmed(pair)
              }"
              @pointerenter="onPointerEnterLine($event, pair)"
              @pointerleave="clearHover"
              @click="onLineRowClick(pair, $event)">
              <input type="checkbox" :disabled="locked"
                :checked="selectedLineIds.has(pair.erp_line_id)"
                :aria-label="`${doc.erp_doc_no} 第 ${pair.erp_line_no} 行 ${pair.material_code}`"
                @change="emit('toggle-line', pair, $event.target.checked)" />
              <span class="letter-badge mini" :style="{ background: itemMeta.get(pair.req_item_id)?.color || '#1b65d4' }">
                {{ itemMeta.get(pair.req_item_id)?.letter || '?' }}
              </span>
              <div class="line-main">
                <div class="line-top">
                  <span class="mono muted">#{{ pair.erp_line_no ?? '—' }}</span>
                  <strong class="mono">{{ pair.material_code }}</strong>
                  <span class="muted truncate">{{ pair.material || itemMeta.get(pair.req_item_id)?.item.material || '' }}</span>
                  <span v-if="pair.is_shared" class="pill warn" title="该出库行同时匹配其他待开申请，请核对后手动勾选">多单共用</span>
                </div>
                <div class="line-sub">
                  <span>项目 {{ pair.erp_project_code || '—' }}</span>
                  <select v-if="(targetsByCode.get(pair.material_code)?.length || 0) > 1"
                    class="target-select" :disabled="locked" :value="pair.req_item_id"
                    @change="emit('set-target', { pair, itemId: Number($event.target.value) })">
                    <option v-for="t in targetsByCode.get(pair.material_code)" :key="t.item.id" :value="t.item.id">
                      → 项次 #{{ t.position }}（待开 {{ fmtQty(t.item.remaining_qty) }} {{ t.item.unit }}）
                    </option>
                  </select>
                </div>
              </div>
              <div class="line-qty">
                <b class="mono" :class="{
                  bad: selectedLineIds.has(pair.erp_line_id) && overflowItems.has(pair.req_item_id),
                  blue: selectedLineIds.has(pair.erp_line_id) && !overflowItems.has(pair.req_item_id)
                }">
                  {{ fmtQty(pair.qty) }} {{ pair.unit || itemMeta.get(pair.req_item_id)?.item.unit || '' }}
                </b>
                <small>{{ selectedLineIds.has(pair.erp_line_id) ? (overflowItems.has(pair.req_item_id) ? '超量' : '已勾选') : locked ? '待接单' : '点击勾选' }}</small>
              </div>
            </div>
          </div>
        </article>
      </div>
    </div>
  </div>
</template>

<style scoped>
.mapping-wrap {
  container-type: inline-size;
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.mapping-legend {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 6px 12px;
  font-size: 12px;
  color: var(--muted);
}
.legend-items {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
}
.legend-items span {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}
.swatch-solid, .swatch-dash, .swatch-err {
  display: inline-block;
  width: 16px;
}
.swatch-solid { height: 2.5px; border-radius: 2px; background: var(--blue); }
.swatch-dash { border-top: 2px dashed #90a2b8; }
.swatch-err { height: 2.5px; border-radius: 2px; background: #c43f33; }

.mapping-board {
  position: relative;
  isolation: isolate;
  display: grid;
  grid-template-columns: minmax(250px, 44%) minmax(46px, 8%) minmax(260px, 48%);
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
.wire { transition: opacity .15s; }
.wire.dimmed { opacity: .15; }
.wire .halo { fill: none; stroke: #fff; stroke-width: 5.5; opacity: .88; }
.wire .stroke { fill: none; stroke: currentColor; stroke-width: 2.2; opacity: .92; }
.wire.unchecked .stroke { stroke-width: 1.5; opacity: .48; }
.wire.emph .stroke { stroke-width: 3.2; opacity: 1; }
.wire circle { fill: currentColor; }
.wire-alert circle { fill: #c43f33; stroke: #fff; stroke-width: 1.5; }
.wire-alert text { fill: #fff; font: 700 12px sans-serif; text-anchor: middle; }

.bank {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-width: 0;
}
.bank-head {
  padding: 7px 11px;
  border-radius: 8px;
  border: 1px solid var(--line);
  background: #f6f9fd;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-size: 12px;
}
.bank-head strong { color: var(--ink); font-size: 12.5px; }
.head-ops { display: flex; align-items: center; gap: 10px; }
.gutter { display: flex; justify-content: center; padding-top: 7px; }
.gutter-chip {
  font-size: 11.5px;
  color: var(--muted);
  padding: 2px 7px;
  border-radius: 99px;
  border: 1px solid var(--line);
  background: #f6f9fd;
}

.bank-empty {
  border: 1px dashed #cfdbe9;
  border-radius: 10px;
  padding: 28px 16px;
  text-align: center;
  color: var(--muted);
  font-size: 12.5px;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 10px;
}
.empty-ops { display: flex; flex-wrap: wrap; justify-content: center; gap: 8px; }
.soft-btn {
  background: #eef5ff;
  border-color: #c1dafd;
  color: var(--blue);
  font-weight: 600;
}

.mat-slot {
  border: 1px solid #dfe7f2;
  border-radius: 10px;
  background: #fff;
  padding: 10px 12px;
  cursor: pointer;
  transition: border-color .14s, box-shadow .14s, opacity .14s;
}
.mat-slot:hover { border-color: #a6c7fa; }
.mat-slot.over { border-color: #df6960; background: #fffafa; }
.mat-slot.emph, .erp-line-row.emph {
  box-shadow: 0 0 0 2px var(--node-color, var(--blue));
  border-color: var(--node-color, var(--blue));
}
.mat-slot.dimmed, .erp-line-row.dimmed { opacity: .45; }

.mat-head { display: flex; align-items: flex-start; gap: 9px; }
.letter-badge {
  width: 22px;
  height: 22px;
  border-radius: 6px;
  color: #fff;
  font-weight: 700;
  font-size: 12px;
  display: grid;
  place-items: center;
  flex: none;
}
.letter-badge.mini { width: 20px; height: 20px; font-size: 11px; }
.mat-info { flex: 1; min-width: 0; }
.mat-title-row { display: flex; align-items: center; justify-content: space-between; gap: 6px; }
.mat-title { font-weight: 600; font-size: 13px; color: var(--ink); }
.mat-sub {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 2px;
  font-size: 12px;
  color: var(--muted);
  min-width: 0;
}
.code-btn { color: var(--blue); font-weight: 600; font-size: 12px; }
.code-btn:hover { text-decoration: underline; }

.qty-strip {
  margin-top: 8px;
  padding: 6px 9px;
  border-radius: 8px;
  background: #f6f9fd;
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 6px;
  font-size: 12px;
}
.qty-strip small { font-size: 11px; color: var(--muted); display: block; }
.qty-strip b { font-size: 12.5px; color: var(--ink); }
.qty-strip b.blue { color: var(--blue); }
.qty-strip b.bad, .line-qty b.bad { color: #c43f33; }
.qty-strip b.muted { color: #8c9db4; }

.prog-row { margin-top: 8px; display: flex; align-items: center; gap: 8px; }
.stack-bar {
  flex: 1;
  height: 6px;
  border-radius: 99px;
  background: #e8eef6;
  overflow: hidden;
  display: flex;
}
.seg-issued { display: block; height: 100%; background: var(--ok); }
.seg-planned { display: block; height: 100%; transition: width .16s; }
.pick-btn { font-size: 12px; }

.erp-doc-card {
  border: 1px solid #dfe7f2;
  border-radius: 10px;
  background: #fff;
  overflow: hidden;
}
.erp-doc-card.unapproved { border-color: #f0c26b; }
.doc-head {
  padding: 8px 11px;
  background: #f6f9fd;
  border-bottom: 1px solid var(--line);
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.erp-doc-card.unapproved .doc-head { background: #fffaf0; }
.doc-r1 { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; font-size: 12px; }
.fold-btn { width: 18px; height: 18px; color: var(--muted); border-radius: 4px; }
.fold-btn:hover { background: #e8f0fc; color: var(--blue); }
.doc-no { font-size: 13px; font-weight: 700; color: var(--ink); }
.doc-no:hover { color: var(--blue); }
.remove-doc { width: 22px; height: 22px; border-radius: 5px; color: var(--muted); }
.remove-doc:hover { background: #feecec; color: #c43f33; }
.doc-r2 {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding-left: 22px;
  font-size: 11.5px;
  color: var(--muted);
}
.doc-date { flex: none; }

.doc-folded {
  padding: 9px 12px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 12px;
  color: var(--muted);
}
.erp-line-row {
  padding: 9px 11px;
  border-top: 1px solid #eef2f8;
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12px;
  cursor: pointer;
  transition: background .12s, opacity .14s;
}
.erp-line-row:first-child { border-top: 0; }
.erp-line-row.locked { cursor: default; }
.erp-line-row:not(.locked):hover { background: #f6faff; }
.erp-line-row.checked { background: #eef5ff; }
.line-main { flex: 1; min-width: 0; }
.line-top { display: flex; align-items: center; gap: 5px; flex-wrap: wrap; }
.line-sub {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin-top: 2px;
  font-size: 11.5px;
  color: var(--muted);
}
.target-select {
  height: 24px;
  padding: 0 6px;
  border-radius: 5px;
  border: 1px solid #cbd7e7;
  background: #fff;
  font-size: 11.5px;
  color: var(--ink);
  max-width: 100%;
}
.line-qty { text-align: right; flex: none; }
.line-qty b { display: block; font-size: 13px; color: var(--ink); }
.line-qty b.blue { color: var(--blue); }
.line-qty small { font-size: 11px; color: var(--muted); }

.pill {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  font-size: 11.5px;
  font-weight: 500;
  padding: 1px 6px;
  border-radius: 5px;
  border: 1px solid transparent;
  white-space: nowrap;
}
.pill.blue { background: #edf4ff; color: var(--blue); border-color: #c5ddfd; }
.pill.ok { background: #e6f6ef; color: #0c7a52; border-color: #b4e6d2; }
.pill.warn { background: #fff5e3; color: #ad5a00; border-color: #f4d69c; }
.pill.bad { background: #fef0ef; color: #c43f33; border-color: #f6c2be; font-weight: 600; }
.pill.muted { background: #f1f4f9; color: var(--muted); border-color: #e0e7f1; }

@container (max-width: 760px) {
  .mapping-board {
    display: flex;
    flex-direction: column;
    gap: 14px;
  }
  .mapping-wires, .gutter, .legend-tip { display: none; }
}
@container (max-width: 480px) {
  .qty-strip { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
</style>
