<script setup>
import { useRouter } from 'vue-router'
import { hasPerm } from '../store'

defineProps({ row: { type: Object, required: true } })
const emit = defineEmits(['detail', 'edit', 'copy', 'cancel', 'delete'])
const router = useRouter()
</script>

<template>
  <el-button size="small" link type="primary" @click.stop="emit('detail', row)">详情</el-button>
  <el-button
    v-if="hasPerm('issue:view') && row.status === 'APPROVED' && !row.issue_done"
    size="small" link type="primary"
    @click.stop="router.push({ path: '/issue', query: { req: row.id } })"
  >去配单</el-button>
  <el-button v-if="row.can_edit" size="small" link type="primary" @click.stop="emit('edit', row)">
    {{ row.status === 'PENDING' ? '修改' : '重提' }}
  </el-button>
  <el-button v-if="hasPerm('req:create')" size="small" link @click.stop="emit('copy', row)">复制</el-button>
  <el-button v-if="row.can_cancel" size="small" link type="warning" @click.stop="emit('cancel', row)">撤回</el-button>
  <el-button v-if="row.can_delete" size="small" link type="danger" @click.stop="emit('delete', row)">删除</el-button>
</template>
