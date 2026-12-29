<script setup>
import { computed } from 'vue'
import { ElMessage } from 'element-plus'
import { ERP_STATUS_NAMES, SOURCE_NAMES } from '../../erpDocs'
import { copyText } from '../../utils'

const props = defineProps({
  doc: { type: Object, required: true },
  canEditStatus: Boolean
})

const emit = defineEmits(['locate-doc', 'change-status'])

const isOut = computed(() => props.doc.doc_type === 'LL' || props.doc.doc_type === 'AB')
const isIn = computed(() => props.doc.doc_type === 'TL')
const lines = computed(() => props.doc.lines || [])

async function copyCode(code) {
  const ok = await copyText(code)
  ElMessage[ok ? 'success' : 'warning'](ok ? `已复制物料编码 ${code}` : '复制失败，请手动复制')
}
</script>

<template>
  <div class="sub-table-wrap">
    <div class="sub-table-scroll">
      <table class="erp-line-table" :aria-label="`${doc.no} 物料明细`">
        <thead>
          <tr>
            <th scope="col" class="col-lno">行号</th>
            <th scope="col" class="col-code">物料编码</th>
            <th scope="col">物料名称 / 规格</th>
            <th scope="col" class="col-qty">数量</th>
            <th scope="col" class="col-rel">{{ isIn ? '源出库单 / 核销' : '已绑领用行' }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="l in lines" :key="l.id || l.line_no">
            <td class="col-lno num">{{ l.line_no }}</td>
            <td class="col-code">
              <div class="code-wrap">
                <span class="mono code-text" :title="l.material_code">{{ l.material_code }}</span>
                <button
                  type="button"
                  class="copy-btn"
                  title="复制物料编码"
                  :aria-label="`复制物料编码 ${l.material_code}`"
                  @click.stop="copyCode(l.material_code)"
                >
                  <el-icon :size="12"><CopyDocument /></el-icon>
                </button>
              </div>
            </td>
            <td :title="[l.material, l.spec].filter(Boolean).join(' · ')">
              <div class="mat-name">{{ l.material }}</div>
              <div v-if="l.spec" class="mat-spec">{{ l.spec }}</div>
            </td>
            <td class="col-qty num">
              <b>{{ l.qty }}</b>
              <span v-if="l.unit" class="unit-txt"> {{ l.unit }}</span>
            </td>
            <td class="col-rel">
              <template v-if="isOut">
                <div class="rel-cell">
                  <template v-if="l.bound_lines?.length">
                    <span v-for="line in l.bound_lines" :key="line.id" class="bound-pair">
                      <router-link :to="`/line/${line.id}`" class="mono rel-link">{{ line.code }}</router-link>
                      <router-link v-if="line.requisition_id" :to="`/req/${line.requisition_id}`" class="req-sub-link">申请</router-link>
                    </span>
                  </template>
                  <span v-else-if="l.bound_line" class="mono">{{ l.bound_line }}</span>
                  <span v-else class="muted">未绑定</span>

                  <template v-if="l.downstream_docs?.length">
                    <button
                      v-for="d in l.downstream_docs"
                      :key="`${d.doc_id}-${d.line_no}`"
                      type="button"
                      class="down-chip num"
                      :title="`点击原地定位退库单 ${d.doc_no}（退库 ${d.qty}）`"
                      @click.stop="emit('locate-doc', d.doc_no)"
                    >退 {{ d.qty }} ↗</button>
                  </template>
                </div>
              </template>

              <template v-else-if="isIn">
                <div class="rel-cell">
                  <template v-if="l.src_bill_no">
                    <button
                      v-if="l.src_doc_synced || l.src_scope === 'MANAGED'"
                      type="button"
                      class="mono src-btn"
                      :title="`点击原地定位源出库单 ${l.src_bill_no}`"
                      @click.stop="emit('locate-doc', l.src_bill_no)"
                    >{{ l.src_bill_no }}</button>
                    <span v-else class="mono">{{ l.src_bill_no }}</span>
                    <span v-if="l.src_line_no" class="muted num">#{{ l.src_line_no }}</span>
                    <span v-if="l.src_scope === 'HISTORY'" class="micro-tag">
                      {{ l.in_history_baseline ? '历史基线' : '历史' }}
                    </span>
                  </template>
                  <span v-else class="muted">无源单</span>

                  <span v-if="l.src_scope !== 'HISTORY'" class="alloc-txt num">
                    核销 {{ l.allocated_qty ?? 0 }}/{{ l.qty }}
                  </span>
                </div>
              </template>

              <span v-else class="muted">—</span>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <div v-if="canEditStatus" class="sub-foot-bar">
      <span class="muted">
        应急补录单据（来源：{{ SOURCE_NAMES[doc.source] || doc.source }}）
      </span>
      <el-dropdown trigger="click" @command="cmd => emit('change-status', cmd)">
        <el-button size="small" link type="primary">
          修改金蝶状态<el-icon class="el-icon--right"><ArrowDown /></el-icon>
        </el-button>
        <template #dropdown>
          <el-dropdown-menu>
            <el-dropdown-item
              v-for="(n, k) in ERP_STATUS_NAMES"
              :key="k"
              :command="{ s: k, c: 'A' }"
            >{{ k }} {{ n }}（未作废）</el-dropdown-item>
            <el-dropdown-item divided :command="{ s: doc.erp_doc_status || 'C', c: 'B' }">
              标记已作废
            </el-dropdown-item>
          </el-dropdown-menu>
        </template>
      </el-dropdown>
    </div>
  </div>
</template>

<style scoped>
.sub-table-wrap {
  border: 1px solid var(--line);
  border-radius: 7px;
  overflow: hidden;
  background: var(--surface);
}
.sub-table-scroll {
  overflow-x: auto;
}
.erp-line-table {
  width: 100%;
  min-width: 640px;
  table-layout: fixed;
  border-collapse: collapse;
  text-align: left;
  font-size: 12.5px;
  color: var(--ink);
  line-height: 1.45;
}
.erp-line-table th,
.erp-line-table td {
  padding: 7px 10px;
  border-bottom: 1px solid var(--line-soft);
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
  vertical-align: middle;
}
.erp-line-table th {
  color: #53667f;
  font-size: 12px;
  font-weight: 600;
  background: var(--surface-sub);
  border-color: var(--line);
}
.erp-line-table td {
  height: 44px;
  background: var(--surface);
}
.erp-line-table tbody tr:hover td {
  background: var(--brand-soft);
}
.erp-line-table tbody tr:last-child td {
  border-bottom: none;
}

.col-lno {
  width: 54px;
  text-align: center;
  color: var(--ink2);
}
.col-code {
  width: 162px;
}
.col-qty {
  width: 112px;
  text-align: right;
  font-variant-numeric: tabular-nums;
}
.col-rel {
  width: 248px;
}

.code-wrap {
  display: flex;
  align-items: center;
  gap: 3px;
  min-width: 0;
}
.code-text {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  color: var(--brand);
  font-size: 13px;
  font-weight: 600;
}
.copy-btn {
  flex: none;
  display: inline-grid;
  place-items: center;
  padding: 3px;
  border: none;
  border-radius: 4px;
  background: transparent;
  color: var(--ink2);
  cursor: pointer;
  opacity: 0.65;
}
.copy-btn:hover,
.copy-btn:focus-visible {
  background: var(--brand-soft);
  color: var(--brand);
  opacity: 1;
}

.mat-name,
.mat-spec {
  overflow: hidden;
  text-overflow: ellipsis;
}
.mat-name {
  font-size: 13px;
  font-weight: 500;
  color: var(--ink);
}
.mat-spec {
  font-size: 12px;
  color: var(--ink2);
}
.unit-txt {
  color: var(--ink2);
  font-size: 12px;
}

.rel-cell {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px 7px;
  white-space: normal;
  line-height: 1.4;
}
.bound-pair {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}
.rel-link {
  color: var(--brand);
  font-size: 12.5px;
}
.req-sub-link {
  font-size: 11.5px;
  color: var(--ink2);
}
.req-sub-link:hover {
  color: var(--brand);
}
.src-btn {
  border: 0;
  background: none;
  padding: 0;
  color: var(--brand);
  font-size: 12.5px;
  cursor: pointer;
}
.src-btn:hover {
  text-decoration: underline;
}
.down-chip {
  border: 0;
  padding: 0 6px;
  height: 19px;
  border-radius: 4px;
  background: #ecfdf5;
  color: #047857;
  font: inherit;
  font-size: 11.5px;
  font-weight: 500;
  cursor: pointer;
}
.down-chip:hover {
  background: #d1fae5;
}
.micro-tag {
  display: inline-flex;
  align-items: center;
  height: 18px;
  padding: 0 5px;
  border-radius: 4px;
  font-size: 11px;
  background: #f3f4f6;
  color: #4b5563;
}
.alloc-txt {
  font-size: 12px;
  color: var(--ink2);
}

.sub-foot-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 6px 12px;
  border-top: 1px solid var(--line-soft);
  background: #fbfcfe;
  font-size: 12px;
}
</style>
