<template>
  <div>
    <div class="page-head">
      <div class="head-title">
        <h2>账号权限</h2>
        <span class="sub">通讯录职务仅供展示。授权岗位可多选，直属上级按汇报关系审核下属申请。</span>
      </div>
      <div class="head-actions">
        <el-dropdown v-if="wx.configured" split-button :disabled="syncing || syncingDepts" @click="syncContacts()" @command="onWxSyncCmd">
          {{ syncing ? '同步中…' : '同步企微通讯录' }}
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item command="scope">设置同步范围（选择部门节点）…</el-dropdown-item>
              <el-dropdown-item command="depts">仅同步部门树（不拉成员）</el-dropdown-item>
              <el-dropdown-item command="bound">{{ $t('wx.boundOnly') }}</el-dropdown-item>
              <el-dropdown-item v-if="wx.scope?.effective_source === 'agent_scope'" command="force" divided>同步全部可见范围（慎用）</el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
        <el-button v-if="wx.configured" type="primary" plain @click="openDir">
          <el-icon><UserFilled /></el-icon>从企微开通{{ wx.unbound_count ? `（${wx.unbound_count}）` : '' }}
        </el-button>
        <el-button type="primary" @click="openNew"><el-icon><Plus /></el-icon>新建账号</el-button>
      </div>
    </div>

    <div v-if="wx.configured" class="sync-bar">
      <el-tag size="small" type="success" effect="plain">企微已启用</el-tag>
      <b class="wx-scope" :title="wxScopeSummary">{{ wxScopeSummary }}</b>
      <span class="muted">部门缓存 {{ wx.dept_count ?? 0 }}</span>
      <span class="muted">已拉成员 {{ wx.synced_dept_count ?? 0 }} 部门 / {{ wx.member_count ?? 0 }} 人</span>
      <span class="muted">待开通 <b>{{ wx.unbound_count ?? 0 }}</b> 人</span>
      <span class="grow" />
      <el-button v-if="wx.candidate_user_ids?.length" size="small" type="warning" plain @click="openBindings">
        {{ $t('wx.candidates', { n: wx.candidate_user_ids.length }) }}
      </el-button>
      <el-button size="small" type="primary" plain @click="openHistory">{{ $t('wx.history') }}</el-button>
      <el-button size="small" link type="primary" @click="openScopeDlg">设置同步范围</el-button>
      <div class="wx-last">
        <span>{{ $t('wx.directoryTime') }}　{{ wx.sync_times?.directory_at || '—' }}</span>
        <span>{{ $t('wx.accountTime') }}　{{ wx.sync_times?.checked_at || wx.last_run_at || '—' }}</span>
        <span v-if="wx.last_result" class="wx-counts">{{ resultText(wx.last_result) }}</span>
      </div>
    </div>
    <template v-if="wx.configured">
      <el-alert v-for="note in warnings" :key="note" class="wx-notice" :title="note" type="warning" show-icon :closable="false" />
      <WeComBindingDialog v-model="bindingDlg" :users="all" :members="dirMembers" @bound="afterUserChange(true)" />
      <WeComSyncReport v-model="reportDlg" :status="wx" />
    </template>

    <div class="filter-bar">
      <el-select v-model="roleFilter" clearable placeholder="按岗位角色筛选" style="width: 160px" @change="clearUserSelection">
        <el-option v-for="r in roles" :key="r.code" :value="r.code" :label="r.name" />
      </el-select>
      <el-input v-model="q" placeholder="搜索姓名 / 账号 / 工号" clearable style="width: 220px" @change="load" />
      <el-checkbox v-model="inactive" @change="load">含已停用</el-checkbox>
      <span class="grow" />
      <span class="muted">共 <b>{{ filteredRows.length }}</b> 个账号</span>
    </div>

    <div v-if="selectedUsers.length" class="batch-bar">
      <span>已选择 <b>{{ selectedUsers.length }}</b> 个账号</span>
      <span class="grow" />
      <el-button size="small" @click="clearUserSelection">取消选择</el-button>
      <el-button type="primary" size="small" @click="openBatchRoles">批量修改角色</el-button>
      <el-button type="danger" size="small" :loading="batchDeleting" @click="batchRemove">批量删除所选账号</el-button>
    </div>

    <div class="table-card">
      <el-table ref="userTableRef" :data="filteredRows" row-key="id" @row-click="onUserRowClick" @selection-change="onUserSelection">
        <el-table-column type="selection" width="44" :selectable="row => row.id !== store.user?.id" />
        <el-table-column prop="name" label="姓名" width="100">
          <template #default="{ row }"><b>{{ row.name }}</b></template>
        </el-table-column>
        <el-table-column prop="username" label="账号" width="130">
          <template #default="{ row }"><span class="mono">{{ row.username }}</span></template>
        </el-table-column>
        <el-table-column prop="emp_no" label="工号" width="96">
          <template #default="{ row }"><span class="mono muted">{{ row.emp_no || '—' }}</span></template>
        </el-table-column>
        <el-table-column prop="title" label="通讯录职务" min-width="130" show-overflow-tooltip>
          <template #default="{ row }">{{ row.title || '—' }}</template>
        </el-table-column>
        <el-table-column prop="manager_name" label="直属上级" width="100">
          <template #default="{ row }">{{ row.manager_name || '—' }}</template>
        </el-table-column>
        <el-table-column prop="wecom_userid" label="企微账号" width="130" show-overflow-tooltip>
          <template #default="{ row }"><span class="mono muted">{{ row.wecom_userid || '—' }}</span></template>
        </el-table-column>
        <el-table-column label="授权岗位" min-width="180">
          <template #default="{ row }">
            <div class="tag-group">
              <el-tag v-for="r in row.role_names" :key="r" size="small" effect="plain">{{ r }}</el-tag>
              <el-tag v-if="row.is_manager" size="small" type="success" effect="plain">直属上级</el-tag>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="110">
          <template #default="{ row }">
            <div class="tag-group">
              <el-tag v-if="!row.active" type="info" size="small">停用</el-tag>
              <el-tag v-if="row.frozen" type="danger" size="small">冻结</el-tag>
              <el-tooltip v-if="row.active && pendingIds.has(row.id)" content="原岗位权限已暂停，仅可处理本人未结事项">
                <el-tag type="warning" size="small">{{ $t('wx.blocked') }}</el-tag>
              </el-tooltip>
              <el-tag v-else-if="row.active && !row.frozen" type="success" effect="plain" size="small">正常</el-tag>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="160" fixed="right">
          <template #default="{ row }">
            <el-button size="small" link type="primary" @click.stop="edit(row)">修改</el-button>
            <template v-if="row.id !== store.user?.id">
              <el-button size="small" link :type="row.active ? 'warning' : 'success'" @click.stop="toggleActive(row)">{{ row.active ? '停用' : '启用' }}</el-button>
              <el-button size="small" link type="danger" @click.stop="remove(row)">删除</el-button>
            </template>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <div v-if="!wx.configured" class="muted" style="margin-top: 8px">未配置企业微信：使用账号密码登录，通知仅在站内待办展示。</div>

    <UserFormDialog
      v-model="dlg"
      :initial="formSeed"
      :pick-member="pickSeed"
      :all-users="all"
      :pending-ids="pendingIds"
      :roles="roles"
      :wx-configured="!!wx.configured"
      :dir-members="dirMembers"
      :dir-loaded="dirLoaded"
      :current-user-id="store.user?.id || null"
      @request-dir="loadDir"
      @saved="afterUserChange"
      @delete="remove"
    />

    <WeComDirectoryDrawer
      v-model="dirOpen"
      :roles="roles"
      :depts="dirDepts"
      :members="dirMembers"
      :total-members="dirTotal"
      :unbound-total="dirUnboundTotal"
      :last-run-at="dirLastRun"
      :loading="dirLoading"
      :syncing="syncing"
      :syncing-depts="syncingDepts"
      :syncing-node="syncingNode"
      @reload="({ includeInactive }) => { dirInactive = includeInactive; loadDir() }"
      @open-scope="openScopeDlg"
      @sync-depts="syncDeptsOnly"
      @sync-scope="syncContacts({ reloadDirectory: true })"
      @sync-node="onSyncNode"
      @provision-single="openProvisionSingle"
      @edit-user="editByUserId"
      @provisioned="afterUserChange(true)"
    />

    <WeComScopeDialog
      v-model="scopeDlg"
      :depts="dirDepts"
      :dept-names-fallback="wx.scope?.dept_names || {}"
      :fallback-scope="formatScopeSummary(wx.scope, t, true)"
      :syncing="syncing"
      :syncing-depts="syncingDepts"
      @sync-depts="syncDeptsOnly(true)"
      @saved="onScopeSaved"
    />

    <el-dialog v-model="batchRoleDlg" title="批量修改岗位角色" width="540px">
      <div class="muted" style="margin-bottom: 10px">
        将把已选择的 <b>{{ selectedUsers.length }}</b> 个账号的岗位角色统一替换为下方勾选项（普通研发人员仅需保留默认的「申请人」即可）。
      </div>
      <HandoverPreview v-if="batchRoleDlg" :ids="selectedUsers.map(u => u.id)" />
      <el-form label-width="96px">
        <el-form-item label="统一岗位角色">
          <el-checkbox-group v-model="batchRoleCodes">
            <el-tooltip
              v-for="r in roles"
              :key="r.code"
              :content="r.desc || r.name"
              placement="top"
              :disabled="!r.desc"
            >
              <el-checkbox :value="r.code" :disabled="r.code === 'USER'">{{ r.name }}</el-checkbox>
            </el-tooltip>
          </el-checkbox-group>
        </el-form-item>
      </el-form>
      <el-alert
        v-if="selectedUsers.length > 5 && batchRoleCodes.some(r => r !== 'USER')"
        type="warning"
        show-icon
        :closable="false"
        title="多人将获得所选岗位权限。待办按业务归属、接单和经手情况分派，请核对授权范围。"
      />
      <template #footer>
        <el-button @click="batchRoleDlg = false">取消</el-button>
        <el-button type="primary" :loading="batchRoleSaving" @click="submitBatchRoles">
          确认修改（{{ selectedUsers.length }} 人）
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, h, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  batchDeleteUsers,
  batchUpdateUserRoles,
  deleteUser,
  listAllUsers,
  listRoles,
  listUsers,
  setUserActive
} from '../apis/users'
import {
  getWeComDirectory,
  getWeComStatus,
  syncWeComContacts,
  syncWeComDepts
} from '../apis/wecom'
import UserFormDialog from '../components/users/UserFormDialog.vue'
import HandoverPreview from '../components/users/HandoverPreview.vue'
import WeComDirectoryDrawer from '../components/users/WeComDirectoryDrawer.vue'
import WeComScopeDialog from '../components/users/WeComScopeDialog.vue'
import WeComBindingDialog from '../components/users/WeComBindingDialog.vue'
import WeComSyncReport from '../components/users/WeComSyncReport.vue'
import { formatScopeSummary, syncSummary } from '../components/users/wecomTree'
import { t } from '../i18n'
import { store } from '../store'
import { useRefresh } from '../useRefresh'

const rows = ref([])
const all = ref([])
const roles = ref([])
const q = ref('')
const roleFilter = ref('')
const inactive = ref(false)
const userTableRef = ref(null)
const selectedUsers = ref([])
const batchDeleting = ref(false)
const batchRoleDlg = ref(false)
const batchRoleCodes = ref(['USER'])
const batchRoleSaving = ref(false)

const filteredRows = computed(() => (
  roleFilter.value ? rows.value.filter(u => (u.roles || []).includes(roleFilter.value)) : rows.value
))

const dlg = ref(false)
const formSeed = ref({})
const pickSeed = ref(null)

const wx = ref({ configured: false })
const syncing = ref(false)
const syncingDepts = ref(false)
const syncingNode = ref(false)

const dirOpen = ref(false)
const dirLoading = ref(false)
const dirLoaded = ref(false)
const dirInactive = ref(false)
const dirDepts = ref([])
const dirMembers = ref([])
const dirTotal = ref(0)
const dirUnboundTotal = ref(0)
const dirLastRun = ref(null)
const scopeDlg = ref(false)

const wxScopeSummary = computed(() => formatScopeSummary(wx.value?.scope, t))
const bindingDlg = ref(false)
const reportDlg = ref(false)
const pendingIds = computed(() => new Set(wx.value.offboard_pending_ids || []))
const resultText = r => syncSummary(r, t)
const warnings = computed(() => {
  const s = wx.value
  const notes = []
  if (s.admin_guard?.needs_handover) notes.push(t(s.admin_guard.active_count ? 'wx.soleAdmin' : 'wx.noAdmin'))
  if (s.directory_stale?.reason) notes.push(t('wx.preserve', { reason: s.directory_stale.reason }))
  const faults = Object.values(s.sync_times?.failures || {}).filter(f => f.error !== s.directory_stale?.reason)
    .sort((a, b) => a.at.localeCompare(b.at))
  if (faults.length) notes.push(t('wx.failed', { time: faults.at(-1).at, error: faults.at(-1).error }))
  if (s.last_result?.unrouted) notes.push(t('wx.unrouted', { n: s.last_result.unrouted }))
  return notes
})

async function openBindings() {
  await Promise.all([load(), loadDir()])
  bindingDlg.value = true
}

async function openHistory() {
  await refreshWxStatus()
  reportDlg.value = true
}

async function load() {
  rows.value = await listUsers({ q: q.value, includeInactive: inactive.value })
  all.value = await listAllUsers()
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
  wx.value = await getWeComStatus()
}

async function loadDir() {
  if (!wx.value.configured) return
  dirLoading.value = true
  try {
    const r = await getWeComDirectory({ includeInactive: dirInactive.value })
    dirDepts.value = r.depts || []
    dirMembers.value = r.members || []
    dirTotal.value = r.total_members ?? 0
    dirUnboundTotal.value = r.unbound_total ?? 0
    dirLastRun.value = r.last_run_at || null
    dirLoaded.value = true
  } finally {
    dirLoading.value = false
  }
}

async function afterUserChange(forceDir = false) {
  await load()
  if (wx.value.configured) {
    await refreshWxStatus()
    if (forceDir || dirOpen.value || dirLoaded.value) await loadDir()
  }
}

async function openDir() {
  dirOpen.value = true
  await loadDir()
}

function openNew() {
  pickSeed.value = null
  formSeed.value = { username: '', name: '', title: '', emp_no: '', wecom_userid: '', roles: ['USER'], active: true, manager_id: null, password: '' }
  dlg.value = true
  if (wx.value.configured && !dirLoaded.value) loadDir()
}

function openProvisionSingle(m) {
  pickSeed.value = m
  formSeed.value = { username: '', name: '', title: '', emp_no: '', wecom_userid: '', roles: ['USER'], active: true, manager_id: null, password: '', _fromWeCom: true }
  dlg.value = true
}

function edit(u) {
  pickSeed.value = null
  formSeed.value = { ...u, roles: [...u.roles], password: '' }
  dlg.value = true
  if (wx.value.configured && !u.wecom_userid && !dirLoaded.value) loadDir()
}

async function editByUserId(uid) {
  let target = all.value.find(u => u.id === uid) || rows.value.find(u => u.id === uid)
  if (!target) {
    const everyone = await listUsers({ includeInactive: true })
    target = everyone.find(u => u.id === uid)
  }
  if (!target) {
    ElMessage.warning('未找到对应系统账号，请刷新页面重试')
    return
  }
  edit(target)
}

async function toggleActive(u) {
  const next = !u.active
  try {
    await ElMessageBox.confirm(
      next ? `确认重新启用账号「${u.name}（${u.username}）」？` : h('div', [
        h(HandoverPreview, { ids: [u.id] }),
        `确认停用账号「${u.name}（${u.username}）」？停用后该账号将无法登录。`
      ]),
      next ? '启用账号' : '停用账号',
      { type: next ? 'info' : 'warning' }
    )
  } catch { return }
  await setUserActive(u.id, next)
  ElMessage.success(next ? '已启用' : '已停用')
  await afterUserChange()
}

async function remove(u) {
  try {
    await ElMessageBox.confirm(
      `确认删除账号「${u.name}（${u.username}）」？删除后无法恢复；如该账号已有业务记录，请改用「停用」。`,
      '删除账号',
      { type: 'warning', confirmButtonText: '确认删除' }
    )
  } catch { return }
  await deleteUser(u.id)
  ElMessage.success('已删除')
  if (dlg.value && formSeed.value?.id === u.id) dlg.value = false
  await afterUserChange()
}

function openBatchRoles() {
  if (!selectedUsers.value.length) return
  batchRoleCodes.value = ['USER']
  batchRoleDlg.value = true
}

async function submitBatchRoles() {
  if (!selectedUsers.value.length) return
  batchRoleSaving.value = true
  try {
    const r = await batchUpdateUserRoles(selectedUsers.value.map(u => u.id), batchRoleCodes.value)
    const skipMsg = r.skipped?.length ? `，跳过 ${r.skipped.length} 个` : ''
    ElMessage.success(`已更新 ${r.updated} 个账号的岗位角色${skipMsg}`)
    batchRoleDlg.value = false
    await afterUserChange()
  } finally {
    batchRoleSaving.value = false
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
    const r = await batchDeleteUsers(selectedUsers.value.map(u => u.id))
    const skipMsg = r.skipped?.length ? `，跳过 ${r.skipped.length} 个（已有业务记录或当前账号）` : ''
    ElMessage({ type: r.skipped?.length ? 'warning' : 'success', message: `已删除 ${r.deleted} 个账号${skipMsg}`, duration: r.skipped?.length ? 5000 : 3000 })
    await afterUserChange()
  } finally {
    batchDeleting.value = false
  }
}

async function openScopeDlg() {
  if (!dirLoaded.value || dirDepts.value.length === 0) await loadDir()
  scopeDlg.value = true
}

async function syncDeptsOnly(openScopeAfter = false) {
  if (syncing.value || syncingDepts.value) return
  syncingDepts.value = true
  try {
    const r = await syncWeComDepts()
    if (r.scope_empty) {
      ElMessage.warning('企微自建应用的「可见范围」为空：请先在企微管理后台设置可见部门或人员')
    } else {
      ElMessage.success(`部门树已更新：共 ${r.depts ?? 0} 个部门（未拉取成员）`)
    }
    await loadDir()
    if (!scopeDlg.value && openScopeAfter && !r.scope_empty) {
      scopeDlg.value = true
    }
  } catch (error) {
    if (error.status !== 409) reportDlg.value = true
  } finally {
    syncingDepts.value = false
    await refreshWxStatus()
  }
}

async function onScopeSaved({ andSync }) {
  await refreshWxStatus()
  if (andSync) {
    await syncContacts({ reloadDirectory: true })
  } else if (dirOpen.value || dirLoaded.value) {
    await loadDir()
  }
}

async function onSyncNode({ deptId, includeChildren }) {
  syncingNode.value = true
  try {
    await syncContacts({ dept_ids: [deptId], include_children: includeChildren, reloadDirectory: true })
  } finally {
    syncingNode.value = false
  }
}

async function onWxSyncCmd(cmd) {
  if (cmd === 'scope') {
    await openScopeDlg()
  } else if (cmd === 'depts') {
    await syncDeptsOnly(false)
  } else if (cmd === 'bound') {
    await syncContacts({ only_bound_users: true })
  } else if (cmd === 'force') {
    await syncContacts({ force: true, reloadDirectory: true })
  }
}

async function confirmSync(options) {
  const id = options.dept_ids?.[0]
  const name = dirDepts.value.find(d => d.id === id)?.name || ('#' + id)
  const scope = id
    ? name + ' · ' + t(options.include_children ? 'wx.children' : 'wx.oneDept')
    : (options.only_bound_users ? t('wx.noDirectory') : wxScopeSummary.value)
  const lines = [
    t('wx.readScope', { scope }),
    t(id ? 'wx.checkPart' : 'wx.checkAll'),
    t('wx.impact')
  ]
  if (wx.value.admin_guard?.needs_handover) {
    lines.push(t(wx.value.admin_guard.active_count ? 'wx.soleAdmin' : 'wx.noAdmin'))
  }
  if (options.force) lines.push(t('wx.large'))
  try {
    await ElMessageBox.confirm(
      h('div', { style: { maxHeight: '56vh', overflowY: 'auto', overflowWrap: 'anywhere' } }, lines.map((line, i) => h('div', {
        style: { marginBottom: '8px', color: i > 1 ? 'var(--warn)' : 'var(--ink)' }
      }, line))), t('wx.confirmScope'),
      { confirmButtonText: t('wx.proceed'), cancelButtonText: t('wx.cancel'), type: 'warning' }
    )
    return true
  } catch { return false }
}

async function syncContacts(opts = {}) {
  const options = typeof opts === 'boolean' ? { reloadDirectory: opts } : (opts || {})
  if (syncing.value || syncingDepts.value) return
  syncing.value = true
  try {
    await refreshWxStatus()
    if (options.force && wx.value.scope?.effective_source !== 'agent_scope') {
      ElMessage.warning(t('wx.scopeChanged'))
      return
    }
    const revision = wx.value.scope?.revision
    if (!await confirmSync(options)) return
    const payload = {}
    if (!options.dept_ids?.length && !options.only_bound_users) payload.scope_revision = revision
    if (options.dept_ids?.length) payload.dept_ids = options.dept_ids
    if (options.include_children !== undefined) payload.include_children = options.include_children
    if (options.only_bound_users) payload.only_bound_users = true
    if (options.force) payload.force = true

    const r = await syncWeComContacts(payload)
    if (r.needs_scope_selection) {
      ElMessage({
        type: 'warning',
        message: `企微可见范围包含 ${r.depts ?? 0} 个部门，已先拉取部门树（未拉成员），请勾选需要同步的部门节点后再同步`,
        duration: 6000
      })
      await refreshWxStatus()
      await loadDir()
      scopeDlg.value = true
      return
    }
    await afterUserChange(options.reloadDirectory)
    reportDlg.value = true
  } catch (error) {
    // 失败时也重新读取任务状态，保留上一次成功的目录与账号摘要。
    await refreshWxStatus()
    if (dirOpen.value || dirLoaded.value) await loadDir()
    if (error.status !== 409) reportDlg.value = true
  } finally {
    syncing.value = false
  }
}

useRefresh(() => afterUserChange(), async () => {
  const [roleList] = await Promise.all([
    listRoles(),
    refreshWxStatus(),
    load()
  ])
  roles.value = roleList
})
</script>

<style scoped>
.wx-scope { max-width: min(40vw, 480px); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.wx-last {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  width: 100%;
  gap: 6px 20px;
  border-top: 1px solid var(--line-soft);
  padding-top: 8px;
  color: var(--ink2);
  font-variant-numeric: tabular-nums;
}
.wx-counts { color: var(--ink); }
.wx-notice { margin-bottom: 10px; }
.wx-status-line {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}
.wx-batch-bar {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 14px;
  background: #f0f6ff;
  border: 1px solid #c9dffb;
  border-radius: 8px;
  font-size: 13px;
}
.wx-batch-bar .grow {
  flex: 1;
}
</style>
