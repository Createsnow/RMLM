<template>
  <div class="guide-wrap" :class="[`tone-${flow.urgency}`, { compact }]">
    <!-- 顶部：当前环节与责任归属引导条 -->
    <div class="guide-banner">
      <div class="gb-left">
        <div class="gb-head">
          <span class="owner-pill" :class="{ mine: flow.ownerIsMe, crit: flow.urgency === 'critical' }">
            {{ flow.ownerLabel }}
          </span>
          <span class="gb-title">{{ flow.detailTitle }}</span>
        </div>
        <div class="gb-desc">{{ flow.detailGuide }}</div>
      </div>

      <!-- 聚焦主操作（签收 / 接收转交 / 退废核销 / 解锁 / 撤回转交 等单步强引导动作） -->
      <div v-if="bannerActions.length" class="gb-actions">
        <el-button
          v-for="act in bannerActions"
          :key="act.key"
          :size="compact ? 'small' : 'default'"
          :type="act.type || 'default'"
          :plain="!!act.plain"
          @click="$emit('action', act.key, act)"
        >
          {{ act.label }}
        </el-button>
      </div>
    </div>

    <!-- 场景分组操作面板（仅在制可用时展示，彻底取代 12 个平铺按钮） -->
    <div v-if="showActionGroups && actionGroups.length" class="action-lanes" :class="{ compact }">
      <div v-for="grp in actionGroups" :key="grp.key" class="action-lane">
        <div class="lane-meta">
          <span class="lane-title">{{ grp.title }}</span>
          <span class="lane-sub">{{ grp.subtitle }}</span>
        </div>
        <div v-if="grp.items.length" class="lane-btns">
          <el-tooltip
            v-for="it in grp.items"
            :key="it.key"
            :content="it.hint"
            placement="top"
            :show-after="300"
            :disabled="!it.hint"
          >
            <el-button
              size="small"
              :type="it.btnType || 'default'"
              :plain="it.plain !== undefined ? it.plain : false"
              @click="$emit('action', it.key, it)"
            >
              <el-icon v-if="it.key === 'labels'" style="margin-right: 3px"><Printer /></el-icon>
              {{ it.label }}
            </el-button>
          </el-tooltip>
        </div>
      </div>
    </div>

    <!-- 未签收时静默告知解锁条件 -->
    <div v-else-if="line.status === 'S0' && !line.locked" class="locked-note">
      <template v-if="ledgerDrawer">签收后可登记使用 / 损耗、良品退库、报废退仓或残料清零，也可办理拆分、暂存、外出、转交与延期。</template>
      <template v-else>签收完成后自动解锁：使用 / 损耗、拆分换码、WIP 暂存 / 外出、转交、退库、报废与延期申请。</template>
    </div>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { buildActionGroups } from '../../ledgerFlow'

const props = defineProps({
  line: { type: Object, required: true },
  flow: { type: Object, required: true },
  compact: Boolean,
  ledgerDrawer: Boolean
})

defineEmits(['action'])

/**
 * 顶部聚焦按钮：
 * - 当处于 S0、待确认转交、待指派外部转交、锁行、S6 待核销、S7 待补实验结论时，直接把核心动作放到引导条右侧
 * - 在制流转时下方已有清晰的三栏场景操作面板，不重复放「记使用」，只在有特殊待办（如填实验结论 / 确认转交）时放聚焦按钮
 */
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
  if (props.flow.primaryAction?.key === 'go_dispose') {
    list.push(props.flow.primaryAction)
    return list
  }
  if (props.flow.primaryAction?.key === 'conclusion') {
    list.push(props.flow.primaryAction)
    return list
  }
  return list
})

const bannerActionKeys = computed(() => new Set(bannerActions.value.map(a => a.key)))

const actionGroups = computed(() =>
  buildActionGroups(props.line, { ledgerDrawer: props.ledgerDrawer })
    .map(g => ({ ...g, items: g.items.filter(it => !bannerActionKeys.value.has(it.key)) }))
    .filter(g => g.items.length > 0 || (g.key === 'flow_hold' && props.line.status === 'S5' && props.line.actions?.consume))
)

const showActionGroups = computed(() => {
  if (props.line.locked || props.line.status === 'VOID') return false
  // S0 时只保留标签/撤绑在引导条，不铺开分组；S6/S7 若只有打印标签则按需展示
  if (props.line.status === 'S0') {
    return Boolean(props.line.signed || !props.line.actions?.sign_needs_codes) && actionGroups.value.some(g => g.items.some(i => i.key === 'labels'))
  }
  return actionGroups.value.length > 0
})
</script>

<style scoped>
.guide-wrap {
  border-radius: 9px;
  border: 1px solid var(--line);
  background: var(--surface-sub);
  overflow: hidden;
}
.guide-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px 16px;
  flex-wrap: wrap;
  padding: 12px 14px;
}
.gb-left {
  flex: 1;
  min-width: 220px;
}
.gb-head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.gb-title {
  font-size: 13.5px;
  font-weight: 700;
  color: var(--ink);
}
.gb-desc {
  margin-top: 4px;
  font-size: 12.5px;
  color: #475569;
  line-height: 1.55;
}
.gb-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  flex-shrink: 0;
}

.owner-pill {
  display: inline-flex;
  align-items: center;
  height: 21px;
  padding: 0 8px;
  border-radius: 11px;
  font-size: 11.5px;
  font-weight: 600;
  background: #e2e8f0;
  color: #334155;
  white-space: nowrap;
}
.owner-pill.mine {
  background: var(--brand);
  color: #fff;
}
.owner-pill.crit {
  background: #dc2626;
  color: #fff;
}

/* Tone tints */
.tone-critical {
  border-color: #fecaca;
  background: #fff7f7;
}
.tone-critical .gb-title { color: #991b1b; }

.tone-action {
  border-color: #bfdbfe;
  background: #f3f8ff;
}
.tone-action .gb-title { color: #1e3a8a; }

.tone-waiting {
  border-color: #fde68a;
  background: #fffbeb;
}
.tone-waiting .gb-title { color: #92400e; }

.tone-done {
  border-color: #bbf7d0;
  background: #f4fdf7;
}
.tone-done .gb-title { color: #166534; }
.tone-done .owner-pill { background: #dcfce7; color: #166534; }

/* Scenario action lanes */
.action-lanes {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
  gap: 10px;
  padding: 11px 14px 13px;
  background: #fff;
  border-top: 1px solid var(--line-soft);
}
.action-lanes.compact {
  grid-template-columns: 1fr;
  gap: 8px;
  padding: 10px 12px 12px;
}
.action-lane {
  display: flex;
  flex-direction: column;
  gap: 7px;
  padding: 9px 11px;
  border-radius: 8px;
  background: #f8fafd;
  border: 1px solid #edf2f8;
}
.lane-meta {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}
.lane-title {
  font-size: 12.5px;
  font-weight: 700;
  color: var(--ink);
}
.lane-sub {
  font-size: 11px;
  color: var(--ink2);
}
.lane-btns {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.lane-btns .el-button + .el-button {
  margin-left: 0;
}

.locked-note {
  padding: 8px 14px;
  background: rgba(255, 255, 255, .7);
  border-top: 1px dashed rgba(148, 163, 184, .35);
  font-size: 12px;
  color: var(--ink2);
}
</style>
