<template>
  <div>
    <div class="page-head">
      <h2>用户管理</h2><span class="sub">创建账号时勾选角色；"直属上级"由上下级关系自动得出，不是角色</span>
      <span class="grow" />
      <el-checkbox v-model="inactive" @change="load">含已停用</el-checkbox>
      <el-input v-model="q" placeholder="姓名 / 账号 / 工号" clearable style="width: 170px" @change="load" />
      <el-button v-if="wx.configured" :loading="syncing" @click="syncContacts(false)"><el-icon><Refresh /></el-icon>同步企微通讯录</el-button>
      <el-button v-if="wx.configured" type="primary" plain @click="openDir">
        <el-icon><UserFilled /></el-icon>从企微开通{{ wx.unbound_count ? `（${wx.unbound_count}）` : '' }}
      </el-button>
      <el-upload :show-file-list="false" :http-request="doImport" accept=".xlsx"><el-button><el-icon><Upload /></el-icon>批量导入</el-button></el-upload>
      <el-button type="primary" @click="openNew"><el-icon><Plus /></el-icon>新建账号</el-button>
    </div>
    <div v-if="selectedUsers.length" class="wx-batch-bar" style="margin: 0 0 10px">
      <span>已选择 <b>{{ selectedUsers.length }}</b> 个账号</span>
      <span class="grow" />
      <el-button size="small" @click="clearUserSelection">取消选择</el-button>
      <el-button type="danger" size="small" :loading="batchDeleting" @click="batchRemove">批量删除所选账号</el-button>
    </div>
    <div class="card" style="padding: 0">
      <el-table ref="userTableRef" :data="rows" row-key="id" @row-click="onUserRowClick" @selection-change="onUserSelection">
        <el-table-column type="selection" width="40" :selectable="row => row.id !== store.user?.id" />
        <el-table-column prop="username" label="账号" width="120" />
        <el-table-column prop="name" label="姓名" width="100" />
        <el-table-column prop="title" label="岗位" />
        <el-table-column prop="emp_no" label="工号" width="90" />
        <el-table-column prop="wecom_userid" label="企微账号" width="120" />
        <el-table-column prop="manager_name" label="直属上级" width="100" />
        <el-table-column label="角色"><template #default="{ row }">
          <el-tag v-for="r in row.role_names" :key="r" size="small" class="flag">{{ r }}</el-tag>
          <el-tag v-if="row.is_manager" size="small" type="success" class="flag">直属上级</el-tag>
        </template></el-table-column>
        <el-table-column label="状态" width="110"><template #default="{ row }">
          <el-tag v-if="!row.active" type="info" size="small">停用</el-tag>
          <el-tag v-if="row.frozen" type="danger" size="small">冻结</el-tag>
        </template></el-table-column>
        <el-table-column label="操作" width="170"><template #default="{ row }">
          <el-button size="small" link type="primary" @click.stop="edit(row)">修改</el-button>
          <template v-if="row.id !== store.user?.id">
            <el-button size="small" link :type="row.active ? 'warning' : 'success'" @click.stop="toggleActive(row)">{{ row.active ? '停用' : '启用' }}</el-button>
            <el-button size="small" link type="danger" @click.stop="remove(row)">删除</el-button>
          </template>
        </template></el-table-column>
      </el-table>
    </div>
    <div class="muted">批量导入列：序号 | 岗位 | 姓名 | 直属上级（姓名，顶层填 /）| 账号 | 角色（代码逗号分隔，可空）| 企微 UserID（可空）。初始密码 Rmlm@123456，请提醒本人登录后在“修改密码”里自行修改（系统不强制）。</div>
    <div class="muted">{{ wx.configured ? `已启用企业微信：点击「同步企微通讯录」自动同步应用可见范围的部门架构与成员目录（当前已缓存 ${wx.dept_count ?? 0} 个部门、${wx.member_count ?? 0} 名在职成员，待开通 ${wx.unbound_count ?? 0} 人），不自动建号；可在「从企微开通」中按部门或搜索单人/批量开通，已开通账号每天自动同步岗位、工号、直属上级与离职状态。${wx.last_run_at ? '最近同步 ' + wx.last_run_at : '尚未同步'}` : '未配置企业微信：用账号密码登录，消息只在站内待办。' }}</div>

    <!-- 新建 / 编辑账号弹窗（支持手工新建，也支持直接搜索企微通讯录自动带入） -->
    <el-dialog v-model="dlg" :title="f.id ? '编辑账号' : (f._fromWeCom ? '从企微开通账号' : '新建账号')" width="540px">
      <el-form label-width="92px">
        <el-form-item v-if="wx.configured && (!f.id || !f.wecom_userid)" label="从企微带入">
          <el-select
            v-model="pickWxUid"
            filterable
            clearable
            :filter-method="onPickFilter"
            style="width: 100%"
            :placeholder="dirMembers.length ? '输入姓名 / 工号 / 企微账号搜索，自动带出工号、上级和 UserID（手工建号可不选）' : '尚未同步企微目录，可先点「同步企微通讯录」或直接手工填写'"
            @visible-change="onPickVisible"
            @change="applyWeComPick"
          >
            <el-option
              v-for="m in filteredPickMembers"
              :key="m.userid"
              :value="m.userid"
              :label="`${m.name}${m.emp_no ? ' · ' + m.emp_no : ''}${m.position ? ' · ' + m.position : ''}（${m.userid}）`"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="账号" required>
          <el-input v-model="f.username" placeholder="系统登录账号（优先填工号或拼音）" />
        </el-form-item>
        <el-form-item label="姓名" required><el-input v-model="f.name" /></el-form-item>
        <el-form-item label="岗位"><el-input v-model="f.title" /></el-form-item>
        <el-form-item label="工号"><el-input v-model="f.emp_no" /></el-form-item>
        <el-form-item label="企微账号"><el-input v-model="f.wecom_userid" placeholder="企业微信 UserID，用于免密登录和消息推送" /></el-form-item>
        <el-form-item label="直属上级">
          <el-select v-model="f.manager_id" filterable clearable style="width: 100%">
            <el-option v-for="u in all.filter(x => x.id !== f.id)" :key="u.id" :value="u.id" :label="`${u.name}（${u.username}）`" />
          </el-select>
          <div v-if="pickedLeaderHint && !f.manager_id" class="wx-hint">
            企微直属上级为「{{ pickedLeaderHint }}」（尚未在本系统开通），待其开通后将自动关联；也可先在此手动指定。
          </div>
          <div class="muted">审核人按"直属上级"确定；部门负责人的直属上级请设为研发副总。</div>
        </el-form-item>
        <el-form-item label="角色">
          <el-checkbox-group v-model="f.roles">
            <el-checkbox v-for="r in roles" :key="r.code" :value="r.code" :disabled="r.code === 'USER' || (f.id === store.user?.id && r.code === 'ADMIN')">{{ r.name }}</el-checkbox>
          </el-checkbox-group>
        </el-form-item>
        <el-form-item :label="f.id ? '重置密码' : '初始密码'">
          <el-input v-model="f.password" :placeholder="f.id ? '留空不改' : '留空则为 Rmlm@123456（企微内打开免密登录）'" />
        </el-form-item>
        <el-form-item v-if="f.id" label="启用"><el-switch v-model="f.active" :disabled="f.id === store.user?.id" />
          <span class="muted" style="margin-left: 8px">{{ f.id === store.user?.id ? '不能停用当前登录账号' : '停用前名下结存必须清零（离职 / 调岗卡点）' }}</span></el-form-item>
      </el-form>
      <template #footer>
        <el-button v-if="f.id && f.id !== store.user?.id" type="danger" plain @click="remove(f)">删除</el-button>
        <el-button v-if="f.id" @click="clearance">离职检查</el-button>
        <el-button type="primary" @click="save">{{ f.id ? '保存' : '创建账号' }}</el-button>
      </template>
    </el-dialog>

    <!-- 从企微通讯录开通账号抽屉：左侧部门树 + 顶部搜索 + 右侧成员勾选/开通 -->
    <el-drawer v-model="dirOpen" size="min(1120px, 94vw)" :with-header="true" class="wx-drawer">
      <template #header>
        <div class="wx-drawer-head">
          <div>
            <span class="wx-drawer-title">从企微通讯录开通账号</span>
            <span class="muted" style="margin-left: 10px">
              共 {{ dirTotal }} 名在职成员，待开通 {{ dirUnboundTotal }} 人{{ dirLastRun ? ` · 最近同步 ${dirLastRun}` : '' }}
            </span>
          </div>
          <el-button size="small" :loading="syncing" @click="syncContacts(true)">
            <el-icon><Refresh /></el-icon>重新同步企微通讯录
          </el-button>
        </div>
      </template>

      <div class="wx-drawer-body" v-loading="dirLoading">
        <div class="wx-toolbar">
          <el-input v-model="dirQ" placeholder="搜索姓名 / 工号 / 企微账号 / 岗位" clearable style="width: 260px">
            <template #prefix><el-icon><Search /></el-icon></template>
          </el-input>
          <el-radio-group v-model="dirStatus" size="small">
            <el-radio-button value="unbound">未开通</el-radio-button>
            <el-radio-button value="all">全部</el-radio-button>
            <el-radio-button value="bound">已开通</el-radio-button>
          </el-radio-group>
          <el-checkbox v-model="dirInactive" @change="loadDir">含已离职/禁用</el-checkbox>
          <el-tag v-if="dirDeptId !== null" closable size="small" type="info" @close="selectDept(null)">
            部门：{{ activeDeptName }}
          </el-tag>
        </div>

        <div v-if="!dirLoading && dirDepts.length === 0 && dirMembers.length === 0" class="wx-empty">
          <el-empty description="尚未拉取企业微信通讯录目录（或应用可见范围内暂无部门与成员）">
            <el-button type="primary" :loading="syncing" @click="syncContacts(true)">
              <el-icon><Refresh /></el-icon>立即同步企微通讯录
            </el-button>
          </el-empty>
          <div class="muted" style="margin-top: 8px">
            提示：系统会自动读取企微自建应用后台配置的「可见范围」，仅同步目录供点选开通，不会自动创建系统账号。
          </div>
        </div>

        <div v-else class="wx-split">
          <div class="wx-tree-pane">
            <el-tree
              ref="treeRef"
              :data="deptTree"
              node-key="id"
              :props="{ label: 'name', children: 'children' }"
              highlight-current
              :expand-on-click-node="false"
              :default-expanded-keys="defaultExpandedKeys"
              :current-node-key="dirDeptId"
              @node-click="onDeptNodeClick"
            >
              <template #default="{ data }">
                <div class="wx-tree-node">
                  <span class="wx-tree-name" :title="data.name">{{ data.name }}</span>
                  <span class="wx-tree-cnt">
                    <span v-if="data.unbound_count > 0" class="wx-tree-new" title="待开通人数">{{ data.unbound_count }}</span>
                    <span class="muted">/{{ data.member_count }}</span>
                  </span>
                </div>
              </template>
            </el-tree>
          </div>

          <div class="wx-table-pane">
            <el-table
              ref="dirTableRef"
              :data="filteredDirMembers"
              row-key="userid"
              height="100%"
              size="small"
              @selection-change="onDirSelection"
            >
              <el-table-column type="selection" width="40" :selectable="canSelectMember" />
              <el-table-column label="姓名" min-width="135">
                <template #default="{ row }">
                  <span style="font-weight: 600">{{ row.name }}</span>
                  <el-tag v-if="!isWxActive(row)" size="small" type="danger" style="margin-left: 6px">已离职</el-tag>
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
                  <el-button v-if="!row.provisioned && isWxActive(row)" size="small" type="primary" link @click="openProvisionSingle(row)">
                    开通账号
                  </el-button>
                  <el-button v-else-if="row.provisioned" size="small" type="primary" link @click="editByUserId(row.user_id)">
                    编辑({{ row.username }})
                  </el-button>
                  <span v-else class="muted">不可开通</span>
                </template>
              </el-table-column>
            </el-table>
          </div>
        </div>

        <div v-if="dirSelected.length" class="wx-batch-bar">
          <span>已选择 <b>{{ dirSelected.length }}</b> 名未开通人员</span>
          <span class="grow" />
          <el-button size="small" @click="clearDirSelection">取消选择</el-button>
          <el-button type="primary" size="small" @click="openBatchDialog">批量开通所选人员</el-button>
        </div>
      </div>
    </el-drawer>

    <!-- 批量开通确认弹窗 -->
    <el-dialog v-model="batchDlg" title="批量开通所选企微成员" width="540px">
      <div class="wx-batch-list">
        <el-tag v-for="m in dirSelected" :key="m.userid" size="small" style="margin: 0 6px 6px 0">
          {{ m.name }}（账号：{{ m.suggested_username }}）
        </el-tag>
      </div>
      <div class="muted" style="margin: 8px 0 14px">
        系统将自动带入工号、岗位、企微 UserID；直属上级若已开通或在本次同批开通，将自动关联上下级关系（也可稍后在用户列表调整）。
      </div>
      <el-form label-width="96px">
        <el-form-item label="统一角色">
          <el-checkbox-group v-model="batchForm.roles">
            <el-checkbox v-for="r in roles" :key="r.code" :value="r.code" :disabled="r.code === 'USER'">{{ r.name }}</el-checkbox>
          </el-checkbox-group>
        </el-form-item>
        <el-form-item label="统一初始密码">
          <el-input v-model="batchForm.password" placeholder="留空则为 Rmlm@123456（企微内打开免密登录）" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="batchDlg = false">取消</el-button>
        <el-button type="primary" :loading="batchSaving" @click="submitBatch">确认开通（{{ dirSelected.length }} 人）</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, nextTick, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api } from '../api'
import { setUser, store } from '../store'
import { useRefresh } from '../useRefresh'

const rows = ref([])
const all = ref([])
const roles = ref([])
const q = ref('')
const inactive = ref(false)
const dlg = ref(false)
const f = reactive({})
const wx = ref({ configured: false })
const syncing = ref(false)
const userTableRef = ref(null)
const selectedUsers = ref([])
const batchDeleting = ref(false)

// 企微通讯录抽屉状态
const dirOpen = ref(false)
const dirLoading = ref(false)
const dirLoaded = ref(false)
const dirDepts = ref([])
const dirMembers = ref([])
const dirTotal = ref(0)
const dirUnboundTotal = ref(0)
const dirLastRun = ref(null)
const dirDeptId = ref(null)
const dirQ = ref('')
const dirStatus = ref('unbound')
const dirInactive = ref(false)
const dirSelected = ref([])
const dirTableRef = ref(null)
const treeRef = ref(null)

// 批量开通弹窗状态
const batchDlg = ref(false)
const batchSaving = ref(false)
const batchForm = reactive({ roles: ['USER'], password: '' })

// 新建/编辑弹窗内的「从企微带入」状态
const pickWxUid = ref('')
const pickFilter = ref('')
const pickedLeaderHint = ref('')

function isWxActive(m) {
  return m && (m.status === 1 || m.status === 4)
}

function canSelectMember(row) {
  return !row.provisioned && isWxActive(row)
}

async function load() {
  rows.value = await api.get(`/api/users?q=${encodeURIComponent(q.value)}&include_inactive=${inactive.value}`)
  all.value = await api.get('/api/users')
  clearUserSelection()
}

function onUserSelection(list) {
  selectedUsers.value = list || []
}

function clearUserSelection() {
  selectedUsers.value = []
  userTableRef.value?.clearSelection()
}

function onUserRowClick(row, column) {
  if (column?.type === 'selection') return
  edit(row)
}

async function refreshWxStatus() {
  wx.value = await api.get('/api/admin/wecom/status')
}

async function loadDir() {
  if (!wx.value.configured) return
  dirLoading.value = true
  try {
    const r = await api.get(`/api/admin/wecom/directory?include_inactive=${dirInactive.value}`)
    dirDepts.value = r.depts || []
    dirMembers.value = r.members || []
    dirTotal.value = r.total_members ?? 0
    dirUnboundTotal.value = r.unbound_total ?? 0
    dirLastRun.value = r.last_run_at || null
    dirLoaded.value = true
    if (dirDeptId.value !== null && !dirDepts.value.some(d => d.id === dirDeptId.value)) {
      dirDeptId.value = null
    }
    clearDirSelection()
  } finally {
    dirLoading.value = false
  }
}

async function openDir() {
  dirOpen.value = true
  await loadDir()
}

// 构建部门树：parent_id 为 0 或父部门不在可见范围内的部门自动挂到根节点下
const deptTree = computed(() => {
  const byId = new Map()
  for (const d of dirDepts.value) {
    byId.set(d.id, { ...d, children: [] })
  }
  const roots = []
  for (const node of byId.values()) {
    if (node.parent_id && byId.has(node.parent_id) && node.parent_id !== node.id) {
      byId.get(node.parent_id).children.push(node)
    } else {
      roots.push(node)
    }
  }
  return [{
    id: null,
    name: '全部可见人员',
    member_count: dirTotal.value,
    unbound_count: dirUnboundTotal.value,
    children: roots
  }]
})

const defaultExpandedKeys = computed(() => {
  const keys = [null]
  const rootChildren = deptTree.value[0]?.children || []
  for (const c of rootChildren) keys.push(c.id)
  return keys
})

const deptSubtreeMap = computed(() => {
  const children = new Map()
  for (const d of dirDepts.value) {
    if (!children.has(d.parent_id)) children.set(d.parent_id, [])
    children.get(d.parent_id).push(d.id)
  }
  const cache = new Map()
  function walk(id, visiting) {
    if (cache.has(id)) return cache.get(id)
    const set = new Set([id])
    visiting.add(id)
    for (const cid of children.get(id) || []) {
      if (!visiting.has(cid)) {
        for (const sub of walk(cid, visiting)) set.add(sub)
      }
    }
    visiting.delete(id)
    cache.set(id, set)
    return set
  }
  for (const d of dirDepts.value) walk(d.id, new Set())
  return cache
})

const activeDeptName = computed(() => {
  if (dirDeptId.value === null) return '全部可见人员'
  return dirDepts.value.find(d => d.id === dirDeptId.value)?.name || `部门 ${dirDeptId.value}`
})

const filteredDirMembers = computed(() => {
  const kw = dirQ.value.trim().toLowerCase()
  const allowed = dirDeptId.value !== null ? (deptSubtreeMap.value.get(dirDeptId.value) || new Set([dirDeptId.value])) : null
  return dirMembers.value.filter(m => {
    if (!dirInactive.value && !isWxActive(m)) return false
    if (dirStatus.value === 'unbound' && m.provisioned) return false
    if (dirStatus.value === 'bound' && !m.provisioned) return false
    if (allowed) {
      const ds = m.dept_ids || []
      if (!ds.some(id => allowed.has(id))) return false
    }
    if (kw) {
      const hay = [m.name, m.emp_no, m.userid, m.position, m.email, m.username].filter(Boolean).join(' ').toLowerCase()
      if (!hay.includes(kw)) return false
    }
    return true
  })
})

const filteredPickMembers = computed(() => {
  const kw = pickFilter.value.trim().toLowerCase()
  return dirMembers.value.filter(m => {
    if (m.provisioned || !isWxActive(m)) return false
    if (!kw) return true
    const hay = [m.name, m.emp_no, m.userid, m.position].filter(Boolean).join(' ').toLowerCase()
    return hay.includes(kw)
  }).slice(0, 80)
})

function onPickFilter(val) {
  pickFilter.value = val || ''
}

async function onPickVisible(visible) {
  if (visible && wx.value.configured && !dirLoaded.value) {
    await loadDir()
  }
}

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

function resetForm(init) {
  Object.keys(f).forEach(k => delete f[k])
  Object.assign(f, init)
  pickWxUid.value = ''
  pickFilter.value = ''
  pickedLeaderHint.value = ''
}

function openNew() {
  resetForm({ username: '', name: '', title: '', emp_no: '', wecom_userid: '', roles: ['USER'], active: true, manager_id: null, password: '' })
  dlg.value = true
  if (wx.value.configured && !dirLoaded.value) loadDir()
}

function applyMemberToForm(m) {
  if (!m) {
    pickedLeaderHint.value = ''
    return
  }
  if (!f.id) {
    f.username = m.suggested_username || m.emp_no || m.userid
    f.name = m.name || ''
  } else if (!f.name) {
    f.name = m.name || ''
  }
  if (m.position) f.title = m.position
  if (m.emp_no) f.emp_no = m.emp_no
  f.wecom_userid = m.userid
  if (m.direct_leader_user_id && m.direct_leader_user_id !== f.id) {
    f.manager_id = m.direct_leader_user_id
    pickedLeaderHint.value = ''
  } else {
    if (!f.id) f.manager_id = null
    pickedLeaderHint.value = m.direct_leader_name || ''
  }
}

function applyWeComPick(uid) {
  if (!uid) {
    pickedLeaderHint.value = ''
    return
  }
  const m = dirMembers.value.find(x => x.userid === uid)
  applyMemberToForm(m)
}

function openProvisionSingle(m) {
  resetForm({ username: '', name: '', title: '', emp_no: '', wecom_userid: '', roles: ['USER'], active: true, manager_id: null, password: '', _fromWeCom: true })
  pickWxUid.value = m.userid
  applyMemberToForm(m)
  dlg.value = true
}

function edit(u) {
  resetForm({ ...u, roles: [...u.roles], password: '' })
  dlg.value = true
  if (wx.value.configured && !u.wecom_userid && !dirLoaded.value) loadDir()
}

async function editByUserId(uid) {
  let target = all.value.find(u => u.id === uid) || rows.value.find(u => u.id === uid)
  if (!target) {
    const everyone = await api.get('/api/users?include_inactive=true')
    target = everyone.find(u => u.id === uid)
  }
  if (!target) {
    ElMessage.warning('未找到对应系统账号，请刷新页面重试')
    return
  }
  edit(target)
}

async function save() {
  const body = {
    username: f.username,
    name: f.name,
    title: f.title,
    emp_no: f.emp_no,
    manager_id: f.manager_id || null,
    roles: f.roles,
    password: f.password || null,
    active: f.active,
    wecom_userid: f.wecom_userid || null
  }
  if (f.id) await api.put(`/api/users/${f.id}`, body)
  else await api.post('/api/users', body)
  if (f.id && f.id === store.user?.id) setUser(await api.get('/api/auth/me'))
  ElMessage.success(f.id ? '已保存' : '账号已创建')
  dlg.value = false
  await load()
  if (wx.value.configured) {
    await refreshWxStatus()
    if (dirOpen.value || dirLoaded.value) await loadDir()
  }
}

function openBatchDialog() {
  if (!dirSelected.value.length) return
  batchForm.roles = ['USER']
  batchForm.password = ''
  batchDlg.value = true
}

async function submitBatch() {
  if (!dirSelected.value.length) return
  batchSaving.value = true
  try {
    const r = await api.post('/api/admin/wecom/provision', {
      userids: dirSelected.value.map(m => m.userid),
      roles: batchForm.roles,
      password: batchForm.password || null
    })
    const linked = r.linked_subordinates ? `，自动回连 ${r.linked_subordinates} 名下属上级` : ''
    ElMessage.success(`已开通 ${r.created} 个账号${linked}（初始密码 ${r.initial_password}）`)
    batchDlg.value = false
    clearDirSelection()
    await load()
    await refreshWxStatus()
    await loadDir()
  } finally {
    batchSaving.value = false
  }
}

async function toggleActive(u) {
  const next = !u.active
  try {
    await ElMessageBox.confirm(
      next ? `确认重新启用账号「${u.name}（${u.username}）」？` : `确认停用账号「${u.name}（${u.username}）」？停用后该账号将无法登录。`,
      next ? '启用账号' : '停用账号',
      { type: next ? 'info' : 'warning' }
    )
  } catch { return }
  await api.post(`/api/users/${u.id}/active`, { active: next })
  ElMessage.success(next ? '已启用' : '已停用')
  await load()
  if (dirLoaded.value) await loadDir()
}

async function remove(u) {
  try {
    await ElMessageBox.confirm(
      `确认删除账号「${u.name}（${u.username}）」？删除后无法恢复；如该账号已有业务记录，请改用「停用」。`,
      '删除账号',
      { type: 'warning', confirmButtonText: '确认删除' }
    )
  } catch { return }
  await api.del(`/api/users/${u.id}`)
  ElMessage.success('已删除')
  if (dlg.value && f.id === u.id) dlg.value = false
  await load()
  if (wx.value.configured) {
    await refreshWxStatus()
    if (dirLoaded.value) await loadDir()
  }
}

async function batchRemove() {
  if (!selectedUsers.value.length) return
  try {
    await ElMessageBox.confirm(
      `确认批量删除已勾选的 ${selectedUsers.value.length} 个账号？删除后无法恢复；已有业务记录的账号会自动跳过。`,
      '批量删除账号',
      { type: 'warning', confirmButtonText: '确认删除' }
    )
  } catch { return }
  batchDeleting.value = true
  try {
    const r = await api.post('/api/users/batch-delete', { ids: selectedUsers.value.map(u => u.id) })
    const skipMsg = r.skipped?.length ? `，跳过 ${r.skipped.length} 个（已有业务记录或当前账号）` : ''
    ElMessage({ type: r.skipped?.length ? 'warning' : 'success', message: `已删除 ${r.deleted} 个账号${skipMsg}`, duration: r.skipped?.length ? 5000 : 3000 })
    await load()
    if (wx.value.configured) {
      await refreshWxStatus()
      if (dirLoaded.value) await loadDir()
    }
  } finally {
    batchDeleting.value = false
  }
}

async function clearance() {
  const r = await api.get(`/api/users/${f.id}/clearance`)
  const detail = [r.text, r.lines.length ? '未清零的行：' + r.lines.map(l => l.code + '（' + l.balance + '）').join('、') : ''].filter(Boolean).join('。')
  ElMessageBox.alert(r.clear ? '名下无结存、无待确认转交、无未开完单的申请，可以办理离职 / 调岗。' : detail, '离职检查')
}

async function doImport({ file }) {
  const r = await api.upload('/api/users/import', file)
  ElMessage.success(`新建 ${r.created} 个账号，初始密码 ${r.initial_password}`)
  await load()
  if (wx.value.configured) {
    await refreshWxStatus()
    if (dirLoaded.value) await loadDir()
  }
}

async function syncContacts(reloadDirectory = false) {
  syncing.value = true
  try {
    const r = await api.post('/api/admin/wecom/sync-contacts')
    if (r.scope_empty) {
      ElMessage({
        type: 'warning',
        message: '企微自建应用的「可见范围」为空：请先在企微管理后台设置应用的可见部门或人员后再同步',
        duration: 6000
      })
    } else {
      const extra = [
        r.blocked ? `${r.blocked} 人离职但名下有结存，已通知直属上级` : '',
        r.skipped ? `${r.skipped} 人无权读取（请检查企微应用可见范围）` : ''
      ].filter(Boolean).join('；')
      const dirPart = `拉取 ${r.depts ?? 0} 个部门、${r.members ?? 0} 名成员（仅更新目录缓存，未自动建号）`
      const checkPart = `核对已开通 ${r.checked ?? 0} 人（绑定 ${r.bound ?? 0}，更新 ${r.updated ?? 0}，停用 ${r.deactivated ?? 0}）`
      const msg = `同步完成：${dirPart}；${checkPart}` + (extra ? `；${extra}` : '')
      ElMessage({ type: r.skipped || r.blocked ? 'warning' : 'success', message: msg, duration: r.skipped || r.blocked ? 6000 : 4000 })
    }
    await refreshWxStatus()
    await load()
    if (reloadDirectory || dirOpen.value || dirLoaded.value) await loadDir()
  } finally {
    syncing.value = false
  }
}

useRefresh(load, async () => {
  roles.value = await api.get('/api/roles')
  await refreshWxStatus()
  await load()
})
</script>

<style scoped>
.wx-hint {
  margin-top: 4px;
  font-size: 12px;
  color: #b46a00;
  line-height: 1.5;
}
.wx-drawer-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  width: 100%;
  padding-right: 12px;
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
  width: 248px;
  flex-shrink: 0;
  border-right: 1px solid var(--line);
  padding: 8px 6px;
  overflow-y: auto;
  background: #fafbfd;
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
.wx-table-pane {
  flex: 1;
  min-width: 0;
  overflow: hidden;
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
.wx-batch-list {
  max-height: 150px;
  overflow-y: auto;
  padding: 8px;
  background: #fafbfd;
  border: 1px solid var(--line);
  border-radius: 6px;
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
