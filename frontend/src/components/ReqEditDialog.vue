<template>
  <el-dialog
    v-model="visible"
    :title="req ? `修改领料申请 · ${req.no}` : '修改领料申请'"
    width="720px"
    style="max-width: 94vw"
    destroy-on-close
  >
    <el-alert
      v-if="statusTip"
      :type="statusTip.type"
      :closable="false"
      show-icon
      style="margin-bottom: 12px"
      :title="statusTip.text"
    />
    <el-alert
      v-if="selfFrozen"
      type="error"
      :closable="false"
      show-icon
      style="margin-bottom: 12px"
      title="您因超期未处理已被冻结新领用，请先处理超期物料并联系直属上级解冻。"
    />
    <div v-if="req && req.user_id !== store.user?.id" class="muted" style="margin-bottom: 10px">
      使用人：{{ req.user }}
    </div>

    <el-form ref="formRef" :model="f" :rules="rules" label-position="top" :disabled="selfFrozen">
      <el-row :gutter="14">
        <el-col :md="10" :xs="24">
          <el-form-item label="项目（只能从 ERP 项目档案选择）" prop="project_id" required>
            <RemoteSelect
              v-model="f.project_id"
              kind="project"
              :initial-option="project"
              @picked="p => (project = p)"
            />
          </el-form-item>
        </el-col>
        <el-col :md="6" :xs="24">
          <el-form-item label="客户代码" prop="customer_code">
            <el-input v-model="f.customer_code" maxlength="32" clearable placeholder="选填，如 1195" />
          </el-form-item>
        </el-col>
        <el-col :md="8" :xs="24">
          <el-form-item label="领料原因" prop="reason_code" required>
            <el-select v-model="f.reason_code" style="width: 100%">
              <el-option v-for="d in dictOptions('REASON')" :key="d.code" :value="d.code" :label="`${d.code} ${d.name}`" />
            </el-select>
          </el-form-item>
        </el-col>
      </el-row>

      <el-form-item label="领料原因明细备注（必填）" prop="remark" required>
        <el-input
          v-model="f.remark"
          type="textarea"
          :rows="2"
          :placeholder="f.reason_code === 'R01' ? '请写明实际做的验证明细' : '写清用途和明细'"
        />
      </el-form-item>

      <el-row :gutter="14">
        <el-col :md="12" :xs="24">
          <el-form-item label="预计归还日" prop="expected_return" required>
            <el-date-picker
              v-model="f.expected_return"
              value-format="YYYY-MM-DD"
              style="width: 100%"
              :disabled-date="d => d < Date.now() - 86400000"
            />
          </el-form-item>
        </el-col>
        <el-col :md="12" :xs="24">
          <el-form-item label="长周期物料">
            <el-switch v-model="f.long_cycle" @change="onLongCycleToggle" />
            <el-input-number
              v-if="f.long_cycle"
              v-model="f.long_cycle_months"
              :min="1"
              :max="12"
              size="small"
              style="margin-left: 8px; width: 110px"
            />
            <span v-if="f.long_cycle" class="muted" style="margin-left: 4px">个月</span>
          </el-form-item>
        </el-col>
      </el-row>

      <el-alert
        v-if="f.long_cycle"
        type="info"
        :closable="false"
        style="margin-bottom: 12px"
        title="长周期：直属上级审核时一并确认；不触发 2 周冻结，每季度需确认一次“仍在使用”，最长 12 个月，到期需续期。"
      />

      <el-form-item label="物料（扫码或从基础资料选择）" prop="items" required>
        <div v-for="(it, i) in f.items" :key="it._key" class="item">
          <RemoteSelect
            v-model="it.material_id"
            kind="material"
            :initial-option="it.m"
            style="flex: 2"
            @picked="m => (it.m = m)"
          />
          <el-input-number v-model="it.qty" :min="0" :precision="3" style="width: 140px" />
          <span class="muted" style="width: 30px">{{ it.m?.unit }}</span>
          <el-button v-if="f.items.length > 1" circle :icon="'Close'" @click="f.items.splice(i, 1)" />
        </div>
        <el-button size="small" @click="addItem"><el-icon><Plus /></el-icon>添加物料</el-button>
      </el-form-item>
    </el-form>

    <template #footer>
      <el-button @click="visible = false">取消</el-button>
      <el-button type="primary" :loading="saving" :disabled="selfFrozen" @click="submit">
        {{ req?.status === 'PENDING' ? '保存修改' : '保存并重提审核' }}
      </el-button>
    </template>
  </el-dialog>
</template>

<script setup>
import { computed, nextTick, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { updateRequisition } from '../apis/requisitions'
import { store } from '../store'
import { dictOptions, today } from '../utils'
import RemoteSelect from './RemoteSelect.vue'

const props = defineProps({
  req: { type: Object, default: null }
})
const visible = defineModel({ type: Boolean, default: false })
const emit = defineEmits(['saved'])

const formRef = ref(null)
const project = ref(null)
const saving = ref(false)
let itemSeq = 0
const nextKey = () => ++itemSeq

const f = reactive({
  project_id: null,
  customer_code: '',
  reason_code: 'R01',
  remark: '',
  expected_return: today(30),
  long_cycle: false,
  long_cycle_months: 6,
  items: []
})

const selfFrozen = computed(() => !!(props.req && props.req.user_id === store.user?.id && store.user?.frozen))

const statusTip = computed(() => {
  const r = props.req
  if (!r) return null
  if (r.status === 'APPROVED') {
    return {
      type: 'warning',
      text: '该申请已通过审核（尚未开单），修改保存后将重置为「待审核」，需重新经直属上级审核。'
    }
  }
  if (r.status === 'REJECTED') {
    const why = r.decision_note ? `（驳回原因：${r.decision_note}）` : ''
    return {
      type: 'info',
      text: `该申请已被驳回${why}，修改保存后将重新提交审核。`
    }
  }
  if (r.status === 'RETURNED') {
    const why = r.return_note ? `（退单原因：${r.return_note}）` : ''
    return {
      type: 'warning',
      text: `该申请已被领料专员退单${why}，修改保存后将重新提交审核。`
    }
  }
  if (r.status === 'CANCELLED') {
    return {
      type: 'info',
      text: '该申请已撤回，修改保存后将重新提交审核。'
    }
  }
  return null
})

function addItem() {
  f.items.push({ _key: nextKey(), material_id: null, qty: 1, m: null })
}

function onLongCycleToggle(on) {
  if (on && !(Number(f.long_cycle_months) >= 1 && Number(f.long_cycle_months) <= 12)) {
    f.long_cycle_months = 6
  }
}

function seedForm(r) {
  if (!r) return
  f.project_id = r.project_id ?? null
  project.value = r.project_id
    ? { id: r.project_id, code: r.project, name: r.project_name }
    : null
  f.customer_code = r.customer_code || ''
  f.reason_code = r.reason_code || 'R01'
  f.remark = r.remark || ''
  f.expected_return = r.expected_return || today(30)
  f.long_cycle = !!r.long_cycle
  f.long_cycle_months = r.long_cycle_months || 6
  f.items = (r.items || []).length
    ? r.items.map(it => ({
        _key: nextKey(),
        material_id: it.material_id,
        qty: Number(it.qty),
        m: { id: it.material_id, code: it.material_code, name: it.material, spec: it.spec, unit: it.unit }
      }))
    : [{ _key: nextKey(), material_id: null, qty: 1, m: null }]
  nextTick(() => formRef.value?.clearValidate())
}

watch(
  [visible, () => props.req],
  ([open, r]) => {
    if (open && r) seedForm(r)
  },
  { immediate: true }
)

const rules = {
  project_id: [{ required: true, message: '请从项目档案中选择项目', trigger: 'change' }],
  reason_code: [{ required: true, message: '请选择领料原因', trigger: 'change' }],
  remark: [{
    validator: (_rule, val, cb) => (val || '').trim() ? cb() : cb(new Error('领料原因明细备注必填（R01 请写明实际做的验证明细）')),
    trigger: 'blur'
  }],
  expected_return: [{
    validator: (_rule, val, cb) => {
      if (!val) return cb(new Error('请选择预计归还日'))
      if (val < today()) return cb(new Error('预计归还日不能早于今天'))
      cb()
    },
    trigger: 'change'
  }],
  items: [{
    validator: (_rule, val, cb) => {
      const picked = (val || []).filter(i => i.material_id)
      if (!picked.length) return cb(new Error('至少选择一项物料'))
      if (picked.some(i => !(Number(i.qty) > 0))) return cb(new Error('物料数量必须大于 0'))
      cb()
    },
    trigger: 'change'
  }]
}

async function submit() {
  if (!props.req) return
  if (formRef.value) {
    try {
      await formRef.value.validate()
    } catch (fields) {
      const first = fields && Object.values(fields)[0]?.[0]?.message
      ElMessage.warning(first || '请先完整填写领料申请')
      return
    }
  }
  if (f.long_cycle && !(Number(f.long_cycle_months) >= 1 && Number(f.long_cycle_months) <= 12)) {
    ElMessage.warning('长周期预计周期为 1–12 个月')
    return
  }
  saving.value = true
  try {
    const wasPending = props.req.status === 'PENDING'
    const body = {
      project_id: f.project_id,
      customer_code: (f.customer_code || '').trim() || null,
      reason_code: f.reason_code,
      remark: f.remark,
      expected_return: f.expected_return,
      long_cycle: f.long_cycle,
      long_cycle_months: f.long_cycle ? f.long_cycle_months : null,
      items: f.items.filter(i => i.material_id).map(i => ({ material_id: i.material_id, qty: i.qty }))
    }
    const updated = await updateRequisition(props.req.id, body)
    ElMessage.success(wasPending ? `已更新申请 ${updated.no}` : `已修改并重新提交 ${updated.no}，审核人：${updated.approver}`)
    visible.value = false
    emit('saved', updated)
  } finally {
    saving.value = false
  }
}
</script>

<style scoped>
.item { display: flex; gap: 8px; align-items: center; width: 100%; margin-bottom: 8px; }
</style>
