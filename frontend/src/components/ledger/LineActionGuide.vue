<template>
  <div class="guide">
    <div v-if="showNotice" class="notice" :class="{ critical: flow.urgency === 'critical' }">
      <strong>{{ flow.detailTitle }}</strong>
      <div>{{ flow.detailGuide }}</div>
      <div v-if="bannerActions.length" class="buttons">
        <el-button v-for="act in bannerActions" :key="act.key" :type="act.type" :plain="act.plain"
          @click="$emit('action', act.key, act)">{{ act.label }}</el-button>
      </div>
    </div>
    <div v-if="groups.length" class="action-groups">
      <section v-for="group in groups" :key="group.key" :class="group.key">
        <div class="heading">
          <h4>{{ group.title }}</h4>
          <span v-if="group.key === 'consume_close'">{{ $t('drawer.destinationHint') }}</span>
        </div>
        <div class="action-list">
          <button v-for="item in group.items" :key="item.key" type="button" :class="item.key"
            :title="item.hint" @click="$emit('action', item.key, item)">
            <el-icon v-if="icons[item.key]" class="symbol" aria-hidden="true"><component :is="icons[item.key]" /></el-icon>
            <span class="action-label">{{ item.label }}</span>
            <small>{{ $t('drawer.hint.' + (item.key === 'move' && line.out_dest ? 'move_out' : item.key)) }}</small>
            <el-icon class="chevron" aria-hidden="true"><ArrowRight /></el-icon>
          </button>
        </div>
      </section>
    </div>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import {
  Box, Calendar, CircleCheck, Clock, Connection, Delete, EditPen, House,
  Location, Printer, Switch, TopRight, Warning
} from '@element-plus/icons-vue'
import { buildActionGroups } from '../../ledgerFlow'
import { batchAction } from '../../ledgerBatch'

const props = defineProps({
  line: { type: Object, required: true },
  flow: { type: Object, required: true },
  batchActions: { type: Array, default: null }
})
defineEmits(['action'])

const icons = {
  consume: EditPen, return: Box, scrap_whole: Warning, scrap_residue: Delete, split: Connection,
  hold: House, out: TopRight, move: Location, transfer: Switch, due_change: Calendar,
  renew: Clock, qconfirm: CircleCheck, labels: Printer
}

const bannerActions = computed(() => {
  const a = props.line?.actions || {}
  const list = []
  if (props.batchActions) return list
  if (props.line.locked) {
    if (a.unlock) list.push({ key: 'unlock', label: '管理员解锁', type: 'danger' })
    return list
  }
  if (props.line.status === 'S0') {
    if (a.sign && props.line.erp_approved !== false) {
      list.push({
        key: 'sign',
        label: props.flow.ownerIsMe ? '立即本人签收' : '代签收',
        type: 'primary',
        plain: !props.flow.ownerIsMe
      })
    }
    if (a.unbind) list.push({ key: 'unbind', label: '撤销绑定', type: 'danger', plain: true })
    return list
  }
  if (a.confirm_transfer) {
    list.push({ key: 'accept_transfer', label: '确认接收转交', type: 'primary' })
    list.push({ key: 'reject_transfer', label: '拒绝转交', type: 'default' })
    return list
  }
  return list
})

// 在制行直接展示去向。签收、转交、超期、锁行等需要单独说明责任与限制。
const showNotice = computed(() => props.line.locked || props.line.pending_transfer ||
  ['S0', 'S3', 'S5', 'S6', 'S7', 'VOID'].includes(props.line.status) || !props.flow.canOperate)

const groups = computed(() => {
  const line = props.line
  if (line.status === 'VOID') return []
  // 撤绑只在签收引导中出现一次。锁行允许打印已有标签。
  return buildActionGroups(line, { ledgerDrawer: true }).map(group => ({
    ...group,
    items: group.items.filter(item => {
      if (props.batchActions) return batchAction(props.batchActions, item.key)
      return item.key !== 'unbind' && (!(line.locked || line.status === 'S0') || item.key === 'labels')
    })
  })).filter(group => group.items.length)
})
</script>

<style scoped>
.guide { display: grid; gap: 16px; font-size: 13px; color: var(--ink); container-type: inline-size; }
.notice { padding: 12px 14px; background: var(--brand-soft); border-radius: 8px; line-height: 1.6; overflow-wrap: anywhere; }
.notice.critical { color: #9b3034; background: #fff2f2; }
.notice strong { display: block; margin-bottom: 3px; }
.notice .buttons { display: flex; align-items: center; flex-wrap: wrap; gap: 9px; margin-top: 10px; }
.action-groups { display: grid; gap: 16px; grid-template-columns: minmax(0, 1fr); }
section { display: flex; flex-direction: column; gap: 9px; }
.heading { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 6px; }
.heading h4 { display: flex; align-items: center; gap: 7px; margin: 0; font-size: 14px; line-height: 1.5; }
.heading h4::before { content: ''; width: 3px; height: 14px; background: var(--brand); border-radius: 2px; }
.heading span, small, .chevron { color: var(--ink2); font-size: 12px; }
.action-list {
  display: grid; grid-auto-rows: 1fr; flex: 1; border: 1px solid var(--line);
  border-radius: 9px; overflow: hidden; background: var(--surface);
}
.action-list button {
  display: grid; grid-template-columns: 20px auto minmax(0, 1fr) 14px; align-items: center;
  gap: 8px; min-height: 50px; padding: 8px 11px; border: 0; background: transparent;
  font: inherit; color: inherit; line-height: 1.5; text-align: left; cursor: pointer; overflow-wrap: anywhere;
}
.action-list button + button { border-top: 1px solid var(--line); }
.action-label { font-weight: 500; }
small { text-align: right; }
.symbol { justify-self: center; font-size: 16px; color: var(--ink2); }
.chevron { justify-self: end; }
.consume_close button {
  grid-template-columns: 32px minmax(0, 1fr) 14px; grid-template-rows: auto auto;
  gap: 3px 10px; align-content: center; padding: 10px 12px; min-height: 66px;
}
.consume_close .action-label { font-size: 14px; font-weight: 600; }
.consume_close small { grid-column: 2; text-align: left; }
.consume_close .chevron { grid-area: 1 / 3 / 3 / 4; }
.consume_close .symbol {
  grid-row: 1 / 3; width: 32px; height: 32px; border-radius: 8px;
  font-size: 18px; background: var(--brand-soft); color: var(--brand);
}
.return .symbol { color: var(--ok); background: #e9f7f2; }
.scrap_whole .symbol { color: var(--bad); background: #fcecec; }
.scrap_residue .symbol { color: var(--warn); background: #fdf4e8; }
.action-list button:hover, .action-list button:focus-visible { color: var(--brand); background: var(--brand-soft); }
.action-list button:focus-visible { outline: 2px solid var(--brand); outline-offset: -2px; }
@container (min-width: 500px) {
  .action-groups { grid-template-columns: minmax(0, 1.02fr) minmax(0, 1fr); }
  section:only-child { grid-column: 1 / -1; }
  /* 三组齐全时，去向处理与右边两组等高。只有两组时各占一栏。 */
  .consume_close:nth-last-child(3) { grid-row: span 2; }
  .consume_close button { min-height: 84px; }
}
@media (max-height: 840px) and (pointer: fine) {
  .notice + .action-groups { gap: 12px; }
  .notice + .action-groups section { gap: 6px; }
  .notice + .action-groups button { min-height: 40px; padding-block: 6px; }
  .notice + .action-groups .consume_close button { min-height: 66px; }
}
</style>
