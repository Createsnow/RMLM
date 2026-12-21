<script setup>
import { computed, ref, watch } from 'vue'
import { REQ_STATUS, dictName } from '../utils'

const props = defineProps({
  rows: { type: Array, required: true },
  loading: Boolean,
  batchDeleting: Boolean
})
const emit = defineEmits(['detail', 'batch-remove'])
const selected = defineModel({ type: Array, required: true })
const selectable = computed(() => props.rows.filter(row => row.can_delete))
const selectedIds = computed(() => new Set(selected.value.map(row => row.id)))
const allSelected = computed(() => selectable.value.length > 0 && selectedIds.value.size === selectable.value.length)
const expanded = ref(new Set())

// 勾选只针对整张申请，收起明细不影响选择。切换筛选结果时默认展开首单。
watch(() => props.rows, (rows, previous) => {
  // 从详情返回时会重新取数，同一批申请保留原来的展开位置。
  if (previous?.length === rows.length && rows.every((row, index) => row.id === previous[index].id)) return
  expanded.value = new Set(rows.length ? [rows[0].id] : [])
}, { immediate: true })

function toggleExpanded(id) {
  if (expanded.value.has(id)) expanded.value.delete(id)
  else expanded.value.add(id)
}

function selectRow(row, checked) {
  if (!row.can_delete) return
  selected.value = checked ? [...selected.value, row] : selected.value.filter(r => r.id !== row.id)
}
</script>

<template>
  <div v-loading="loading" class="my-reqs">
    <div class="selection">
      <label>
        <input
          type="checkbox"
          :disabled="!selectable.length"
          :checked="allSelected"
          :indeterminate="!!selected.length && !allSelected"
          @change="selected = $event.target.checked ? selectable : []"
        >
        全选可删除申请
      </label>
      <template v-if="selected.length">
        <span>已选择 <b>{{ selected.length }}</b> 条可删除申请</span>
        <el-button size="small" link type="primary" class="clear" @click="selected = []">取消选择</el-button>
        <el-button size="small" type="danger" :loading="batchDeleting" @click="emit('batch-remove')">
          批量删除所选申请
        </el-button>
      </template>
      <span v-else>共 {{ rows.length }} 条申请</span>
    </div>

    <section
      v-for="row in rows" :key="row.id" class="req-group" :aria-label="row.no"
      :class="{ selected: selectedIds.has(row.id), open: expanded.has(row.id) }"
    >
      <header class="req-head" @click="emit('detail', row)">
        <button
          type="button" class="toggle"
          :aria-label="(expanded.has(row.id) ? '收起' : '展开') + ' ' + row.no"
          :aria-expanded="expanded.has(row.id)"
          @click.stop="toggleExpanded(row.id)"
        >
          <el-icon :size="14"><ArrowDown v-if="expanded.has(row.id)" /><ArrowRight v-else /></el-icon>
        </button>
        <input
          type="checkbox" :aria-label="'选择 ' + row.no" :disabled="!row.can_delete"
          :checked="selectedIds.has(row.id)" @click.stop @change="selectRow(row, $event.target.checked)"
        >
        <div class="head-line">
          <div class="identity">
            <router-link :to="'/req/' + row.id" class="mono req-no" @click.stop>{{ row.no }}</router-link>
            <el-tag :type="REQ_STATUS[row.status]?.[1] || 'info'" size="small">
              {{ REQ_STATUS[row.status]?.[0] || row.status }}
            </el-tag>
            <span class="project"><span class="mono">{{ row.project }}</span>{{ row.project_name }}</span>
            <el-tag v-if="row.long_cycle" size="small" effect="plain">长周期 {{ row.long_cycle_months }} 个月</el-tag>
          </div>
          <div class="progress num">
            <span v-if="expanded.has(row.id) || !row.items.length">物料 {{ row.items.length }} 项</span>
            <span v-else class="summary" :title="row.items.map(i => i.material + '×' + i.qty + i.unit).join('，')">
              {{ row.items[0].material }} × {{ row.items[0].qty }} {{ row.items[0].unit }}
              <template v-if="row.items.length > 1"> 等 {{ row.items.length }} 项</template>
            </span>
            <span v-if="row.has_lines && row.issue_done" class="done">
              已开齐<template v-if="row.bound_docs?.length"> · {{ row.bound_docs.length }} 单</template>
            </span>
            <span v-else-if="row.has_lines" class="pending">
              已开齐 {{ row.issued_item_count ?? 0 }}/{{ row.total_item_count ?? row.items.length }} 项
            </span>
            <span v-else-if="row.status === 'APPROVED'">
              {{ row.issue_claimed_by ? row.issue_claimed_by + ' 开单中' : '待专员接单' }}
            </span>
            <router-link
              v-if="row.unsigned_line_count"
              :to="{ path: '/ledger', query: { scope: 'visible', status: 'S0', q: row.no } }"
              @click.stop
            >待签收 {{ row.unsigned_line_count }} 行 ›</router-link>
          </div>
        </div>
        <div class="head-line">
          <div class="meta">
            <span>使用人 <b>{{ row.user || '—' }}</b></span>
            <span>审核人 <b>{{ row.approver || '—' }}</b></span>
            <span>客户代码 <b>{{ row.customer_code || '—' }}</b></span>
            <span>领料原因 <b>{{ dictName('REASON', row.reason_code) || '—' }}</b></span>
            <span>提交时间 <b class="num">{{ row.created_at }}</b></span>
          </div>
          <div class="actions" @click.stop><slot name="actions" :row="row" /></div>
        </div>
      </header>

      <template v-if="expanded.has(row.id)">
        <div class="items-scroll">
          <table :aria-label="row.no + ' 物料明细'">
            <thead>
              <tr>
                <th class="index">序号</th>
                <th class="code">物料编码</th>
                <th class="material">物料名称</th>
                <th>规格型号</th>
                <th class="unit">单位</th>
                <th class="qty">申请数量</th>
                <th class="qty">已开数量</th>
                <th class="qty">待开数量</th>
                <th class="state">开单状态</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="(it, index) in row.items" :key="it.id">
                <td class="index">{{ index + 1 }}</td>
                <td class="mono code">{{ it.material_code }}</td>
                <td>{{ it.material }}</td>
                <td class="spec">{{ it.spec || '—' }}</td>
                <td class="unit">{{ it.unit }}</td>
                <td class="qty"><b>{{ it.qty }}</b></td>
                <td class="qty">{{ it.issued_qty ?? 0 }}</td>
                <td class="qty" :class="{ pending: row.status === 'APPROVED' && +it.remaining_qty > 0 }">
                  {{ row.status === 'APPROVED' ? (it.remaining_qty ?? '—') : '—' }}
                </td>
                <td class="state">
                  <el-tag v-if="it.issue_done" type="success" size="small">已开齐</el-tag>
                  <el-tag v-else-if="+it.issued_qty > 0" type="warning" size="small">部分已开</el-tag>
                  <el-tag v-else type="info" size="small">未开单</el-tag>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <div class="remark"><span>备注</span>{{ row.remark || '—' }}</div>
      </template>
    </section>
    <el-empty v-if="!loading && !rows.length" description="暂无领料申请" :image-size="60" />
  </div>
</template>

<style scoped>
.my-reqs { container-type: inline-size; min-height: 120px; margin-top: -8px; font-size: 13px; line-height: 1.5; }
.selection, .selection label, .head-line, .identity, .progress, .meta, .actions {
  display: flex; align-items: center; flex-wrap: wrap; gap: 4px 12px;
}
.selection { min-height: 39px; padding: 6px 10px 6px 39px; color: var(--ink2); font-size: 12px; }
.selection label { gap: 8px; cursor: pointer; }
.selection .clear { margin-left: auto; }
.selection .el-button + .el-button { margin-left: 0; }
input[type="checkbox"] { width: 14px; height: 14px; margin: 0; accent-color: var(--brand); cursor: pointer; }
input:disabled { cursor: not-allowed; }
.req-group {
  overflow: hidden; border: 1px solid var(--line); border-radius: var(--radius);
  background: var(--surface); overflow-wrap: anywhere;
}
.req-group + .req-group { margin-top: 10px; }
.req-group.selected { border-color: var(--brand); }
.req-head {
  display: grid; grid-template-columns: 22px 14px minmax(0, 1fr); gap: 4px 8px;
  align-items: center; padding: 8px 15px 7px 8px; cursor: pointer;
}
.open .req-head { background: #f4f7fb; }
.selected .req-head, .req-head:hover { background: var(--brand-soft); }
.toggle {
  display: grid; place-items: center; height: 24px; padding: 0; border: none;
  background: none; color: var(--ink2); cursor: pointer;
}
.toggle:hover, .req-no:hover { color: var(--brand); }
.head-line { grid-column: 3; justify-content: space-between; min-height: 23px; }
.identity, .progress { column-gap: 10px; min-width: 0; }
.req-no { font-size: 16px; font-weight: 700; color: var(--ink); }
.project { font-weight: 600; }
.project .mono { margin-right: 6px; color: #53667f; font-weight: 400; }
.progress { color: #53667f; font-size: 12.5px; }
.progress > * + *::before { content: '·'; margin-right: 10px; color: var(--ink2); }
.summary { max-width: 36em; }
.done { color: var(--ok); }
.pending { color: var(--warn); }
.meta { font-size: 12px; color: var(--ink2); }
.meta span + span { padding-left: 12px; border-left: 1px solid var(--line); }
.meta b { font-weight: 400; color: var(--ink); }
.actions { margin-left: auto; }
.actions :deep(.el-button) { margin: 0; padding: 0; min-height: 23px; font-size: 12.5px; }
.actions :deep(.el-button--default), .actions :deep(.el-button--primary) { color: var(--brand); }
.actions :deep(.el-button:hover) { text-decoration: underline; }
.req-group :deep(.el-tag--success) { color: var(--ok); }
.req-group :deep(.el-tag--warning) { color: var(--warn); }
.req-group :deep(.el-tag--info) { color: var(--ink2); }
.req-group :deep(.el-tag--danger) { color: var(--bad); }
.items-scroll { overflow-x: auto; }
table { border-collapse: collapse; table-layout: fixed; width: 100%; min-width: 680px; }
th, td { padding: 5px 10px; text-align: left; border-top: 1px solid var(--line); }
th { font-size: 12px; height: 32px; color: #53667f; font-weight: 600; white-space: nowrap; }
td { height: 39px; }
tbody tr:hover { background: var(--surface-sub); }
.index { width: 46px; text-align: center; color: var(--ink2); font-size: 12px; }
.code { width: 14%; color: #53667f; }
.material { width: 16%; }
.spec { color: var(--ink2); font-size: 12.5px; }
.unit { width: 6%; text-align: center; }
.qty { width: 10%; text-align: right; font-variant-numeric: tabular-nums; }
.state { width: 12%; text-align: center; }
.remark { display: flex; gap: 12px; padding: 7px 16px; border-top: 1px solid var(--line); font-size: 12px; color: #53667f; }
.remark span { flex-shrink: 0; color: var(--ink2); }
@container (max-width: 960px) {
  .req-head { padding-right: 10px; column-gap: 6px; }
  .selection { padding-left: 37px; }
  .req-no { font-size: 15px; }
  .meta, .progress, .identity { column-gap: 6px; }
  .meta span + span { padding-left: 6px; }
  .progress > * + *::before { margin-right: 6px; }
  th, td { padding: 4px 6px; }
  .index { width: 38px; }
}
</style>
