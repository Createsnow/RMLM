<template>
  <div class="board">
    <div v-if="groups.length" class="cols" :class="'cols-' + groups.length">
      <section v-for="group in groups" :key="group.key" class="col-box" :class="group.key">
        <div class="sec-lbl"><i />{{ group.title }}</div>
        <button
          v-for="item in group.items"
          :key="item.key"
          type="button"
          class="col-btn"
          :class="item.key"
          :title="item.hint"
          @click="$emit('action', item.key, item)"
        >
          <span v-if="icons[item.key]" class="ic-sq" :class="item.key" aria-hidden="true">
            <el-icon><component :is="icons[item.key]" /></el-icon>
          </span>
          <span class="act-lbl">{{ item.label }}</span>
        </button>
      </section>
    </div>
    <div v-else class="idle-box muted">{{ emptyText }}</div>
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

const groups = computed(() => {
  const line = props.line
  if (line.status === 'VOID') return []
  return buildActionGroups(line, { ledgerDrawer: true }).map(group => ({
    ...group,
    title: group.key === 'consume_close' ? '扣减结存'
      : group.key === 'flow_hold' ? '位置与流转' : '期限与标签',
    items: group.items.filter(item => {
      if (props.batchActions) return batchAction(props.batchActions, item.key)
      return item.key !== 'unbind' && (!(line.locked || line.status === 'S0') || item.key === 'labels')
    })
  })).filter(group => group.items.length)
})

const emptyText = computed(() => {
  const l = props.line
  if (l.status === 'VOID' || l.voided) return '该领用行已作废，仅可查看流转记录。'
  if (l.locked) return '该行已锁定，解锁前暂不可办理去向。'
  if (l.status === 'S0') return '请先完成本人签收，签收后开启流向办理。'
  if (l.status === 'S6') return '结存已归零，等待领料对账员核销退库单后自动结案。'
  if (l.status === 'S7') return l.lab_pending?.length ? '实物已结案，请在「流转记录」中完成实验结论回填。' : '全生命周期已闭环结案。'
  return '当前角色对本行无可执行流向操作。'
})
</script>

<style scoped>
.board { container-type: inline-size; }
.cols { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 10px; }
.cols-1 { grid-template-columns: minmax(0, 1fr); }
.cols-2 { grid-template-columns: repeat(2, minmax(0, 1fr)); }
.col-box {
  background: var(--surface);
  border: 1px solid var(--line);
  border-radius: 10px;
  padding: 11px 12px;
  display: flex;
  flex-direction: column;
  gap: 7px;
  min-width: 0;
}
.sec-lbl {
  font-size: 12px;
  font-weight: 700;
  color: var(--ink2);
  display: flex;
  align-items: center;
  gap: 6px;
}
.sec-lbl i { width: 3px; height: 12px; border-radius: 2px; background: var(--brand); }
.flow_hold .sec-lbl i { background: #4338ca; }
.term_util .sec-lbl i { background: var(--ink3); }

.col-btn {
  display: flex;
  align-items: center;
  gap: 9px;
  padding: 9px 10px;
  border-radius: 7px;
  border: 1px solid var(--line);
  background: var(--surface);
  color: var(--ink);
  font: inherit;
  font-size: 12.5px;
  font-weight: 600;
  text-align: left;
  cursor: pointer;
  transition: .12s;
}
.col-btn:hover, .col-btn:focus-visible {
  border-color: var(--brand);
  background: var(--brand-soft);
  color: var(--brand);
}
.ic-sq {
  width: 26px;
  height: 26px;
  border-radius: 6px;
  display: inline-grid;
  place-items: center;
  flex: none;
  font-size: 14px;
  background: #f1f5f9;
  color: #475569;
}
.ic-sq.consume, .ic-sq.transfer { background: var(--brand-soft); color: var(--brand); }
.ic-sq.return { background: #ebf8f2; color: var(--ok); }
.ic-sq.scrap_whole { background: #fef1f0; color: var(--bad); }
.ic-sq.scrap_residue { background: #fff7e8; color: var(--warn); }
.ic-sq.split { background: #f4efff; color: #6c46bf; }
.ic-sq.hold, .ic-sq.out, .ic-sq.move { background: #eef2ff; color: #4338ca; }
.act-lbl { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }

.idle-box {
  padding: 14px 16px;
  border-radius: 10px;
  background: var(--surface);
  border: 1px solid var(--line);
  font-size: 12.5px;
}
@container (max-width: 540px) {
  .cols { grid-template-columns: minmax(0, 1fr); }
}
</style>
