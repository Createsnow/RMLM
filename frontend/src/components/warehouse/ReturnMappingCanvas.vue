<script setup>
import { computed, nextTick, onActivated, onBeforeUnmount, onDeactivated, onMounted, ref, shallowRef, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { fmtQty, fromMilli, toMilli } from '../../disposalFlow'
import { isWireCrossDoc } from './returnWork'

const COLORS = ['#1b65d4', '#0d8a6a', '#7c4dff', '#d97706', '#0284c7', '#be185d', '#0f766e', '#6d28d9']
const LETTERS = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ'

function letterOf(index) {
  return index < LETTERS.length ? LETTERS[index] : LETTERS[index % LETTERS.length] + Math.floor(index / LETTERS.length)
}

const props = defineProps({
  outboundGroups: { type: Array, default: () => [] },
  tlDocs: { type: Array, default: () => [] },
  wires: { type: Array, default: () => [] },
  review: { type: Object, required: true },
  multiReq: Boolean,
  canAllocate: Boolean,
  canPick: Boolean,
  highlightEventId: { type: Number, default: null }
})

const emit = defineEmits([
  'add-wire',
  'update-wire',
  'remove-wire',
  'remove-doc',
  'open-drawer',
  'copy'
])

const board = ref(null)
const wiresSvg = ref(null)
const linking = ref(null) // { side: 'left'|'right', id: number }
const hoverKey = ref(null) // 'ev:1' | 'tl:2' | 'wire:1:2'
const editingWireKey = ref(null)
const editQtyText = ref('')
const popPos = ref({ left: 0, top: 0 })
const edges = shallowRef([])
const rubberPath = ref('')

let dragState = null
let rafId = 0
let ro = null
let mo = null

const allEvents = computed(() => props.outboundGroups.flatMap(g => g.events))
const evById = computed(() => new Map(allEvents.value.map(e => [e.event_id, e])))
const evMeta = computed(() => {
  const map = new Map()
  allEvents.value.forEach((ev, idx) => {
    map.set(ev.event_id, { letter: letterOf(idx), color: COLORS[idx % COLORS.length] })
  })
  return map
})

const lineInfoById = computed(() => {
  const map = new Map()
  for (const doc of props.tlDocs) {
    for (const line of doc.lines || []) {
      map.set(line.id, { doc, line })
    }
  }
  return map
})

const wireByKey = computed(() => new Map(props.wires.map(w => [w.key, w])))

const evPlannedM = evId => props.review.plannedByEvent?.get(evId) || 0
const evRemM = ev => Math.max(0, toMilli(ev.rest) - evPlannedM(ev.event_id))
const linePlannedM = lineId => props.review.plannedByLine?.get(lineId) || 0
const lineRemM = line => Math.max(0, toMilli(line.unallocated_qty ?? line.qty) - linePlannedM(line.id))

const activeLinkingHint = computed(() => {
  if (!linking.value) return null
  if (linking.value.side === 'left') {
    const ev = evById.value.get(linking.value.id)
    if (!ev) return null
    const m = evMeta.value.get(ev.event_id)
    return {
      side: 'left',
      title: `[${m?.letter || ''}] ${ev.material_code} · ${ev.material}`,
      remText: `${fmtQty(fromMilli(evRemM(ev)))} ${ev.unit || ''}`.trim()
    }
  }
  const info = lineInfoById.value.get(linking.value.id)
  if (!info) return null
  return {
    side: 'right',
    title: `${info.doc.no} · ${info.line.material_code} · ${info.line.material}`,
    remText: `${fmtQty(fromMilli(lineRemM(info.line)))} ${info.line.unit || ''}`.trim()
  }
})

const editingWireDetail = computed(() => {
  if (!editingWireKey.value) return null
  const wire = wireByKey.value.get(editingWireKey.value)
  if (!wire) return null
  const ev = evById.value.get(wire.eventId)
  const info = lineInfoById.value.get(wire.erpLineId)
  if (!ev || !info) return null
  const maxEv = evRemM(ev) + wire.qtyMilli
  const maxLn = lineRemM(info.line) + wire.qtyMilli
  const maxMilli = Math.min(maxEv, maxLn)
  return {
    wire,
    ev,
    doc: info.doc,
    line: info.line,
    cross: isWireCrossDoc(ev, info.line),
    maxMilli,
    maxText: fmtQty(fromMilli(maxMilli))
  }
})

watch(editingWireDetail, detail => {
  if (!detail) {
    editingWireKey.value = null
    return
  }
  editQtyText.value = fmtQty(fromMilli(detail.wire.qtyMilli))
  nextTick(updatePopoverPosition)
})

function cancelLinking() {
  linking.value = null
  rubberPath.value = ''
}

function closePopover() {
  editingWireKey.value = null
}

function leftRowState(ev) {
  const planned = evPlannedM(ev.event_id)
  const rem = evRemM(ev)
  const base = {
    planned,
    rem,
    statusText: rem === 0 ? '将核平' : planned > 0 ? '部分核' : '待连线',
    statusTone: rem === 0 ? 'done' : planned > 0 ? 'part' : 'idle',
    rowCls: {},
    portCls: { connected: planned > 0 },
    cta: null
  }

  if (linking.value) {
    if (linking.value.side === 'left') {
      if (linking.value.id === ev.event_id) {
        base.rowCls['linking-src'] = true
        base.portCls.active = true
      } else {
        base.rowCls.dim = true
      }
    } else {
      const info = lineInfoById.value.get(linking.value.id)
      if (info) {
        const tlRem = lineRemM(info.line)
        const existing = wireByKey.value.get(`${ev.event_id}:${info.line.id}`)
        if (info.line.material_code === ev.material_code && ((rem > 0 && tlRem > 0) || existing)) {
          const cross = isWireCrossDoc(ev, info.line)
          base.rowCls[cross ? 'target-cross' : 'target-valid'] = true
          base.portCls[cross ? 'target-warn' : 'target-ok'] = true
          const addable = Math.min(rem, tlRem)
          base.cta = existing
            ? { text: `已连 ${fmtQty(fromMilli(existing.qtyMilli))} · 点改量`, warn: cross }
            : { text: `${cross ? '跨单连' : '点连'} +${fmtQty(fromMilli(addable))}`, warn: cross }
        } else {
          base.rowCls['target-invalid'] = true
        }
      }
    }
  } else if (hoverKey.value) {
    const [kind, id] = hoverKey.value.split(':')
    let emph = false
    if (kind === 'ev') emph = Number(id) === ev.event_id
    else if (kind === 'tl') emph = props.wires.some(w => w.eventId === ev.event_id && w.erpLineId === Number(id))
    else if (kind === 'wire') emph = props.wires.some(w => w.key === hoverKey.value.slice(5) && w.eventId === ev.event_id)
    base.rowCls.emph = emph
    base.rowCls.dim = !emph
  }

  if (props.highlightEventId && props.highlightEventId === ev.event_id) {
    base.rowCls.highlighted = true
  }
  return base
}

function rightRowState(doc, line) {
  const planned = linePlannedM(line.id)
  const rem = lineRemM(line)
  const cancelled = doc.erp_cancel_status === 'B'
  const unapproved = !cancelled && !doc.erp_approved
  const base = {
    planned,
    rem,
    statusText: cancelled ? '已作废' : unapproved ? '未审' : rem === 0 ? '将摊完' : planned > 0 ? '部分摊' : '待连线',
    statusTone: cancelled || unapproved ? 'block' : rem === 0 ? 'done' : planned > 0 ? 'part' : 'idle',
    rowCls: {},
    portCls: { connected: planned > 0 },
    cta: null
  }

  if (linking.value) {
    if (linking.value.side === 'right') {
      if (linking.value.id === line.id) {
        base.rowCls['linking-src'] = true
        base.portCls.active = true
      } else {
        base.rowCls.dim = true
      }
    } else {
      const ev = evById.value.get(linking.value.id)
      if (ev) {
        const evRem = evRemM(ev)
        const existing = wireByKey.value.get(`${ev.event_id}:${line.id}`)
        if (!cancelled && line.material_code === ev.material_code && ((rem > 0 && evRem > 0) || existing)) {
          const cross = isWireCrossDoc(ev, line)
          base.rowCls[cross ? 'target-cross' : 'target-valid'] = true
          base.portCls[cross ? 'target-warn' : 'target-ok'] = true
          const addable = Math.min(rem, evRem)
          base.cta = existing
            ? { text: `已连 ${fmtQty(fromMilli(existing.qtyMilli))} · 点改量`, warn: cross }
            : { text: `${cross ? '跨单连' : '点连'} +${fmtQty(fromMilli(addable))}`, warn: cross }
        } else {
          base.rowCls['target-invalid'] = true
        }
      }
    }
  } else if (hoverKey.value) {
    const [kind, id] = hoverKey.value.split(':')
    let emph = false
    if (kind === 'tl') emph = Number(id) === line.id
    else if (kind === 'ev') emph = props.wires.some(w => w.erpLineId === line.id && w.eventId === Number(id))
    else if (kind === 'wire') emph = props.wires.some(w => w.key === hoverKey.value.slice(5) && w.erpLineId === line.id)
    base.rowCls.emph = emph
    base.rowCls.dim = !emph
  }
  return base
}

function connectPair(evId, lineId) {
  const ev = evById.value.get(evId)
  const info = lineInfoById.value.get(lineId)
  if (!ev || !info) return
  if (info.doc.erp_cancel_status === 'B') {
    ElMessage.warning('该退库单已作废，禁止连线')
    return
  }
  if (ev.material_code !== info.line.material_code) {
    ElMessage.warning(`禁止连线：物料编码不一致（${ev.material_code} ≠ ${info.line.material_code}）`)
    return
  }
  const key = `${evId}:${lineId}`
  const existing = wireByKey.value.get(key)
  if (existing) {
    cancelLinking()
    editingWireKey.value = key
    ElMessage.info('两者已存在连线，可在弹窗中直接改量或断开')
    return
  }
  const evRem = evRemM(ev)
  const tlRem = lineRemM(info.line)
  if (evRem <= 0 || tlRem <= 0) {
    ElMessage.warning('其中一端剩余可连数量为 0，请先调整或断开已有连线')
    return
  }
  const qtyMilli = Math.min(evRem, tlRem)
  emit('add-wire', { eventId: evId, erpDocId: info.doc.id, erpLineId: lineId, qtyMilli })
  cancelLinking()
  editingWireKey.value = key
  if (isWireCrossDoc(ev, info.line)) {
    ElMessage.warning(`已建立跨源单连线（×${fmtQty(fromMilli(qtyMilli))}），对账台将标记源单不符`)
  }
}

function onClickLeftRow(ev, event) {
  if (!props.canAllocate) return
  if (event.target.closest('button, input, a') || window.getSelection()?.toString()) return
  editingWireKey.value = null
  if (!linking.value) {
    if (evRemM(ev) <= 0) {
      ElMessage.info('该退库明细已全量连线，可点击连线上的数量胶囊拆量或断开')
      return
    }
    linking.value = { side: 'left', id: ev.event_id }
    return
  }
  if (linking.value.side === 'left') {
    if (linking.value.id === ev.event_id) cancelLinking()
    else linking.value = { side: 'left', id: ev.event_id }
    return
  }
  connectPair(ev.event_id, linking.value.id)
}

function onClickRightRow(doc, line, event) {
  if (!props.canAllocate) return
  if (event.target.closest('button, input, a') || window.getSelection()?.toString()) return
  editingWireKey.value = null
  if (!linking.value) {
    if (doc.erp_cancel_status === 'B') {
      ElMessage.warning('已作废退库单不可连线')
      return
    }
    if (lineRemM(line) <= 0) {
      ElMessage.info('该退库单明细已全部分摊，可点击连线上的数量胶囊拆量或断开')
      return
    }
    linking.value = { side: 'right', id: line.id }
    return
  }
  if (linking.value.side === 'right') {
    if (linking.value.id === line.id) cancelLinking()
    else linking.value = { side: 'right', id: line.id }
    return
  }
  connectPair(linking.value.id, line.id)
}

function startDragPort(event, side, id) {
  if (!props.canAllocate) return
  event.stopPropagation()
  event.preventDefault()
  editingWireKey.value = null
  dragState = { side, id, moved: false, startX: event.clientX, startY: event.clientY }
  linking.value = { side, id }
}

function onGlobalMouseMove(event) {
  if (!linking.value || !board.value) return
  if (dragState && (Math.abs(event.clientX - dragState.startX) > 6 || Math.abs(event.clientY - dragState.startY) > 6)) {
    dragState.moved = true
  }
  const bRect = board.value.getBoundingClientRect()
  const sel = linking.value.side === 'left'
    ? `.port-right[data-port-id="${linking.value.id}"]`
    : `.port-left[data-port-id="${linking.value.id}"]`
  const pEl = board.value.querySelector(sel)
  if (!pEl) {
    rubberPath.value = ''
    return
  }
  const pr = pEl.getBoundingClientRect()
  const x1 = pr.left + pr.width / 2 - bRect.left
  const y1 = pr.top + pr.height / 2 - bRect.top
  const x2 = event.clientX - bRect.left
  const y2 = event.clientY - bRect.top
  const dx = Math.max(36, Math.abs(x2 - x1) * 0.45)
  const c1x = linking.value.side === 'left' ? x1 + dx : x1 - dx
  const c2x = linking.value.side === 'left' ? x2 - dx : x2 + dx
  rubberPath.value = `M ${x1} ${y1} C ${c1x} ${y1}, ${c2x} ${y2}, ${x2} ${y2}`
}

function onGlobalMouseUp(event) {
  if (!dragState) return
  const ds = dragState
  dragState = null
  if (!ds.moved) return
  const target = document.elementFromPoint(event.clientX, event.clientY)
  if (ds.side === 'left') {
    const row = target?.closest?.('.right-row')
    if (row) connectPair(ds.id, Number(row.dataset.tlId))
    else cancelLinking()
  } else {
    const row = target?.closest?.('.left-row')
    if (row) connectPair(Number(row.dataset.evId), ds.id)
    else cancelLinking()
  }
}

function onGlobalKeyDown(event) {
  if (event.key === 'Escape') {
    if (linking.value) cancelLinking()
    else if (editingWireKey.value) closePopover()
  }
}

function openWirePopover(event, wireKey) {
  event.stopPropagation()
  cancelLinking()
  editingWireKey.value = editingWireKey.value === wireKey ? null : wireKey
}

function stepSizeFor(maxMilli) {
  return maxMilli < 1000 ? 100 : 1000
}

function applyEditQty(nextMilli) {
  const detail = editingWireDetail.value
  if (!detail) return
  if (!Number.isFinite(nextMilli) || nextMilli <= 0) {
    ElMessage.warning('分摊数量必须大于 0')
    editQtyText.value = fmtQty(fromMilli(detail.wire.qtyMilli))
    return
  }
  const clamped = Math.min(Math.round(nextMilli), detail.maxMilli)
  if (nextMilli > detail.maxMilli) {
    ElMessage.warning(`超出上限，最大可连 ${detail.maxText}`)
  }
  emit('update-wire', { key: detail.wire.key, qtyMilli: clamped })
  editQtyText.value = fmtQty(fromMilli(clamped))
}

function onInputQtyCommit() {
  const raw = String(editQtyText.value || '').trim()
  const num = Number(raw)
  if (!raw || !Number.isFinite(num) || num <= 0) {
    ElMessage.warning('请输入大于 0 的有效数量（最多 3 位小数）')
    if (editingWireDetail.value) editQtyText.value = fmtQty(fromMilli(editingWireDetail.value.wire.qtyMilli))
    return
  }
  const milli = toMilli(num)
  if (Math.abs(num * 1000 - milli) > 1e-6) {
    ElMessage.warning('分摊数量最多保留 3 位小数')
    if (editingWireDetail.value) editQtyText.value = fmtQty(fromMilli(editingWireDetail.value.wire.qtyMilli))
    return
  }
  applyEditQty(milli)
}

function stepEditQty(delta) {
  const detail = editingWireDetail.value
  if (!detail) return
  const step = stepSizeFor(detail.maxMilli)
  const next = detail.wire.qtyMilli + delta * step
  if (next <= 0) applyEditQty(Math.min(1, detail.maxMilli))
  else applyEditQty(next)
}

function removeEditingWire() {
  if (!editingWireKey.value) return
  emit('remove-wire', editingWireKey.value)
  editingWireKey.value = null
}

function pillWidth(text) {
  let width = 16
  for (const ch of String(text || '')) {
    width += ch.charCodeAt(0) > 127 ? 11 : 6.8
  }
  return Math.max(38, Math.round(width))
}

function recomputeWires() {
  const el = board.value
  if (!el) {
    edges.value = []
    return
  }
  const bRect = el.getBoundingClientRect()
  if (bRect.width < 10) {
    edges.value = []
    return
  }

  const raw = []
  for (const w of props.wires) {
    const lPort = el.querySelector(`.port-right[data-port-id="${w.eventId}"]`)
    const rPort = el.querySelector(`.port-left[data-port-id="${w.erpLineId}"]`)
    if (!lPort || !rPort) continue
    const lr = lPort.getBoundingClientRect()
    const rr = rPort.getBoundingClientRect()
    const x1 = lr.left + lr.width / 2 - bRect.left
    const y1 = lr.top + lr.height / 2 - bRect.top
    const x2 = rr.left + rr.width / 2 - bRect.left
    const y2 = rr.top + rr.height / 2 - bRect.top
    const dx = Math.max(38, (x2 - x1) * 0.45)
    const d = `M ${x1} ${y1} C ${x1 + dx} ${y1}, ${x2 - dx} ${y2}, ${x2} ${y2}`

    const ev = evById.value.get(w.eventId)
    const info = lineInfoById.value.get(w.erpLineId)
    const cross = Boolean(ev && info && isWireCrossDoc(ev, info.line))
    const color = cross ? '#d97706' : (evMeta.value.get(w.eventId)?.color || '#1b65d4')
    const qtyText = fmtQty(fromMilli(w.qtyMilli))
    const label = cross ? `×${qtyText} 跨` : `×${qtyText}`
    raw.push({
      key: w.key,
      eventId: w.eventId,
      erpLineId: w.erpLineId,
      d,
      x: (x1 + x2) / 2,
      y: (y1 + y2) / 2,
      label,
      pw: pillWidth(label),
      color,
      cross
    })
  }

  raw.sort((a, b) => a.y - b.y)
  for (let i = 1; i < raw.length; i++) {
    if (Math.abs(raw[i].y - raw[i - 1].y) < 22) {
      raw[i].y = raw[i - 1].y + 22
    }
  }
  edges.value = raw
  updatePopoverPosition()
}

function updatePopoverPosition() {
  if (!editingWireKey.value || !board.value) return
  const edge = edges.value.find(e => e.key === editingWireKey.value)
  if (!edge) return
  const bWidth = board.value.clientWidth || 1000
  const left = Math.max(12, Math.min(bWidth - 274, Math.round(edge.x - 130)))
  const top = Math.max(12, Math.round(edge.y + 18))
  popPos.value = { left, top }
}

function scheduleRedraw() {
  if (rafId) cancelAnimationFrame(rafId)
  rafId = requestAnimationFrame(() => {
    rafId = 0
    recomputeWires()
  })
}

function edgeState(edge) {
  if (hoverKey.value && !linking.value) {
    const [kind, id] = hoverKey.value.split(':')
    const emph =
      (kind === 'ev' && Number(id) === edge.eventId) ||
      (kind === 'tl' && Number(id) === edge.erpLineId) ||
      (kind === 'wire' && hoverKey.value.slice(5) === edge.key)
    return { emph, dim: !emph }
  }
  if (editingWireKey.value) {
    const emph = editingWireKey.value === edge.key
    return { emph, dim: !emph }
  }
  return { emph: false, dim: false }
}

function setHover(key) {
  if (linking.value) return
  hoverKey.value = key
}

function shortDocTail(no) {
  const s = String(no || '')
  return s.length > 6 ? s.slice(-6) : s
}

watch(
  [() => props.outboundGroups, () => props.tlDocs, () => props.wires],
  () => {
    if (linking.value) {
      const valid = linking.value.side === 'left'
        ? evById.value.has(linking.value.id)
        : lineInfoById.value.has(linking.value.id)
      if (!valid) cancelLinking()
    }
    nextTick(scheduleRedraw)
  },
  { deep: true }
)

onMounted(() => {
  window.addEventListener('mousemove', onGlobalMouseMove)
  window.addEventListener('mouseup', onGlobalMouseUp)
  window.addEventListener('keydown', onGlobalKeyDown)
  window.addEventListener('resize', scheduleRedraw)
  if (board.value && typeof ResizeObserver !== 'undefined') {
    ro = new ResizeObserver(scheduleRedraw)
    ro.observe(board.value)
  }
  if (board.value && typeof MutationObserver !== 'undefined') {
    mo = new MutationObserver(scheduleRedraw)
    mo.observe(board.value, { childList: true, subtree: true })
  }
  nextTick(scheduleRedraw)
})

onActivated(() => nextTick(scheduleRedraw))
onDeactivated(() => {
  cancelLinking()
  closePopover()
})

onBeforeUnmount(() => {
  window.removeEventListener('mousemove', onGlobalMouseMove)
  window.removeEventListener('mouseup', onGlobalMouseUp)
  window.removeEventListener('keydown', onGlobalKeyDown)
  window.removeEventListener('resize', scheduleRedraw)
  if (rafId) cancelAnimationFrame(rafId)
  ro?.disconnect()
  mo?.disconnect()
})

defineExpose({ cancelLinking, closePopover, scheduleRedraw })
</script>

<template>
  <div class="rmap-wrap">
    <!-- 连线交互引导条 -->
    <div class="wire-banner" :class="{ linking: !!activeLinkingHint }">
      <template v-if="activeLinkingHint">
        <span class="dot-pulse" aria-hidden="true"></span>
        <span class="banner-text">
          正在手动连线：<strong>{{ activeLinkingHint.title }}</strong>（剩余 <b>{{ activeLinkingHint.remText }}</b>）
          → 请点击对侧高亮的同物料明细行
        </span>
        <span class="spacer"></span>
        <button type="button" class="mini-btn" @click="cancelLinking">取消 (Esc)</button>
      </template>
      <template v-else>
        <el-icon :size="15" class="banner-ic"><Connection /></el-icon>
        <span class="banner-text">
          <template v-if="canAllocate">
            点击任意行或行边 <b>● 端口</b>（亦支持拖拽）再点对侧同物料行即可<b>手动连线</b>；点击连线上的<b>数量胶囊</b>可改量或断开。
          </template>
          <template v-else>
            当前为只读视图，悬停任意行或连线可查看出库单与退库单对应关系。
          </template>
        </span>
      </template>
    </div>

    <div class="rmap-scroll">
      <div ref="board" class="rmap-board" @click.self="closePopover">
        <!-- 左子表：出库单分组下的待核销退库明细 -->
        <div class="col-pane">
          <div class="col-head">
            <span>出库单 · 待核销退库明细</span>
            <span class="col-sub">共 {{ outboundGroups.length }} 组 · {{ allEvents.length }} 项</span>
          </div>

          <div v-for="group in outboundGroups" :key="group.key" class="doc-card">
            <div class="doc-card-hd">
              <span class="hd-tag info">{{ group.docNo ? '出库单' : '待归单' }}</span>
              <span class="mono doc-no" :title="group.docNo ? '点击复制出库单号' : ''"
                @click="group.docNo && emit('copy', group.docNo)">{{ group.label }}</span>
              <span v-if="multiReq" class="hd-tag muted">{{ group.reqNo }}</span>
              <span class="spacer"></span>
              <span class="hd-cnt">{{ group.events.length }} 项</span>
            </div>

            <div class="tbl-hdr">
              <span>物料编码</span>
              <span>物料名称</span>
              <span class="ctr-col">单位</span>
              <span class="num-col">数量</span>
              <span class="num-col">待核</span>
              <span class="num-col">未核</span>
              <span class="num-col">状态</span>
            </div>

            <div v-for="ev in group.events" :key="ev.event_id" class="mat-row left-row"
              :class="[leftRowState(ev).rowCls, { readonly: !canAllocate }]" :data-ev-id="ev.event_id"
              @mouseenter="setHover('ev:' + ev.event_id)" @mouseleave="setHover(null)"
              @click="onClickLeftRow(ev, $event)">
              <div class="r-line1">
                <div class="code-cell">
                  <span class="badge-letter" :style="{ background: evMeta.get(ev.event_id)?.color }">
                    {{ evMeta.get(ev.event_id)?.letter }}
                  </span>
                  <span class="mono code-txt truncate" :title="ev.material_code">{{ ev.material_code }}</span>
                </div>
                <span class="name-txt truncate" :title="ev.material">{{ ev.material }}</span>
                <span class="unit-txt truncate">{{ ev.unit || '—' }}</span>
                <span class="mono num-col">{{ fmtQty(ev.qty) }}</span>
                <span class="mono num-col qty-plan">{{ fmtQty(fromMilli(leftRowState(ev).planned)) }}</span>
                <span class="mono num-col qty-rem" :class="leftRowState(ev).rem === 0 ? 'zero' : 'left'">
                  {{ fmtQty(fromMilli(leftRowState(ev).rem)) }}
                </span>
                <span class="st-pill" :class="leftRowState(ev).statusTone">{{ leftRowState(ev).statusText }}</span>
              </div>
              <div class="r-line2">
                <span class="spec-txt truncate" :title="ev.spec || '无规格'">{{ ev.spec || '—' }}</span>
                <span v-if="ev.return_kind === 'SCRAP'" class="mini-flag scrap">报废</span>
                <span v-if="ev.overdue_diff" class="mini-flag over">超期</span>
                <span v-if="leftRowState(ev).cta" class="mini-flag"
                  :class="leftRowState(ev).cta.warn ? 'link-cta-warn' : 'link-cta'">
                  {{ leftRowState(ev).cta.text }}
                </span>
              </div>
              <div class="port port-right" :class="leftRowState(ev).portCls"
                :data-port-id="ev.event_id"
                :title="canAllocate ? '点击或拖拽此端口，连线到右侧退库单明细' : ''"
                @mousedown="startDragPort($event, 'left', ev.event_id)"></div>
            </div>
          </div>
        </div>

        <!-- 中间连线通道 -->
        <div class="wire-gutter" aria-hidden="true"></div>

        <!-- 右子表：金蝶退库单（其他入库单 TL） -->
        <div class="col-pane">
          <div class="col-head">
            <span>金蝶退库单（其他入库单 TL）</span>
            <span class="col-sub">已接入 {{ tlDocs.length }} 张 · 支持多单并行连线</span>
          </div>

          <div v-if="!tlDocs.length" class="empty-right">
            <el-icon :size="26" class="empty-ic"><Document /></el-icon>
            <strong>暂未接入金蝶退库单</strong>
            <p>点击「+ 添加退库单」从右侧抽屉选择 1 张或多张退库单加入画布</p>
            <button v-if="canPick" type="button" class="btn add-doc-inline" @click="emit('open-drawer')">
              <el-icon><Plus /></el-icon>添加退库单
            </button>
          </div>

          <div v-for="doc in tlDocs" :key="doc.id" class="doc-card"
            :class="{ unapproved: !doc.erp_approved || doc.erp_cancel_status === 'B' }">
            <div class="doc-card-hd">
              <span class="hd-tag"
                :class="doc.erp_cancel_status === 'B' || !doc.erp_approved ? 'err' : 'ok'">
                {{ doc.erp_cancel_status === 'B' ? '已作废' : doc.erp_approved ? '已审' : (doc.erp_doc_status_name || '未审') }}
              </span>
              <span class="mono doc-no" title="点击复制退库单号" @click="emit('copy', doc.no)">{{ doc.no }}</span>
              <span v-if="doc.history_source_only" class="hd-tag warn">历史源单</span>
              <span class="hd-date">{{ doc.doc_date }}</span>
              <span class="spacer"></span>
              <button type="button" class="doc-rm" title="从当前画布移出该退库单" @click="emit('remove-doc', doc.id)">
                <el-icon :size="14"><Close /></el-icon>
              </button>
            </div>

            <div class="tbl-hdr right-hdr">
              <span>物料编码</span>
              <span>物料名称</span>
              <span class="ctr-col">单位</span>
              <span class="num-col">数量</span>
              <span class="num-col">待摊</span>
              <span class="num-col">未摊</span>
              <span class="num-col">状态</span>
            </div>

            <div v-for="ln in doc.lines" :key="ln.id" class="mat-row right-row"
              :class="[rightRowState(doc, ln).rowCls, { readonly: !canAllocate }]" :data-tl-id="ln.id"
              @mouseenter="setHover('tl:' + ln.id)" @mouseleave="setHover(null)"
              @click="onClickRightRow(doc, ln, $event)">
              <div class="port port-left" :class="rightRowState(doc, ln).portCls"
                :data-port-id="ln.id"
                :title="canAllocate ? '点击或拖拽此端口，连线到左侧出库退库明细' : ''"
                @mousedown="startDragPort($event, 'right', ln.id)"></div>
              <div class="r-line1">
                <div class="code-cell">
                  <span class="mono code-txt truncate" :title="ln.material_code">{{ ln.material_code }}</span>
                </div>
                <span class="name-txt truncate" :title="ln.material">{{ ln.material }}</span>
                <span class="unit-txt truncate">{{ ln.unit || '—' }}</span>
                <span class="mono num-col">{{ fmtQty(ln.qty) }}</span>
                <span class="mono num-col qty-plan">{{ fmtQty(fromMilli(rightRowState(doc, ln).planned)) }}</span>
                <span class="mono num-col qty-rem" :class="rightRowState(doc, ln).rem === 0 ? 'zero' : 'left'">
                  {{ fmtQty(fromMilli(rightRowState(doc, ln).rem)) }}
                </span>
                <span class="st-pill" :class="rightRowState(doc, ln).statusTone">{{ rightRowState(doc, ln).statusText }}</span>
              </div>
              <div class="r-line2">
                <span class="spec-txt truncate" :title="ln.spec || '无规格'">{{ ln.spec || '—' }}</span>
                <span v-if="ln.src_bill_no" class="mini-flag src" :title="'源出库单：' + ln.src_bill_no">
                  源:{{ shortDocTail(ln.src_bill_no) }}
                </span>
                <span v-else class="mini-flag">无源单</span>
                <span v-if="rightRowState(doc, ln).cta" class="mini-flag"
                  :class="rightRowState(doc, ln).cta.warn ? 'link-cta-warn' : 'link-cta'">
                  {{ rightRowState(doc, ln).cta.text }}
                </span>
              </div>
            </div>
          </div>
        </div>

        <!-- SVG 贝塞尔连线层 -->
        <svg ref="wiresSvg" class="wires-svg">
          <g v-for="edge in edges" :key="edge.key">
            <path class="wire-hit" :d="edge.d"
              @mouseenter="setHover('wire:' + edge.key)" @mouseleave="setHover(null)"
              @click="canAllocate && openWirePopover($event, edge.key)" />
            <path class="wire-path"
              :class="{ cross: edge.cross, emph: edgeState(edge).emph, dim: edgeState(edge).dim }"
              :d="edge.d" :stroke="edge.color" />
          </g>
          <g v-for="edge in edges" :key="'pill-' + edge.key" class="wire-pill-g"
            :opacity="edgeState(edge).dim ? 0.28 : 1"
            @mouseenter="setHover('wire:' + edge.key)" @mouseleave="setHover(null)"
            @click="canAllocate && openWirePopover($event, edge.key)">
            <rect class="wire-pill-rect" :x="edge.x - edge.pw / 2" :y="edge.y - 10" :width="edge.pw" height="20"
              rx="10" :fill="edge.color" stroke="#ffffff" stroke-width="1.5" />
            <text class="wire-pill-txt" :x="edge.x" :y="edge.y + 0.5">{{ edge.label }}</text>
          </g>
          <path v-if="rubberPath" class="rubber-path" :d="rubberPath" />
        </svg>

        <!-- 连线数量拆量与断开浮层 -->
        <div v-if="editingWireDetail && canAllocate" class="wire-pop"
          :style="{ left: popPos.left + 'px', top: popPos.top + 'px' }" @click.stop>
          <div class="wire-pop-hd">
            <span>调整连线分摊量</span>
            <button type="button" class="pop-x" aria-label="关闭" @click="closePopover">
              <el-icon :size="14"><Close /></el-icon>
            </button>
          </div>
          <div class="wire-pop-sub">
            <div>左：<b class="mono">{{ editingWireDetail.ev.source_doc || '无源出库单' }}</b> · {{ editingWireDetail.ev.material_code }}</div>
            <div>
              右：<b class="mono">{{ editingWireDetail.doc.no }}</b> · {{ editingWireDetail.line.material_code }}
              <span v-if="editingWireDetail.cross" class="hd-tag warn" style="margin-left:4px;">跨源单</span>
            </div>
            <div>本次最大可连：<b>{{ editingWireDetail.maxText }} {{ editingWireDetail.ev.unit }}</b></div>
          </div>
          <div class="wire-qty-row">
            <button type="button" class="mini-btn" @click="stepEditQty(-1)">−</button>
            <input v-model="editQtyText" class="wire-qty-input mono" type="text" inputmode="decimal"
              @keyup.enter="onInputQtyCommit" @blur="onInputQtyCommit" />
            <button type="button" class="mini-btn" @click="stepEditQty(1)">+</button>
            <button type="button" class="mini-btn" @click="applyEditQty(editingWireDetail.maxMilli)">拉满</button>
          </div>
          <div class="wire-pop-actions">
            <button type="button" class="mini-btn danger" @click="removeEditingWire">断开连线</button>
            <button type="button" class="mini-btn primary-soft" @click="closePopover">完成</button>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.rmap-wrap {
  flex: 1;
  min-height: 0;
  min-width: 0;
  display: flex;
  flex-direction: column;
}
.wire-banner {
  flex: none;
  margin: 10px clamp(14px, 1.6vw, 20px) 0;
  padding: 6px 11px;
  border-radius: 8px;
  border: 1px solid #e1e9f4;
  background: #f6f9fd;
  color: #546881;
  font-size: 12px;
  display: flex;
  align-items: center;
  gap: 7px;
}
.wire-banner.linking {
  border-color: #7caef8;
  background: #edf4ff;
  color: #163763;
}
.banner-ic { color: var(--blue); }
.banner-text { line-height: 1.45; }
.dot-pulse {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--blue);
  flex: none;
  box-shadow: 0 0 0 3px #1b65d430;
}

.rmap-scroll {
  flex: 1;
  min-height: 0;
  overflow: auto;
  padding: 10px clamp(14px, 1.6vw, 20px) 18px;
  scrollbar-width: thin;
  scrollbar-color: #cfd9e6 transparent;
}
.rmap-board {
  position: relative;
  min-width: 1020px;
  display: grid;
  grid-template-columns: minmax(448px, 1fr) 124px minmax(448px, 1fr);
  align-items: start;
}
.col-pane {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-width: 0;
  position: relative;
  z-index: 2;
}
.col-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 0 2px;
  font-size: 12.5px;
  font-weight: 700;
  color: var(--ink);
}
.col-sub {
  font-size: 11.5px;
  font-weight: 500;
  color: var(--muted);
}

.doc-card {
  background: #fff;
  border: 1px solid #dfe7f2;
  border-radius: 10px;
  overflow: hidden;
  box-shadow: 0 1px 4px #18366408;
}
.doc-card.unapproved {
  border-color: #f0b9b4;
}
.doc-card-hd {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 7px 10px;
  background: #f6f9fd;
  border-bottom: 1px solid #e6edf6;
  font-size: 12px;
}
.doc-card.unapproved .doc-card-hd {
  background: #fff7f6;
}
.doc-no {
  font-weight: 700;
  font-size: 12.5px;
  color: var(--ink);
  cursor: pointer;
}
.doc-no:hover { color: var(--blue); }
.hd-date, .hd-cnt { font-size: 11.5px; color: #74869e; }
.hd-tag {
  display: inline-flex;
  align-items: center;
  height: 19px;
  padding: 0 6px;
  border-radius: 5px;
  font-size: 11px;
  font-weight: 600;
  flex: none;
}
.hd-tag.info { background: #e8f1ff; color: var(--blue); }
.hd-tag.ok { background: #e4f6ee; color: #0a7852; }
.hd-tag.warn { background: #fff2dc; color: #ad5a00; }
.hd-tag.err { background: #fdecea; color: #c43f33; }
.hd-tag.muted { background: #eef2f7; color: #5d7088; }
.doc-rm {
  width: 22px;
  height: 22px;
  border-radius: 6px;
  color: #7c8da3;
}
.doc-rm:hover { background: #fdecea; color: #c43f33; }

/* 严格两行结构：7 列第一行 + 物料规格第二行 */
.tbl-hdr {
  display: grid;
  grid-template-columns: 104px minmax(84px, 1fr) 38px 46px 48px 48px 54px;
  gap: 5px;
  align-items: center;
  padding: 5px 12px 5px 10px;
  font-size: 11px;
  font-weight: 600;
  color: #60728b;
  background: #fafcff;
  border-bottom: 1px solid #e8eef6;
}
.tbl-hdr.right-hdr {
  padding: 5px 10px 5px 14px;
}
.num-col { text-align: right; }
.ctr-col { text-align: center; }

.mat-row {
  position: relative;
  padding: 7px 12px 7px 10px;
  border-bottom: 1px solid #eef2f8;
  transition: background .12s, opacity .12s, box-shadow .12s;
  cursor: pointer;
  user-select: none;
}
.mat-row.right-row { padding: 7px 10px 7px 14px; }
.mat-row:last-child { border-bottom: 0; }
.mat-row.readonly { cursor: default; }
.mat-row:not(.readonly):hover { background: #f5f9ff; }
.mat-row.emph { background: #edf4ff; }
.mat-row.dim { opacity: .34; }
.mat-row.highlighted {
  box-shadow: inset 3px 0 0 #d97706;
  background: #fffaf0;
}
.mat-row.linking-src {
  background: #e9f2ff;
  box-shadow: inset 3px 0 0 var(--blue);
}
.mat-row.target-valid {
  background: #eefaf3;
  box-shadow: inset 0 0 0 1.5px #16a34a99;
}
.mat-row.target-valid:hover {
  background: #e2f7eb;
  box-shadow: inset 0 0 0 2px #16a34a;
}
.mat-row.target-cross {
  background: #fff9ec;
  box-shadow: inset 0 0 0 1.5px #d9770699;
}
.mat-row.target-cross:hover {
  background: #fff2d6;
  box-shadow: inset 0 0 0 2px #d97706;
}
.mat-row.target-invalid {
  opacity: .32;
  cursor: not-allowed;
}

.r-line1 {
  display: grid;
  grid-template-columns: 104px minmax(84px, 1fr) 38px 46px 48px 48px 54px;
  gap: 5px;
  align-items: center;
  min-height: 20px;
}
.code-cell {
  display: flex;
  align-items: center;
  gap: 5px;
  min-width: 0;
}
.badge-letter {
  width: 17px;
  height: 17px;
  border-radius: 5px;
  flex: none;
  font-size: 10.5px;
  font-weight: 800;
  color: #fff;
  display: inline-grid;
  place-items: center;
}
.mono {
  font-family: Consolas, "SFMono-Regular", Menlo, Monaco, monospace;
  font-variant-numeric: tabular-nums;
}
.code-txt { font-weight: 700; font-size: 12px; color: var(--ink); }
.name-txt { font-weight: 600; font-size: 12.5px; color: var(--ink); }
.unit-txt { font-size: 11.5px; color: var(--muted); text-align: center; }
.qty-plan { font-weight: 700; color: var(--blue); }
.qty-rem.zero { font-weight: 700; color: #0c7a52; }
.qty-rem.left { font-weight: 700; color: #b45d00; }

.st-pill {
  justify-self: end;
  padding: 1px 5px;
  border-radius: 5px;
  font-size: 10.5px;
  font-weight: 700;
  white-space: nowrap;
}
.st-pill.done { background: #e5f6ee; color: #0c7a52; }
.st-pill.part { background: #e9f2ff; color: var(--blue); }
.st-pill.idle { background: #eef2f7; color: #60728b; }
.st-pill.block { background: #fdecea; color: #c43f33; }

.r-line2 {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-top: 2px;
  padding-left: 22px;
  min-height: 17px;
  font-size: 11.5px;
  color: #6b7d94;
}
.right-row .r-line2 { padding-left: 0; }
.spec-txt { flex: 1; min-width: 0; }
.mini-flag {
  flex: none;
  font-size: 10.5px;
  font-weight: 600;
  padding: 0 5px;
  border-radius: 4px;
  background: #eef2f7;
  color: #5b6e87;
  line-height: 17px;
}
.mini-flag.scrap { background: #fff0da; color: #ad5a00; }
.mini-flag.over { background: #fdecea; color: #c43f33; }
.mini-flag.src { background: #e6f4fe; color: #0369a1; }
.mini-flag.link-cta { background: #16a34a; color: #fff; font-weight: 700; }
.mini-flag.link-cta-warn { background: #d97706; color: #fff; font-weight: 700; }

/* 内侧连线端口 */
.port {
  position: absolute;
  top: 50%;
  transform: translateY(-50%);
  width: 12px;
  height: 12px;
  border-radius: 50%;
  border: 2px solid #c5d2e3;
  background: #fff;
  z-index: 6;
  transition: transform .12s, border-color .12s, background .12s;
  cursor: crosshair;
}
.mat-row.readonly .port { cursor: default; }
.port-right { right: -6px; }
.port-left { left: -6px; }
.mat-row:not(.readonly):hover .port, .port:hover {
  transform: translateY(-50%) scale(1.22);
  border-color: var(--blue);
}
.port.connected { border-color: var(--blue); background: var(--blue); }
.port.active {
  transform: translateY(-50%) scale(1.3);
  border-color: var(--blue);
  background: var(--blue);
  box-shadow: 0 0 0 4px #1b65d430;
}
.port.target-ok {
  transform: translateY(-50%) scale(1.24);
  border-color: #16a34a;
  background: #16a34a;
  box-shadow: 0 0 0 3px #16a34a33;
}
.port.target-warn {
  transform: translateY(-50%) scale(1.24);
  border-color: #d97706;
  background: #d97706;
  box-shadow: 0 0 0 3px #d9770633;
}

/* SVG 贝塞尔连线 */
.wires-svg {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  pointer-events: none;
  z-index: 4;
  overflow: visible;
}
.wire-hit {
  fill: none;
  stroke: transparent;
  stroke-width: 14;
  pointer-events: stroke;
  cursor: pointer;
}
.wire-path {
  fill: none;
  stroke-width: 2.3;
  transition: opacity .12s, stroke-width .12s;
  pointer-events: none;
}
.wire-path.cross { stroke-dasharray: 6 4; }
.wire-path.emph { stroke-width: 3.4; }
.wire-path.dim { opacity: .18; }
.wire-pill-g { pointer-events: all; cursor: pointer; }
.wire-pill-rect { transition: filter .12s; }
.wire-pill-g:hover .wire-pill-rect { filter: brightness(1.08); }
.wire-pill-txt {
  font-size: 11px;
  font-weight: 700;
  fill: #fff;
  font-family: Consolas, monospace;
  dominant-baseline: central;
  text-anchor: middle;
  pointer-events: none;
}
.rubber-path {
  fill: none;
  stroke: var(--blue);
  stroke-width: 2.2;
  stroke-dasharray: 5 4;
  pointer-events: none;
}

/* 拆量与断开浮层 */
.wire-pop {
  position: absolute;
  z-index: 25;
  width: 262px;
  padding: 10px 12px;
  border-radius: 10px;
  background: #fff;
  border: 1px solid #d5e0ee;
  box-shadow: 0 12px 30px #0f254428;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.wire-pop-hd {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 12.5px;
  font-weight: 700;
  color: var(--ink);
}
.pop-x {
  width: 22px;
  height: 22px;
  border-radius: 5px;
  color: #6b7e96;
}
.pop-x:hover { background: #f1f5fa; color: var(--ink); }
.wire-pop-sub {
  font-size: 11.5px;
  color: #556880;
  line-height: 1.5;
}
.wire-qty-row {
  display: flex;
  align-items: center;
  gap: 5px;
}
.wire-qty-input {
  width: 82px !important;
  height: 28px;
  padding: 0 8px !important;
  border-radius: 6px;
  border: 1px solid #cbd7e7 !important;
  background: #fafcff !important;
  text-align: right;
  font-weight: 700;
  font-size: 12.5px;
  color: var(--ink);
}
.wire-qty-input:focus { border-color: var(--blue) !important; background: #fff !important; }
.wire-pop-actions {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding-top: 6px;
  border-top: 1px solid #ebf0f7;
}
.mini-btn {
  height: 26px;
  padding: 0 9px !important;
  border-radius: 6px;
  border: 1px solid #d5dfec !important;
  background: #fff !important;
  color: #364b66 !important;
  font-size: 12px !important;
  font-weight: 500;
}
.mini-btn:hover { border-color: var(--blue) !important; color: var(--blue) !important; background: #f2f7ff !important; }
.mini-btn.danger { color: #c43f33 !important; border-color: #f0c2be !important; }
.mini-btn.danger:hover { background: #fff2f1 !important; border-color: #c43f33 !important; }
.mini-btn.primary-soft {
  background: #e9f2ff !important;
  border-color: #b7d3fb !important;
  color: var(--blue) !important;
  font-weight: 600;
}

.empty-right {
  border: 1.5px dashed #cfdbe9;
  border-radius: 10px;
  padding: 32px 16px;
  text-align: center;
  background: #fafcfe;
  color: var(--muted);
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 7px;
}
.empty-right strong { font-size: 14px; color: var(--ink); }
.empty-right p { margin: 0; font-size: 12px; }
.empty-ic { color: #94a6be; }
.add-doc-inline {
  margin-top: 4px;
  height: 31px !important;
  background: #edf4ff !important;
  border-color: #bfd8fd !important;
  color: var(--blue) !important;
  font-weight: 600 !important;
}

@container warehouse (max-width: 820px) {
  .rmap-board {
    min-width: 0;
    display: flex;
    flex-direction: column;
    gap: 14px;
  }
  .wires-svg, .wire-gutter, .port { display: none; }
}
</style>
