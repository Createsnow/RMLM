<template>
  <span v-if="!line" class="fields labels">
    <span>物料编码</span><span>物料名称</span><span>{{ quantityLabel }}</span>
  </span>
  <span v-else class="fields values">
    <span class="code">
      <ReconMaterialMark :index="line.index" :active="active" />
      <code><span class="sr">物料编码 </span>{{ line.material.material_code || '—' }}</code>
    </span>
    <b><span class="sr">物料名称 </span>{{ line.material.material_name || '—' }}</b>
    <span><span class="sr">{{ quantityLabel }} </span><b>{{ quantity ?? '—' }}</b> <small v-if="quantity != null">{{ line.material.unit }}</small></span>
  </span>
</template>

<script setup>
import { computed } from 'vue'
import ReconMaterialMark from './ReconMaterialMark.vue'

const props = defineProps({ line: Object, outbound: Boolean, active: Boolean })
const quantityLabel = computed(() => props.outbound ? '出库数量' : '计入数量')
const quantity = computed(() => {
  if (!props.outbound) return props.line.ref.qty
  return props.line.material.in_out_doc ? props.line.material.out_qty : null
})
</script>

<style scoped>
.fields { display: grid; align-items: center; grid-template-columns: minmax(0,38fr) minmax(0,37fr) minmax(58px,25fr); gap: 5px; width: 100%; text-align: left; overflow-wrap: anywhere; }
.fields > :last-child { text-align: right; }
.labels { color: #5a6d85; font-size: 12px; padding-block: 6px; }
.labels > :first-child { padding-left: 28px; }
.values { color: var(--ink); font-size: 13px; }
.code { display: flex; align-items: center; gap: 5px; }
.code code { min-width: 0; font: 600 13px/1.45 Consolas, Menlo, monospace; }
.values > :last-child b { font-size: 17px; line-height: 1.2; }
.values small { font-size: 12px; color: #5a6d85; }
.sr { position: absolute; width: 1px; height: 1px; clip-path: inset(50%); overflow: hidden; white-space: nowrap; }
@container (max-width: 300px) {
  .fields { gap: 3px; }
  .labels > :first-child { padding-left: 0; }
  .code code, .values { font-size: 12px; }
}
</style>
