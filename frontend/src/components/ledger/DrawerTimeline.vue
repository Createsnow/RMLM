<script setup>
import { computed, nextTick, ref, watch } from 'vue'
import { dictName } from '../../utils'
import { eventStatusLabel } from '../../ledgerFlow'
import { eventTitle, quantityKey, quantitySourceKey } from './lineQuantity'
import { timelineGroups } from './lineTimeline'

const props = defineProps({
  line: { type: Object, required: true },
  eventId: Number
})
const emit = defineEmits(['quantity', 'trace', 'conclusion'])
const timeline = ref(null)
const filter = ref('all')
const expanded = ref(null)
const filters = { all: '全部事件', deductions: '扣减结存', photos: '有照片' }
const index = computed(() => timelineGroups(props.line))
const rows = computed(() => {
  const { groups } = index.value
  return filter.value === 'deductions' ? groups.all.filter(quantityKey) : groups[filter.value]
})

function quantityLabel(e) {
  if (quantityKey(e)) return '−' + e.qty + ' ' + props.line.unit
  if (+e.qty) return e.qty + ' ' + props.line.unit
  return '不扣量'
}

async function reveal(id) {
  filter.value = 'all'
  expanded.value = id ?? null
  if (id == null) return
  await nextTick()
  timeline.value?.querySelector('.expanded')?.scrollIntoView({ block: 'nearest' })
}

watch(() => [props.line.id, props.eventId], () => reveal(props.eventId), { immediate: true })
</script>

<template>
  <section ref="timeline" class="drawer-timeline" aria-label="流转时间线">
    <header>
      <h3>流转时间线</h3>
      <span aria-live="polite">新到旧 · 共 {{ rows.length }} 条</span>
    </header>
    <div class="filters" role="group" aria-label="筛选流转记录">
      <button v-for="(label, key) in filters" :key="key" type="button" :aria-pressed="filter === key"
        @click="filter = key; expanded = null">{{ label }}</button>
    </div>
    <div v-for="e in rows" :key="e.id" class="entry" :class="{ expanded: expanded === e.id }">
      <time :title="e.created_at">{{ e.created_at?.slice(5, 16) }}</time>
      <i class="dot" :class="quantityKey(e)" aria-hidden="true" />
      <div class="record">
        <button type="button" class="summary" :aria-expanded="expanded === e.id"
          @click="expanded = expanded === e.id ? null : e.id">
          <span class="main">
            <strong>{{ eventTitle(e, dictName) }}</strong>
            <span>{{ e.operator || '—' }}</span>
            <span v-if="e.photos?.length" class="photos" :aria-label="'现场照片 ' + e.photos.length + ' 张'">
              <el-icon><Camera /></el-icon>{{ e.photos.length }}
            </span>
            <span v-if="index.labs.has(e.id)" class="flag">待回填</span>
            <span v-if="e.reversed" class="flag excluded">已冲销</span>
            <span v-else-if="index.pendingReversals.has(e.id)" class="flag">冲销待复核</span>
            <span v-else-if="e.status !== 'EFFECTIVE'" class="flag">{{ eventStatusLabel(e) }}</span>
            <span v-if="e.is_proxy" class="flag">代录</span>
          </span>
          <b :class="{ excluded: e.reversed }">{{ quantityLabel(e) }}</b>
          <el-icon><ArrowDown v-if="expanded === e.id" /><ArrowRight v-else /></el-icon>
        </button>
        <div v-if="expanded === e.id" class="details">
          <div class="meta">
            <span>#{{ e.id }} · {{ e.reversed ? '已冲销，不计入结存' : e.status === 'EFFECTIVE' ? '已生效' : eventStatusLabel(e) }}</span>
            <span>{{ e.created_at }}</span>
            <span v-if="e.holder">当时持有人 {{ e.holder }}</span>
            <span v-if="e.code" class="mono">{{ e.code }}</span>
          </div>
          <div v-if="e.extra?.pieces?.length">
            拆出 {{ e.extra.pieces.join('、') }} {{ line.unit }}
            <template v-if="e.extra.remainder != null">，余量 {{ e.extra.remainder }} {{ line.unit }}</template>
          </div>
          <div v-if="e.etype === 'BIND_CODE'">换码 {{ e.extra?.old }} → {{ e.extra?.new }}</div>
          <div v-if="e.etype === 'SPLIT_IN' && e.extra?.from">来源码 {{ e.extra.from }}</div>
          <div v-if="e.dest">去向 {{ dictName('DEST', e.dest) }}</div>
          <div v-if="e.extra?.ship_no">出货单 {{ e.extra.ship_no }}</div>
          <div v-if="e.is_loss">损耗原因 {{ dictName('LOSS_REASON', e.loss_reason) }}</div>
          <div v-if="e.scrap_reason">报废原因 {{ dictName('SCRAP_REASON', e.scrap_reason) }} {{ e.box }}</div>
          <div v-if="e.location">位置 {{ e.location }}</div>
          <div v-if="e.to_user">受让人 {{ e.to_user }}</div>
          <div v-if="e.extra?.external">外部受让人 {{ e.extra.external }}</div>
          <div v-if="e.reason">原因 {{ e.reason }}</div>
          <div v-if="e.note" class="note">{{ e.note }}</div>
          <div class="links">
            <button v-if="e.reverses_id || e.extra?.for" type="button" @click="reveal(e.reverses_id || e.extra.for)">
              原始记录 #{{ e.reverses_id || e.extra.for }} ›
            </button>
            <button v-if="['SPLIT_OUT', 'SPLIT_IN'].includes(e.etype)" type="button" @click="emit('trace')">拆分追溯 ›</button>
            <button v-else-if="quantitySourceKey(e)" type="button" @click="emit('quantity', quantitySourceKey(e))">数量来源 ›</button>
            <button v-if="index.labs.has(e.id) && line.actions?.conclusion && !line.voided"
              type="button" @click="emit('conclusion', e)">回填结论 ›</button>
          </div>
        </div>
      </div>
    </div>
    <div v-if="!rows.length" class="empty">
      {{ !line.signed ? '等待签收，暂无流转记录' : filter === 'all' ? '暂无流转记录' : '没有符合条件的记录' }}
    </div>
  </section>
</template>

<style scoped>
.drawer-timeline {
  container-type: inline-size;
  background: var(--surface);
  border: 1px solid var(--line);
  border-radius: var(--radius);
  padding: 14px;
  color: var(--ink);
  font-size: 13px;
  line-height: 1.5;
  overflow-wrap: anywhere;
  font-variant-numeric: tabular-nums;
}
header, .filters, .main, .meta, .links { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 9px; }
header, .meta, time, .empty { font-size: 12px; color: var(--ink2); }
header { justify-content: space-between; }
h3 { margin: 0; font-size: 14px; color: var(--ink); }
button { font: inherit; cursor: pointer; background: none; color: inherit; border: 0; padding: 0; }
.filters { margin: 12px 0; gap: 5px; }
.filters button {
  border: 1px solid transparent; border-radius: 6px; background: var(--surface-sub);
  font-size: 12px; padding: 5px 9px; color: #526781;
}
.filters button[aria-pressed=true], .filters button:hover { border-color: #bbd5fa; background: var(--brand-soft); color: var(--brand); }
.filters button[aria-pressed=true] { font-weight: 600; }
.entry {
  position: relative; display: grid; grid-template-columns: 86px 9px minmax(0, 1fr);
  column-gap: 10px; align-items: start; scroll-margin-block: 8px;
}
time { padding-top: 11px; }
.dot { position: relative; margin-top: 16px; width: 8px; height: 8px; border-radius: 50%; background: var(--ink2); }
.dot.consumed { background: #4079b9; }
.dot.loss { background: var(--warn); }
.dot.split_out { background: #7852bb; }
.dot.returned { background: #078369; }
.dot.scrapped { background: var(--bad); }
.entry:not(:last-child)::before {
  content: ''; position: absolute; left: 99.5px; top: 28px; bottom: -12px; border-left: 1px solid #d6e0ee;
}
.record { border-radius: 7px; }
.expanded .record, .summary:hover { background: var(--brand-soft); }
.summary {
  display: grid; grid-template-columns: minmax(0, 1fr) auto 13px; gap: 8px;
  width: 100%; align-items: center; min-height: 40px; text-align: left; padding: 7px 9px; border-radius: 7px;
}
.main { color: var(--ink2); font-size: 12px; gap: 4px 7px; }
strong { color: var(--ink); font-size: 13px; }
.expanded .summary, .expanded strong { color: var(--brand); }
.photos { display: inline-flex; align-items: center; gap: 4px; }
.photos .el-icon { font-size: 15px; }
.flag { border-radius: 4px; padding: 1px 5px; background: #fff3df; color: #984c00; font-size: 11.5px; }
.excluded { color: var(--ink2); }
b.excluded { text-decoration: line-through; }
.flag.excluded { background: #e6ebf2; }
.details { padding: 3px 9px 9px; }
.meta { margin-bottom: 3px; }
.note { white-space: pre-wrap; }
.links { justify-content: flex-end; color: var(--brand); }
.links button { min-height: 26px; }
.links button:hover { text-decoration: underline; }
.empty { padding: 24px 0; text-align: center; }
@container (max-width: 430px) {
  .entry { grid-template-columns: 9px minmax(0, 1fr); column-gap: 5px; }
  .entry:not(:last-child)::before { left: 3.5px; }
  time { grid-column: 2; grid-row: 1; padding: 10px 7px 2px; }
  .dot { grid-column: 1; grid-row: 1; }
  .record { grid-column: 2; }
  .summary { padding-inline: 7px; gap: 5px; }
  .filters button { padding-inline: 6px; }
}
@media (pointer: coarse) {
  .filters button, .links button, .summary { min-height: 42px; }
}
</style>
