<script setup>
import { computed, ref, watch } from 'vue'
import { REQ_STATUS, dictName } from '../utils'

const props = defineProps({
  rows: { type: Array, required: true },
  loading: Boolean
})
const selected = defineModel({ type: Array, required: true })

const selectable = computed(() => props.rows.filter(row => row.can_delete))
const selectedIds = computed(() => new Set(selected.value.map(row => row.id)))
const selectedCount = computed(() => selectable.value.filter(row => selectedIds.value.has(row.id)).length)
const allSelected = computed(() => selectable.value.length > 0 && selectedCount.value === selectable.value.length)

const expanded = ref(new Set())
const allExpanded = computed(() => props.rows.length > 0 && props.rows.every(row => expanded.value.has(row.id)))
const totalItemCount = computed(() => props.rows.reduce((sum, row) => sum + (row.items?.length || 0), 0))

// 默认全部收起；从详情返回重载同一批申请时保留手动展开位置，切换筛选/数据源时重置为全部收起。
watch(() => props.rows, (rows, previous) => {
  if (previous?.length === rows.length && rows.every((row, index) => row.id === previous[index].id)) return
  expanded.value = new Set()
}, { immediate: true })

function toggleExpanded(id) {
  const next = new Set(expanded.value)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  expanded.value = next
}

function onRowClick(row, event) {
  if (event.target.closest('button, a, input, label') || window.getSelection()?.toString()) return
  toggleExpanded(row.id)
}

function toggleExpandAll() {
  expanded.value = allExpanded.value ? new Set() : new Set(props.rows.map(row => row.id))
}

function selectAll(checked) {
  selected.value = checked ? [...selectable.value] : []
}

function selectRow(row, checked) {
  if (!row.can_delete) return
  if (checked) {
    if (!selectedIds.value.has(row.id)) selected.value = [...selected.value, row]
  } else {
    selected.value = selected.value.filter(r => r.id !== row.id)
  }
}

// 严格按当前阶段单一展示：审核中 → 待开单 → 已开单/未开齐 → 待签收 → 已完成（另保留已驳回/已退单/已撤回）。
function statusInfo(row) {
  if (row.status === 'PENDING') {
    return {
      label: '审核中',
      type: 'warning',
      effect: 'light',
      tip: row.approver ? `主审 ${row.approver}` : '等待审核'
    }
  }
  if (row.status === 'REJECTED') {
    return {
      label: '已驳回',
      type: 'danger',
      effect: 'light',
      tip: row.decision_note ? `驳回原因：${row.decision_note}` : '审核已驳回'
    }
  }
  if (row.status === 'RETURNED') {
    return {
      label: '已退单',
      type: 'danger',
      effect: 'plain',
      tip: row.return_note ? `退单原因：${row.return_note}` : '领料对账员已退单'
    }
  }
  if (row.status === 'CANCELLED') {
    return { label: '已撤回', type: 'info', effect: 'light', tip: '申请已撤回' }
  }
  if (row.status === 'APPROVED') {
    if (!row.has_lines) {
      return {
        label: '待开单',
        type: 'primary',
        effect: 'plain',
        tip: row.issue_claimed_by ? `${row.issue_claimed_by} 已接单开单中` : '已审核通过，待专员接单开单'
      }
    }
    if (!row.issue_done) {
      const issued = row.issued_item_count ?? 0
      const total = row.total_item_count ?? row.items?.length ?? 0
      return {
        label: '已开单/未开齐',
        type: 'warning',
        effect: 'plain',
        tip: `已开齐 ${issued}/${total} 项物料`
      }
    }
    if (row.unsigned_line_count > 0) {
      return {
        label: '待签收',
        type: 'primary',
        effect: 'light',
        tip: `全部物料已开齐，尚有 ${row.unsigned_line_count} 行待使用人签收`
      }
    }
    return {
      label: '已完成',
      type: 'success',
      effect: 'light',
      tip: row.bound_docs?.length ? `全部物料已开齐并签收（${row.bound_docs.length} 单）` : '全部物料已开齐并签收'
    }
  }
  return {
    label: REQ_STATUS[row.status]?.[0] || row.status,
    type: REQ_STATUS[row.status]?.[1] || 'info',
    effect: 'light',
    tip: ''
  }
}
</script>

<template>
  <div v-loading="loading" class="table-card my-reqs">
    <div class="table-scroll">
      <table class="req-table" aria-label="我的领料申请">
        <thead>
          <tr>
            <th scope="col" class="col-sel">
              <input
                type="checkbox"
                aria-label="全选可删除申请"
                title="全选可删除申请"
                :disabled="!selectable.length"
                :checked="allSelected"
                :indeterminate="selectedCount > 0 && !allSelected"
                @change="selectAll($event.target.checked)"
              >
            </th>
            <th scope="col" class="col-exp">
              <button
                type="button"
                class="toggle"
                :disabled="!rows.length"
                :aria-expanded="allExpanded"
                :aria-label="allExpanded ? '收起全部明细' : '展开全部明细'"
                :title="allExpanded ? '收起全部明细' : '展开全部明细'"
                @click="toggleExpandAll"
              >
                <el-icon :size="14"><ArrowDown v-if="allExpanded" /><ArrowRight v-else /></el-icon>
              </button>
            </th>
            <th scope="col" class="col-no">申请号</th>
            <th scope="col" class="col-project">项目</th>
            <th scope="col" class="col-customer">客户代码</th>
            <th scope="col" class="col-reason">领料原因</th>
            <th scope="col" class="col-user">使用人</th>
            <th scope="col" class="col-approver">{{ $t('approval.primary') }}</th>
            <th scope="col" class="col-status">状态</th>
            <th scope="col" class="col-time">提交时间</th>
            <th scope="col" class="col-actions">操作</th>
          </tr>
        </thead>
        <tbody v-if="rows.length">
          <template v-for="row in rows" :key="row.id">
            <tr
              class="req-row"
              :class="{ selected: selectedIds.has(row.id), open: expanded.has(row.id) }"
              @click="onRowClick(row, $event)"
            >
              <td class="col-sel" @click.stop>
                <input
                  type="checkbox"
                  :aria-label="'选择 ' + row.no"
                  :disabled="!row.can_delete"
                  :checked="selectedIds.has(row.id)"
                  @change="selectRow(row, $event.target.checked)"
                >
              </td>
              <td class="col-exp">
                <button
                  type="button"
                  class="toggle"
                  :aria-label="(expanded.has(row.id) ? '收起' : '展开') + ' ' + row.no"
                  :aria-expanded="expanded.has(row.id)"
                  :title="expanded.has(row.id) ? '收起物料明细' : '展开物料明细'"
                  @click.stop="toggleExpanded(row.id)"
                >
                  <el-icon :size="14"><ArrowDown v-if="expanded.has(row.id)" /><ArrowRight v-else /></el-icon>
                </button>
              </td>
              <td class="col-no">
                <div class="no-cell">
                  <span class="mono req-no">{{ row.no }}</span>
                  <el-tag
                    v-if="row.long_cycle"
                    size="small"
                    effect="plain"
                    :title="`长周期 ${row.long_cycle_months} 个月`"
                  >长{{ row.long_cycle_months }}月</el-tag>
                </div>
              </td>
              <td class="col-project">
                <div class="proj-cell" :title="[row.project, row.project_name].filter(Boolean).join(' ')">
                  <span class="mono proj-code">{{ row.project }}</span>
                  <span v-if="row.project_name" class="proj-name">{{ row.project_name }}</span>
                </div>
              </td>
              <td class="col-customer">
                <span class="mono muted ellipsis" :title="row.customer_code || ''">{{ row.customer_code || '—' }}</span>
              </td>
              <td class="col-reason">
                <span class="ellipsis" :title="dictName('REASON', row.reason_code) || ''">
                  {{ dictName('REASON', row.reason_code) || '—' }}
                </span>
              </td>
              <td class="col-user">
                <span :title="row.created_by && row.created_by !== row.user ? `${row.created_by} 代申请` : (row.user || '')">
                  {{ row.user || '—' }}
                </span>
              </td>
              <td class="col-approver">{{ row.approver || '—' }}</td>
              <td class="col-status">
                <el-tag
                  :type="statusInfo(row).type"
                  :effect="statusInfo(row).effect"
                  size="small"
                  :title="statusInfo(row).tip"
                >
                  {{ statusInfo(row).label }}
                </el-tag>
              </td>
              <td class="col-time"><span class="muted num">{{ row.created_at }}</span></td>
              <td class="col-actions" @click.stop>
                <div class="actions"><slot name="actions" :row="row" /></div>
              </td>
            </tr>

            <tr v-if="expanded.has(row.id)" class="expand-row">
              <td colspan="11">
                <div class="expand-box">
                  <div class="sub-table-wrap">
                    <table class="sub-table" :aria-label="row.no + ' 物料明细'">
                      <thead>
                        <tr>
                          <th class="sub-index">序号</th>
                          <th class="sub-code">物料编码</th>
                          <th class="sub-material">物料名称</th>
                          <th>规格型号</th>
                          <th class="sub-unit">单位</th>
                          <th class="sub-qty">申请数量</th>
                          <th class="sub-qty">已开数量</th>
                          <th class="sub-qty">待开数量</th>
                          <th class="sub-state">开单状态</th>
                        </tr>
                      </thead>
                      <tbody>
                        <tr v-for="(it, index) in row.items || []" :key="it.id">
                          <td class="sub-index">{{ index + 1 }}</td>
                          <td class="mono sub-code">{{ it.material_code }}</td>
                          <td>{{ it.material }}</td>
                          <td class="sub-spec">{{ it.spec || '—' }}</td>
                          <td class="sub-unit">{{ it.unit }}</td>
                          <td class="sub-qty"><b>{{ it.qty }}</b></td>
                          <td class="sub-qty">{{ it.issued_qty ?? 0 }}</td>
                          <td class="sub-qty" :class="{ pending: row.status === 'APPROVED' && +it.remaining_qty > 0 }">
                            {{ row.status === 'APPROVED' ? (it.remaining_qty ?? '—') : '—' }}
                          </td>
                          <td class="sub-state">
                            <el-tag v-if="it.issue_done" type="success" size="small" effect="plain">已开齐</el-tag>
                            <el-tag v-else-if="+it.issued_qty > 0" type="warning" size="small" effect="plain">部分已开</el-tag>
                            <el-tag v-else type="info" size="small" effect="plain">未开单</el-tag>
                          </td>
                        </tr>
                      </tbody>
                    </table>
                  </div>
                </div>
              </td>
            </tr>
          </template>
        </tbody>
      </table>
    </div>

    <div v-if="!loading && !rows.length" class="empty-wrap">
      <el-empty description="暂无领料申请" :image-size="60" />
    </div>

    <footer v-if="rows.length" class="table-foot">
      <span class="num">共 <b>{{ rows.length }}</b> 条申请 · 合计 <b>{{ totalItemCount }}</b> 项物料明细</span>
      <el-button size="small" link type="primary" @click="toggleExpandAll">
        {{ allExpanded ? '收起全部明细' : '展开全部明细' }}
      </el-button>
    </footer>
  </div>
</template>

<style scoped>
.my-reqs {
  min-height: 120px;
  font-size: 13px;
  line-height: 1.45;
}
.table-scroll {
  overflow-x: auto;
}
.req-table {
  width: 100%;
  min-width: 1020px;
  border-collapse: collapse;
  text-align: left;
}
.req-table thead th {
  padding: 10px;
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
.req-row.selected,
.req-row:hover {
  --row-bg: #f5f9ff;
}
.req-row td {
  padding: 10px;
  background: var(--row-bg);
  border-bottom: 1px solid #edf1f7;
  vertical-align: middle;
  white-space: nowrap;
}
input[type="checkbox"] {
  width: 14px;
  height: 14px;
  margin: 0;
  vertical-align: middle;
  accent-color: var(--brand);
  cursor: pointer;
}
input:disabled {
  cursor: not-allowed;
}
.col-sel {
  width: 40px;
  padding-inline: 8px;
  text-align: center;
}
.col-exp {
  width: 36px;
  padding-inline: 4px;
  text-align: center;
}
.col-customer {
  width: 96px;
  max-width: 112px;
}
.col-reason {
  width: 118px;
  max-width: 136px;
}
.col-user,
.col-approver {
  width: 82px;
}
.col-status {
  width: 112px;
}
.col-time {
  width: 144px;
}
.col-actions {
  position: sticky;
  right: 0;
  z-index: 1;
  box-shadow: -8px 0 12px -10px rgba(11, 25, 44, 0.18);
}
thead th.col-actions {
  z-index: 2;
  background: #f8fafd;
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
}
.req-no {
  font-weight: 600;
  color: var(--ink);
}
.proj-cell {
  display: flex;
  align-items: center;
  gap: 6px;
  max-width: 220px;
  overflow: hidden;
  text-overflow: ellipsis;
}
.proj-code {
  flex-shrink: 0;
  color: var(--ink2);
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
.actions {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  flex-wrap: nowrap;
}
.actions :deep(.el-button) {
  margin: 0;
  padding: 0;
  min-height: 22px;
  font-size: 12.5px;
}
.expand-row td {
  padding: 0;
  background: var(--surface-sub);
  border-bottom: 1px solid var(--line);
}
.expand-box {
  padding: 10px 16px 12px 76px;
}
.sub-table-wrap {
  border: 1px solid var(--line);
  border-radius: 6px;
  overflow: hidden;
  background: var(--surface);
}
.sub-table {
  width: 100%;
  min-width: 680px;
  border-collapse: collapse;
  table-layout: fixed;
  font-size: 12.5px;
}
.sub-table th,
.sub-table td {
  padding: 6px 10px;
  text-align: left;
  border-top: 1px solid var(--line-soft);
}
.sub-table thead th {
  border-top: none;
  background: var(--surface-sub);
  color: #53667f;
  font-size: 12px;
  font-weight: 600;
  white-space: nowrap;
}
.sub-table tbody tr:hover {
  background: var(--surface-sub);
}
.sub-index {
  width: 44px;
  color: var(--ink2);
  font-size: 12px;
}
.sub-code {
  width: 14%;
  color: #53667f;
}
.sub-material {
  width: 17%;
}
.sub-spec {
  color: var(--ink2);
}
.sub-unit {
  width: 6%;
  text-align: center;
}
.sub-qty {
  width: 10%;
  text-align: right;
  font-variant-numeric: tabular-nums;
}
.sub-qty.pending {
  color: var(--warn);
  font-weight: 600;
}
.sub-state {
  width: 11%;
  text-align: center;
}
.empty-wrap {
  padding: 18px 0;
}
.table-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
  padding: 8px 14px;
  border-top: 1px solid var(--line);
  background: var(--surface-sub);
  font-size: 12px;
  color: var(--ink2);
}
.table-foot b {
  color: var(--ink);
}
</style>
