<script setup>
import { computed } from 'vue'
import { ElMessage } from 'element-plus'
import { ledgerCodeLabel } from '../../ledgerGroups'
import { copyText } from '../../utils'

const props = defineProps({
  row: { type: Object, required: true },
  material: Boolean,
  openInDrawer: Boolean
})
const label = computed(() => props.material ? '物料编码' : ledgerCodeLabel(props.row))
const value = computed(() => props.material ? props.row.material_code : props.row.code)
const drawerTitle = computed(() => {
  const parts = [`${label.value}：${value.value}`]
  if (props.material && props.row.code) parts.push(`${ledgerCodeLabel(props.row)}：${props.row.code}`)
  parts.push('查看并办理')
  return parts.join(' · ')
})

async function copy() {
  const ok = await copyText(value.value)
  if (ok) ElMessage.success(`已复制${label.value} ${value.value}`)
  else ElMessage.warning('复制失败，请手动复制')
}
</script>

<template>
  <div v-if="value" class="code" :class="{ material }">
    <!-- 台账明细让点击和键盘激活统一冒泡给物料行。外部待认领区仍直达详情页。 -->
    <button v-if="openInDrawer" type="button" class="mono code-text" aria-haspopup="dialog"
      :title="drawerTitle">{{ value }}</button>
    <router-link v-else :to="`/line/${row.id}`" class="mono code-text" :title="`${label}：${value}`" @click.stop>
      {{ value }}
    </router-link>
    <button type="button" class="copy-btn" :title="'复制' + label" :aria-label="'复制' + label + ' ' + value" @click.stop="copy">
      <el-icon :size="12"><CopyDocument /></el-icon>
    </button>
  </div>
  <span v-else class="muted">—</span>
</template>

<style scoped>
.code { display: flex; align-items: center; gap: 3px; min-width: 0; line-height: 18px; }
.code-text {
  min-width: 0; overflow: hidden; white-space: nowrap; text-overflow: ellipsis;
  color: var(--ink2); font-size: 12px; line-height: inherit;
}
button.code-text { padding: 0; border: none; background: transparent; cursor: pointer; }
.material .code-text { color: var(--brand); font-size: 13px; font-weight: 600; }
.code-text:hover { color: var(--brand); text-decoration: underline; }
.copy-btn {
  flex: none; display: inline-grid; place-items: center; padding: 3px; border: none; border-radius: 4px;
  background: transparent; color: var(--ink2); cursor: pointer; opacity: .68;
}
.copy-btn:hover, .copy-btn:focus-visible { background: var(--brand-soft); color: var(--brand); opacity: 1; }
</style>
