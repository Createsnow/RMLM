<template>
  <dl class="material-trace">
    <dt>出库单</dt>
    <dd>
      <span v-if="row.doc_type === 'TL'">无对应出库单</span>
      <router-link v-else-if="hasPerm('erp:view')" :to="erpLink(row.erp_doc_no)">{{ row.erp_doc_no }} ↗</router-link>
      <span v-else>{{ row.erp_doc_no }}</span>
    </dd>
    <template v-if="returnNo">
      <dt>退库单</dt>
      <dd>
        <router-link v-if="hasPerm('erp:view')" :to="erpLink(returnNo)">{{ returnNo }} ↗</router-link>
        <span v-else>{{ returnNo }}</span>
      </dd>
    </template>
    <template v-if="row.req_nos?.length">
      <dt>领料申请</dt>
      <dd>
        <template v-for="(no, i) in row.req_nos" :key="no">
          <router-link v-if="row.req_ids?.[i]" :to="'/req/' + row.req_ids[i]">{{ no }} ↗</router-link>
          <span v-else>{{ no }}</span>
        </template>
      </dd>
    </template>
    <template v-if="material.ledger_line_ids?.length">
      <dt>领用台账</dt>
      <dd>
        <router-link v-for="(id, i) in material.ledger_line_ids" :key="id" :to="'/line/' + id">
          {{ material.ledger_codes?.[i] || '领用行 #' + id }} ↗
        </router-link>
      </dd>
    </template>
    <dt>项目</dt><dd>{{ row.projects.join('、') || '—' }}</dd>
    <dt>领用人</dt><dd>{{ row.applicants.join('、') || '—' }}</dd>
    <dt>领料对账员</dt><dd>{{ row.handlers.join('、') || '待认领' }}</dd>
  </dl>
</template>

<script setup>
import { hasPerm } from '../../store'
import { erpLink } from '../../utils/reconMaterials'

defineProps({
  row: { type: Object, required: true },
  material: { type: Object, required: true },
  returnNo: String
})
</script>

<style scoped>
.material-trace { display: grid; margin: 0; }
dt, dd { margin: 0; }
dd { display: grid; gap: 6px; }
.source-info dt, .source-info dd { line-height: 1.35; }
.source-info dt { color: #61748c; }
.dialog-trace { grid-template-columns: 92px minmax(0, 1fr) 92px minmax(0, 1fr); }
.dialog-trace dt, .dialog-trace dd { padding: 13px 10px 13px 4px; border-bottom: 1px solid var(--line-soft); }
.dialog-trace dt { color: #64758c; }
.dialog-trace dd { color: #1d3651; }
@media (max-width: 765px) {
  .dialog-trace { grid-template-columns: 100px minmax(0, 1fr); }
}
</style>
