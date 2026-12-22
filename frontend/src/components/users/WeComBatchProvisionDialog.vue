<template>
  <el-dialog
    :model-value="modelValue"
    :title="result ? $t('users.wxBatchResult') : '批量开通所选企微成员'"
    width="540px"
    @update:model-value="$emit('update:modelValue', $event)"
  >
    <template v-if="result">
      <el-alert
        type="warning"
        show-icon
        :closable="false"
        :title="$t('users.wxBatchTotals', { created: result.created, skipped: result.skipped })"
      />
      <p v-if="result.linked_subordinates" class="muted">
        {{ $t('users.wxBatchLinked', { count: result.linked_subordinates }) }}
      </p>
      <ul class="wx-skipped">
        <li v-for="(item, i) in result.skipped_details" :key="i">
          <strong>{{ item.name || item.userid }}</strong>
          <span v-if="item.name" class="mono muted">{{ item.userid }}</span>
          <div>{{ $t('users.wxSkip.' + item.code) }}</div>
        </li>
      </ul>
    </template>
    <template v-else>
      <div class="wx-batch-list">
        <el-tag v-for="m in members" :key="m.userid" size="small" style="margin: 0 6px 6px 0">
          {{ m.name }}（账号：{{ m.suggested_username }}）
        </el-tag>
      </div>
      <div class="muted" style="margin: 8px 0 14px">
        系统将自动带入工号、岗位、企微 UserID；直属上级若已开通或在本次同批开通，将自动关联上下级关系（也可稍后在用户列表调整）。
      </div>
      <el-form label-width="96px">
        <el-form-item label="统一岗位角色">
          <el-checkbox-group v-model="form.roles">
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
        <el-form-item label="统一初始密码">
          <el-input v-model="form.password" placeholder="留空则按各人工号生成 adt#+工号（企微内打开免密登录）" />
        </el-form-item>
      </el-form>
      <el-alert
        v-if="members.length > 5 && form.roles.some(r => r !== 'USER')"
        type="warning"
        show-icon
        :closable="false"
        style="margin-top: 4px"
        title="已勾选业务执行/管理岗位：批量授予多人后，待开单、审核、对账或关账待办会同时推送给该岗位下的全部成员。普通领料人员仅需保留默认的「申请人」，专员/管理员请开通后再单独授权。"
      />
    </template>
    <template #footer>
      <el-button v-if="result" type="primary" @click="$emit('update:modelValue', false)">{{ $t('users.wxBatchClose') }}</el-button>
      <template v-else>
        <el-button @click="$emit('update:modelValue', false)">取消</el-button>
        <el-button type="primary" :loading="saving" @click="submit">确认开通（{{ members.length }} 人）</el-button>
      </template>
    </template>
  </el-dialog>
</template>

<script setup>
import { reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { provisionWeComMembers } from '../../apis/wecom'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  members: { type: Array, default: () => [] },
  roles: { type: Array, default: () => [] }
})

const emit = defineEmits(['update:modelValue', 'done'])

const saving = ref(false)
const result = ref(null)
const form = reactive({ roles: ['USER'], password: '' })

watch(() => props.modelValue, open => {
  if (!open) return
  result.value = null
  form.roles = ['USER']
  form.password = ''
})

async function submit() {
  if (!props.members.length) return
  saving.value = true
  try {
    const r = await provisionWeComMembers({
      userids: props.members.map(m => m.userid),
      roles: form.roles,
      password: form.password || null
    })
    if (r.skipped) {
      result.value = r
    } else {
      const linked = r.linked_subordinates ? `，自动回连 ${r.linked_subordinates} 名下属上级` : ''
      ElMessage.success(`已开通 ${r.created} 个账号${linked}（初始密码 ${r.initial_password}）`)
      emit('update:modelValue', false)
    }
    emit('done')
  } finally {
    saving.value = false
  }
}
</script>

<style scoped>
.wx-skipped {
  max-height: 280px;
  overflow-y: auto;
  list-style: none;
  margin: 10px 0 0;
  padding: 0;
}
.wx-skipped li {
  padding: 10px 4px;
  border-bottom: 1px solid var(--line);
  overflow-wrap: anywhere;
  line-height: 1.6;
}
.wx-skipped .mono {
  margin-left: 8px;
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
