<script setup>
import { computed, useId } from 'vue'
import { hasPerm } from '../../store'
import { dictName } from '../../utils'
import { summarizeLedgerGroup } from '../../ledgerGroups'

const props = defineProps({
  groups: { type: Array, required: true },
  expandedKeys: { type: Set, required: true },
  allExpanded: Boolean
})
const emit = defineEmits(['toggle', 'toggle-all'])
const panelId = useId()
const canViewErp = computed(() => hasPerm('erp:view'))
const summaries = computed(() => props.groups.map(summarizeLedgerGroup))

function reasonText(code) {
  return code ? dictName('REASON', code) : ''
}

function onRowClick(key, event) {
  if (event.target.closest('button, a, input, label') || window.getSelection()?.toString()) return
  emit('toggle', key)
}
</script>

<template>
  <div class="req-table-scroll">
    <table class="req-table" aria-label="按申请分组领用台账">
      <thead>
        <tr>
          <th scope="col" class="col-exp">
            <button
              type="button"
              class="toggle"
              :disabled="!summaries.length"
              :aria-expanded="allExpanded"
              :aria-label="allExpanded ? '全部收起' : '全部展开'"
              :title="allExpanded ? '全部收起' : '全部展开'"
              @click="emit('toggle-all')"
            >
              <el-icon :size="14"><ArrowDown v-if="allExpanded" /><ArrowRight v-else /></el-icon>
            </button>
          </th>
          <th scope="col" class="col-no">申请号</th>
          <th scope="col" class="col-project">项目</th>
          <th scope="col" class="col-customer">客户代码</th>
          <th scope="col" class="col-reason">领料原因</th>
          <th scope="col" class="col-docs">出库单</th>
          <th scope="col" class="col-status">状态</th>
        </tr>
      </thead>
      <tbody>
        <template v-for="(item, index) in summaries" :key="item.group.key">
          <tr
            class="req-row"
            :class="{ open: expandedKeys.has(item.group.key) }"
            @click="onRowClick(item.group.key, $event)"
          >
            <td class="col-exp">
              <button
                type="button"
                class="toggle"
                :aria-expanded="expandedKeys.has(item.group.key)"
                :aria-controls="panelId + '-' + index"
                :aria-label="(expandedKeys.has(item.group.key) ? '收起' : '展开') + ' ' + item.title"
                :title="expandedKeys.has(item.group.key) ? '收起领用明细' : '展开领用明细'"
                @click.stop="emit('toggle', item.group.key)"
              >
                <el-icon :size="14">
                  <ArrowDown v-if="expandedKeys.has(item.group.key)" />
                  <ArrowRight v-else />
                </el-icon>
              </button>
            </td>
            <td class="col-no">
              <div class="no-cell">
                <span class="mono req-no" :title="item.title">{{ item.title }}</span>
                <el-tag
                  v-if="item.longCycle"
                  size="small"
                  effect="plain"
                  :title="item.longCycleMax ? `长周期上限 ${item.longCycleMax}` : '长周期物料'"
                >长周期</el-tag>
              </div>
            </td>
            <td class="col-project">
              <div class="proj-cell" :title="[item.project, item.projectName].filter(Boolean).join(' · ')">
                <span v-if="item.project" class="mono proj-code">{{ item.project }}</span>
                <span v-if="item.projectName" class="proj-name">{{ item.projectName }}</span>
                <span v-else-if="!item.project" class="muted">—</span>
              </div>
            </td>
            <td class="col-customer">
              <span class="mono muted ellipsis" :title="item.customerCode || ''">{{ item.customerCode || '—' }}</span>
            </td>
            <td class="col-reason">
              <span class="ellipsis" :title="reasonText(item.reasonCode) || ''">{{ reasonText(item.reasonCode) || '—' }}</span>
            </td>
            <td class="col-docs">
              <div v-if="item.docs.length" class="doc-list">
                <div v-for="doc in item.docs" :key="doc.no" class="doc-item">
                  <router-link
                    v-if="canViewErp"
                    class="mono doc-link"
                    :to="{ path: '/erp', query: { q: doc.no, exact: '1' } }"
                    @click.stop
                  >{{ doc.no }}</router-link>
                  <span v-else class="mono doc-txt">{{ doc.no }}</span>
                  <span v-if="doc.cancelled" class="doc-flag danger">已作废</span>
                  <span v-else-if="doc.approved === false" class="doc-flag warn">未审核</span>
                </div>
              </div>
              <span v-else class="muted">—</span>
            </td>
            <td class="col-status">
              <el-tooltip placement="top" :show-after="160">
                <template #content>
                  <div class="grp-tip">
                    <div class="grp-tip-head">{{ item.materialCount }} 种物料 · {{ item.rowCount }} 条领用行</div>
                    <div v-for="line in item.breakdown" :key="line">{{ line }}</div>
                  </div>
                </template>
                <div class="status-wrap">
                  <span class="status-pill" :class="`st-${item.primary.tone}`">
                    <i class="st-dot" />
                    <span>{{ item.primary.label }}</span>
                  </span>
                  <span v-if="item.extra" class="status-extra num">{{ item.extra }}</span>
                </div>
              </el-tooltip>
            </td>
          </tr>
          <tr v-if="expandedKeys.has(item.group.key)" :id="panelId + '-' + index" class="expand-row">
            <td colspan="7">
              <div class="expand-box">
                <div class="sub-table-wrap">
                  <slot :rows="item.group.rows" :group="item.group" />
                </div>
              </div>
            </td>
          </tr>
        </template>
      </tbody>
    </table>
  </div>
</template>

<style scoped>
.req-table-scroll {
  width: 100%;
}
.req-table {
  width: 100%;
  min-width: 920px;
  border-collapse: collapse;
  text-align: left;
  font-size: 13px;
  line-height: 1.45;
  color: var(--ink);
}
.req-table > thead th {
  position: sticky;
  top: 0;
  z-index: 3;
  padding: 9px 10px;
  background: #f8fafd;
  color: #475569;
  font-size: 12.5px;
  font-weight: 600;
  white-space: nowrap;
  border-bottom: 1px solid #edf1f7;
}
.req-row {
  --row-bg: var(--surface);
  cursor: pointer;
  transition: background-color 0.12s;
}
.req-row.open {
  --row-bg: #f4f7fb;
}
.req-row:hover {
  --row-bg: #f5f9ff;
}
.req-row td {
  padding: 9px 10px;
  background: var(--row-bg);
  border-bottom: 1px solid #edf1f7;
  vertical-align: middle;
  white-space: nowrap;
}
.col-exp {
  width: 38px;
  padding-inline: 6px !important;
  text-align: center;
}
.col-no {
  width: 186px;
}
.col-project {
  min-width: 210px;
}
.col-customer {
  width: 96px;
  max-width: 112px;
}
.col-reason {
  width: 124px;
  max-width: 140px;
}
.col-docs {
  width: 186px;
}
.col-status {
  width: 176px;
}
.toggle {
  display: inline-grid;
  place-items: center;
  width: 24px;
  height: 24px;
  padding: 0;
  border: none;
  border-radius: 4px;
  background: transparent;
  color: var(--ink2);
  cursor: pointer;
}
.toggle:hover:not(:disabled) {
  color: var(--brand);
  background: rgba(27, 101, 212, 0.08);
}
.toggle:disabled {
  opacity: 0.4;
  cursor: not-allowed;
}
.no-cell {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  max-width: 100%;
}
.req-no {
  font-weight: 600;
  color: var(--ink);
  overflow: hidden;
  text-overflow: ellipsis;
}
.proj-cell {
  display: flex;
  align-items: center;
  gap: 6px;
  max-width: 320px;
  overflow: hidden;
}
.proj-code {
  flex-shrink: 0;
  color: var(--ink2);
  font-size: 12.5px;
}
.proj-name {
  overflow: hidden;
  text-overflow: ellipsis;
  font-weight: 500;
  color: var(--ink);
}
.ellipsis {
  display: inline-block;
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  vertical-align: bottom;
}
.doc-list {
  display: flex;
  flex-direction: column;
  gap: 3px;
}
.doc-item {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  line-height: 1.35;
}
.doc-link {
  color: var(--brand);
  font-size: 12.5px;
}
.doc-link:hover {
  text-decoration: underline;
}
.doc-txt {
  color: var(--ink);
  font-size: 12.5px;
}
.doc-flag {
  font-size: 11px;
  line-height: 16px;
  padding: 0 4px;
  border-radius: 3px;
  font-weight: 500;
}
.doc-flag.warn {
  background: #fff3de;
  color: #9a5508;
}
.doc-flag.danger {
  background: #fee2e2;
  color: #b91c1c;
}
.status-wrap {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}
.status-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 2px 8px;
  border-radius: 5px;
  font-size: 12px;
  font-weight: 500;
  line-height: 18px;
  white-space: nowrap;
}
.st-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  flex: none;
}
.st-primary { background: #edf3fb; color: #1e40af; }
.st-primary .st-dot { background: #1b65d4; }
.st-warning { background: #fff7e6; color: #92400e; }
.st-warning .st-dot { background: #d97706; }
.st-orange { background: #fff1e6; color: #9a3412; }
.st-orange .st-dot { background: #ea580c; }
.st-danger { background: #fdf0ef; color: #b91c1c; }
.st-danger .st-dot { background: #dc2626; }
.st-indigo { background: #eef2ff; color: #4338ca; }
.st-indigo .st-dot { background: #6366f1; }
.st-success { background: #edf8f2; color: #166534; }
.st-success .st-dot { background: #16a34a; }
.st-muted { background: #f3f4f6; color: #6b7280; }
.st-muted .st-dot { background: #9ca3af; }
.status-extra {
  font-size: 12px;
  color: var(--ink2);
}
.grp-tip {
  font-size: 12px;
  line-height: 1.6;
}
.grp-tip-head {
  font-weight: 600;
  margin-bottom: 2px;
}
.expand-row > td {
  padding: 0;
  background: var(--surface-sub);
  border-bottom: 1px solid var(--line);
}
.expand-box {
  padding: 10px 14px 12px 44px;
}
.sub-table-wrap {
  border: 1px solid var(--line);
  border-radius: 7px;
  overflow: hidden;
  background: var(--surface);
}
@media (max-width: 960px) {
  .expand-box {
    padding: 8px 10px 10px 24px;
  }
}
</style>
