<template>
  <article class="event-detail" aria-live="polite" aria-label="流转记录详情">
    <header>
      <div class="row">
        <h3>{{ eventTitle(event, dictName) }}</h3>
        <el-tag v-if="waiting" type="warning" size="small">待回填</el-tag>
        <el-tag v-if="event.reversed" type="info" size="small">已冲销</el-tag>
        <el-tag v-else-if="pending" type="warning" size="small">冲销待复核</el-tag>
        <el-tag v-else-if="event.status !== 'EFFECTIVE'" :type="event.status === 'PENDING' ? 'warning' : 'info'" size="small">
          {{ eventStatusLabel(event) }}
        </el-tag>
        <el-tag v-else-if="!waiting" type="success" size="small">有效</el-tag>
        <el-tag v-if="event.is_proxy" size="small" type="warning">代录</el-tag>
        <span class="muted event-id">#{{ event.id }}</span>
      </div>
      <time>{{ event.created_at?.slice(0, 19) }}</time>
    </header>
    <dl>
      <div><dt>经手人</dt><dd>{{ event.operator || '—' }}</dd></div>
      <div><dt>当时持有人</dt><dd>{{ event.holder || '—' }}</dd></div>
      <div><dt>事件条码</dt><dd class="mono">{{ event.code || '—' }}</dd></div>
      <div v-if="event.dest"><dt>业务去向</dt><dd>{{ destination }}</dd></div>
      <div v-if="event.is_loss"><dt>损耗原因</dt><dd>{{ dictName('LOSS_REASON', event.loss_reason) || '—' }}</dd></div>
      <div v-if="event.scrap_mode === 'WHOLE'">
        <dt>报废原因</dt><dd>{{ dictName('SCRAP_REASON', event.scrap_reason) }} <span v-if="event.box">（{{ event.box }}）</span></dd>
      </div>
      <div v-if="event.location"><dt>位置</dt><dd>{{ event.location }}</dd></div>
      <div v-if="event.to_user"><dt>受让人</dt><dd>{{ event.to_user }}</dd></div>
      <div v-if="event.extra?.external"><dt>外部受让人</dt><dd>{{ event.extra.external }}</dd></div>
      <div v-if="event.extra?.ship_no"><dt>出货单</dt><dd class="mono">{{ event.extra.ship_no }}</dd></div>
      <div v-if="relatedId">
        <dt>{{ event.etype === 'CONCLUSION' ? '送实验记录' : '冲销对象' }}</dt>
        <dd><button type="button" class="related" @click="emit('locate', relatedId)">#{{ relatedId }} ›</button></dd>
      </div>
      <div v-if="event.extra?.children?.length" class="wide"><dt>拆分新码</dt><dd class="mono">{{ event.extra.children.join('、') }}</dd></div>
      <div v-if="ledgerDrawer && event.extra?.pieces?.length" class="wide">
        <dt>拆出数量</dt>
        <dd>{{ event.extra.pieces.join('、') }} {{ line.unit }}
          <template v-if="event.extra.remainder != null">，余量 {{ event.extra.remainder }} {{ line.unit }}</template>
        </dd>
      </div>
      <div v-if="event.etype === 'BIND_CODE'" class="wide"><dt>换码</dt><dd class="mono">{{ event.extra?.old }} → {{ event.extra?.new }}</dd></div>
      <div v-if="event.etype === 'SPLIT_IN' && event.extra?.from"><dt>来源码</dt><dd class="mono">{{ event.extra.from }}</dd></div>
      <div><dt>记录数量</dt><dd>{{ +event.qty ? quantity : '—' }}</dd></div>
      <div><dt>对本行结存的影响</dt><dd class="impact">{{ impact }}</dd></div>
    </dl>
    <div v-if="event.reason || event.note" class="note">
      <template v-if="event.reason"><span>原因</span><p>{{ event.reason }}</p></template>
      <template v-if="event.note"><span>登记说明</span><p>{{ event.note }}</p></template>
    </div>
    <section v-if="event.photos?.length">
      <div class="row"><b>现场照片</b><span class="muted">{{ event.photos.length }} 张</span></div>
      <PhotoThumbs :key="event.id" :ids="event.photos" />
    </section>
    <div v-else class="no-photo"><el-icon><Camera /></el-icon>本次登记未附照片</div>
    <footer>
      <span v-if="waiting" class="deadline">送实验后 30 天内回填</span>
      <span v-else class="muted">流水只增不改</span>
      <div class="row">
        <el-button v-if="reversible" size="small" link type="danger" @click="emit('reverse', event)">发起冲销</el-button>
        <el-button v-if="waiting && line.actions.conclusion" type="primary" plain @click="emit('conclusion', event)">回填本次实验结论</el-button>
        <el-button v-else-if="['SPLIT_OUT', 'SPLIT_IN'].includes(event.etype)" type="primary" plain @click="emit('trace')">查看拆分追溯</el-button>
        <el-button v-else-if="source" type="primary" plain @click="emit('quantity', source)">查看数量来源</el-button>
      </div>
    </footer>
  </article>
</template>

<script setup>
import { computed } from 'vue'
import PhotoThumbs from '../PhotoThumbs.vue'
import { dictName } from '../../utils'
import { eventStatusLabel } from '../../ledgerFlow'
import { eventTitle, quantitySourceKey } from './lineQuantity'

const props = defineProps({
  event: { type: Object, required: true },
  ledgerDrawer: Boolean,
  line: { type: Object, required: true },
  waiting: Boolean,
  pending: Boolean,
  reversible: Boolean
})
const emit = defineEmits(['conclusion', 'reverse', 'quantity', 'trace', 'locate'])
const relatedId = computed(() => props.event.reverses_id || props.event.extra?.for)
const source = computed(() => quantitySourceKey(props.event))
const quantity = computed(() => props.event.qty + ' ' + props.line.unit)
const destination = computed(() => {
  const e = props.event
  if (e.etype === 'RETURN' || e.etype === 'SCRAP') return e.dest + ' ' + eventTitle(e)
  return dictName('DEST', e.dest)
})
const impact = computed(() => {
  const e = props.event
  if (e.reversed) return '已冲销，不计入'
  if (e.status !== 'EFFECTIVE') return '未生效'
  if (e.etype === 'REVERSAL') return '已冲销原记录'
  if (source.value === 'qty') return '初始 ' + quantity.value
  return source.value ? '−' + quantity.value : '不扣减'
})
</script>

<style scoped>
.event-detail {
  display: flex; flex-direction: column; gap: 12px; min-width: 0;
  padding: 16px 18px; color: var(--ink); background: var(--surface);
  border: 1px solid var(--line); border-radius: var(--radius);
  font-size: 13px; line-height: 1.5; overflow-wrap: anywhere;
}
.row, footer, .no-photo { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
header { padding-bottom: 10px; border-bottom: 1px solid var(--line-soft); }
h3 { font-size: 17px; margin: 0; }
time, dt, .note span, .no-photo, footer { font-size: 12px; color: var(--ink2); }
.event-id { margin-left: auto; }
time { display: block; margin-top: 3px; }
dl { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px 16px; margin: 0; }
dd { margin: 3px 0 0; font-weight: 550; }
.wide { grid-column: 1/-1; }
.impact, .related { color: var(--brand); }
.related { background: none; font: inherit; border: none; padding: 0; cursor: pointer; }
.note, .no-photo { padding: 9px 12px; border-radius: 6px; background: var(--surface-sub); }
.note { border-left: 3px solid var(--line); }
.note p { white-space: pre-wrap; margin: 2px 0 0; }
.note p + span { display: block; margin-top: 6px; }
section .row { margin-bottom: 7px; }
section :deep(.pt) { gap: 8px; max-width: 100%; }
section :deep(.pt .img) { width: 86px; height: 62px; border: 1px solid var(--line); border-radius: 6px; }
footer { margin-top: auto; padding-top: 12px; border-top: 1px solid var(--line-soft); justify-content: space-between; }
footer .el-button { margin-left: 0; }
.deadline { color: var(--warn); }
@container (max-width: 750px) {
  .event-detail { gap: 10px; padding: 12px; }
  dl { gap: 8px; }
  h3 { font-size: 15px; }
}
</style>
