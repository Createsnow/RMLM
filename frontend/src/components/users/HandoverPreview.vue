<template>
  <div class="handover" role="status" aria-live="polite">
    <span v-if="error">未能读取关联事项，请重新打开窗口核对。</span>
    <span v-else-if="!data">正在核对当前关联事项…</span>
    <template v-else>
      <strong>当前关联事项</strong>
      <span>待审申请 {{ data.approvals.length }} · 接单 {{ data.claims.length }} · 待对账 {{ data.recon.length }} · 其他待办 {{ data.tasks }}</span>
      <div v-if="data.claims.length" class="claims">
        <b>未开完的接单</b> {{ data.claims.join('、') }}
        <div>撤岗不会自动释放接单。请核对金蝶已开单和剩余量，由管理员接管后继续配单或释放。</div>
      </div>
      <div v-if="data.approvals.length || data.recon.length || data.tasks">
        保存后按有效岗位、汇报关系和代理期限重算待办，已办记录保留原经手人。
      </div>
    </template>
  </div>
</template>

<script setup>
import { ref, watch } from 'vue'
import { getHandoverPreview } from '../../apis/users'

const props = defineProps({ ids: { type: Array, required: true } })
const data = ref(null)
const error = ref(false)
watch(() => props.ids.join(','), async (_, __, onCleanup) => {
  let stale = false
  onCleanup(() => { stale = true })
  data.value = null
  error.value = false
  try {
    const preview = await getHandoverPreview(props.ids)
    if (!stale) data.value = preview
  } catch {
    if (!stale) error.value = true
  }
}, { immediate: true })
</script>

<style scoped>
.handover { background: var(--el-fill-color-light); border-radius: 6px; margin: 0 0 12px; padding: 10px 12px; font-size: 13px; line-height: 1.65; }
strong, b { margin-right: 8px; }
.claims { color: #915000; overflow-wrap: anywhere; max-height: 130px; overflow-y: auto; }
</style>
