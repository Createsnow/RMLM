<template>
  <div v-if="r">
    <div class="page-head">
      <h2>{{ r.no }}</h2>
      <el-tag :type="REQ_STATUS[r.status][1]">{{ REQ_STATUS[r.status][0] }}</el-tag>
      <el-tag v-if="r.long_cycle">长周期 {{ r.long_cycle_months }} 个月</el-tag>
      <el-button
        v-if="wxDrafts.length"
        size="small"
        type="success"
        plain
        :loading="pushingTodo"
        @click="pushReqTodos"
      >推送到企微待办</el-button>
    </div>
    <div class="card">
      <el-descriptions :column="mobile ? 1 : 3" border size="small">
        <el-descriptions-item label="使用人">{{ r.user }}<span v-if="r.created_by !== r.user" class="muted">（{{ r.created_by }} 代申请）</span></el-descriptions-item>
        <el-descriptions-item label="项目">{{ r.project }} {{ r.project_name }}</el-descriptions-item>
        <el-descriptions-item label="客户代码">{{ r.customer_code || '—' }}</el-descriptions-item>
        <el-descriptions-item label="领料原因">{{ dictName('REASON', r.reason_code) }}</el-descriptions-item>
        <el-descriptions-item label="预计归还日">{{ r.expected_return }}</el-descriptions-item>
        <el-descriptions-item label="提交时间">{{ r.created_at }}</el-descriptions-item>
        <el-descriptions-item label="明细备注" :span="3">{{ r.remark }}</el-descriptions-item>
        <el-descriptions-item label="审核人">{{ r.approver }}<span v-if="r.escalated_to" class="muted">（已升级至 {{ r.escalated_to }}）</span></el-descriptions-item>
        <el-descriptions-item label="审核结果" :span="2">
          <template v-if="r.decided_by">{{ r.decided_by }}{{ { DELEGATE: '（代理）', ESCALATED: '（升级审核）', ADMIN: '（管理员）' }[r.decided_as] || '' }} · {{ r.decided_at }} {{ r.decision_note || '' }}</template>
          <span v-else class="muted">待审核</span>
        </el-descriptions-item>
      </el-descriptions>
    </div>
    <div class="card">
      <h3>物料明细</h3>
      <el-table :data="r.items" size="small">
        <el-table-column label="物料"><template #default="{ row }">{{ row.material_code }} {{ row.material }}<div class="muted">{{ row.spec }}</div></template></el-table-column>
        <el-table-column label="数量" width="110"><template #default="{ row }">{{ row.qty }} {{ row.unit }}</template></el-table-column>
        <el-table-column label="领用行" min-width="160"><template #default="{ row }">
          <router-link v-for="l in row.lines" :key="l.id" :to="`${mobile ? '/m' : ''}/line/${l.id}`" class="mono" style="margin-right: 8px">{{ l.code }}</router-link>
          <span v-if="!row.lines.length" class="muted">未开单</span>
        </template></el-table-column>
      </el-table>
    </div>
    <div v-if="r.can_approve" class="card">
      <h3>审核</h3>
      <div class="muted" style="margin-bottom: 8px">只能同意或驳回；要改数量请驳回后由申请人修改重提。<template v-if="r.long_cycle">同意即确认为长周期物料。</template></div>
      <el-input v-model="note" placeholder="意见（驳回必填）" style="margin-bottom: 10px" />
      <el-button type="primary" @click="decide(true)">同意</el-button>
      <el-button type="danger" plain @click="decide(false)">驳回</el-button>
    </div>
    <div v-if="r.can_edit || r.can_cancel || r.can_delete" class="actions-bar">
      <el-button v-if="r.can_edit" type="primary" plain @click="editOpen = true">
        {{ r.status === 'PENDING' ? '修改申请' : '修改并重提' }}
      </el-button>
      <el-button v-if="r.can_cancel" @click="cancel">
        {{ r.status === 'APPROVED' && r.has_lines ? '撤回未开单部分' : '撤回申请' }}
      </el-button>
      <el-button v-if="r.can_delete" type="danger" plain @click="remove">删除申请</el-button>
    </div>
    <div v-else-if="r.has_lines" class="muted">该申请已生成领用行（已开单），不能修改或删除。</div>
    <ReqEditDialog v-model="editOpen" :req="r" @saved="onEdited" />
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api } from '../api'
import { cancelRequisition, decideRequisition, deleteRequisition, getRequisition } from '../apis/requisitions'
import ReqEditDialog from '../components/ReqEditDialog.vue'
import { closeTab } from '../tabs'
import { REQ_STATUS, dictName } from '../utils'
import { useRefresh } from '../useRefresh'
import { createWeComTodoDraft, inWeCom, isWeComEnabled } from '../wecom'

const route = useRoute()
const router = useRouter()
const mobile = computed(() => route.path.startsWith('/m'))
const r = ref(null)
const note = ref('')
const wxDrafts = ref([])
const pushingTodo = ref(false)
const editOpen = ref(false)
async function load() {
  r.value = await getRequisition(route.params.id)
  wxDrafts.value = []
  if (inWeCom() && ['PENDING', 'APPROVED'].includes(r.value?.status) && await isWeComEnabled(api)) {
    try {
      const res = await api.get(`/api/wecom/todos/drafts?ref_type=req&ref_id=${r.value.id}`, {
        silent: true,
        skipWeComTodo: true
      })
      wxDrafts.value = res?.drafts || []
    } catch { /* ignore */ }
  }
}
async function pushReqTodos() {
  pushingTodo.value = true
  try {
    let created = 0
    for (const draft of wxDrafts.value) {
      const res = await createWeComTodoDraft(api, draft)
      if (res.status === 'created') created += 1
      else if (res.status === 'no_permission') break
    }
    if (created > 0) {
      ElMessage.success(`已同步 ${created} 条待办到企业微信「待办」`)
      load()
    }
  } finally {
    pushingTodo.value = false
  }
}
async function decide(approve) {
  await decideRequisition(r.value.id, { approve, note: note.value })
  ElMessage.success(approve ? '已同意' : '已驳回')
  load()
}
async function cancel() {
  const tip = r.value.status === 'APPROVED' && r.value.has_lines
    ? '确定撤回该申请的未开单部分？已生成的领用行不受影响。'
    : '确定撤回该申请？'
  try {
    await ElMessageBox.confirm(tip, '撤回申请', { type: 'warning', confirmButtonText: '确认撤回' })
  } catch { return }
  await cancelRequisition(r.value.id)
  ElMessage.success('已撤回')
  load()
}
async function remove() {
  const extra = r.value.status === 'APPROVED' ? '该申请虽已审核通过但尚未开单，' : ''
  try {
    await ElMessageBox.confirm(
      `确认删除申请「${r.value.no}」？${extra}删除后无法恢复。`,
      '删除申请',
      { type: 'warning', confirmButtonText: '确认删除' }
    )
  } catch { return }
  await deleteRequisition(r.value.id)
  ElMessage.success('已删除')
  if (!mobile.value) {
    closeTab('/req/:id', '')
    router.replace('/reqs')
  } else {
    router.replace('/m/reqs')
  }
}
function onEdited() {
  load()
}
useRefresh(load)
</script>
