<script setup>
defineProps({ label: String, found: Boolean, target: Object })
</script>

<template>
  <div class="todo-focus" role="status">
    <span>{{ found ? '仅显示待办对应的' + label : '该待办已处理或不在当前范围' }}</span>
    <router-link :to="target" replace>查看全部</router-link>
  </div>
</template>

<style scoped>
.todo-focus {
  display: flex; align-items: center; justify-content: space-between; gap: 12px;
  padding: 10px 14px; margin-bottom: 12px; border-radius: 8px;
  font-size: 13px; background: #edf5ff; color: #244d77;
}
.todo-focus a { flex-shrink: 0; color: var(--brand); }
</style>
