<template>
  <el-drawer
    :model-value="modelValue"
    size="min(1160px, 95vw)"
    :with-header="true"
    class="wx-drawer"
    @update:model-value="$emit('update:modelValue', $event)"
  >
    <template #header>
      <div class="wx-drawer-head">
        <div>
          <span class="wx-drawer-title">从企微通讯录开通账号</span>
          <span class="muted" style="margin-left: 10px">
            {{ $t('wx.directoryCount', { n: totalMembers }) }}，已开通 {{ boundTotal }} 人，待开通 {{ unboundTotal }} 人{{ lastRunAt ? ` · 最近同步 ${lastRunAt}` : '' }}
          </span>
        </div>
        <div class="wx-drawer-actions">
          <el-button size="small" @click="$emit('open-scope')">同步范围</el-button>
          <el-button size="small" :loading="syncingDepts" @click="$emit('sync-depts', false)">刷新部门树</el-button>
          <el-button size="small" type="primary" plain :loading="syncing" @click="$emit('sync-scope')">
            <el-icon><Refresh /></el-icon>同步已选范围
          </el-button>
        </div>
      </div>
    </template>

    <div class="wx-drawer-body" v-loading="loading">
      <div class="wx-toolbar">
        <el-input v-model="dirQ" placeholder="搜索姓名 / 工号 / 企微账号 / 岗位" clearable style="width: 240px">
          <template #prefix><el-icon><Search /></el-icon></template>
        </el-input>
        <el-radio-group v-model="dirStatus" size="small">
          <el-radio-button value="unbound">未开通</el-radio-button>
          <el-radio-button value="all">全部</el-radio-button>
          <el-radio-button value="bound">已开通</el-radio-button>
        </el-radio-group>
        <el-checkbox v-model="dirInactive" @change="onInactiveChange">含已离职/禁用</el-checkbox>
        <template v-if="dirDeptId !== null">
          <el-tag closable size="small" type="info" @close="selectDept(null)">
            部门：{{ activeDeptName }}
          </el-tag>
          <el-button size="small" type="primary" plain :loading="syncingNode" @click="syncSelectedDept(true)">
            <el-icon><Refresh /></el-icon>同步该部门（含子部门）
          </el-button>
          <el-button size="small" plain :loading="syncingNode" @click="syncSelectedDept(false)">仅本部门</el-button>
        </template>
      </div>

      <div v-if="!loading && depts.length === 0 && members.length === 0" class="wx-empty">
        <el-empty description="尚未拉取企业微信通讯录目录（或应用可见范围内暂无部门与成员）">
          <el-button type="primary" :loading="syncingDepts" @click="$emit('sync-depts', true)">
            <el-icon><Refresh /></el-icon>先拉取部门树（推荐，不拉人）
          </el-button>
          <el-button :loading="syncing" @click="$emit('sync-scope')">
            直接同步已选范围
          </el-button>
        </el-empty>
        <div class="muted" style="margin-top: 8px">
          提示：大企业可先点「先拉取部门树」，再选中需要的部门节点单独拉取成员，绝不会自动创建系统账号。
        </div>
      </div>

      <div v-else class="wx-split">
        <div class="wx-tree-pane">
          <el-input v-model="dirDeptQ" size="small" placeholder="搜索部门名称" clearable style="margin-bottom: 6px">
            <template #prefix><el-icon><Search /></el-icon></template>
          </el-input>
          <el-checkbox v-if="hasUnsyncedDepts" v-model="dirOnlySynced" size="small" style="margin: 0 0 6px 4px">
            仅看已拉成员部门
          </el-checkbox>
          <div class="wx-tree-scroll">
            <el-tree
              ref="treeRef"
              :data="deptTree"
              node-key="id"
              :props="{ label: 'name', children: 'children' }"
              highlight-current
              :expand-on-click-node="false"
              :default-expanded-keys="defaultExpandedKeys"
              :current-node-key="dirDeptId"
              :filter-node-method="filterDirDeptNode"
              @node-click="onDeptNodeClick"
            >
              <template #default="{ data }">
                <div class="wx-tree-node">
                  <span class="wx-tree-name" :title="data.name">{{ data.name }}</span>
                  <span v-if="!data.members_synced_at && data.member_count === 0" class="wx-tree-unsynced" title="尚未同步成员">/</span>
                  <span v-else class="wx-tree-cnt" :title="`已开通 ${boundCount(data)} / 共 ${data.member_count} 人`">
                    <span
                      :class="boundCount(data) >= data.member_count ? 'wx-tree-done' : 'wx-tree-new'"
                    >{{ boundCount(data) }}</span>
                    <span class="muted">/{{ data.member_count }}</span>
                  </span>
                </div>
              </template>
            </el-tree>
          </div>
        </div>

        <div class="wx-table-pane">
          <div v-if="dirDeptId !== null && !activeDeptSynced && filteredDirMembers.length === 0" class="wx-empty" style="height: 100%">
            <el-empty :description="`「${activeDeptName}」尚未同步成员`">
              <el-button type="primary" :loading="syncingNode" @click="syncSelectedDept(true)">
                <el-icon><Refresh /></el-icon>同步「{{ activeDeptName }}」成员（含子部门）
              </el-button>
              <el-button :loading="syncingNode" @click="syncSelectedDept(false)">仅同步本部门</el-button>
            </el-empty>
            <div class="muted" style="margin-top: 6px">增量同步该部门节点，不会清空已同步的其他部门成员。</div>
          </div>
          <div v-else class="wx-table-wrap">
            <el-table
              ref="dirTableRef"
              :data="pagedDirMembers"
              row-key="userid"
              height="100%"
              size="small"
              @selection-change="onDirSelection"
            >
            <el-table-column type="selection" width="40" :selectable="canSelectMember" />
            <el-table-column label="姓名" min-width="135">
              <template #default="{ row }">
                <span style="font-weight: 600">{{ row.name }}</span>
                <el-tag v-if="row.stale" size="small" type="warning" style="margin-left: 6px">{{ $t('wx.stale') }}</el-tag>
                <el-tag v-else-if="!isWxActive(row)" size="small" type="danger" style="margin-left: 6px">已离职</el-tag>
                <el-tag v-else-if="row.provisioned && row.user_active" size="small" type="success" style="margin-left: 6px">已开通</el-tag>
                <el-tag v-else-if="row.provisioned && !row.user_active" size="small" type="info" style="margin-left: 6px">已停用</el-tag>
                <el-tag v-else size="small" type="warning" style="margin-left: 6px">未开通</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="工号" width="96">
              <template #default="{ row }"><span class="mono">{{ row.emp_no || '-' }}</span></template>
            </el-table-column>
            <el-table-column prop="position" label="岗位" min-width="110" show-overflow-tooltip>
              <template #default="{ row }">{{ row.position || '-' }}</template>
            </el-table-column>
            <el-table-column label="部门" min-width="120" show-overflow-tooltip>
              <template #default="{ row }">{{ row.dept_names?.length ? row.dept_names.join('、') : '-' }}</template>
            </el-table-column>
            <el-table-column label="直属上级" min-width="115">
              <template #default="{ row }">
                <template v-if="row.direct_leader_name">
                  <span>{{ row.direct_leader_name }}</span>
                  <span v-if="!row.direct_leader_user_id" class="muted" style="margin-left: 4px">(未开通)</span>
                </template>
                <span v-else class="muted">-</span>
              </template>
            </el-table-column>
            <el-table-column label="企微账号" width="120" show-overflow-tooltip>
              <template #default="{ row }"><span class="mono">{{ row.userid }}</span></template>
            </el-table-column>
            <el-table-column label="操作" width="126" fixed="right">
              <template #default="{ row }">
                <el-button v-if="canSelectMember(row)" size="small" type="primary" link @click="$emit('provision-single', row)">
                  开通账号
                </el-button>
                <el-button v-else-if="row.provisioned" size="small" type="primary" link @click="$emit('edit-user', row.user_id)">
                  编辑({{ row.username }})
                </el-button>
                <span v-else class="muted">不可开通</span>
              </template>
            </el-table-column>
            <template #empty>
              <div v-if="dirDeptId !== null && dirStatus === 'unbound' && !dirQ && activeDeptObj?.member_count > 0 && activeDeptObj?.unbound_count === 0" class="wx-all-bound">
                <span>「{{ activeDeptName }}」全部 {{ activeDeptObj.member_count }} 名成员均已开通账号</span>
                <el-button size="small" type="primary" link @click="dirStatus = 'all'">查看全部成员</el-button>
              </div>
              <span v-else>暂无数据</span>
            </template>
            </el-table>
          </div>
          <div v-if="filteredDirMembers.length > dirPageSize" class="wx-pager">
            <el-pagination
              v-model:current-page="dirPage"
              v-model:page-size="dirPageSize"
              :total="filteredDirMembers.length"
              :page-sizes="[30, 50, 100, 200]"
              layout="total, sizes, prev, pager, next"
              size="small"
            />
          </div>
        </div>
      </div>

      <div v-if="dirSelected.length" class="wx-batch-bar">
        <span>已选择 <b>{{ dirSelected.length }}</b> 名未开通人员</span>
        <span class="grow" />
        <el-button size="small" @click="clearDirSelection">取消选择</el-button>
        <el-button type="primary" size="small" @click="batchDlg = true">批量开通所选人员</el-button>
      </div>
    </div>

    <WeComBatchProvisionDialog
      v-model="batchDlg"
      :members="dirSelected"
      :roles="roles"
      @done="onBatchDone"
    />
  </el-drawer>
</template>

<script setup>
import { computed, nextTick, ref, watch } from 'vue'
import WeComBatchProvisionDialog from './WeComBatchProvisionDialog.vue'
import { buildDeptSubtreeMap, buildDeptTree, buildSyncedDeptSet, isWxActive } from './wecomTree'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  roles: { type: Array, default: () => [] },
  depts: { type: Array, default: () => [] },
  members: { type: Array, default: () => [] },
  totalMembers: { type: Number, default: 0 },
  unboundTotal: { type: Number, default: 0 },
  lastRunAt: { type: String, default: null },
  loading: { type: Boolean, default: false },
  syncing: { type: Boolean, default: false },
  syncingDepts: { type: Boolean, default: false },
  syncingNode: { type: Boolean, default: false }
})

const emit = defineEmits([
  'update:modelValue',
  'reload',
  'open-scope',
  'sync-depts',
  'sync-scope',
  'sync-node',
  'provision-single',
  'edit-user',
  'provisioned'
])

const dirDeptId = ref(null)
const dirDeptQ = ref('')
const dirOnlySynced = ref(false)
const dirQ = ref('')
const dirStatus = ref('unbound')
const dirInactive = ref(false)
const dirSelected = ref([])
const dirPage = ref(1)
const dirPageSize = ref(50)
const dirTableRef = ref(null)
const treeRef = ref(null)
const batchDlg = ref(false)

const boundTotal = computed(() => Math.max(0, (props.totalMembers || 0) - (props.unboundTotal || 0)))
const hasAnySyncedDept = computed(() => props.depts.some(d => d.members_synced_at))
const scopeDeptTree = computed(() => buildDeptTree(props.depts))
const deptTree = computed(() => [{
  id: null,
  name: '全部已同步人员',
  member_count: props.totalMembers,
  bound_count: boundTotal.value,
  unbound_count: props.unboundTotal,
  members_synced_at: hasAnySyncedDept.value ? 'synced' : null,
  children: scopeDeptTree.value
}])

function boundCount(d) {
  if (!d) return 0
  if (typeof d.bound_count === 'number') return d.bound_count
  return Math.max(0, (d.member_count || 0) - (d.unbound_count || 0))
}
const defaultExpandedKeys = computed(() => [null, ...scopeDeptTree.value.map(c => c.id)])
const hasUnsyncedDepts = computed(() => props.depts.some(d => !d.members_synced_at))
const deptSubtreeSynced = computed(() => buildSyncedDeptSet(props.depts))
const deptSubtreeMap = computed(() => buildDeptSubtreeMap(props.depts))

const activeDeptObj = computed(() => (dirDeptId.value === null ? null : props.depts.find(d => d.id === dirDeptId.value) || null))
const activeDeptName = computed(() => (dirDeptId.value === null ? '全部已同步人员' : (activeDeptObj.value?.name || `部门 ${dirDeptId.value}`)))
const activeDeptSynced = computed(() => (dirDeptId.value === null ? true : !!(activeDeptObj.value?.members_synced_at || activeDeptObj.value?.member_count > 0)))

const filteredDirMembers = computed(() => {
  const kw = dirQ.value.trim().toLowerCase()
  const allowed = dirDeptId.value !== null ? (deptSubtreeMap.value.get(dirDeptId.value) || new Set([dirDeptId.value])) : null
  return props.members.filter(m => {
    if (!dirInactive.value && !isWxActive(m)) return false
    if (dirStatus.value === 'unbound' && m.provisioned) return false
    if (dirStatus.value === 'bound' && !m.provisioned) return false
    if (allowed && !(m.dept_ids || []).some(id => allowed.has(id))) return false
    if (kw) {
      const hay = [m.name, m.emp_no, m.userid, m.position, m.email, m.username].filter(Boolean).join(' ').toLowerCase()
      if (!hay.includes(kw)) return false
    }
    return true
  })
})

const pagedDirMembers = computed(() => {
  const start = (dirPage.value - 1) * dirPageSize.value
  return filteredDirMembers.value.slice(start, start + dirPageSize.value)
})

watch([dirQ, dirStatus, dirDeptId, dirInactive, dirPageSize], () => {
  dirPage.value = 1
})

function canSelectMember(row) {
  return !row.provisioned && !row.stale && isWxActive(row)
}

function filterDirDeptNode(val, data) {
  if (data.id === null) return true
  if (dirOnlySynced.value && !deptSubtreeSynced.value.has(data.id)) return false
  const kw = (val || '').trim().toLowerCase()
  if (!kw) return true
  return (data.name || '').toLowerCase().includes(kw) || String(data.id).includes(kw)
}

watch([dirDeptQ, dirOnlySynced], () => {
  nextTick(() => treeRef.value?.filter(dirDeptQ.value))
})

watch(() => props.depts, list => {
  if (dirDeptId.value !== null && !list.some(d => d.id === dirDeptId.value)) {
    dirDeptId.value = null
  }
  clearDirSelection()
  if (dirDeptQ.value || dirOnlySynced.value) {
    nextTick(() => treeRef.value?.filter(dirDeptQ.value))
  }
})

function selectDept(id) {
  dirDeptId.value = id
  nextTick(() => treeRef.value?.setCurrentKey(id))
}

function onDeptNodeClick(node) {
  dirDeptId.value = node.id
}

function onDirSelection(list) {
  dirSelected.value = list || []
}

function clearDirSelection() {
  dirSelected.value = []
  dirTableRef.value?.clearSelection()
}

function onInactiveChange() {
  emit('reload', { includeInactive: dirInactive.value })
}

function syncSelectedDept(includeChildren = true) {
  if (dirDeptId.value === null) return
  emit('sync-node', { deptId: dirDeptId.value, includeChildren })
}

function onBatchDone() {
  clearDirSelection()
  emit('provisioned')
}
</script>

<style scoped>
.wx-drawer-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  width: 100%;
  padding-right: 12px;
}
.wx-drawer-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}
.wx-drawer-title {
  font-size: 16px;
  font-weight: 700;
  color: var(--ink);
}
.wx-drawer-body {
  display: flex;
  flex-direction: column;
  height: calc(100vh - 112px);
  min-height: 420px;
}
.wx-toolbar {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 12px;
}
.wx-empty {
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
}
.wx-split {
  flex: 1;
  min-height: 0;
  display: flex;
  border: 1px solid var(--line);
  border-radius: 8px;
  overflow: hidden;
  background: #fff;
}
.wx-tree-pane {
  width: 268px;
  flex-shrink: 0;
  border-right: 1px solid var(--line);
  padding: 8px 6px;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  background: #fafbfd;
}
.wx-tree-scroll {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
}
.wx-tree-unsynced {
  flex-shrink: 0;
  font-size: 11px;
  color: #a0a8b8;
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
  font-variant-numeric: tabular-nums;
}
.wx-tree-new {
  color: var(--brand);
  font-weight: 700;
}
.wx-tree-done {
  color: #16a34a;
  font-weight: 700;
}
.wx-all-bound {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  color: var(--muted);
}
.wx-table-pane {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  display: flex;
  flex-direction: column;
}
.wx-table-wrap {
  flex: 1;
  min-height: 0;
  overflow: hidden;
}
.wx-pager {
  flex: none;
  display: flex;
  justify-content: flex-end;
  padding: 8px 12px;
  border-top: 1px solid var(--line);
  background: #fafbfd;
}
.wx-batch-bar {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-top: 12px;
  padding: 10px 14px;
  background: #f0f6ff;
  border: 1px solid #c9dffb;
  border-radius: 8px;
  font-size: 13px;
}
.wx-batch-bar .grow {
  flex: 1;
}
@media (max-width: 820px) {
  .wx-split {
    flex-direction: column;
  }
  .wx-tree-pane {
    width: 100%;
    max-height: 180px;
    border-right: none;
    border-bottom: 1px solid var(--line);
  }
}
</style>
