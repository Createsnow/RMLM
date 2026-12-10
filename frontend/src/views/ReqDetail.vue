<template>
  <div v-if="r">
    <div class="page-head">
      <h2 class="mono">{{ r.no }}</h2>
      <el-button link type="primary" size="small" class="copy-btn" @click="doCopy(r.no, '申请号')">
        <el-icon><CopyDocument /></el-icon>复制单号
      </el-button>
      <el-tag :type="REQ_STATUS[r.status]?.[1] || 'info'">{{ REQ_STATUS[r.status]?.[0] || r.status }}</el-tag>
      <el-tag v-if="r.long_cycle">长周期 {{ r.long_cycle_months }} 个月</el-tag>
      <el-tag v-if="r.issue_claimed_by && r.status === 'APPROVED'" type="warning" effect="plain">
        开单处理中：{{ r.issue_claimed_by }}
      </el-tag>
      <el-button
        v-if="wxDrafts.length"
        size="small"
        type="success"
        plain
        :loading="pushingTodo"
        @click="pushReqTodos"
      >推送到企微待办</el-button>
    </div>

    <el-alert
      v-if="r.status === 'RETURNED'"
      type="error"
      show-icon
      :closable="false"
      style="margin-bottom: 12px"
      :title="`该申请已被领料专员（${r.returned_by || '专员'}）退单${r.returned_at ? ' · ' + r.returned_at : ''}：${r.return_note || '请核对申请内容'}`"
    />
    <el-alert
      v-else-if="r.issue_claimed_by && r.status === 'APPROVED' && !r.has_lines"
      type="warning"
      show-icon
      :closable="false"
      style="margin-bottom: 12px"
      :title="isAdmin()
        ? `领料专员 ${r.issue_claimed_by} 已接单开单中（${r.issue_claimed_at || ''}）；作为系统管理员，您可直接释放接单、修改或删除该未开单申请。`
        : `领料专员 ${r.issue_claimed_by} 已接单开单中（${r.issue_claimed_at || ''}），当前已锁定修改与删除；如需改单请联系专员释放接单或退单。`"
    />

    <div class="card">
      <el-descriptions :column="mobile ? 1 : 3" border size="small">
        <el-descriptions-item label="使用人">{{ r.user }}<span v-if="r.created_by !== r.user" class="muted">（{{ r.created_by }} 代申请）</span></el-descriptions-item>
        <el-descriptions-item label="项目编码">
          <span class="copy-cell">
            <span class="mono">{{ r.project || '—' }}</span>
            <el-button v-if="r.project" link type="primary" size="small" class="copy-btn" @click="doCopy(r.project, '项目编码')">
              <el-icon><CopyDocument /></el-icon>复制
            </el-button>
          </span>
        </el-descriptions-item>
        <el-descriptions-item label="项目名称">
          <span class="copy-cell">
            <span>{{ r.project_name || '—' }}</span>
            <el-button v-if="r.project_name" link type="primary" size="small" class="copy-btn" @click="doCopy(r.project_name, '项目名称')">
              <el-icon><CopyDocument /></el-icon>复制
            </el-button>
          </span>
        </el-descriptions-item>
        <el-descriptions-item label="客户代码">
          <span class="copy-cell">
            <span class="mono">{{ r.customer_code || '—' }}</span>
            <el-button v-if="r.customer_code" link type="primary" size="small" class="copy-btn" @click="doCopy(r.customer_code, '客户代码')">
              <el-icon><CopyDocument /></el-icon>复制
            </el-button>
          </span>
        </el-descriptions-item>
        <el-descriptions-item label="领料原因">{{ dictName('REASON', r.reason_code) }}</el-descriptions-item>
        <el-descriptions-item label="预计归还日">{{ r.expected_return }}</el-descriptions-item>
        <el-descriptions-item label="领料原因明细备注" :span="3">
          <span>{{ r.remark || '—' }}</span>
          <el-button v-if="r.remark" link type="primary" size="small" class="copy-btn copy-inline" @click="doCopy(r.remark, '领料原因明细备注')">
            <el-icon><CopyDocument /></el-icon>复制
          </el-button>
        </el-descriptions-item>
        <el-descriptions-item label="提交时间">{{ r.created_at }}</el-descriptions-item>
        <el-descriptions-item label="审核人">{{ r.approver }}<span v-if="r.escalated_to" class="muted">（已升级至 {{ r.escalated_to }}）</span></el-descriptions-item>
        <el-descriptions-item label="审核结果">
          <template v-if="r.decided_by">
            <el-tag :type="decisionResult.type" size="small" style="margin-right: 6px">{{ decisionResult.label }}</el-tag>
            <span>{{ r.decided_by }}{{ { DELEGATE: '（代理）', ESCALATED: '（升级审核）', ROLE: '（审核岗）', ADMIN: '（管理员）' }[r.decided_as] || '' }} · {{ r.decided_at }}</span>
            <span v-if="r.decision_note" class="muted"> · {{ r.decision_note }}</span>
          </template>
          <span v-else class="muted">{{ r.status === 'CANCELLED' ? '已撤回' : '待审核' }}</span>
        </el-descriptions-item>
        <el-descriptions-item v-if="r.issue_claimed_by" label="开单接单人" :span="3">
          {{ r.issue_claimed_by }}<span v-if="r.issue_claimed_at" class="muted"> · {{ r.issue_claimed_at }}</span>
        </el-descriptions-item>
        <el-descriptions-item v-if="r.bound_docs?.length" label="已绑 ERP 订单" :span="3">
          <div class="bound-docs-wrap">
            <span v-for="doc in r.bound_docs" :key="doc.id" class="bound-doc-pill">
              <span class="mono"><b>{{ doc.no }}</b></span>
              <span class="muted">{{ doc.erp_line_count }}行</span>
              <el-tag v-if="doc.erp_cancel_status === 'B'" size="small" type="danger">已作废</el-tag>
              <el-tag
                v-else-if="doc.erp_doc_status_name"
                size="small"
                :type="doc.erp_doc_status === 'C' ? 'success' : 'warning'"
                effect="plain"
              >{{ doc.erp_doc_status_name }}</el-tag>
              <el-button link type="primary" size="small" class="copy-btn" title="复制 ERP 单号" @click="doCopy(doc.no, 'ERP 单号')">
                <el-icon><CopyDocument /></el-icon>
              </el-button>
            </span>
          </div>
        </el-descriptions-item>
        <el-descriptions-item v-if="r.returned_by" label="退单信息" :span="3">
          {{ r.returned_by }} · {{ r.returned_at }} · {{ r.return_note }}
        </el-descriptions-item>
      </el-descriptions>
    </div>

    <div class="card">
      <h3>
        物料明细
        <span v-if="r.status === 'APPROVED' || r.has_lines" class="muted" style="font-weight: 400; margin-left: 6px">
          已开齐 {{ r.issued_item_count ?? 0 }}/{{ r.total_item_count ?? r.items.length }} 项<template v-if="r.bound_docs?.length"> · 已绑定 {{ r.bound_docs.length }} 张 ERP 单</template>
        </span>
      </h3>
      <el-table :data="r.items" size="small" border>
        <el-table-column label="物料编码" width="160">
          <template #default="{ row }">
            <span class="copy-cell">
              <span class="mono">{{ row.material_code }}</span>
              <el-button v-if="row.material_code" link type="primary" size="small" class="copy-btn" @click="doCopy(row.material_code, '物料编码')">
                <el-icon><CopyDocument /></el-icon>复制
              </el-button>
            </span>
          </template>
        </el-table-column>
        <el-table-column label="物料名称" min-width="140">
          <template #default="{ row }">
            <span>{{ row.material }}</span>
            <el-button v-if="row.material" link type="primary" size="small" class="copy-btn copy-inline" @click="doCopy(row.material, '物料名称')">
              <el-icon><CopyDocument /></el-icon>复制
            </el-button>
          </template>
        </el-table-column>
        <el-table-column label="规格型号" min-width="200">
          <template #default="{ row }">
            <span>{{ row.spec || '—' }}</span>
            <el-button v-if="row.spec" link type="primary" size="small" class="copy-btn copy-inline" @click="doCopy(row.spec, '规格型号')">
              <el-icon><CopyDocument /></el-icon>复制
            </el-button>
          </template>
        </el-table-column>
        <el-table-column label="已开 / 申请" width="150">
          <template #default="{ row }">
            <div class="num">
              <b>{{ row.issued_qty ?? 0 }}</b> / {{ row.qty }} {{ row.unit }}
            </div>
            <el-tag v-if="row.issue_done" size="small" type="success" effect="plain">已开齐</el-tag>
            <el-tag v-else-if="+(row.issued_qty || 0) > 0" size="small" type="warning" effect="plain">
              待开 {{ row.remaining_qty }} {{ row.unit }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="绑定 ERP 单 / 领用行" min-width="240"><template #default="{ row }">
          <div v-if="row.lines?.length" class="line-list">
            <div v-for="l in row.lines" :key="l.id" class="line-item">
              <span v-if="l.erp_doc_no" class="mono"><b>{{ l.erp_doc_no }}</b><template v-if="l.erp_line_no"> #{{ l.erp_line_no }}</template></span>
              <span v-if="l.qty" class="muted num">{{ l.qty }} {{ row.unit }}</span>
              <router-link :to="`${mobile ? '/m' : ''}/line/${l.id}`" class="mono">{{ l.code }}</router-link>
              <el-tag v-if="l.erp_cancel_status === 'B'" size="small" type="danger">已作废</el-tag>
              <el-tag v-else-if="l.erp_approved === false" size="small" type="warning" effect="plain">{{ l.erp_doc_status_name || '未审核' }}</el-tag>
              <el-tag v-if="l.signed" size="small" type="success" effect="plain">已签收</el-tag>
              <el-tag v-else size="small" type="info" effect="plain">待签收</el-tag>
              <el-button v-if="l.can_unbind" size="small" link type="danger" @click="doUnbind(l)">撤销绑定</el-button>
            </div>
          </div>
          <span v-else class="muted">未开单</span>
        </template></el-table-column>
      </el-table>
    </div>

    <div v-if="r.can_approve" class="card">
      <h3>审核</h3>
      <div class="muted" style="margin-bottom: 8px">只能同意或驳回；要改数量请驳回后由申请人修改重提。<template v-if="r.long_cycle">同意即确认为长周期物料。</template></div>
      <el-input v-model="note" placeholder="意见（驳回必填）" style="margin-bottom: 10px" />
      <el-button type="primary" :loading="deciding" :disabled="deciding" @click="decide(true)">同意</el-button>
      <el-button type="danger" plain :loading="deciding" :disabled="deciding" @click="decide(false)">驳回</el-button>
    </div>

    <div class="actions-bar">
      <el-button v-if="r.can_edit" type="primary" plain @click="editOpen = true">
        {{ r.status === 'PENDING' ? '修改申请' : '修改并重提' }}
      </el-button>
      <el-button @click="copyReq">复制再来一单</el-button>
      <el-button
        v-if="!mobile && hasPerm('issue:view') && r.status === 'APPROVED' && !r.issue_done"
        type="primary"
        @click="router.push(`/issue?req=${r.id}`)"
      >前往出库开单</el-button>
      <el-button v-if="r.can_claim_issue" type="primary" plain @click="doClaimIssue">接单开单</el-button>
      <el-button v-if="r.can_release_issue" type="warning" plain @click="doReleaseIssue">释放接单</el-button>
      <el-button v-if="r.can_return_req" type="danger" plain @click="doReturnReq">退单打回</el-button>
      <el-button v-if="r.can_cancel" @click="cancel">
        {{ r.status === 'APPROVED' && r.has_lines ? '撤回未开单部分' : '撤回申请' }}
      </el-button>
      <el-button v-if="r.can_delete" type="danger" plain @click="remove">删除申请</el-button>
    </div>
    <div v-if="r.has_lines" class="muted" style="margin-top: 6px">该申请已生成领用行（已开单），不能修改或删除；未签收的错绑行可由领料专员撤销绑定。</div>

    <div v-if="r.logs?.length" class="card" style="margin-top: 12px">
      <h3>流转与审批记录</h3>
      <el-timeline>
        <el-timeline-item
          v-for="lg in [...r.logs].reverse()"
          :key="lg.id"
          :timestamp="lg.created_at"
          :type="logType(lg.action)"
          placement="top"
        >
          <div>
            <b>{{ lg.action_name }}</b>
            <span class="muted"> · {{ lg.operator }}</span>
          </div>
          <div v-if="lg.note" class="muted" style="margin-top: 2px">{{ lg.note }}</div>
        </el-timeline-item>
      </el-timeline>
    </div>

    <ReqEditDialog v-model="editOpen" :req="r" @saved="onEdited" />
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api } from '../api'
import {
  cancelRequisition,
  claimIssueRequisition,
  decideRequisition,
  deleteRequisition,
  getRequisition,
  releaseIssueRequisition,
  returnRequisition,
  unbindErpLine
} from '../apis/requisitions'
import ReqEditDialog from '../components/ReqEditDialog.vue'
import { hasPerm, isAdmin } from '../store'
import { closeTab } from '../tabs'
import { REQ_STATUS, copyText, dictName } from '../utils'
import { useRefresh } from '../useRefresh'
import { createWeComTodoDraft, inWeCom, isWeComEnabled } from '../wecom'

const route = useRoute()
const router = useRouter()
const mobile = computed(() => route.path.startsWith('/m'))
const r = ref(null)
const note = ref('')
const wxDrafts = ref([])
const pushingTodo = ref(false)
const deciding = ref(false)
const editOpen = ref(false)

const decisionResult = computed(() => {
  if (!r.value?.decided_by) return { label: '待审核', type: 'info' }
  if (r.value.status === 'REJECTED') return { label: '不同意', type: 'danger' }
  return { label: '同意', type: 'success' }
})

function logType(action) {
  if (['APPROVE', 'BIND'].includes(action)) return 'success'
  if (['REJECT', 'RETURN'].includes(action)) return 'danger'
  if (['ISSUE_CLAIM', 'UNBIND', 'RESUBMIT'].includes(action)) return 'warning'
  return 'primary'
}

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
      else break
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
  if (deciding.value) return
  deciding.value = true
  try {
    await decideRequisition(r.value.id, { approve, note: note.value })
    ElMessage.success(approve ? '已同意' : '已驳回')
    await load()
  } finally {
    deciding.value = false
  }
}

function copyReq() {
  router.push(`${mobile.value ? '/m' : ''}/apply?copy=${r.value.id}`)
}

async function doClaimIssue() {
  await claimIssueRequisition(r.value.id)
  ElMessage.success('已接单锁定，可前往金蝶开单并绑定')
  load()
}

async function doReleaseIssue() {
  await releaseIssueRequisition(r.value.id)
  ElMessage.success('已释放接单')
  load()
}

async function doReturnReq() {
  let reason = ''
  try {
    const res = await ElMessageBox.prompt(
      '请填写退单原因（如仓库无库存、物料禁用、项目或数量有误），提交后将打回给申请人修改重提。',
      '退单打回',
      { confirmButtonText: '确认退单', inputPlaceholder: '必填：退单原因', inputValidator: v => (v || '').trim() ? true : '请填写退单原因' }
    )
    reason = res.value
  } catch { return }
  await returnRequisition(r.value.id, reason)
  ElMessage.success('已退单并通知申请人')
  load()
}

async function doUnbind(line) {
  let reason = ''
  try {
    const res = await ElMessageBox.prompt(
      `确认撤销未签收领用行 ${line.code} 的开单绑定？撤销后可重新绑定正确的金蝶领料单行。`,
      '撤销绑定',
      { confirmButtonText: '确认撤销', inputPlaceholder: '选填：撤销原因（如绑错单据行）' }
    )
    reason = res.value || ''
  } catch { return }
  await unbindErpLine(line.id, reason)
  ElMessage.success(`已撤销 ${line.code} 的开单绑定`)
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

async function doCopy(val, label) {
  if (!val) return
  const ok = await copyText(val)
  if (ok) {
    const s = String(val)
    ElMessage.success(`已复制${label}：${s.length > 32 ? s.slice(0, 32) + '…' : s}`)
  } else {
    ElMessage.warning('复制失败，请手动选中复制')
  }
}
useRefresh(load)
</script>

<style scoped>
.copy-cell { display: inline-flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.copy-btn { padding: 0 2px; height: auto; font-size: 12px; flex: none; vertical-align: baseline; }
.copy-inline { margin-left: 6px; }
.bound-docs-wrap { display: flex; flex-wrap: wrap; gap: 6px; }
.bound-doc-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 2px 8px;
  background: #f5f9ff;
  border: 1px solid #d7e5fb;
  border-radius: 6px;
  font-size: 12px;
}
.line-list { display: flex; flex-direction: column; gap: 4px; }
.line-item { display: inline-flex; align-items: center; gap: 6px; flex-wrap: wrap; font-size: 12px; }
</style>
