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
    <section v-for="group in groups" :key="group.key" :class="group.key">
      <div class="heading">
        <h4>{{ group.title }}</h4>
        <span v-if="group.key === 'consume_close'">{{ $t('drawer.destinationHint') }}</span>
      </div>
      <div class="buttons">
        <button v-for="item in group.items" :key="item.key" type="button" :class="item.key"
          :title="item.hint" @click="$emit('action', item.key, item)">
          <el-icon v-if="icons[item.key]" class="symbol"><component :is="icons[item.key]" /></el-icon>
          <span>{{ item.label }}<small v-if="group.key === 'consume_close'">{{ $t('drawer.hint.' + item.key) }}</small></span>
          <el-icon v-if="group.key === 'consume_close'" class="chevron"><ArrowRight /></el-icon>
        </button>
      </div>
    </section>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import {
  Box, Calendar, CircleCheck, Clock, Connection, Delete, EditPen, House,
  Location, Printer, Switch, TopRight, Warning
} from '@element-plus/icons-vue'
import { buildActionGroups } from '../../ledgerFlow'

const props = defineProps({
  line: { type: Object, required: true },
  flow: { type: Object, required: true }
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
    items: group.items.filter(item => item.key !== 'unbind' &&
      (!(line.locked || line.status === 'S0') || item.key === 'labels'))
  })).filter(group => group.items.length)
})
</script>

<style scoped>
.guide { display: grid; gap: 19px; font-size: 13px; color: var(--ink); }
.notice { padding: 12px 14px; background: var(--brand-soft); border-radius: 8px; line-height: 1.6; overflow-wrap: anywhere; }
.notice.critical { color: #9b3034; background: #fff2f2; }
.notice strong { display: block; margin-bottom: 3px; }
.notice .buttons { margin-top: 10px; }
.heading, .buttons, .term_util { display: flex; align-items: center; flex-wrap: wrap; gap: 9px; }
.heading, .term_util { justify-content: space-between; }
.heading h4 { margin: 0; font-size: 14px; }
.heading span, small, .chevron { color: var(--ink2); font-size: 12px; }
section:not(.term_util) .buttons { margin-top: 10px; display: grid; grid-template-columns: repeat(auto-fit, minmax(125px, 1fr)); }
section.consume_close .buttons { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }
.term_util { border-top: 1px solid var(--line-soft); padding-top: 15px; }
section button {
  display: flex; justify-content: center; align-items: center; gap: 7px; min-height: 37px;
  font: inherit; color: inherit; line-height: 1.5; padding: 7px 10px; background: #fff;
  border: 1px solid var(--line); border-radius: 7px; cursor: pointer; overflow-wrap: anywhere;
}
.symbol { font-size: 16px; }
.consume_close button { gap: 11px; padding: 12px; min-height: 74px; justify-content: flex-start; text-align: left; font-size: 14px; font-weight: 600; border-radius: 9px; }
.consume_close small { display: block; font-weight: 400; margin-top: 2px; }
.chevron { margin-left: auto; }
.consume_close .symbol { flex: none; width: 34px; height: 34px; border-radius: 9px; font-size: 19px; background: #e0edff; color: var(--brand); }
.return .symbol { color: var(--ok); background: #e9f7f2; }
.scrap_whole .symbol { color: var(--bad); background: #fcecec; }
.scrap_residue .symbol { color: var(--warn); background: #fdf4e8; }
button.consume, section button:hover, section button:focus-visible { color: var(--brand); background: var(--brand-soft); border-color: #aacafa; }
section button.consume:hover { border-color: var(--brand); }
@media (max-width: 500px) {
  section.consume_close .buttons { grid-template-columns: 1fr; }
  .consume_close button { padding: 9px; min-height: 56px; }
}
@media (pointer: coarse) { section button { min-height: 44px; } }
</style>
