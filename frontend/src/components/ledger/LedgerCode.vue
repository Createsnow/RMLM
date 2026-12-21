<script setup>
import { computed } from 'vue'
import { ElMessage } from 'element-plus'
import { ledgerCodeLabel } from '../../ledgerGroups'
import { copyText } from '../../utils'

const props = defineProps({
  row: { type: Object, required: true },
  material: Boolean
})
const label = computed(() => props.material ? '物料编码' : ledgerCodeLabel(props.row))
const value = computed(() => props.material ? props.row.material_code : props.row.code)

async function copy() {
  const ok = await copyText(value.value)
  if (ok) ElMessage.success(`已复制${label.value} ${value.value}`)
  else ElMessage.warning('复制失败，请手动复制')
}
</script>

<template>
  <div v-if="value" class="code" :class="{ material }">
    <router-link :to="`/line/${row.id}`" class="mono" :title="`${label}：${value}`" @click.stop>
      {{ value }}
    </router-link>
    <button type="button" :title="'复制' + label" :aria-label="'复制' + label + ' ' + value" @click.stop="copy">
      <el-icon :size="12"><CopyDocument /></el-icon>
    </button>
  </div>
  <span v-else class="muted">—</span>
</template>

<style scoped>
.code { display: flex; align-items: center; gap: 3px; min-width: 0; line-height: 18px; }
.code a { overflow: hidden; white-space: nowrap; text-overflow: ellipsis; color: var(--ink2); font-size: 12px; }
.material a { color: var(--brand); font-size: 13px; font-weight: 600; }
.code a:hover { color: var(--brand); }
button {
  display: inline-grid; place-items: center; padding: 3px; border: none; border-radius: 4px;
  background: transparent; color: var(--ink2); cursor: pointer; opacity: .68;
}
button:hover, button:focus-visible { background: var(--brand-soft); color: var(--brand); opacity: 1; }
</style>
