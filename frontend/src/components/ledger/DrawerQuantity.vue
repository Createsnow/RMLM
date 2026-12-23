<script setup>
import { computed } from 'vue'
import { dictName } from '../../utils'
import { qtySum } from '../../utils/reconCompare'
import { eventTitle, quantityItems, quantitySources } from './lineQuantity'
import { drawerTabs } from './drawerTabs'

const props = defineProps({ line: { type: Object, required: true } })
const part = defineModel('part', { type: String, required: true })
const emit = defineEmits(['event', 'timeline', 'trace'])

const labels = computed(() => ({
  qty: props.line.parent_id ? '初始拆入' : props.line.signed ? '初始领用' : '待签收数量',
  balance: '本行结存'
}))
const active = computed(() => quantityItems.find(item => item.key === part.value))
const segments = computed(() => quantityItems.filter(item => item.key !== 'qty' && +props.line[item.key] > 0))
const records = computed(() => quantitySources(props.line.events, part.value))
const hasTrace = computed(() => drawerTabs(props.line, false).some(tab => tab.key === 'trace'))
const pieces = computed(() => quantitySources(props.line.events, 'split_out').sources
  .flatMap(e => e.extra?.pieces || []).map(q => qtySum([q]) ?? '—'))
const notes = {
  consumed: '正常耗用只含实际使用，拆出独立列示。',
  loss: '损耗含残料清零。整件报废退仓单独统计。',
  split_out: '拆出物料转入子行，分别跟踪。',
  returned: '良品退库登记时扣减结存，核销时不再扣减。',
  scrapped: '整件报废退仓登记时扣减结存，核销时不再扣减。',
  balance: '仅列出影响本行结存的有效扣减记录。'
}
</script>

<template>
  <section class="drawer-quantity">
    <header>
      <h3>本行数量收支</h3>
      <span class="muted">仅计有效记录 · 单位　{{ line.unit }}</span>
    </header>
    <div v-if="line.signed && !line.voided && +line.balance >= 0" class="segments" aria-hidden="true">
      <i v-for="item in segments" :key="item.key" :style="{ flex: +line[item.key], background: item.color }" />
    </div>
    <div class="columns">
      <div class="totals panel">
        <button v-for="item in quantityItems" :key="item.key" type="button" class="metric"
          :aria-pressed="part === item.key" @click="part = item.key">
          <i :style="{ background: item.color || 'var(--ink2)' }" />
          <span>{{ labels[item.key] || item.label }}</span>
          <b v-if="item.key === 'balance' && (!line.signed || line.voided)">—</b>
          <b v-else>{{ item.key !== 'qty' && item.key !== 'balance' && +line[item.key] > 0 ? '−' : '' }}{{ line[item.key] }}</b>
        </button>
      </div>
      <div class="evidence panel" aria-live="polite">
        <header>
          <h3>{{ labels[part] || active?.label }}</h3>
          <span class="count">{{ records.sources.length }} 笔来源</span>
        </header>
        <div v-if="part !== 'balance' || (line.signed && !line.voided)" class="amount">
          <strong>{{ line[part] }}</strong> {{ line.unit }}
        </div>
        <div :key="part" class="sources">
          <button v-for="e in [...records.sources, ...records.reversed]" :key="e.id"
            type="button" class="source" @click="emit('event', e.id)">
            <span>
              <span class="muted">{{ e.created_at?.slice(0, 10) }} · #{{ e.id }}</span>
              <b>{{ eventTitle(e, dictName) }}</b>
              <span v-if="e.reversed" class="muted">冲销已排除</span>
            </span>
            <span :class="{ excluded: e.reversed }">{{ e.qty }} {{ line.unit }}</span>
            <el-icon><ArrowRight /></el-icon>
          </button>
          <span v-if="!records.sources.length" class="muted">
            {{ !line.signed ? '等待使用人签收' : '暂无有效记录' }}
          </span>
        </div>
        <footer>
          <span class="muted">{{ notes[part] }}</span>
          <button type="button" class="link" @click="emit('timeline')">全部流水</button>
        </footer>
      </div>
    </div>
    <button v-if="hasTrace" type="button" class="trace panel" @click="emit('trace')">
      <el-icon><Connection /></el-icon>
      <b v-if="+line.split_out > 0">拆出 {{ line.split_out }} {{ line.unit }}</b>
      <b v-else-if="line.parent_id">拆入 {{ line.qty }} {{ line.unit }}</b>
      <span v-if="pieces.length" class="muted">
        {{ pieces.length }} 份<span v-if="pieces.length <= 4"> · {{ pieces.join(' / ') }} {{ line.unit }}</span>
      </span>
      <span class="link">查看拆分追溯 <el-icon><ArrowRight /></el-icon></span>
    </button>
  </section>
</template>

<style scoped>
.drawer-quantity { container-type: inline-size; font-size: 13px; color: var(--ink); line-height: 1.5; font-variant-numeric: tabular-nums; overflow-wrap: anywhere; }
header, footer, .trace { display: flex; align-items: center; flex-wrap: wrap; gap: 6px 10px; }
header { justify-content: space-between; }
h3 { margin: 0; font-size: 14px; }
.segments { display: flex; height: 10px; margin-top: 8px; border-radius: 4px; overflow: hidden; }
.columns { display: grid; grid-template-columns: minmax(0, 43fr) minmax(0, 55fr); gap: 14px; margin-top: 14px; }
.panel { min-width: 0; border-radius: 8px; border: 1px solid var(--line); background: var(--surface); }
button { color: inherit; border: none; padding: 0; font: inherit; background: transparent; text-align: left; cursor: pointer; overflow-wrap: anywhere; }
.metric, .source { display: grid; width: 100%; align-items: center; gap: 8px; }
.totals { align-self: start; overflow: hidden; }
.metric { grid-template-columns: auto 1fr minmax(0, auto); min-height: 39px; padding: 8px 13px; }
.metric i { width: 7px; height: 7px; border-radius: 50%; }
.metric b { text-align: right; }
.metric + .metric { border-top: 1px solid var(--line); }
.metric:focus-visible { outline-offset: -3px; }
.metric:hover, .metric[aria-pressed=true], .count { color: var(--brand); background: var(--brand-soft); }
.metric[aria-pressed=true] { box-shadow: inset 3px 0 var(--brand); font-weight: 600; }
.evidence, .trace { padding: 14px; }
.count { border-radius: 5px; padding: 2px 7px; font-size: 12px; }
.amount { color: var(--ink2); font-weight: 600; }
.amount strong { font-size: 24px; color: var(--brand); }
.sources { display: grid; gap: 7px; max-height: 288px; overflow: auto; margin: 13px 0; }
.source { grid-template-columns: 1fr minmax(0, auto) auto; padding: 9px 11px; border: 1px solid var(--line); border-radius: 6px; color: var(--brand); background: var(--surface-sub); }
.source b { display: block; color: var(--ink); }
.source:focus-visible { outline-offset: -2px; }
.source:hover, .trace:hover { border-color: var(--brand); }
.excluded { text-decoration: line-through; color: var(--ink2); }
.link { margin-left: auto; display: inline-flex; align-items: center; gap: 6px; color: var(--brand); white-space: nowrap; }
.link:hover { text-decoration: underline; }
.trace { margin-top: 14px; width: 100%; }
.trace > .el-icon { color: #7851bc; background: #f4f0fb; border-radius: 8px; width: 34px; height: 34px; font-size: 18px; }
@container (max-width: 470px) {
  .columns { grid-template-columns: minmax(0, 1fr); gap: 10px; }
  .evidence, .trace { padding: 11px; }
}
@media (pointer: coarse) { button { min-height: 44px; } }
</style>
