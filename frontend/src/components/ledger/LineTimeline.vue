<template>
  <section ref="board" class="timeline-board" aria-label="流转时间线">
    <div class="timeline-list">
      <div class="filters" role="group" aria-label="筛选流转记录">
        <button v-for="item in filters" :key="item.key" type="button" :aria-pressed="filter === item.key" @click="show(item.key)">
          {{ item.label }}<span v-if="item.count" class="filter-count">{{ groups[item.key].length }}</span>
        </button>
      </div>
      <div v-if="stage" class="stage-filter">
        <span>{{ stage }} · {{ rows.length }} 条</span>
        <el-button link type="primary" size="small" @click="show('all')">清除阶段筛选</el-button>
      </div>
      <div ref="list" class="timeline-scroll" role="region" aria-label="流转记录，按时间倒序" tabindex="0">
        <div v-for="e in rows" :key="e.id" class="time-row" :class="{ current: visibleId === e.id }" :data-event-id="e.id">
          <time :title="e.created_at">{{ e.created_at?.slice(5, 10) }}</time>
          <button type="button" class="record" :aria-pressed="narrow ? undefined : visibleId === e.id"
            :aria-expanded="narrow ? visibleId === e.id : undefined" @click="select(e.id)">
            <span class="summary">
              <strong>{{ eventTitle(e, dictName) }}</strong>
              <span v-if="labs.has(e.id)" class="flag">待回填</span>
              <span v-if="e.reversed" class="flag muted-flag">已冲销</span>
              <span v-else-if="pendingReversals.has(e.id)" class="flag">冲销待复核</span>
              <span v-else-if="e.status !== 'EFFECTIVE'" class="flag">{{ eventStatusLabel(e) }}</span>
              <span v-if="e.is_proxy" class="flag">代录</span>
              <b class="qty">{{ quantityLabel(e) }}</b>
            </span>
            <span class="byline">
              <span>{{ e.created_at?.slice(11, 16) }} · {{ e.operator || '—' }}</span>
              <span class="context">{{ context(e) }}</span>
              <span v-if="e.photos?.length" class="photos"><el-icon><Camera /></el-icon>{{ e.photos.length }}</span>
            </span>
          </button>
          <LineEventDetail v-if="narrow && visibleId === e.id"
            class="inline-event" v-bind="detail" v-on="handlers" />
        </div>
        <el-empty v-if="!rows.length" :image-size="66" :description="emptyMessage" />
      </div>
    </div>
    <LineEventDetail v-if="!narrow && selected" :key="selected.id" class="side-event" v-bind="detail" v-on="handlers" />
    <div v-else-if="!narrow" class="blank muted">暂无可查看的流转详情</div>
  </section>
</template>

<script setup>
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { dictName } from '../../utils'
import { eventStatusLabel } from '../../ledgerFlow'
import { eventTitle, quantityKey } from './lineQuantity'
import { canReverseEvent, timelineGroups } from './lineTimeline'
import LineEventDetail from './LineEventDetail.vue'

const props = defineProps({ line: { type: Object, required: true }, canReverse: Boolean, ledgerDrawer: Boolean })
const emit = defineEmits(['conclusion', 'reverse', 'quantity', 'trace'])
const filters = [
  { key: 'all', label: '全部', count: true },
  ...(props.ledgerDrawer ? [{ key: 'deductions', label: '扣减结存' }] : []),
  { key: 'photos', label: '有照片' },
  { key: 'labs', label: '待回填', count: true },
  { key: 'reversals', label: '冲销相关' }
]
const board = ref(null)
const list = ref(null)
const filter = ref('all')
const chosen = ref(null)
const narrow = ref(false)
const expanded = ref(false)
const index = computed(() => timelineGroups(props.line))
const groups = computed(() => index.value.groups)
const labs = computed(() => index.value.labs)
const pendingReversals = computed(() => index.value.pendingReversals)
const rows = computed(() => filter.value === 'deductions' ? groups.value.all.filter(quantityKey) : groups.value[filter.value])
const selected = computed(() => rows.value.find(e => e.id === chosen.value) || rows.value[0])
const visibleId = computed(() => narrow.value && !expanded.value ? null : selected.value?.id)
const stage = computed(() => ({ sign: '本人签收 / 拆入', flow: '在制流转' })[filter.value])
const emptyMessage = computed(() => !props.line.signed ? '等待签收，暂无流转记录' :
  filter.value === 'all' ? '暂无流转记录' : '没有符合条件的记录')
const detail = computed(() => {
  const e = selected.value
  return {
    line: props.line, event: e, waiting: labs.value.has(e.id), ledgerDrawer: props.ledgerDrawer,
    pending: pendingReversals.value.has(e.id),
    reversible: props.canReverse && canReverseEvent(e, pendingReversals.value)
  }
})
const handlers = {
  conclusion: event => emit('conclusion', event),
  reverse: event => emit('reverse', event),
  quantity: part => emit('quantity', part),
  trace: () => emit('trace'),
  locate: id => show('all', id)
}
function quantityLabel(e) {
  if (quantityKey(e)) return '−' + e.qty + ' ' + props.line.unit
  if (+e.qty) return e.qty + ' ' + props.line.unit
  return '不扣量'
}
function context(e) {
  if (e.etype === 'REVERSAL') return '原记录 #' + e.reverses_id
  if (e.etype === 'RETURN') return '退回仓库'
  if (e.is_loss) return dictName('LOSS_REASON', e.loss_reason)
  if (e.scrap_reason) return dictName('SCRAP_REASON', e.scrap_reason)
  return e.location || e.to_user || e.note || e.reason
}

// 来源跳转只滚动记录区，手机展开详情时还需避开底部固定导航。
async function reveal() {
  await nextTick()
  const scroller = list.value
  const target = scroller?.querySelector('.current')
  if (scroller) scroller.scrollTop = target?.offsetTop || 0
  if (narrow.value && target) board.value.scrollIntoView({ block: 'nearest' })
}
function show(key = 'all', id = null) {
  filter.value = key
  chosen.value = id
  expanded.value = id != null
  reveal()
}
function select(id) {
  expanded.value = !narrow.value || selected.value?.id !== id || !expanded.value
  chosen.value = id
  if (narrow.value && expanded.value) reveal()
}
defineExpose({ show })

watch(() => props.line.id, () => show())
let observer
onMounted(() => {
  observer = new ResizeObserver(([entry]) => {
    if (entry.contentRect.width) narrow.value = entry.contentRect.width <= 720
  })
  observer.observe(board.value)
})
onUnmounted(() => observer?.disconnect())
</script>

<style scoped>
.timeline-board {
  display: grid; grid-template-columns: minmax(0, .92fr) minmax(0, 1.08fr);
  grid-template-rows: minmax(0, 1fr); gap: 12px; flex: 1 0 320px; min-width: 0; min-height: 0;
}
.timeline-list, .blank {
  display: flex; flex-direction: column; min-height: 0; min-width: 0; padding: 0 14px;
  background: var(--surface); border: 1px solid var(--line); border-radius: var(--radius);
}
.blank { align-items: center; justify-content: center; }
.filters, .stage-filter { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; border-bottom: 1px solid var(--line-soft); padding: 12px 0; }
.filters button { border: 1px solid transparent; border-radius: 6px; color: #526781; background: #f5f7fb; padding: 6px 10px; cursor: pointer; line-height: 1.4; font-family: inherit; font-size: 12px; }
.filters button:hover, .filters button[aria-pressed=true] { background: var(--brand-soft); color: var(--brand); border-color: #bbd5fa; }
.filters button[aria-pressed=true] { font-weight: 600; }
.filter-count { margin-left: 4px; }
.stage-filter { padding: 7px 0; font-size: 12px; color: var(--ink2); justify-content: space-between; }
.timeline-scroll, .side-event {
  overflow-x: hidden; overflow-y: auto; min-height: 0; scrollbar-width: thin;
  scrollbar-color: #b8c9df transparent; touch-action: pan-y pinch-zoom;
}
.timeline-scroll { position: relative; flex: 1; padding: 6px 5px 6px 0; margin-right: -5px; }
.timeline-scroll:focus-visible { outline: 2px solid var(--brand); outline-offset: -2px; }
.time-row { display: grid; grid-template-columns: 49px minmax(0, 1fr); gap: 7px 19px; position: relative; padding: 3px 0; }
.time-row::before { position: absolute; content: ''; left: 54px; top: 0; bottom: 0; border-left: 1px solid #d6e0ee; }
.time-row:first-child::before { top: 20px; }
.time-row:last-child::before { bottom: auto; height: 20px; }
.time-row:only-child::before { display: none; }
.time-row::after {
  content: ''; position: absolute; top: 17px; left: 50px; width: 7px; height: 7px;
  border: 1px solid var(--ink2); background: white; border-radius: 50%;
}
.time-row.current::after { background: var(--brand); border-color: var(--brand); box-shadow: 0 0 0 4px var(--brand-soft); }
time { color: var(--ink2); font-size: 12px; padding-top: 10px; font-variant-numeric: tabular-nums; }
.record {
  border: 1px solid transparent; border-radius: 7px; color: var(--ink); text-align: left;
  background: var(--surface-sub); font: inherit; padding: 8px 11px; cursor: pointer; min-width: 0;
}
.record:hover { border-color: #bad4fa; }
.current .record { border-color: var(--brand); box-shadow: inset 3px 0 0 var(--brand); background: var(--brand-soft); }
.summary, .byline { display: flex; gap: 4px 8px; align-items: center; line-height: 1.5; }
.summary { flex-wrap: wrap; font-size: 13px; overflow-wrap: anywhere; }
.current strong { color: var(--brand); }
.qty, .photos { margin-left: auto; font-weight: 600; font-variant-numeric: tabular-nums; }
.flag { border-radius: 4px; padding: 1px 5px; background: #fff3df; color: #984c00; font-size: 11.5px; }
.muted-flag { background: #e9eef4; color: #516581; }
.byline { color: #596e88; margin-top: 3px; font-size: 12px; }
.byline span { overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
.context { flex: 1; min-width: 0; }
.photos { display: flex; align-items: center; gap: 4px; flex: none; font-weight: 400; }
.inline-event { grid-column: 1/-1; position: relative; z-index: 1; }
@container (max-width: 900px) {
  .timeline-list { padding: 0 10px; }
  .filters { gap: 4px; }
  .filters button { padding: 6px; }
  .time-row { grid-template-columns: 37px minmax(0, 1fr); gap: 7px 16px; }
  .time-row::before { left: 42px; }
  .time-row::after { left: 38px; }
  .record { padding-inline: 7px; }
  .summary, .byline { column-gap: 5px; }
}
@container (max-width: 720px) {
  .timeline-board { grid-template-columns: minmax(0, 1fr); flex: none; height: clamp(360px, 72dvh, 670px); scroll-margin-block: 54px 64px; }
  .filters { padding: 9px 0; }
  .record { padding-block: 9px; }
  .time-row:has(.inline-event)::before { height: 20px; }
  .blank { display: none; }
}
@container (max-width: 360px) {
  .timeline-list { padding-inline: 7px; }
  .filters { gap: 3px; }
  .filters button { padding-inline: 4px; font-size: 11.5px; }
  .summary { font-size: 12px; }
}
@media (pointer: coarse) {
  .filters button { min-height: 40px; }
}
</style>
