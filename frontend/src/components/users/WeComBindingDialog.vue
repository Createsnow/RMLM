<template>
  <el-dialog
    :model-value="modelValue"
    :title="t('wx.bind.title')"
    width="min(740px, 95vw)"
    :close-on-click-modal="false"
    :close-on-press-escape="!busy"
    :show-close="!busy"
    @update:model-value="$emit('update:modelValue', $event)"
  >
    <el-empty v-if="!account || !member" :description="t('wx.bind.empty')" :image-size="80" />
    <template v-else>
      <el-alert :title="notice" :type="blocked || missing ? 'warning' : 'info'" show-icon :closable="false" />
      <div class="compare">
        <section>
          <header>{{ t('wx.bind.account') }} <span class="muted">({{ candidates.length }})</span></header>
          <el-select
            :model-value="account.id"
            :aria-label="t('wx.bind.account')"
            filterable
            :disabled="busy"
            @change="selectAccount"
          >
            <el-option
              v-for="u in candidates" :key="u.id" :value="u.id"
              :label="[u.name, u.username, u.emp_no !== u.username && u.emp_no].filter(Boolean).join(' · ')"
            />
          </el-select>
          <dl>
            <dt>{{ t('wx.bind.name') }}</dt><dd>{{ account.name }}</dd>
            <dt>{{ t('wx.bind.employee') }}</dt><dd :class="{ conflict }">{{ account.emp_no || '—' }}</dd>
            <dt>{{ t('wx.bind.position') }}</dt><dd>{{ account.title || '—' }}</dd>
            <dt>{{ t('wx.bind.userid') }}</dt><dd>{{ t('wx.bind.unbound') }}</dd>
            <dt>{{ t('wx.bind.manager') }}</dt><dd>{{ account.manager_name || '—' }}</dd>
          </dl>
        </section>
        <section>
          <header>{{ t('wx.bind.member') }} <span class="muted">({{ matches.length }})</span></header>
          <el-select
            :model-value="member.userid"
            :aria-label="t('wx.bind.member')"
            filterable
            :disabled="busy"
            @change="memberId = $event"
          >
            <el-option
              v-for="m in matches" :key="m.userid" :value="m.userid"
              :label="[m.name, m.userid, m.emp_no, ...m.dept_names || []].filter(Boolean).join(' · ')"
            />
          </el-select>
          <dl>
            <dt>{{ t('wx.bind.name') }}</dt><dd>{{ member.name }}</dd>
            <dt>{{ t('wx.bind.employee') }}</dt><dd :class="{ conflict }">{{ member.emp_no || '—' }}</dd>
            <dt>{{ t('wx.bind.position') }}</dt><dd>{{ member.position || '—' }}</dd>
            <dt>{{ t('wx.bind.userid') }}</dt><dd class="mono">{{ member.userid }}</dd>
            <dt>{{ t('wx.bind.department') }}</dt><dd>{{ member.dept_names?.join(' / ') || '—' }}</dd>
          </dl>
        </section>
      </div>
      <div class="roles">
        <span class="muted">{{ t('wx.bind.roles') }}</span>
        <el-tag v-for="role in roles" :key="role" size="small" effect="plain">{{ role }}</el-tag>
      </div>
      <p class="muted">{{ t('wx.bind.impact') }}</p>
      <el-checkbox v-if="!blocked && missing" v-model="verified" :disabled="busy">{{ t('wx.bind.verify') }}</el-checkbox>
    </template>
    <template #footer>
      <el-button :disabled="busy" @click="$emit('update:modelValue', false)">{{ t('common.cancel') }}</el-button>
      <el-button v-if="account && member" type="primary" :loading="busy" :disabled="!canBind" @click="bind">
        {{ t('wx.bind.action') }}
      </el-button>
    </template>
  </el-dialog>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { confirmWeComBinding } from '../../apis/wecom'
import { t } from '../../i18n'
import { isWxActive } from './wecomTree'

const props = defineProps({
  modelValue: Boolean,
  users: { type: Array, default: () => [] },
  members: { type: Array, default: () => [] }
})
const emit = defineEmits(['update:modelValue', 'bound'])
const accountId = ref(null)
const memberId = ref(null)
const verified = ref(false)
const busy = ref(false)

const byName = computed(() => {
  const result = new Map()
  for (const m of props.members) {
    if (!m.name || m.provisioned || m.in_scope === false || !isWxActive(m)) continue
    if (!result.has(m.name)) result.set(m.name, [])
    result.get(m.name).push(m)
  }
  return result
})
const candidates = computed(() => props.users.filter(u => u.active && !u.wecom_userid && byName.value.has(u.name)))
const account = computed(() => candidates.value.find(u => u.id === accountId.value) || candidates.value[0])
const matches = computed(() => byName.value.get(account.value?.name) || [])
const member = computed(() => matches.value.find(m => m.userid === memberId.value) || matches.value[0])
const roles = computed(() => {
  const u = account.value
  const names = [...(u?.role_names || u?.roles || [])]
  if (u?.is_manager) names.push(t('wx.bind.manager'))
  return names
})

function selectAccount(id) {
  accountId.value = id
  memberId.value = null
  verified.value = false
}

watch(() => props.modelValue, open => {
  if (open) selectAccount(null)
})
watch([account, member], () => { verified.value = false })

const localNo = computed(() => account.value?.emp_no?.trim())
const remoteNo = computed(() => member.value?.emp_no?.trim())
const missing = computed(() => !localNo.value || !remoteNo.value)
const conflict = computed(() => !missing.value && localNo.value !== remoteNo.value)
const blocked = computed(() => !account.value || !member.value || member.value.stale || conflict.value)
const canBind = computed(() => !blocked.value && (!missing.value || verified.value))
const notice = computed(() => {
  if (member.value?.stale) return t('users.wxSkip.stale')
  if (conflict.value) return t('wx.bind.conflict')
  return t(missing.value ? 'wx.bind.missing' : 'wx.bind.match')
})

// 只提交被核对的标识和快照。角色、岗位、直属上级等均由原账号保留。
const selection = computed(() => {
  const u = account.value
  const m = member.value
  if (!u || !m) return null
  return {
    user_id: u.id, username: u.username, name: u.name, userid: m.userid,
    local_emp_no: u.emp_no ?? null, member_emp_no: m.emp_no ?? null
  }
})

async function bind() {
  if (busy.value || !canBind.value) return
  const body = selection.value
  busy.value = true
  try {
    const answer = await ElMessageBox.confirm(
      t('wx.bind.question', { ...body, roles: roles.value.join(' / ') }),
      t('wx.bind.confirm'),
      { type: 'warning', confirmButtonText: t('wx.bind.confirm'), cancelButtonText: t('common.cancel') }
    ).catch(() => null)
    if (answer !== 'confirm' || !props.modelValue) return
    if (!canBind.value || body !== selection.value) {
      ElMessage.warning(t('wx.bind.changed'))
      return
    }
    await confirmWeComBinding(body)
    ElMessage.success(t('wx.bind.success', body))
    emit('update:modelValue', false)
    emit('bound')
  } finally {
    busy.value = false
  }
}
</script>

<style scoped>
.compare {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  border: 1px solid var(--line);
  border-radius: 8px;
  overflow: hidden;
  color: var(--ink);
  font-size: 13px;
  margin: 12px 0;
}
section { padding: 0 14px 12px; }
section + section { border-left: 1px solid var(--line); }
header {
  margin: 0 -14px 10px;
  padding: 10px 14px;
  background: #f5f8fc;
  font-weight: 600;
}
dl {
  display: grid;
  grid-template-columns: minmax(64px, max-content) 1fr;
  gap: 8px 10px;
  line-height: 1.55;
  margin: 12px 0 0;
}
dt { color: var(--ink2); }
dd { margin: 0; overflow-wrap: anywhere; }
.conflict { font-weight: 700; color: var(--el-color-danger); }
.roles { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
p { margin: 8px 0 0; line-height: 1.6; }
.el-checkbox { max-width: 100%; height: auto; white-space: normal; margin-top: 10px; }
.el-checkbox :deep(.el-checkbox__label) { line-height: 1.5; }
@media (max-width: 620px) {
  .compare { grid-template-columns: minmax(0, 1fr); }
  section + section { border-left: none; border-top: 1px solid var(--line); }
}
</style>
