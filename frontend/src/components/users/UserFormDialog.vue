<template>
  <el-dialog
    :model-value="modelValue"
    :title="f.id ? '编辑账号' : (f._fromWeCom ? '从企微开通账号' : '新建账号')"
    width="min(620px, 96vw)"
    top="4vh"
    @update:model-value="$emit('update:modelValue', $event)"
  >
    <HandoverPreview v-if="modelValue && f.id" :ids="[f.id]" />
    <el-form label-width="100px">
      <el-form-item v-if="wxConfigured && (!f.id || !initial.wecom_userid)" label="从企微带入" :required="!!f._fromWeCom">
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
        <el-alert
          v-if="empConflict"
          type="warning"
          :closable="false"
          show-icon
          :title="$t('users.wxEmployeeMismatch', empConflict)"
          style="margin-top: 6px"
        />
      </el-form-item>
      <el-form-item label="账号" required>
        <el-input v-model="f.username" placeholder="系统登录账号（优先填工号或拼音）" />
      </el-form-item>
      <el-form-item label="姓名" required><el-input v-model="f.name" /></el-form-item>
      <el-form-item label="通讯录职务"><el-input v-model="f.title" placeholder="仅作展示，不授予权限" /></el-form-item>
      <el-form-item label="工号"><el-input v-model="f.emp_no" /></el-form-item>
      <el-form-item label="企微账号"><el-input v-model="f.wecom_userid" :readonly="!!pickWxUid" placeholder="企业微信 UserID，用于免密登录和消息推送" /></el-form-item>
      <el-form-item label="直属上级">
        <el-select v-model="f.manager_id" filterable clearable style="width: 100%">
          <el-option v-for="u in allUsers.filter(x => x.id !== f.id)" :key="u.id" :value="u.id"
            :disabled="pendingIds.has(u.id)" :label="`${u.name}（${u.username}）${pendingIds.has(u.id) ? ' · 待清零' : ''}`" />
        </el-select>
        <div v-if="pickedLeaderHint && !f.manager_id" class="wx-hint">
          企微直属上级为「{{ pickedLeaderHint }}」（尚未在本系统开通），待其开通后将自动关联；也可先在此手动指定。
        </div>
        <div class="muted">在岗直属上级优先主审。无合适上级时，系统先从审核人中选一人，再考虑系统管理员。</div>
      </el-form-item>
      <el-form-item label="授权岗位">
        <el-checkbox-group v-model="f.roles">
          <el-tooltip
            v-for="r in roles"
            :key="r.code"
            :content="r.desc || r.name"
            placement="top"
            :disabled="!r.desc"
          >
            <el-checkbox :value="r.code" :disabled="r.code === 'USER' || (f.id === currentUserId && r.code === 'ADMIN')">
              {{ r.name }}
            </el-checkbox>
          </el-tooltip>
        </el-checkbox-group>
        <div class="muted" style="line-height: 1.5; margin-top: 4px">
          可兼任多个岗位。审核直属下属的申请无需勾选审核人。审核人和管理员可处理获派申请，也可自审本人的领料及延期申请。关账复核员可复核本人发起的冲销。
        </div>
      </el-form-item>
      <el-form-item :label="f.id ? '重置密码' : '初始密码'">
        <el-input v-model="f.password" :placeholder="f.id ? '留空不改' : defaultPwPlaceholder" />
      </el-form-item>
      <el-form-item v-if="f.id" label="启用">
        <el-switch v-model="f.active" :disabled="f.id === currentUserId" />
        <span class="muted" style="margin-left: 8px">{{ f.id === currentUserId ? '不能停用当前登录账号' : '停用前名下结存必须清零（离职 / 调岗卡点）' }}</span>
      </el-form-item>
    </el-form>
    <template #footer>
      <el-button v-if="f.id && f.id !== currentUserId" type="danger" plain @click="$emit('delete', { ...f })">删除</el-button>
      <el-button v-if="f.id" @click="clearance">离职检查</el-button>
      <el-button type="primary" :loading="saving" :disabled="!canSave" @click="save">{{ f.id ? '保存' : '创建账号' }}</el-button>
    </template>
  </el-dialog>
</template>

<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { createUser, getMe, getUserClearance, updateUser } from '../../apis/users'
import { setUser } from '../../store'
import { isWxActive } from './wecomTree'
import HandoverPreview from './HandoverPreview.vue'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  initial: { type: Object, default: () => ({}) },
  pickMember: { type: Object, default: null },
  allUsers: { type: Array, default: () => [] },
  pendingIds: { type: Set, default: () => new Set() },
  roles: { type: Array, default: () => [] },
  wxConfigured: { type: Boolean, default: false },
  dirMembers: { type: Array, default: () => [] },
  dirLoaded: { type: Boolean, default: false },
  currentUserId: { type: Number, default: null }
})

const emit = defineEmits(['update:modelValue', 'saved', 'delete', 'request-dir'])

const f = reactive({})
const saving = ref(false)
const pickWxUid = ref('')
const pickFilter = ref('')
const pickedLeaderHint = ref('')
const empConflict = ref(null)
const canSave = computed(() => !empConflict.value && (!f._fromWeCom || !!pickWxUid.value))
let beforePick = null

const defaultPwPlaceholder = computed(() => {
  const emp = (f.emp_no || '').trim()
  if (emp) return `留空则为 adt#${emp}（企微内打开免密登录）`
  return '留空则为 adt#+工号（无工号则为 adt#+账号；企微内打开免密登录）'
})

const filteredPickMembers = computed(() => {
  const kw = pickFilter.value.trim().toLowerCase()
  return props.dirMembers.filter(m => {
    if (m.provisioned || m.stale || !isWxActive(m)) return false
    if (!kw) return true
    const hay = [m.name, m.emp_no, m.userid, m.position].filter(Boolean).join(' ').toLowerCase()
    return hay.includes(kw)
  }).slice(0, 80)
})

function resetForm(init) {
  Object.keys(f).forEach(k => delete f[k])
  Object.assign(f, init)
  pickWxUid.value = ''
  pickFilter.value = ''
  pickedLeaderHint.value = ''
  empConflict.value = null
  beforePick = null
}

function applyMemberToForm(m) {
  // 改选和清空都先还原首次点选前的资料，保留独立填写的角色、密码等。
  if (beforePick) Object.assign(f, beforePick)
  pickedLeaderHint.value = ''
  empConflict.value = null
  if (!m) {
    pickWxUid.value = ''
    beforePick = null
    return
  }
  if (!beforePick) {
    const fields = ['username', 'name', 'title', 'emp_no', 'wecom_userid', 'manager_id']
    beforePick = Object.fromEntries(fields.map(key => [key, f[key]]))
  }
  const local = (props.initial.emp_no || '').trim()
  const remote = (m.emp_no || '').trim()
  if (f.id && local && remote && local !== remote) {
    empConflict.value = { local, remote }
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
  } else {
    pickedLeaderHint.value = m.direct_leader_name || ''
  }
}

watch(() => props.modelValue, open => {
  if (!open) return
  resetForm({ ...(props.initial || {}), roles: [...(props.initial?.roles || ['USER'])] })
  if (props.pickMember) {
    pickWxUid.value = props.pickMember.userid
    applyMemberToForm(props.pickMember)
  }
})

function onPickFilter(val) {
  pickFilter.value = val || ''
}

function onPickVisible(visible) {
  if (visible && props.wxConfigured && !props.dirLoaded) {
    emit('request-dir')
  }
}

function applyWeComPick(uid) {
  applyMemberToForm(uid && props.dirMembers.find(x => x.userid === uid))
}

async function save() {
  if (!canSave.value) return
  saving.value = true
  try {
    const body = {
      username: f.username,
      name: f.name,
      title: f.title,
      emp_no: f.emp_no,
      manager_id: f.manager_id || null,
      roles: f.roles,
      password: f.password || null,
      active: f.active,
      wecom_userid: f.wecom_userid || null,
      directory_userid: pickWxUid.value || null
    }
    if (f.id) await updateUser(f.id, body)
    else await createUser(body)
    if (f.id && f.id === props.currentUserId) setUser(await getMe())
    ElMessage.success(f.id ? '已保存' : '账号已创建')
    emit('update:modelValue', false)
    emit('saved')
  } finally {
    saving.value = false
  }
}

async function clearance() {
  const r = await getUserClearance(f.id)
  const detail = [r.text, r.lines.length ? '未清零的行：' + r.lines.map(l => l.code + '（' + l.balance + '）').join('、') : ''].filter(Boolean).join('。')
  ElMessageBox.alert(r.clear ? '个人结存、转交及申请已清。请同时核对当前关联事项，交接未完接单。' : detail, '离职检查')
}
</script>

<style scoped>
.wx-hint {
  margin-top: 4px;
  font-size: 12px;
  color: #b46a00;
  line-height: 1.5;
}
</style>
