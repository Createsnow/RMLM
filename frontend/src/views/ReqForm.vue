<template>
  <div>
    <div v-if="!mobile" class="page-head"><h2>新建领料申请</h2><span class="sub">优先由使用人的直属上级主审，有效代理人也可审核。具备审核权限的使用人可在「领用审核」自审。审核通过后，具备开单权限的使用人也可接单开单。</span></div>
    <el-alert v-if="targetFrozen" type="error" :closable="false" show-icon style="margin-bottom: 12px"
              :title="frozenTip" />
    <el-alert v-if="copiedFrom" type="info" :closable="false" show-icon style="margin-bottom: 12px"
              :title="`已从申请 ${copiedFrom} 复制内容，请核对物料数量、项目与预计归还日后提交。`" />
    <div class="card">
      <el-form ref="formRef" :model="f" :rules="rules" label-position="top" :disabled="targetFrozen && !canProxy">
        <el-form-item v-if="canProxy" label="使用人（留空为本人，可代他人提交申请）">
          <RemoteSelect v-model="f.user_id" kind="user" purpose="apply" placeholder="默认本人，可搜索有权代办的人员" @picked="u => (applicant = u)" />
          <div v-if="f.user_id && f.user_id !== store.user?.id" class="muted" style="margin-top: 4px">
            系统将记录代提交人并通知使用人。您不能审核代提交的申请，使用人具备审核权限时可自审。
          </div>
        </el-form-item>
        <el-row :gutter="14">
          <el-col :md="10" :xs="24">
            <el-form-item label="项目（只能从 ERP 项目档案选择）" prop="project_id" required>
              <RemoteSelect v-model="f.project_id" kind="project" :initial-option="project" @picked="p => (project = p)" @loaded="onProjectLoaded" />
              <div v-if="!project && projectEmpty" class="empty-tip">
                当前项目档案暂无未结项项目，
                <template v-if="hasPerm('master:edit')">
                  请先前往 <el-link type="primary" :underline="false" @click="router.push('/master')">主档资料 → 项目</el-link> 新增或导入。
                </template>
                <template v-else>请联系领料对账员或系统管理员在「主档资料 → 项目」维护。</template>
              </div>
            </el-form-item>
          </el-col>
          <el-col :md="6" :xs="24">
            <el-form-item label="客户代码" prop="customer_code">
              <el-input v-model="f.customer_code" maxlength="32" clearable placeholder="如 1195，无代码填 /" />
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
          <el-input v-model="f.remark" type="textarea" :rows="2" :placeholder="f.reason_code === 'R01' ? '请写明实际做的验证明细' : '写清用途和明细'" />
        </el-form-item>
        <el-row :gutter="14">
          <el-col :md="12" :xs="24">
            <el-form-item label="预计归还日" prop="expected_return" required>
              <el-date-picker v-model="f.expected_return" value-format="YYYY-MM-DD" style="width: 100%" :disabled-date="d => d < Date.now() - 86400000" />
            </el-form-item>
          </el-col>
          <el-col :md="12" :xs="24">
            <el-form-item label="长周期物料">
              <el-switch v-model="f.long_cycle" />
              <el-input-number v-if="f.long_cycle" v-model="f.long_cycle_months" :min="1" :max="12" size="small" style="margin-left: 8px; width: 110px" />
              <span v-if="f.long_cycle" class="muted" style="margin-left: 4px">个月</span>
            </el-form-item>
          </el-col>
        </el-row>
        <el-alert v-if="f.long_cycle" type="info" :closable="false" style="margin-bottom: 12px"
                  title="长周期：审核时一并确认；不触发 2 周冻结，每季度需确认一次“仍在使用”，最长 12 个月，到期需续期。" />
        <el-form-item label="物料（扫码或从主档资料选择）" prop="items" required>
          <div v-for="(it, i) in f.items" :key="it._key" class="item">
            <RemoteSelect v-model="it.material_id" kind="material" :initial-option="it.m" style="flex: 2" @picked="m => (it.m = m)" />
            <el-input-number v-model="it.qty" :min="0" :precision="3" style="width: 150px" />
            <span class="muted" style="width: 30px">{{ it.m?.unit }}</span>
            <el-button v-if="f.items.length > 1" circle :icon="'Close'" @click="f.items.splice(i, 1)" />
          </div>
          <el-button size="small" @click="addItem"><el-icon><Plus /></el-icon>添加物料</el-button>
        </el-form-item>
        <el-button type="primary" size="large" :loading="saving" :disabled="targetFrozen" @click="submit">提交申请</el-button>
      </el-form>
    </div>
  </div>
</template>

<script setup>
import { computed, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { api } from '../api'
import { getRequisition } from '../apis/requisitions'
import { hasPerm, store } from '../store'
import { dictOptions, today } from '../utils'
import RemoteSelect from '../components/RemoteSelect.vue'
import { closeTab } from '../tabs'

const route = useRoute()
const router = useRouter()
const mobile = computed(() => route.path.startsWith('/m'))
const formRef = ref(null)
const project = ref(null)
const applicant = ref(null)
const projectEmpty = ref(false)
const copiedFrom = ref('')
const saving = ref(false)
const canProxy = computed(() => hasPerm('proxy:operate'))
let seq = 1
const nextKey = () => ++seq

const f = reactive({
  user_id: null,
  project_id: null,
  customer_code: '/',
  reason_code: 'R01',
  remark: '',
  expected_return: today(30),
  long_cycle: false,
  long_cycle_months: 6,
  items: [{ _key: 1, material_id: null, qty: 1, m: null }]
})

const targetFrozen = computed(() => {
  if (!f.user_id || f.user_id === store.user?.id) return !!store.user?.frozen
  return !!applicant.value?.frozen
})
const frozenTip = computed(() => (
  f.user_id && f.user_id !== store.user?.id
    ? `所选使用人（${applicant.value?.name || ''}）因超期未处理已被冻结新领用，请先在「团队管控」解冻后再提交。`
    : '您因超期未处理已被冻结新领用，请先处理超期物料并联系直属上级解冻。'
))

function addItem() {
  f.items.push({ _key: nextKey(), material_id: null, qty: 1, m: null })
}

function onProjectLoaded({ query, count }) {
  if (!query) projectEmpty.value = count === 0
}

async function loadCopy(copyId) {
  if (!copyId) return
  try {
    const src = await getRequisition(copyId)
    copiedFrom.value = src.no
    f.project_id = src.project_id ?? null
    project.value = src.project_id
      ? { id: src.project_id, code: src.project, name: src.project_name }
      : null
    f.customer_code = src.customer_code?.trim() || '/'
    f.reason_code = src.reason_code || 'R01'
    f.remark = src.remark || ''
    f.expected_return = src.expected_return && src.expected_return >= today() ? src.expected_return : today(30)
    f.long_cycle = !!src.long_cycle
    f.long_cycle_months = src.long_cycle_months || 6
    f.items = (src.items || []).length
      ? src.items.map(it => ({
          _key: nextKey(),
          material_id: it.material_id,
          qty: Number(it.qty),
          m: { id: it.material_id, code: it.material_code, name: it.material, spec: it.spec, unit: it.unit }
        }))
      : [{ _key: nextKey(), material_id: null, qty: 1, m: null }]
  } catch { /* ignore */ }
}

// 更换来源单时，两端都会按新地址创建表单。切回电脑端缓存的表单时保留已编辑内容。
loadCopy(route.query.copy)

const rules = {
  project_id: [{ required: true, message: '请从项目档案中选择项目', trigger: 'change' }],
  customer_code: [{ required: true, whitespace: true, message: '请填写客户代码', trigger: ['blur', 'change'] }],
  reason_code: [{ required: true, message: '请选择领料原因', trigger: 'change' }],
  remark: [{
    validator: (_rule, val, cb) => (val || '').trim() ? cb() : cb(new Error('领料原因明细备注必填（R01 请写明实际做的验证明细）')),
    trigger: 'blur'
  }],
  expected_return: [{ required: true, message: '请选择预计归还日', trigger: 'change' }],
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
    const body = {
      ...f,
      user_id: f.user_id || null,
      customer_code: f.customer_code.trim(),
      items: f.items.filter(i => i.material_id).map(i => ({ material_id: i.material_id, qty: i.qty }))
    }
    if (!body.long_cycle) body.long_cycle_months = null
    const r = await api.post('/api/requisitions', body)
    ElMessage.success(`已提交 ${r.no}，主审 ${r.approver}`)
    closeTab('/apply', '') // 电脑版：提交后关掉「新建申请」页签，下次打开是空白表单
    router.push(`${mobile.value ? '/m' : ''}/req/${r.id}`)
  } finally { saving.value = false }
}
</script>

<style scoped>
.item { display: flex; gap: 8px; align-items: center; width: 100%; margin-bottom: 8px; }
.empty-tip { font-size: 12px; color: #e6a23c; margin-top: 4px; line-height: 1.5; }
</style>
