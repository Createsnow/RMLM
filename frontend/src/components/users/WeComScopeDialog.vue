<template>
  <el-dialog
    :model-value="modelValue"
    title="企微通讯录同步范围设置"
    width="600px"
    @update:model-value="$emit('update:modelValue', $event)"
  >
    <div class="muted" style="margin-bottom: 10px">
      选择需要同步成员目录的企微部门节点（推荐在大企业场景下仅选研发、仓库、财务等相关部门）；未勾选任何节点时，默认按应用可见范围处理（部门较多时自动拦截防误拉全员）。
    </div>
    <div class="wx-toolbar" style="margin-bottom: 10px">
      <el-input v-model="scopeQ" size="small" placeholder="搜索部门名称 / ID" clearable style="flex: 1">
        <template #prefix><el-icon><Search /></el-icon></template>
      </el-input>
      <el-button size="small" :loading="syncingDepts" @click="$emit('sync-depts')">
        <el-icon><Refresh /></el-icon>刷新部门树（不拉人）
      </el-button>
    </div>
    <div v-if="scopeDeptTree.length === 0" class="wx-scope-empty">
      <el-empty description="尚未拉取企微部门树" :image-size="64">
        <el-button type="primary" size="small" :loading="syncingDepts" @click="$emit('sync-depts')">立即拉取部门树</el-button>
      </el-empty>
    </div>
    <div v-else class="wx-scope-tree-box">
      <el-tree
        ref="scopeTreeRef"
        :data="scopeDeptTree"
        node-key="id"
        show-checkbox
        check-strictly
        :props="{ label: 'name', children: 'children' }"
        :default-expanded-keys="scopeDefaultExpanded"
        :filter-node-method="filterScopeDeptNode"
        @check="onScopeCheck"
      >
        <template #default="{ data }">
          <div class="wx-tree-node">
            <span class="wx-tree-name" :title="data.name">{{ data.name }} <span class="muted">#{{ data.id }}</span></span>
            <span class="wx-tree-cnt">
              <el-tag v-if="data.members_synced_at" size="small" type="success" effect="plain">已拉成员</el-tag>
            </span>
          </div>
        </template>
      </el-tree>
    </div>
    <div style="margin-top: 10px; display: flex; align-items: center; justify-content: space-between; gap: 10px">
      <el-checkbox v-model="form.include_children">包含所选节点的下级子部门</el-checkbox>
      <el-button v-if="form.dept_ids.length" size="small" link type="danger" @click="clearSelection">清空已选</el-button>
    </div>
    <div v-if="form.dept_ids.length" class="wx-batch-list" style="margin-top: 8px">
      <el-tag
        v-for="did in form.dept_ids"
        :key="did"
        size="small"
        closable
        style="margin: 0 6px 6px 0"
        @close="removeDept(did)"
      >
        {{ deptNameById(did) }} (#{{ did }})
      </el-tag>
    </div>
    <div v-else class="muted" style="margin-top: 6px">
      当前未指定节点{{ envDeptIds.length ? `（将使用 .env 配置的部门：${envDeptIds.join(', ')}）` : '（将按企微应用可见范围处理）' }}
    </div>
    <template #footer>
      <el-button @click="$emit('update:modelValue', false)">取消</el-button>
      <el-button :loading="saving" @click="save(false)">仅保存范围</el-button>
      <el-button type="primary" :loading="saving || syncing" @click="save(true)">保存并立即同步</el-button>
    </template>
  </el-dialog>
</template>

<script setup>
import { computed, nextTick, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { getWeComSyncScope, saveWeComSyncScope } from '../../apis/wecom'
import { buildDeptTree } from './wecomTree'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  depts: { type: Array, default: () => [] },
  deptNamesFallback: { type: Object, default: () => ({}) },
  envDeptIds: { type: Array, default: () => [] },
  syncing: { type: Boolean, default: false },
  syncingDepts: { type: Boolean, default: false }
})

const emit = defineEmits(['update:modelValue', 'saved', 'sync-depts'])

const saving = ref(false)
const scopeQ = ref('')
const scopeTreeRef = ref(null)
const form = reactive({ dept_ids: [], include_children: true })

const scopeDeptTree = computed(() => buildDeptTree(props.depts))
const scopeDefaultExpanded = computed(() => scopeDeptTree.value.map(c => c.id))

function deptNameById(id) {
  return props.depts.find(d => d.id === id)?.name || props.deptNamesFallback?.[String(id)] || `部门 ${id}`
}

function filterScopeDeptNode(val, data) {
  const kw = (val || '').trim().toLowerCase()
  if (!kw) return true
  return (data.name || '').toLowerCase().includes(kw) || String(data.id).includes(kw)
}

watch(scopeQ, val => {
  nextTick(() => scopeTreeRef.value?.filter(val))
})

watch(() => props.depts, () => {
  if (props.modelValue) {
    nextTick(() => scopeTreeRef.value?.setCheckedKeys(form.dept_ids, false))
  }
})

watch(() => props.modelValue, async open => {
  if (!open) return
  scopeQ.value = ''
  const sc = await getWeComSyncScope()
  form.dept_ids = [...(sc.dept_ids || [])]
  form.include_children = sc.include_children !== false
  await nextTick()
  scopeTreeRef.value?.setCheckedKeys(form.dept_ids, false)
})

function onScopeCheck(_data, checked) {
  form.dept_ids = [...(checked.checkedKeys || [])]
}

function removeDept(did) {
  form.dept_ids = form.dept_ids.filter(x => x !== did)
  nextTick(() => scopeTreeRef.value?.setCheckedKeys(form.dept_ids, false))
}

function clearSelection() {
  form.dept_ids = []
  nextTick(() => scopeTreeRef.value?.setCheckedKeys([], false))
}

async function save(andSync = false) {
  saving.value = true
  try {
    await saveWeComSyncScope({
      dept_ids: form.dept_ids,
      include_children: form.include_children
    })
    if (!andSync) {
      ElMessage.success(form.dept_ids.length ? `已保存 ${form.dept_ids.length} 个同步节点` : '已清空网页同步节点设置')
    }
    emit('update:modelValue', false)
    emit('saved', { andSync })
  } finally {
    saving.value = false
  }
}
</script>

<style scoped>
.wx-toolbar {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
.wx-scope-tree-box {
  max-height: 320px;
  overflow-y: auto;
  border: 1px solid var(--line);
  border-radius: 6px;
  padding: 8px 6px;
  background: #fafbfd;
}
.wx-scope-empty {
  border: 1px dashed var(--line);
  border-radius: 6px;
  padding: 12px 0;
}
.wx-tree-node {
  flex: 1;
  min-width: 0;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  padding-right: 6px;
  font-size: 13px;
}
.wx-tree-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.wx-tree-cnt {
  flex-shrink: 0;
  font-size: 11.5px;
}
.wx-batch-list {
  max-height: 150px;
  overflow-y: auto;
  padding: 8px;
  background: #fafbfd;
  border: 1px solid var(--line);
  border-radius: 6px;
}
</style>
