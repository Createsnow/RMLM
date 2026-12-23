<script setup>
import { computed } from 'vue'
import { dictName, fmtMoney } from '../../utils'
import { eventTitle, quantityItems, quantitySources } from './lineQuantity'

const props = defineProps({ line: { type: Object, required: true } })
const part = defineModel('part', { type: String, required: true })
const emit = defineEmits(['event', 'timeline', 'trace'])

const active = computed(() => quantityItems.find(item => item.key === part.value))
const records = computed(() => quantitySources(props.line.events, part.value))
const meanings = { qty: '初始量', split_out: '转入子行', balance: '当前结存' }
const note = computed(() => {
  const { qty, balance, unit, parent_id } = props.line
  switch (part.value) {
    case 'qty': return parent_id ? '按拆入本行时的数量计量。' : '初始领用量按本行计量。'
    case 'consumed': return '送实验时已经扣量，回填结论不再扣量。'
    case 'loss': return '损耗含残料清零。整件报废退仓单独统计。'
    case 'split_out': return '拆出物料转入子行，分别跟踪。'
    case 'returned': return '按实际退回的良品数量扣减结存。'
    case 'scrapped': return '按整件报废退仓的数量扣减结存。'
    case 'balance': return `本行 ${records.value.sources.length} 笔有效扣减合计 ${Number((qty - balance).toFixed(3))} ${unit}。`
  }
})

function sourceName(event) {
  if (event.etype === 'SPLIT_OUT' && event.extra?.pieces?.length) {
    return '拆出 ' + event.extra.pieces.join('、') + ' ' + props.line.unit
  }
  const title = eventTitle(event, dictName)
  if (event.is_loss || event.etype === 'SCRAP') {
    const reason = event.is_loss ? dictName('LOSS_REASON', event.loss_reason) : dictName('SCRAP_REASON', event.scrap_reason)
    return reason ? `${title} · ${reason}` : title
  }
  return event.dest ? `${event.dest} · ${title}` : title
}
</script>

<template>
  <div class="quantities">
    <section class="card">
      <div class="section-head">
        <h3><el-icon><DataAnalysis /></el-icon>本行数量收支</h3>
        <span class="muted">仅计有效记录</span>
      </div>
      <div class="rows">
        <div class="row labels"><span>项目</span><span>本行口径</span><span>数量（{{ line.unit }}）</span></div>
        <button v-for="item in quantityItems" :key="item.key" type="button" class="row"
          :class="{ total: item.key === 'balance' }" :aria-pressed="part === item.key" @click="part = item.key">
          <span class="category"><i v-if="item.color" :style="{ background: item.color }" />{{ item.label }}</span>
          <span>{{ meanings[item.key] || '扣减' }}</span>
          <b class="num">{{ item.key !== 'qty' && item.key !== 'balance' && +line[item.key] > 0 ? '−' : '' }}{{ line[item.key] }}</b>
        </button>
      </div>
      <div class="amount">
        <span class="muted">结存金额</span><b class="num">¥{{ fmtMoney(line.balance_amount) }}</b>
        <span class="muted">单价 {{ line.unit_price == null ? '—' : '¥' + line.unit_price }}</span>
      </div>
    </section>

    <section class="card" aria-live="polite">
      <div class="section-head">
        <h3><el-icon><List /></el-icon>{{ active.label }} · {{ records.sources.length }} 笔来源</h3>
        <button type="button" class="link" @click="emit('timeline')">全部流水</button>
      </div>
      <div class="summary">
        <div class="muted">{{ active.label }}数量</div>
        <strong class="num">{{ line[part] }}</strong> <span class="muted">{{ line.unit }}</span>
      </div>
      <div :key="part" class="sources">
        <button v-for="e in records.sources" :key="e.id" type="button" class="source" @click="emit('event', e.id)">
          <span class="muted">{{ e.created_at?.slice(0, 10) }}</span>
          <span class="link">#{{ e.id }} · {{ sourceName(e) }}</span>
          <b class="num">{{ e.qty }} {{ line.unit }}</b>
        </button>
        <p v-if="!records.sources.length" class="muted">{{ part === 'qty' && !line.signed ? '等待使用人签收' : '暂无有效记录' }}</p>
        <button v-for="e in records.reversed" :key="e.id" type="button" class="source excluded" @click="emit('event', e.id)">
          <span>冲销已排除</span><span class="link">#{{ e.id }} · {{ sourceName(e) }}</span>
          <s class="num">{{ e.qty }} {{ line.unit }}</s>
        </button>
      </div>
      <div class="note">{{ note }}</div>
      <button v-if="part === 'split_out'" class="link jump" type="button" @click="emit('trace')">查看拆分追溯 ›</button>
    </section>
  </div>
</template>

<style scoped>
.quantities { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; font-size: 13px; }
.card { --pad: 15px; padding: var(--pad); margin: 0; min-width: 0; overflow-wrap: anywhere; }
.section-head h3 { margin: 0; }
.section-head .el-icon, .link, .category { color: var(--brand); }
button { padding: 0; border: none; background: transparent; color: inherit; font: inherit; text-align: left; cursor: pointer; overflow-wrap: anywhere; }
button.link:hover, .source:hover .link { text-decoration: underline; }
.rows { margin-inline: calc(-1 * var(--pad)); }
.row, .source { display: grid; align-items: center; gap: 8px; width: 100%; line-height: 1.5; border-bottom: 1px solid var(--line-soft); }
.row { grid-template-columns: 1.2fr 1fr 1.2fr; padding: 10px var(--pad); }
.row > :last-child, .source > :last-child { text-align: right; }
.category { display: flex; gap: 6px; align-items: center; }
.category i { width: 8px; height: 8px; border-radius: 2px; flex: none; }
.labels, .total, .summary { background: var(--surface-sub); }
.labels, .excluded { color: var(--ink2); font-size: 12px; }
.total, .row[aria-pressed=true] { font-weight: 600; }
button.row:hover, .row[aria-pressed=true], .note { background: var(--brand-soft); color: var(--brand); }
.row[aria-pressed=true] { box-shadow: inset 3px 0 var(--brand); }
.amount { display: flex; align-items: baseline; justify-content: space-between; flex-wrap: wrap; gap: 8px; margin-top: 14px; }
.summary, .note { padding: 11px 12px; border-radius: 7px; line-height: 1.5; }
.summary strong { color: var(--brand); font-size: 26px; }
.sources { max-height: 300px; overflow-y: auto; overflow-x: hidden; }
.source { grid-template-columns: auto 1fr minmax(15%, auto); padding-block: 11px; }
.source:hover { background: var(--surface-sub); }
.source:focus-visible { outline-offset: -2px; }
.note, .jump { margin-top: 10px; }
@container (max-width: 720px) {
  .quantities { grid-template-columns: minmax(0, 1fr); }
  .card { --pad: 12px; }
  .row { padding-block: 9px; }
}
@container (max-width: 460px) {
  .source { grid-template-columns: 1fr 1fr; gap: 4px; }
  .source .link { grid-row: 2; grid-column: 1 / -1; }
  .labels, .row { gap: 4px; font-size: 12px; }
}
@media (pointer: coarse) {
  button { min-height: 44px; }
}
</style>
