<script setup>
import { computed, useId } from 'vue'
import { isLedgerDueSoon } from '../../ledgerGroups'

const props = defineProps({
  groups: { type: Array, required: true },
  expandedKeys: { type: Set, required: true }
})
const emit = defineEmits(['toggle'])
const panelId = useId()

// 只汇总当前可见且命中筛选的领用行。拆分行单独计行，同一物料只计一次。
function summarize(group) {
  const first = group.rows[0]
  let reqNo
  const materials = new Map()
  const holders = new Map()
  const docs = new Set()
  const counts = { S5: 0, S0: 0, S6: 0, soon: 0 }
  for (const row of group.rows) {
    reqNo ||= row.requisition_no?.trim()
    materials.set(row.material_id ?? row.material_code ?? row.material, row.material || row.material_code)
    if (row.holder) holders.set(row.holder_id ?? row.holder, row.holder)
    if (row.erp_doc_no) docs.add(row.erp_doc_no)
    if (['S5', 'S0', 'S6'].includes(row.status)) counts[row.status]++
    if (isLedgerDueSoon(row)) counts.soon++
  }
  return {
    group,
    first,
    title: reqNo || (first.requisition_id ? `申请 #${first.requisition_id}` : `未关联申请 · ${first.code || first.id}`),
    materials: [...materials.values()],
    holders: [...holders.values()],
    docs: [...docs],
    counts
  }
}

const summaries = computed(() => props.groups.map(summarize))
</script>

<template>
  <div class="req-groups">
    <section
      v-for="({ group, first, title, materials, holders, docs, counts }, index) in summaries"
      :key="group.key" class="req-group" :class="{ open: expandedKeys.has(group.key) }"
      :aria-label="title"
    >
      <button
        type="button" class="req-head" :aria-expanded="expandedKeys.has(group.key)"
        :aria-controls="panelId + '-' + index" @click="emit('toggle', group.key)"
      >
        <el-icon class="chevron" :size="14" aria-hidden="true"><ArrowRight /></el-icon>
        <span class="head-line">
          <span class="mono req-no">{{ title }}</span>
          <span class="project" :title="[first.project, first.project_name].filter(Boolean).join(' · ')">
            <span class="mono">{{ first.project }}</span>{{ first.project_name }}
          </span>
          <span class="progress num">
            <span v-if="counts.S5" class="risk overdue">超期 {{ counts.S5 }}</span>
            <span v-if="counts.S0" class="risk">待签收 {{ counts.S0 }}</span>
            <span v-if="counts.S6" class="risk">待核销 {{ counts.S6 }}</span>
            <span v-if="counts.soon" class="risk">临期 {{ counts.soon }}</span>
            <span class="count">{{ materials.length }} 种物料 · {{ group.rows.length }} 行</span>
          </span>
        </span>
        <span class="head-line meta">
          <span>使用人 <b>{{ first.user || '—' }}</b></span>
          <span class="docs" :title="docs.join('、')">
            出库单 <b class="mono">{{ docs[0] || '—' }}</b><template v-if="docs.length > 1"> 等 {{ docs.length }} 单</template>
          </span>
          <span v-if="expandedKeys.has(group.key)" class="summary" :title="holders.join('、')">
            持有人 <b>{{ holders.slice(0, 3).join('、') || '—' }}</b><template v-if="holders.length > 3"> 等 {{ holders.length }} 人</template>
          </span>
          <span v-else class="summary" :title="materials.join('、')">
            {{ materials.slice(0, 2).join('、') }}<template v-if="materials.length > 2"> 等</template>
          </span>
        </span>
      </button>
      <div :id="panelId + '-' + index">
        <slot v-if="expandedKeys.has(group.key)" :rows="group.rows" :group="group" />
      </div>
    </section>
  </div>
</template>

<style scoped>
.req-groups { container-type: inline-size; }
.req-group {
  overflow: clip;
  background: var(--surface);
  border: 1px solid var(--line);
  border-radius: 8px;
}
.req-group + .req-group { margin-top: 9px; }
.req-group.open { border-color: #c8d9ef; }
.req-head {
  display: grid;
  grid-template-columns: 21px minmax(0, 1fr);
  gap: 4px 7px;
  width: 100%;
  padding: 9px 13px 9px 7px;
  border: none;
  background: var(--surface);
  color: var(--ink);
  font: inherit;
  font-size: 12px;
  line-height: 1.5;
  text-align: left;
  overflow-wrap: anywhere;
  cursor: pointer;
}
.open .req-head { background: #f4f7fb; border-bottom: 1px solid var(--line); }
.req-head:hover, .req-head:focus-visible { background: var(--brand-soft); }
.req-head:focus-visible { outline: 2px solid var(--brand); outline-offset: -2px; }
.chevron { justify-self: center; margin-top: 4px; color: var(--ink2); }
.open .chevron { transform: rotate(90deg); color: var(--brand); }
.head-line, .progress { display: flex; align-items: center; flex-wrap: wrap; gap: 4px 11px; }
.head-line { grid-column: 2; }
.req-no { font-size: 15px; font-weight: 700; }
.project, .summary { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.project { flex: 1 1 12em; font-weight: 600; }
.project .mono { margin-right: 6px; color: var(--ink2); font-weight: 400; }
.progress { margin-left: auto; gap: 4px 7px; color: var(--ink2); }
.count { white-space: nowrap; }
.risk {
  padding: 1px 7px;
  border-radius: 4px;
  background: #fff3de;
  color: #945009;
  font-weight: 600;
  white-space: nowrap;
}
.overdue { background: #fce8e8; color: var(--bad); }
.meta { color: var(--ink2); }
.meta b { color: var(--ink); font-weight: 500; }
.docs { border-left: 1px solid var(--line); padding-left: 11px; }
.summary { flex: 1 1 12em; text-align: right; }
@container (max-width: 760px) {
  .req-head { padding: 8px 9px 8px 4px; column-gap: 4px; }
  .head-line { column-gap: 7px; }
  .req-no { font-size: 14px; }
  .docs { padding-left: 7px; }
}
@container (max-width: 560px) {
  .project { order: 1; flex-basis: 100%; }
  .summary { flex-basis: 100%; text-align: left; }
  .progress { margin-left: 0; }
}
</style>
