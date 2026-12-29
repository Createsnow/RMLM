<script setup>
import { computed, useId } from 'vue'
import { ElMessage } from 'element-plus'
import { t } from '../../i18n'
import {
  DOC_DIR_SHORT,
  DOC_TYPE_FALLBACK,
  SOURCE_BADGES,
  SOURCE_NAMES,
  canEditErpStatus,
  describeKingdeeStatus,
  describePlatformStatus,
  splitRemarkParts
} from '../../erpDocs'
import { copyText } from '../../utils'
import ErpDocLineTable from './ErpDocLineTable.vue'

const props = defineProps({
  rows: { type: Array, required: true },
  expandedIds: { type: Set, required: true },
  allExpanded: Boolean,
  canManage: Boolean
})

const emit = defineEmits(['toggle', 'toggle-all', 'locate-doc', 'change-status'])
const panelId = useId()

const items = computed(() => {
  const outsideReconLabel = t('erp.outsideRecon')
  return props.rows.map(row => ({
    row,
    k3: describeKingdeeStatus(row),
    platform: describePlatformStatus(row, { outsideReconLabel }),
    remarkParts: splitRemarkParts(row.remark),
    editable: canEditErpStatus(row, props.canManage)
  }))
})

function onRowClick(id, event) {
  if (event.target.closest('button, a, input, label') || window.getSelection()?.toString()) return
  emit('toggle', id)
}

function dirClass(docType) {
  if (docType === 'LL') return 'dir-out'
  if (docType === 'TL') return 'dir-in'
  return 'dir-ab'
}

async function copyDocNo(no) {
  const ok = await copyText(no)
  ElMessage[ok ? 'success' : 'warning'](ok ? `已复制单据号：${no}` : '复制失败')
}
</script>

<template>
  <div class="erp-table-scroll">
    <table class="erp-table" aria-label="金蝶单据列表">
      <thead>
        <tr>
          <th scope="col" class="col-exp">
            <button
              type="button"
              class="toggle"
              :disabled="!items.length"
              :aria-expanded="allExpanded"
              :aria-label="allExpanded ? '全部收起' : '全部展开'"
              :title="allExpanded ? '全部收起' : '全部展开'"
              @click="emit('toggle-all')"
            >
              <el-icon :size="14"><ArrowDown v-if="allExpanded" /><ArrowRight v-else /></el-icon>
            </button>
          </th>
          <th scope="col" class="col-date">单据日期</th>
          <th scope="col" class="col-no">单据号</th>
          <th scope="col" class="col-type">单据类型</th>
          <th scope="col" class="col-k3">金蝶状态</th>
          <th scope="col" class="col-biz">中台状态</th>
          <th scope="col" class="col-remark">备注</th>
        </tr>
      </thead>
      <tbody>
        <template v-for="(item, index) in items" :key="item.row.id">
          <tr
            class="doc-row"
            :class="{ open: expandedIds.has(item.row.id) }"
            @click="onRowClick(item.row.id, $event)"
          >
            <td class="col-exp">
              <button
                type="button"
                class="toggle"
                :aria-expanded="expandedIds.has(item.row.id)"
                :aria-controls="panelId + '-' + index"
                :aria-label="(expandedIds.has(item.row.id) ? '收起' : '展开') + ' ' + item.row.no"
                :title="expandedIds.has(item.row.id) ? '收起物料明细' : '展开物料明细'"
                @click.stop="emit('toggle', item.row.id)"
              >
                <el-icon :size="14">
                  <ArrowDown v-if="expandedIds.has(item.row.id)" />
                  <ArrowRight v-else />
                </el-icon>
              </button>
            </td>

            <td class="col-date">
              <span
                class="num date-txt"
                :title="item.row.erp_modified_at ? `金蝶修改时间：${item.row.erp_modified_at}` : undefined"
              >{{ item.row.doc_date || '—' }}</span>
            </td>

            <td class="col-no">
              <div class="no-cell">
                <span class="mono doc-no" :title="item.row.no">{{ item.row.no }}</span>
                <span
                  v-if="item.row.source && item.row.source !== 'API'"
                  class="src-tag"
                  :title="`来源：${SOURCE_NAMES[item.row.source] || item.row.source}`"
                >{{ SOURCE_BADGES[item.row.source] || SOURCE_NAMES[item.row.source] || item.row.source }}</span>
                <button
                  type="button"
                  class="copy-ic"
                  title="复制单据号"
                  :aria-label="`复制单据号 ${item.row.no}`"
                  @click.stop="copyDocNo(item.row.no)"
                >
                  <el-icon :size="12"><CopyDocument /></el-icon>
                </button>
              </div>
            </td>

            <td class="col-type">
              <div
                class="type-cell"
                :title="item.row.erp_bill_type || DOC_TYPE_FALLBACK[item.row.doc_type] || item.row.doc_type"
              >
                <span class="dir-tag" :class="dirClass(item.row.doc_type)">
                  {{ DOC_DIR_SHORT[item.row.doc_type] || item.row.doc_type }}
                </span>
                <span class="type-name">
                  {{ item.row.erp_bill_type || DOC_TYPE_FALLBACK[item.row.doc_type] || item.row.doc_type }}
                </span>
              </div>
            </td>

            <td class="col-k3">
              <span v-if="item.k3.tone !== 'none'" class="status-pill" :class="`st-${item.k3.tone}`">
                <i class="st-dot" />
                <span>{{ item.k3.label }}</span>
              </span>
              <span v-else class="muted">—</span>
            </td>

            <td class="col-biz">
              <el-tooltip placement="top" :show-after="160">
                <template #content>
                  <div class="grp-tip">
                    <div
                      v-for="(line, idx) in item.platform.detailLines"
                      :key="line"
                      :class="{ 'grp-tip-head': idx === 0 }"
                    >{{ line }}</div>
                  </div>
                </template>
                <span
                  v-if="item.platform.tone !== 'none'"
                  class="status-pill num"
                  :class="`st-${item.platform.tone}`"
                >
                  <i class="st-dot" />
                  <span>{{ item.platform.label }}</span>
                </span>
                <span v-else class="muted">—</span>
              </el-tooltip>
            </td>

            <td class="col-remark">
              <span v-if="item.remarkParts.length" class="remark-txt ellipsis" :title="item.row.remark">
                <template v-for="(part, idx) in item.remarkParts" :key="idx">
                  <span v-if="part.isReq" class="mono req-hl">{{ part.text }}</span>
                  <template v-else>{{ part.text }}</template>
                </template>
              </span>
              <span v-else class="muted">—</span>
            </td>
          </tr>

          <tr v-if="expandedIds.has(item.row.id)" :id="panelId + '-' + index" class="expand-row">
            <td colspan="7">
              <div class="expand-box">
                <ErpDocLineTable
                  :doc="item.row"
                  :can-edit-status="item.editable"
                  @locate-doc="emit('locate-doc', $event)"
                  @change-status="cmd => emit('change-status', item.row, cmd)"
                />
              </div>
            </td>
          </tr>
        </template>
      </tbody>
    </table>
  </div>
</template>

<style scoped>
.erp-table-scroll {
  width: 100%;
}
.erp-table {
  width: 100%;
  min-width: 900px;
  border-collapse: collapse;
  text-align: left;
  font-size: 13px;
  line-height: 1.45;
  color: var(--ink);
}
.erp-table > thead th {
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
.doc-row {
  --row-bg: var(--surface);
  cursor: pointer;
  transition: background-color 0.12s;
}
.doc-row.open {
  --row-bg: #f4f7fb;
}
.doc-row:hover {
  --row-bg: #f5f9ff;
}
.doc-row td {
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
.col-date {
  width: 108px;
}
.col-no {
  width: 214px;
}
.col-type {
  width: 196px;
}
.col-k3 {
  width: 106px;
}
.col-biz {
  width: 136px;
}
.col-remark {
  min-width: 180px;
  max-width: 340px;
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

.date-txt {
  color: var(--ink);
}
.no-cell {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  max-width: 100%;
}
.doc-no {
  font-weight: 600;
  color: var(--ink);
  overflow: hidden;
  text-overflow: ellipsis;
}
.src-tag {
  flex: none;
  display: inline-flex;
  align-items: center;
  height: 18px;
  padding: 0 5px;
  border-radius: 4px;
  font-size: 11px;
  font-weight: 500;
  background: #f3f4f6;
  color: #4b5563;
}
.copy-ic {
  flex: none;
  display: inline-grid;
  place-items: center;
  width: 20px;
  height: 20px;
  padding: 0;
  border: none;
  border-radius: 4px;
  background: transparent;
  color: var(--ink3);
  cursor: pointer;
  opacity: 0;
  transition: opacity 0.12s, color 0.12s, background-color 0.12s;
}
.doc-row:hover .copy-ic,
.copy-ic:focus-visible {
  opacity: 0.85;
}
.copy-ic:hover {
  opacity: 1;
  color: var(--brand);
  background: var(--brand-soft);
}

.type-cell {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  max-width: 100%;
}
.dir-tag {
  flex: none;
  display: inline-flex;
  align-items: center;
  height: 18px;
  padding: 0 5px;
  border-radius: 4px;
  font-size: 11px;
  font-weight: 500;
}
.dir-out {
  background: #edf4ff;
  color: #1d4ed8;
}
.dir-in {
  background: #ecfdf5;
  color: #047857;
}
.dir-ab {
  background: #f3f4f6;
  color: #4b5563;
}
.type-name {
  overflow: hidden;
  text-overflow: ellipsis;
  color: var(--ink);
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
.st-danger { background: #fdf0ef; color: #b91c1c; }
.st-danger .st-dot { background: #dc2626; }
.st-success { background: #edf8f2; color: #166534; }
.st-success .st-dot { background: #16a34a; }
.st-muted { background: #f3f4f6; color: #6b7280; }
.st-muted .st-dot { background: #9ca3af; }

.ellipsis {
  display: inline-block;
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  vertical-align: bottom;
}
.remark-txt {
  color: var(--ink2);
}
.req-hl {
  color: var(--brand);
  font-weight: 500;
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
@media (max-width: 960px) {
  .expand-box {
    padding: 8px 10px 10px 24px;
  }
}
</style>
