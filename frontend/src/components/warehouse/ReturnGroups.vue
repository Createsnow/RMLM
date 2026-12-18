<script setup>
import { computed, ref, watch } from 'vue'
import { fmtQty } from '../../disposalFlow'
import { groupReturnEvents, returnGroupKey, setReturnSelection, returnDate } from './returnWork'

const props = defineProps({
  events: { type: Array, required: true },
  grouped: Boolean,
  filtered: Boolean
})
const checked = defineModel({ type: Set, required: true })
const expanded = ref(new Set())
const groups = computed(() => props.grouped
  ? groupReturnEvents(props.events, checked.value)
  : [{ key: 'flat', items: props.events }])

// 筛选后展开命中的组，刷新时保留仍在队列中的展开项。展开不改变勾选。
watch(() => props.events, events => {
  const keys = new Set(events.map(returnGroupKey))
  const open = props.filtered ? keys : new Set([...expanded.value].filter(key => keys.has(key)))
  if (!open.size && events.length) open.add(returnGroupKey(events[0]))
  expanded.value = open
}, { immediate: true })

// 来自待办、台账、选单或快捷操作的勾选，要能定位到具体登记。
watch([checked, () => props.grouped], ([ids, grouped], [previous, wasGrouped]) => {
  if (!grouped) return
  for (const event of props.events) {
    if (ids.has(event.event_id) && (!wasGrouped || !previous.has(event.event_id))) {
      expanded.value.add(returnGroupKey(event))
    }
  }
})

function toggle(key) {
  if (expanded.value.has(key)) expanded.value.delete(key)
  else expanded.value.add(key)
}
</script>

<template>
  <section v-for="group in groups" :key="group.key" :class="{ 'source-group': grouped }">
    <div v-if="grouped" class="source-head" :class="{ open: expanded.has(group.key) }">
      <input type="checkbox" :aria-label="'选择本组退库记录 ' + (group.source || group.code)"
        :checked="group.selectedCount === group.items.length"
        :indeterminate="group.selectedCount > 0 && group.selectedCount < group.items.length"
        @change="checked = setReturnSelection(checked, group.items, $event.target.checked)" />
      <button :aria-expanded="expanded.has(group.key)" @click="toggle(group.key)">
        <span>{{ group.source ? '源出库单' : '无源单' }}</span>
        <b>{{ group.source || group.code }}</b>
        <span class="spacer"></span>
        <span v-if="group.overdueCount && !expanded.has(group.key)" class="danger">超期 {{ group.overdueCount }}</span>
        <span class="count" v-if="group.selectedCount">已选 {{ group.selectedCount }}/{{ group.items.length }}</span>
        <span class="count" v-else>{{ group.items.length }} 条</span>
        <el-icon><ArrowDown v-if="expanded.has(group.key)" /><ArrowRight v-else /></el-icon>
      </button>
    </div>
    <template v-if="!grouped || expanded.has(group.key)">
      <label v-for="e in group.items" :key="e.event_id" class="row event" :class="{ selected: checked.has(e.event_id) }">
        <input type="checkbox" v-model="checked" :value="e.event_id" />
        <span class="grow">
          <span class="line">
            <span v-if="e.source_line_no" class="muted">#{{ e.source_line_no }}</span>
            <strong :title="[e.material, e.material_code, e.spec].filter(Boolean).join(' · ')">{{ e.material }}</strong>
            <span class="kind" :class="e.return_kind === 'SCRAP' ? 'warn' : 'ok'">{{ e.return_kind === 'SCRAP' ? '报废' : '良品' }}</span>
            <b class="num">{{ fmtQty(e.rest) }} <small>{{ e.unit }}</small></b>
          </span>
          <span class="line meta-line">
            <span v-if="!grouped">{{ e.source_doc || '无源单' }}</span>
            <span>{{ e.holder || '—' }}</span>
            <time :title="e.created_at">{{ returnDate(e.created_at) }}</time>
            <span>{{ e.code }}</span>
            <span v-if="e.overdue_diff" class="danger"><el-icon><Clock /></el-icon>超期</span>
          </span>
          <small class="warn" v-if="Number(e.allocated_qty) > 0">已核销 {{ fmtQty(e.allocated_qty) }} / {{ fmtQty(e.qty) }} {{ e.unit }}</small>
        </span>
      </label>
    </template>
  </section>
</template>

<style scoped>
.source-group {
  background: white; border: 1px solid #dfe6ef; border-radius: 10px; overflow: hidden;
  box-shadow: 0 2px 4px #1c3f6b04;
}
.source-group + .source-group { margin-top: 11px; }
.source-group:has(.open) { border-color: #bfd4fd; }
.source-head, .source-head button, .event { display: flex; align-items: center; gap: 10px; }
.source-head { padding: 0 13px; }
.source-head.open { background: #eaf2ff; border-bottom: 1px solid #dbe7fb; }
.source-head:hover { background: #e5efff; }
.source-head button {
  flex: 1; min-width: 0; min-height: 50px; padding: 7px 0; justify-content: flex-start; flex-wrap: wrap;
  gap: 4px 7px; font-size: 12px; color: #4f627a; white-space: normal; text-align: left;
}
.source-head button b { font-size: 15px; color: var(--ink); overflow-wrap: anywhere; }
.source-head.open :is(b, .el-icon) { color: #164dbf; }
.count { padding: 2px 6px; border-radius: 5px; background: #f1f4f8; }
.open .count { color: #2857b1; background: none; padding-inline: 0; }
.event { padding: 12px 14px; }
.source-group .event { padding-left: 35px; }
.source-group .event:last-child { border-bottom: 0; }
.source-group .event.selected { background: #f6f9ff; }
.source-group .event:hover { background: #eef4ff; }
.source-group .event::before {
  content: ''; position: absolute; left: 21px; inset-block: 0 50%; width: 10px;
  border: solid #ccdbf2; border-width: 0 0 1px 1px; border-bottom-left-radius: 4px; background: none;
}
.source-group .event:not(:last-child)::after {
  content: ''; position: absolute; left: 21px; inset-block: 44% -1px; border-left: 1px solid #ccdbf2;
}
.event .line { gap: 6px; flex-wrap: wrap; }
.event .line strong { font-size: 14px; color: var(--ink); overflow-wrap: anywhere; max-width: 100%; }
.event .num { margin-left: auto; font-size: 17px; color: #193555; white-space: normal; overflow-wrap: anywhere; }
.event .num small { display: inline; }
.event .line.meta-line {
  margin-top: 6px; gap: 4px 6px; font-size: 12px; color: var(--muted);
  justify-content: flex-start; overflow-wrap: anywhere;
}
.meta-line time { margin-left: 0; }
.meta-line > :not(:first-child, .danger)::before { content: '·'; margin-right: 6px; color: #8798b0; }
.meta-line .danger { display: inline-flex; gap: 3px; align-items: center; margin-left: auto; padding: 0 4px; background: #ffebea; border-radius: 4px; }
.event .warn:not(.kind) { margin-top: 4px; }
@container warehouse (min-width: 846px) and (max-width: 1150px) {
  .source-head { padding: 0 10px; gap: 7px; }
  .source-head button { gap: 4px; }
  .source-group .event { gap: 7px; padding-right: 9px; }
  .event .line.meta-line { gap: 4px; }
  .meta-line > :not(:first-child, .danger)::before { margin-right: 4px; }
}
</style>
