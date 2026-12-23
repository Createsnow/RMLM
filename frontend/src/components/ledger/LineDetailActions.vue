<template>
  <div v-if="actions.primary.length || actions.more.length" class="detail-actions" :class="{ mobile }" role="group" aria-label="领用行操作">
    <button
      v-for="item in actions.primary"
      :key="item.key"
      type="button"
      class="command"
      :class="item.key"
      @click="run(item)"
    >
      <el-icon v-if="icons[item.key]" :size="16"><component :is="icons[item.key]" /></el-icon>
      {{ item.label }}
    </button>
    <el-dropdown v-if="actions.more.length" :key="line.id" placement="bottom-end" trigger="click" @command="run">
      <button type="button" class="command more">更多<el-icon><ArrowDown /></el-icon></button>
      <template #dropdown>
        <el-dropdown-menu class="detail-menu">
          <template v-for="group in actions.more" :key="group.key">
            <li class="group-title" role="presentation">{{ group.title }}</li>
            <el-dropdown-item
              v-for="item in group.items"
              :key="item.key"
              :command="item"
              :icon="icons[item.key]"
            >{{ item.label }}</el-dropdown-item>
          </template>
        </el-dropdown-menu>
      </template>
    </el-dropdown>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import {
  Box, Calendar, Checked, CircleCheck, Clock, Connection, EditPen, House, Location,
  Printer, Switch, TopRight, Warning
} from '@element-plus/icons-vue'
import { buildActionGroups } from '../../ledgerFlow'
import { store } from '../../store'

const props = defineProps({ line: { type: Object, required: true }, mobile: Boolean })
const emit = defineEmits(['action'])
const icons = {
  consume: EditPen, return: Box, scrap: Warning, split: Connection,
  hold: House, out: TopRight, move: Location, transfer: Switch, due_change: Calendar,
  renew: Clock, qconfirm: CircleCheck, labels: Printer, conclusion: Checked
}

const actions = computed(() => {
  const line = props.line
  const a = line.actions || {}
  const primary = []
  const more = []
  if (line.status === 'VOID' || line.voided) return { primary, more }
  if (line.locked) {
    if (a.unlock) primary.push({ key: 'unlock', label: '管理员解锁' })
    return { primary, more }
  }

  if (line.status === 'S0') {
    if (a.sign && line.erp_approved !== false) {
      primary.push({ key: 'sign', label: store.user?.id === line.holder_id ? '本人签收' : '代签收' })
    }
    if (a.unbind) primary.push({ key: 'unbind', label: '撤销绑定' })
    if (!a.sign_needs_codes) primary.push({ key: 'labels', label: '打印标签' })
    return { primary, more }
  }

  // 转交接收人可能同时有代录权限，先呈现接收选择，其余可用动作放入更多。
  if (a.confirm_transfer) {
    primary.push({ key: 'accept_transfer', label: '确认接收转交' }, { key: 'reject_transfer', label: '拒绝转交' })
  }
  if (a.conclusion && line.lab_pending?.length && ['S6', 'S7'].includes(line.status)) {
    primary.push({ key: 'conclusion', label: `回填实验结论 · ${line.lab_pending.length}` })
  }
  const groups = buildActionGroups(line)
  for (const group of groups) {
    if (!group.items.length) continue
    if (group.key === 'consume_close') {
      // 详情页保留报废方式切换，不能传抽屉的固定 scrapMode。
      const items = group.items.map(item => ({
        ...item, label: { return: '良品退库', scrap: '报废退仓' }[item.key] || item.label
      }))
      if (a.confirm_transfer) more.push({ ...group, title: '去向处理', items })
      else primary.push(...items)
    } else if (groups.length === 1 && group.items.length === 1 && group.items[0].key === 'labels') {
      primary.push(group.items[0])
    } else {
      more.push(group)
    }
  }
  return { primary, more }
})

function run(item) {
  emit('action', item.key, item)
}
</script>

<style scoped>
.detail-actions {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  flex-wrap: wrap;
  gap: 8px;
  max-width: 100%;
}
.command {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  min-height: 36px;
  padding: 6px 12px;
  border-radius: 7px;
  border: 1px solid var(--line);
  color: var(--ink);
  background: var(--surface);
  font-family: inherit;
  font-size: 13px;
  font-weight: 500;
  line-height: 1.45;
  white-space: nowrap;
  cursor: pointer;
}
.command.more { color: var(--ink2); padding-inline: 6px; border-color: transparent; }
.command:hover, .command.conclusion { color: var(--brand); border-color: #bdd6fa; background: var(--brand-soft); }
.command.consume, .command.sign, .command.accept_transfer {
  background: var(--brand);
  border-color: var(--brand);
  color: white;
  font-weight: 600;
}
.command:is(.consume, .sign, .accept_transfer):hover { filter: brightness(1.08); }
.command.return .el-icon { color: var(--ok); }
.command.return:hover { color: var(--ok); border-color: var(--ok); background: #f0faf5; }
.command.scrap .el-icon, .command.unbind, .command.unlock { color: var(--bad); }
.command:is(.scrap,.unbind,.unlock):hover { color: var(--bad); border-color: var(--bad); background: #fff3f2; }
.detail-menu {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 3px 6px;
  width: min(284px, calc(100vw - 30px));
  padding: 10px;
}
.detail-menu .group-title {
  grid-column: 1 / -1;
  color: var(--ink2);
  font-size: 12px;
  padding: 3px 8px;
}
.detail-menu .group-title:not(:first-child) { border-top: 1px solid var(--line); padding-top: 9px; }
.detail-menu :deep(.el-dropdown-menu__item) {
  padding: 7px 8px;
  font-size: 13px;
  border-radius: 6px;
}
.mobile .command { min-height: 42px; }
@media (pointer: coarse) {
  .detail-menu :deep(.el-dropdown-menu__item), .detail-actions .command { min-height: 44px; }
}
@container (max-width: 460px) {
  .detail-actions { gap: 5px; width: 100%; }
  .command { flex: 1 1 auto; padding-inline: 5px; font-size: 12px; }
  .command.more { gap: 2px; padding-inline: 3px; }
  .command:not(.more) .el-icon { display: none; }
}
</style>
