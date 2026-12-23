<script setup>
import { computed, ref } from 'vue'
import { dictName } from '../../utils'
import { qtyDiff, qtySum } from '../../utils/reconCompare'
import { eventTitle, quantityKey, traceRows } from './lineQuantity'

const props = defineProps({ line: { type: Object, required: true } })
const emit = defineEmits(['event', 'close'])
const selected = ref('')
const rows = computed(() => traceRows(props.line))
const current = computed(() => rows.value.find(r => r.code === selected.value) ||
  rows.value.find(r => r.own && r.code === props.line.code) || rows.value[0])
const deductions = computed(() => props.line.events.filter(e => quantityKey(e) && e.etype !== 'SPLIT_OUT'))

// 仅按明确的拆分事件挂接新码。无法匹配来源的关联子行单列，不按数量或层级猜测。
const tree = computed(() => {
  const branches = new Map()
  for (const row of rows.value) {
    if (row.origin?.etype !== 'SPLIT_OUT') continue
    const id = row.origin.id
    if (!branches.has(id)) branches.set(id, [])
    const group = branches.get(id)
    if (row.own) group.unshift(row)
    else group.push(row)
  }
  const nodes = []
  const visited = new Set()
  function visit(row, depth) {
    if (visited.has(row.code)) return
    visited.add(row.code)
    nodes.push({ row, depth })
    for (const split of row.splits || []) {
      nodes.push({ split, depth: depth + 1, before: beforeSplit(row, split) })
      for (const child of branches.get(split.id) || []) visit(child, depth + 1)
    }
  }
  for (const row of rows.value) visit(row, 0)
  return nodes
})

// 换码时的历史数量与本行实时结存分开。已冲销或前后数量无法核对时不展示算式。
function beforeSplit(row, split) {
  if (!quantityKey(split) || split.extra?.remainder == null || row.qty_init == null) return
  const events = deductions.value.filter(e => e.code === row.code && e.id < split.id)
  const qty = qtySum([split.qty, split.extra.remainder])
  if (qty == null || qtyDiff(row.qty_init, qtySum(events.map(e => e.qty))) !== qty) return
  return { initial: row.qty_init, events, qty }
}

function badge(row) {
  if (row.child?.voided || (row.own && props.line.voided)) return '已作废'
  if (row.state === 'B4') return '已失效'
  if (row.origin?.reversed && !row.own) return '已冲销'
  if (row.own) return row.code === props.line.code ? '当前行' : '本行'
  return row.child ? '子行' : '拆出时'
}

const selectedEvents = computed(() => current.value?.own
  ? deductions.value.filter(e => e.code === current.value.code) : [])
</script>

<template>
  <section class="drawer-trace">
    <header>
      <h3>拆分换码记录</h3>
      <router-link v-if="line.parent_id" :to="`/line/${line.parent_id}`" @click="emit('close')">查看父行 #{{ line.parent_id }} ›</router-link>
      <span class="muted">数量按各码生成时记录</span>
    </header>
    <div v-if="!tree.length" class="muted">{{ line.signed ? '暂无物料码或拆分记录' : '签收后可查看物料码及拆分记录' }}</div>
    <div v-for="{ row, split, depth, before } in tree" :key="row ? row.code : 'split-' + split.id"
      class="node" :class="{ branch: depth, transition: split }" :style="{ '--depth': depth }">
      <template v-if="split">
        <div v-if="before?.events.length" class="muted">
          换码前　{{ before.initial }} {{ line.unit }}
          <span v-for="e in before.events" :key="e.id"> − {{ eventTitle(e, dictName) }} {{ e.qty }} {{ line.unit }}</span>
          = {{ before.qty }} {{ line.unit }}
        </div>
        <div class="split muted">
          <span>{{ split.created_at?.slice(5, 16) }}　{{ split.operator }} · 拆出 {{ split.qty }} {{ line.unit }}</span>
          <span v-if="split.reversed">已冲销</span>
          <button type="button" class="link" @click="emit('event', split.id)">查看事件 #{{ split.id }}</button>
        </div>
      </template>
      <button v-else type="button" class="code" :aria-pressed="row.code === current.code" @click="selected = row.code">
        <b class="mono">{{ row.code }}</b>
        <span class="muted">{{ row.label }}</span>
        <span class="badge" :class="{ own: row.own, inactive: row.state === 'B4' || row.child?.voided || row.origin?.reversed || line.voided }">
          {{ badge(row) }}
        </span>
        <span class="qty">
          <span v-if="row.child && !row.origin" class="muted">子行初始量</span>
          {{ qtySum([row.qty_init]) ?? '—' }} {{ line.unit }}
        </span>
        <el-icon><ArrowRight /></el-icon>
      </button>
    </div>
    <article v-if="current" aria-live="polite">
      <header>
        <h3>{{ current.label }} · <span class="mono">{{ current.code }}</span></h3>
        <button v-if="current.origin" class="link" type="button" @click="emit('event', current.origin.id)">
          {{ eventTitle(current.origin) }} #{{ current.origin.id }}{{ current.origin.reversed ? '（已冲销）' : '' }}
        </button>
      </header>
      <div v-if="current.parent_code" class="muted">上级码　<span class="mono">{{ current.parent_code }}</span></div>
      <div v-if="current.own">
        <span>{{ current.origin?.etype === 'SPLIT_OUT' ? '换码时余量' : '初始量' }} {{ current.qty_init }} {{ line.unit }}</span>
        <button v-for="e in selectedEvents" :key="e.id" type="button" class="link" @click="emit('event', e.id)">
          {{ eventTitle(e, dictName) }} −{{ e.qty }} {{ line.unit }}
        </button>
        <b v-if="current.code === line.code && line.signed && !line.voided">本行结存 {{ line.balance }} {{ line.unit }}</b>
      </div>
      <div v-if="current.child?.voided || (current.origin?.reversed && !current.own)">此拆出记录已失效，不计入有效拆出量。</div>
      <div v-else-if="current.child && !current.origin">子行 #{{ current.child.id }} · 未匹配到直接上级码，数量为子行初始量。</div>
      <div v-else-if="current.child">子行 #{{ current.child.id }} · 这里展示拆出时的数量。当前结存请查看对应子行。</div>
      <div v-else-if="!current.own">此处仅保留拆出时的物料码，当前子行可能已换码。</div>
      <div v-else-if="current.state === 'B4'" class="muted">此码已失效，仅用于追溯历史记录。</div>
      <router-link v-if="current.child?.id" :to="`/line/${current.child.id}`" @click="emit('close')">查看子行 #{{ current.child.id }} ›</router-link>
    </article>
  </section>
</template>

<style scoped>
.drawer-trace { container-type: inline-size; font-size: 13px; color: var(--ink); line-height: 1.55; font-variant-numeric: tabular-nums; overflow-wrap: anywhere; }
header, .split, .code, article > div { display: flex; align-items: center; flex-wrap: wrap; gap: 4px 10px; }
header { justify-content: space-between; }
h3 { margin: 0; font-size: 14px; }
.drawer-trace > header { margin-bottom: 12px; }
.node { --indent: 44px; margin-left: calc(var(--depth) * var(--indent)); position: relative; }
.node + .node { padding-top: 7px; }
.branch::before { content: ''; position: absolute; top: 0; bottom: 0; right: 100%; width: calc(var(--indent) * .55); border-left: 1px solid var(--line); }
.branch:not(.transition)::before { bottom: calc(50% - 3px); border-bottom: 1px solid var(--line); }
.branch:has(+ .branch):not(.transition)::after { content: ''; position: absolute; top: calc(50% + 3px); bottom: 0; right: calc(100% + var(--indent) * .55); border-left: 1px solid var(--line); }
.split { margin: 8px 0 2px; }
.split .link { margin-left: auto; }
button { font: inherit; text-align: left; color: inherit; padding: 0; border: none; background: transparent; cursor: pointer; overflow-wrap: anywhere; }
.code, article { background: var(--surface); border: 1px solid var(--line); border-radius: 8px; }
.code { width: 100%; min-height: 44px; padding: 9px 13px; }
.code:hover, .code[aria-pressed=true] { border-color: var(--brand); }
.code[aria-pressed=true] { box-shadow: inset 3px 0 var(--brand); background: var(--brand-soft); }
.qty { margin-left: auto; }
.badge { color: #7851bc; background: #f4f0fb; font-size: 12px; border-radius: 5px; padding: 2px 7px; }
.own { color: var(--brand); background: #e7effc; }
.inactive { color: var(--ink2); background: #eff1f4; }
article { padding: 14px; margin-top: 14px; }
article > div { margin-top: 7px; }
.link { color: var(--brand); }
.link:hover { text-decoration: underline; }
@container (max-width: 470px) {
  .node { --indent: 18px; }
  .code { padding-inline: 9px; gap: 4px 6px; }
}
@media (pointer: coarse) { button { min-height: 44px; } }
</style>
