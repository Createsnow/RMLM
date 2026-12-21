<template>
  <div class="recon-expand" :class="{ orphan }" @click.stop>
    <template v-for="doc in groups" :key="doc.doc_id">
      <button v-if="!orphan" type="button" class="child-row return-row"
        :disabled="!doc.lines.length" :aria-expanded="doc.lines.length ? expanded.has(doc.doc_id) : undefined"
        @click="toggle(doc)">
        <span class="doc-identity">
          <el-icon v-if="doc.lines.length" class="row-caret" :size="14"><ArrowRight /></el-icon>
          <span>退库单</span><code>{{ doc.doc_no }}</code>
        </span>
        <span class="measure returned">退库 <b>{{ doc.qty }}</b></span>
        <span class="measure">已核销 <b>{{ doc.allocated_qty }}</b></span>
        <span class="measure pending" :class="{ warn: +doc.unallocated_qty > 0 }">待核销 <b>{{ doc.unallocated_qty }}</b></span>
      </button>
      <template v-if="orphan || expanded.has(doc.doc_id)">
        <button v-for="line in doc.lines" :key="line.ref.line_no" type="button" class="child-row material-row"
          aria-haspopup="dialog" :title="'查看物料详情 · ' + line.material.material_code"
          @click="emit('open-material', { row, doc, line, trigger: $event.currentTarget })">
          <span class="material-identity">
            <code>{{ line.material.material_code }}</code>
            <span>{{ line.material.material_name }}</span>
          </span>
          <span class="measure returned">退库 <b>{{ line.ref.qty }} {{ line.material.unit }}</b></span>
          <span class="measure">已核销 <b>{{ line.ref.allocated_qty ?? '—' }} {{ line.material.unit }}</b></span>
        </button>
      </template>
    </template>
  </div>
</template>

<script setup>
import { computed, reactive } from 'vue'
import { buildReturnGroups } from '../../utils/reconMaterials'

const props = defineProps({ row: { type: Object, required: true } })
const emit = defineEmits(['open-material'])
const orphan = computed(() => props.row.doc_type === 'TL')
const groups = computed(() => buildReturnGroups(props.row))
const expanded = reactive(new Set())

function toggle(doc) {
  if (expanded.has(doc.doc_id)) expanded.delete(doc.doc_id)
  else expanded.add(doc.doc_id)
}
</script>

<style scoped>
.recon-expand {
  position: sticky;
  left: 0;
  width: min(100%, 100cqi);
  color: #243955;
  font-size: 13px;
  font-variant-numeric: tabular-nums;
  line-height: 1.45;
  overflow-wrap: anywhere;
}

/* 两层行使用相同的数量列，物料行只缩进编码和名称。 */
.child-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) repeat(3, minmax(120px, 19%));
  align-items: center;
  width: 100%;
  min-height: 42px;
  padding: 8px max(24px, 4cqi) 8px 46px;
  font: inherit;
  text-align: left;
  color: inherit;
  background: #f4f8fe;
  border: 0;
  cursor: pointer;
}
.child-row + .child-row { border-top: 1px solid #e3ebf6; }
.child-row:focus-visible { outline: 2px solid var(--brand); outline-offset: -2px; }
.return-row:disabled { cursor: default; }
.return-row:enabled:hover, .return-row[aria-expanded="true"] { background: #ebf4ff; }
.doc-identity { display: flex; align-items: center; gap: 11px; min-width: 0; }
.doc-identity > span { color: #4b6180; white-space: nowrap; }
code { font-family: Consolas, Menlo, monospace; }
.doc-identity code { color: #1d4c85; font-size: 14px; font-weight: 600; }
.row-caret { flex: none; color: var(--brand); transition: transform .15s; }
.return-row[aria-expanded="true"] .row-caret { transform: rotate(90deg); }
.return-row[aria-expanded="true"] code { color: var(--brand); }
.measure {
  display: grid;
  grid-template-columns: auto minmax(44px, 36%);
  justify-content: end;
  align-items: baseline;
  gap: 10px;
  color: var(--ink2);
  font-size: 12px;
}
.returned { grid-template-columns: auto minmax(44px, 50%); }
.pending { grid-template-columns: auto minmax(32px, 12%); }
.measure b { color: #1b324e; font-size: 13.5px; font-weight: 500; }
.return-row .measure b { font-weight: 600; }
.measure.warn b { color: var(--warn); }
.material-row { min-height: 37px; color: #233b55; background: var(--surface); }
.material-row:hover { background: var(--surface-sub); text-decoration: none; }
.material-row:hover code { text-decoration: underline; }
.material-identity {
  position: relative;
  display: grid;
  grid-template-columns: minmax(102px, 35%) minmax(0, 1fr);
  align-items: center;
  gap: 12px;
  padding-left: 96px;
}
.material-identity code { color: var(--brand); }
.material-identity::before {
  content: '';
  position: absolute;
  left: 79px;
  top: -9px;
  bottom: -9px;
  width: 1px;
  background: #d7e5f7;
}
.orphan .material-identity { padding-left: 25px; }
.orphan .material-identity::before { display: none; }

@container (max-width: 960px) {
  .child-row { padding-inline: 26px; grid-template-columns: minmax(0, 1fr) repeat(3, minmax(96px, 16%)); }
  .material-identity { padding-left: 78px; grid-template-columns: minmax(72px, 37%) minmax(0, 1fr); }
  .material-identity::before { left: 64px; }
}
@container (max-width: 675px) {
  .child-row { padding: 8px 16px; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 5px; }
  .doc-identity, .material-identity { grid-column: 1 / -1; }
  .material-identity { padding-left: 25px; grid-template-columns: minmax(80px, 36%) minmax(0, 1fr); }
  .material-identity::before { display: none; }
  .measure { display: flex; flex-wrap: wrap; justify-content: flex-start; padding-left: 25px; gap: 6px; }
}
@container (max-width: 435px) {
  .child-row { padding: 9px 10px 9px 8px; gap: 4px; }
  .measure { padding-left: 10px; font-size: 11.5px; gap: 4px; }
  .measure b { font-size: 12px; }
  .doc-identity { gap: 6px; }
  .material-identity, .orphan .material-identity { padding-left: 15px; }
}
</style>
