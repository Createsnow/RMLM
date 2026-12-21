<template>
  <div class="recon-expand" :class="{ orphan }" @click.stop>
    <template v-for="doc in groups" :key="doc.doc_id">
      <div v-if="!orphan" class="child-row return-row" :class="{ expandable: doc.lines.length }"
        @click="onReturnClick(doc)">
        <div class="return-identity">
          <button v-if="doc.lines.length" type="button" class="return-toggle"
            :aria-expanded="expanded.has(doc.doc_id)"
            :aria-label="(expanded.has(doc.doc_id) ? '收起' : '展开') + '退库单 ' + doc.doc_no"
            @click.stop="toggle(doc)">
            <el-icon :size="14"><ArrowDown v-if="expanded.has(doc.doc_id)" /><ArrowRight v-else /></el-icon>
          </button>
          <span>退库单</span>
          <router-link v-if="hasPerm('erp:view')" class="mono" title="查看退库原单"
            :to="erpLink(doc.doc_no)" @click.stop>{{ doc.doc_no }}</router-link>
          <span v-else class="mono">{{ doc.doc_no }}</span>
          <el-tag size="small" :type="linkTagType(doc.link_status)" effect="plain">{{ doc.link_status_name }}</el-tag>
        </div>
        <span class="measure">退库 <b>{{ doc.qty }}</b></span>
        <span class="measure">已核销 <b>{{ doc.allocated_qty }}</b></span>
        <span class="measure" :class="{ warn: +doc.unallocated_qty > 0 }">待核销 <b>{{ doc.unallocated_qty }}</b></span>
      </div>
      <template v-if="orphan || expanded.has(doc.doc_id)">
        <button v-for="line in doc.lines" :key="line.ref.line_no" type="button" class="child-row material-row"
          aria-haspopup="dialog" :title="'查看物料详情 · ' + line.material.material_code"
          @click="emit('open-material', { row, doc, line, trigger: $event.currentTarget })">
          <span class="material-identity">
            <span class="mono">{{ line.material.material_code }}</span>
            <span>{{ line.material.material_name }}</span>
          </span>
          <span class="measure">退库 <b>{{ line.ref.qty }} {{ line.material.unit }}</b></span>
          <span class="measure">已核销 <b>{{ line.ref.allocated_qty ?? '—' }} {{ line.material.unit }}</b></span>
        </button>
      </template>
    </template>
  </div>
</template>

<script setup>
import { computed, reactive } from 'vue'
import { hasPerm } from '../../store'
import { buildReturnGroups, erpLink, linkTagType } from '../../utils/reconMaterials'

const props = defineProps({ row: { type: Object, required: true } })
const emit = defineEmits(['open-material'])
const orphan = computed(() => props.row.doc_type === 'TL')
const groups = computed(() => buildReturnGroups(props.row))
const expanded = reactive(new Set())

function onReturnClick(doc) {
  if (doc.lines.length && !window.getSelection()?.toString()) toggle(doc)
}

function toggle(doc) {
  if (expanded.has(doc.doc_id)) expanded.delete(doc.doc_id)
  else expanded.add(doc.doc_id)
}
</script>

<style scoped>
.recon-expand {
  margin-left: var(--doc-indent);
  color: #53667f;
  font-size: 12.5px;
}

/* 两层行使用相同的数量列，物料行只缩进编码和名称。 */
.child-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) repeat(3, minmax(96px, 15%));
  align-items: center;
  gap: 5px 12px;
  width: 100%;
  min-height: 39px;
  padding: 7px 20px 7px 0;
  font: inherit;
  text-align: left;
  color: inherit;
  background: var(--surface);
  border: 0;
  border-top: 1px solid var(--line);
}
.return-row.expandable, .material-row { cursor: pointer; }
.return-row.expandable:hover, .material-row:hover { background: #f4f7fb; }
button:focus-visible { outline: 2px solid var(--brand); outline-offset: -2px; }
.return-identity { display: flex; align-items: center; flex-wrap: wrap; gap: 4px 8px; }
.return-identity .mono { font-size: 14px; font-weight: 600; }
.return-identity :deep(.el-tag--success) { color: var(--ok); }
.return-identity :deep(.el-tag--warning) { color: var(--warn); }
.return-identity :deep(.el-tag--danger) { color: var(--bad); }
.return-toggle {
  display: grid;
  place-items: center;
  width: 22px;
  height: 24px;
  border: 0;
  padding: 0;
  color: var(--ink2);
  background: none;
  cursor: pointer;
}
.return-toggle:hover { color: var(--brand); }
.measure {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  align-items: center;
  gap: 8px;
  text-align: right;
  font-size: 12px;
}
.measure b { min-width: 46px; color: var(--ink); font-size: 13px; font-weight: 500; }
.return-row .measure b { font-weight: 600; }
.measure.warn b { color: var(--warn); }
.material-row { position: relative; min-height: 35px; padding-block: 6px; }
.material-row:hover .mono { text-decoration: underline; }
.material-identity {
  display: grid;
  grid-template-columns: minmax(95px, 42%) minmax(0, 1fr);
  align-items: center;
  gap: 8px;
  padding-left: 34px;
  color: var(--ink);
}
.material-identity .mono { color: var(--brand); }
.recon-expand:not(.orphan) .material-row::before {
  content: '';
  position: absolute;
  left: 11px;
  top: -1px;
  bottom: 0;
  width: 1px;
  background: var(--line);
}
.orphan .material-identity { padding-left: 0; }

@container (max-width: 850px) {
  .child-row { grid-template-columns: minmax(0, 1fr) repeat(3, minmax(82px, 16%)); column-gap: 6px; padding-right: 12px; }
  .measure { gap: 4px; }
  .measure b { min-width: 34px; }
}
@container (max-width: 660px) {
  .recon-expand { margin-left: 12px; }
  .child-row { grid-template-columns: repeat(3, minmax(0, 1fr)); padding: 8px 8px 8px 0; }
  .return-identity, .material-identity { grid-column: 1 / -1; }
  .measure { justify-content: flex-start; padding-left: 8px; text-align: left; }
  .recon-expand:not(.orphan) .material-identity + .measure { padding-left: 22px; }
  .measure b { min-width: 0; }
}
@container (max-width: 470px) {
  .return-identity { column-gap: 5px; }
  .return-identity .mono { font-size: 13px; }
  .material-row { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .material-identity { padding-left: 22px; }
}
@media (pointer: coarse) {
  .child-row { min-height: 44px; }
}
</style>
