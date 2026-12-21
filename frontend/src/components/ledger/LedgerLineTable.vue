<script setup>
import { computed } from 'vue'
import { hasPerm, isAdmin } from '../../store'
import { fmtMoney } from '../../utils'
import LedgerCode from './LedgerCode.vue'

const props = defineProps({
  rows: { type: Array, required: true },
  grouped: Boolean,
  trackingSignatures: Boolean
})
const emit = defineEmits(['open'])
const selectedIds = defineModel('selectedIds', { type: Set, required: true })
const selectable = computed(() => props.rows.filter(row => row.actions?.delete))
const selectedCount = computed(() => selectable.value.filter(row => selectedIds.value.has(row.id)).length)

function selectPage(checked) {
  selectedIds.value = new Set(checked ? selectable.value.map(row => row.id) : [])
}

function rowClassName(row) {
  if (row.locked || row.status === 'S5') return 'row-critical'
  if (row._flow.needsMyAction) return 'row-mine'
  return ''
}
</script>

<template>
  <div class="table-scroll" :class="{ grouped }">
    <table class="ledger-table" :class="{ signing: trackingSignatures, admin: isAdmin() }"
      :aria-label="grouped ? (rows[0]?.requisition_no || '未关联申请') + ' 领用明细' : '领用明细'">
      <thead>
        <tr>
          <th v-if="isAdmin()" class="selection">
            <input v-if="!grouped" type="checkbox" aria-label="全选本页可删除领用行"
              :checked="!!selectable.length && selectedCount === selectable.length"
              :indeterminate="selectedCount > 0 && selectedCount < selectable.length"
              :disabled="!selectable.length" @change="selectPage($event.target.checked)">
          </th>
          <th class="material-code">物料编码</th>
          <th>物料名称 / 规格</th>
          <th class="tracking">{{ trackingSignatures ? '申请号 / 行码' : grouped ? '行码' : '项目 / 行码' }}</th>
          <th class="holder">持有人</th>
          <th class="quantity">{{ trackingSignatures ? '领用数量' : '结存 / 初始' }}</th>
          <th class="due">{{ trackingSignatures ? '出库单 / 行号' : '到期' }}</th>
          <th class="status">状态</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="row.id" :class="rowClassName(row)" @click="emit('open', row)">
          <td v-if="isAdmin()" class="selection" @click.stop>
            <input v-model="selectedIds" type="checkbox" :value="row.id" :disabled="!row.actions?.delete"
              :aria-label="'选择领用行 ' + row.code">
          </td>
          <td><LedgerCode :row="row" material open-in-drawer /></td>
          <td :title="[row.material, row.spec].filter(Boolean).join(' · ')">
            <div class="mat-line">
              <span class="mat-name">{{ row.material }}</span>
              <span v-if="row.locked" class="micro-tag danger">锁定</span>
              <span v-if="row.long_cycle" class="micro-tag">长周期</span>
              <span v-if="row.level === 2" class="micro-tag">子行</span>
            </div>
            <div v-if="row.spec" class="mat-spec">{{ row.spec }}</div>
          </td>
          <td>
            <template v-if="trackingSignatures">
              <router-link v-if="row.requisition_id" :to="`/req/${row.requisition_id}`" class="mono req-link" :title="row.requisition_no" @click.stop>
                {{ row.requisition_no }}
                <span v-if="!row._flow.primaryAction || row._flow.primaryAction.key === 'unbind'" class="binding-link">绑定明细</span>
              </router-link>
              <span v-else class="muted">—</span>
            </template>
            <span
              v-else-if="!grouped"
              class="mono proj-txt"
              :title="[row.project, row.project_name, row.customer_code ? `客户 ${row.customer_code}` : '', row.erp_doc_no].filter(Boolean).join(' · ')"
            >{{ row.project || '—' }}</span>
            <LedgerCode :row="row" open-in-drawer />
          </td>
          <td>
            <span class="holder-txt" :title="[row.holder, row.location].filter(Boolean).join(' · ')">
              {{ row.holder || '—' }}
            </span>
          </td>
          <td class="quantity">
            <span v-if="trackingSignatures" class="num" :title="`${row.qty} ${row.unit}`">{{ row.qty }} {{ row.unit }}</span>
            <el-tooltip v-else placement="top" :show-after="160">
              <template #content>
                <div class="bal-tip-content">
                  <div>初始领用：{{ row.qty }} {{ row.unit }}</div>
                  <div>正常耗用：{{ row.consumed }} {{ row.unit }}</div>
                  <div>损耗：{{ row.loss }} {{ row.unit }}</div>
                  <div v-if="+(row.split_out || 0)">拆出：{{ row.split_out }} {{ row.unit }}</div>
                  <div>退库：{{ row.returned }} {{ row.unit }}<template v-if="+(row.return_pending || 0)">（待挂单 {{ row.return_pending }}）</template></div>
                  <div>报废：{{ row.scrapped }} {{ row.unit }}<template v-if="+(row.scrap_pending || 0)">（待挂单 {{ row.scrap_pending }}）</template></div>
                  <div class="bal-tip-foot">当前结存：{{ row.balance }} {{ row.unit }}（¥{{ fmtMoney(row.balance_amount) }}）</div>
                </div>
              </template>
              <span class="qty-inline num">
                <b :class="{ zero: +row.balance <= 0 }">{{ row.balance }}</b>
                <span class="qty-dim"> / {{ row.qty }} {{ row.unit }}</span>
              </span>
            </el-tooltip>
          </td>
          <td :title="trackingSignatures ? [row.erp_doc_no, row.erp_line_no].filter(Boolean).join(' #') : undefined">
            <template v-if="trackingSignatures">
              <router-link v-if="row.erp_doc_no && hasPerm('erp:view')" class="mono" :to="{ path: '/erp', query: { q: row.erp_doc_no, exact: '1' } }" @click.stop>{{ row.erp_doc_no }}</router-link>
              <span v-else class="mono">{{ row.erp_doc_no || '—' }}</span>
              <span v-if="row.erp_line_no" class="muted"> #{{ row.erp_line_no }}</span>
            </template>
            <span
              v-else
              class="due-inline num"
              :class="`due-${row._dueBrief.tone}`"
              :title="row.due_date ? `预计归还日：${row.due_date}` : '未设置预计归还日'"
            >{{ row._dueBrief.text }}</span>
          </td>
          <td>
            <div class="status-cell">
              <el-tooltip placement="top" :show-after="160">
                <template #content>
                  <div class="st-tip">
                    <div class="st-tip-owner">{{ row._flow.ownerLabel }}</div>
                    <div>{{ row._flow.shortNext }}</div>
                  </div>
                </template>
                <span class="status-dot-cell" :class="`st-${row._dotStatus.tone}`">
                  <i class="st-dot" />
                  <span class="st-lbl">{{ row._dotStatus.label }}</span>
                </span>
              </el-tooltip>
              <button type="button" class="open-row" title="查看并办理" aria-haspopup="dialog"
                :aria-label="`查看并办理 ${row.material} ${row.code}`" @click.stop="emit('open', row)">
                <el-icon :size="14"><ArrowRight /></el-icon>
              </button>
            </div>
          </td>
        </tr>
      </tbody>
    </table>
  </div>
</template>

<style scoped>
.table-scroll { container-type: inline-size; }
.table-scroll.grouped { overflow-x: auto; }
.ledger-table {
  width: 100%; min-width: 775px; table-layout: fixed; border-spacing: 0;
  text-align: left; font-size: 12.5px; color: var(--ink); line-height: 1.45;
}
th, td {
  padding: 7px 10px; border-bottom: 1px solid var(--line-soft);
  overflow: hidden; white-space: nowrap; text-overflow: ellipsis;
}
th {
  position: sticky; top: 0; z-index: 2; color: #53667f; font-size: 12px; font-weight: 600;
  background: var(--surface-sub); border-color: var(--line);
}
.grouped th { background: var(--surface); }
.grouped .ledger-table:not(.admin) :is(th, td):first-child { padding-left: 35px; }
tbody tr { cursor: pointer; --row-bg: var(--surface); }
tbody tr.row-critical { --row-bg: #fffbfb; }
tbody tr:hover { --row-bg: var(--brand-soft); }
td { background: var(--row-bg); height: 44px; }
.grouped tbody tr:last-child td { border-bottom: none; }
.row-mine td:first-child { box-shadow: inset 2px 0 var(--brand); }
.row-critical td:first-child { box-shadow: inset 2px 0 #dc2626; }
.selection { width: 36px; padding: 0; text-align: center; }
.selection input { margin: 0; width: 14px; height: 14px; vertical-align: middle; accent-color: var(--brand); cursor: pointer; }
.selection input:disabled { cursor: default; }
.material-code { width: 14%; }
.tracking { width: 16%; }
.signing .tracking { width: 168px; }
.holder { width: 88px; }
.quantity { width: 126px; text-align: right; font-variant-numeric: tabular-nums; }
.signing .quantity { width: 98px; }
.due { width: 112px; }
.signing .due { width: 166px; }
.status { width: 146px; }
.binding-link { display: block; font-size: 11px; }
.req-link, .proj-txt { display: block; text-overflow: ellipsis; overflow: hidden; }
.mat-line { display: flex; align-items: center; gap: 5px; }
.mat-name, .mat-spec { overflow: hidden; text-overflow: ellipsis; }
.mat-name { font-size: 13px; font-weight: 500; }
.mat-spec { font-size: 12px; color: var(--ink2); }
@container (max-width: 1080px) {
  th, td { padding-inline: 6px; }
  .holder { width: 72px; }
  .signing .tracking { width: 145px; }
  .signing .due { width: 140px; }
  .due { width: 105px; }
  .status { width: 134px; }
}
@container (max-width: 965px) {
  .grouped .ledger-table:not(.admin) :is(th, td):first-child { padding-left: 12px; }
  .selection { width: 31px; }
  .material-code { width: 108px; }
  .tracking { width: 114px; }
  .signing .tracking { width: 134px; }
  .holder { width: 61px; }
  .quantity { width: 100px; }
  .signing .quantity { width: 77px; }
  .due { width: 99px; }
  .signing .due { width: 122px; }
  .status { width: 124px; }
}
.micro-tag {
  flex: none;
  font-size: 11px;
  line-height: 18px;
  padding: 0 5px;
  border-radius: 4px;
  background: #f3f4f6;
  color: #4b5563;
}
.micro-tag.danger {
  background: #fee2e2;
  color: #b91c1c;
  font-weight: 600;
}

.proj-txt {
  font-size: 12.5px;
  color: #4b5563;
}
.holder-txt {
  font-size: 12.5px;
  color: #374151;
}

.qty-inline {
  font-size: 12.5px;
  white-space: nowrap;
}
.qty-inline b {
  font-weight: 600;
  color: #111827;
}
.qty-inline b.zero {
  color: #9ca3af;
  font-weight: 500;
}
.qty-dim {
  color: var(--ink2);
  font-size: 12px;
}

.bal-tip-content {
  line-height: 1.65;
  font-size: 12px;
}
.bal-tip-foot {
  margin-top: 4px;
  padding-top: 4px;
  border-top: 1px solid rgba(255, 255, 255, .15);
  font-weight: 600;
}

.due-inline {
  font-size: 12.5px;
  white-space: nowrap;
}
.due-danger { color: #dc2626; font-weight: 600; }
.due-warning { color: #b45309; font-weight: 500; }
.due-normal { color: #6b7280; }
.due-muted { color: #9ca3af; }

/* 业界标准圆点状态 */
.status-dot-cell {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12.5px;
  font-weight: 500;
  white-space: nowrap;
}
.st-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  flex: none;
}
.st-primary { color: #1e40af; }
.st-primary .st-dot { background: #1b65d4; }
.st-warning { color: #92400e; }
.st-warning .st-dot { background: #d97706; }
.st-orange { color: #9a3412; }
.st-orange .st-dot { background: #ea580c; }
.st-danger { color: #b91c1c; }
.st-danger .st-dot { background: #dc2626; }
.st-indigo { color: #4338ca; }
.st-indigo .st-dot { background: #6366f1; }
.st-success { color: #166534; }
.st-success .st-dot { background: #16a34a; }
.st-muted { color: #6b7280; }
.st-muted .st-dot { background: #9ca3af; }

.st-tip {
  max-width: 260px;
  font-size: 12px;
  line-height: 1.5;
}
.st-tip-owner {
  font-weight: 600;
  margin-bottom: 2px;
}

.status-cell { display: flex; align-items: center; justify-content: space-between; gap: 4px; }
.open-row {
  display: inline-grid; place-items: center; flex: none;
  width: 24px; height: 24px; padding: 0; border: none; border-radius: 4px;
  background: transparent; color: #7087a3; cursor: pointer;
}
tr:hover .open-row, .open-row:focus-visible { color: var(--brand); background: #dfeeff; }
</style>
