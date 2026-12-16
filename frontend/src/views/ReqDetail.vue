<template>
  <div v-if="r">
    <!-- 顶栏：单号 + 状态标签 + 主要操作按钮 -->
    <div class="page-head">
      <div class="head-title">
        <div class="head-row">
          <h2 class="mono">{{ r.no }}</h2>
          <el-tooltip content="复制申请号">
            <el-button link class="copy-ic-btn" @click="doCopy(r.no, '申请号')">
              <el-icon><CopyDocument /></el-icon>
            </el-button>
          </el-tooltip>
          <el-tag :type="REQ_STATUS[r.status]?.[1] || 'info'">{{ REQ_STATUS[r.status]?.[0] || r.status }}</el-tag>
          <el-tag v-if="r.long_cycle" effect="plain">长周期 {{ r.long_cycle_months }} 个月</el-tag>
          <el-tag v-if="r.issue_claimed_by && r.status === 'APPROVED'" type="warning" effect="plain">
            开单处理中：{{ r.issue_claimed_by }}
          </el-tag>
        </div>
        <span class="sub">提交于 {{ r.created_at }} · 申请人 {{ r.user }}</span>
      </div>
      <div class="head-actions">
        <el-button
          v-if="wxDrafts.length"
          size="small"
          type="success"
          plain
          :loading="pushingTodo"
          @click="pushReqTodos"
        >推送到企微待办</el-button>
        <el-button v-if="r.can_edit" type="primary" plain size="small" @click="editOpen = true">
          {{ r.status === 'PENDING' ? '修改申请' : '修改并重提' }}
        </el-button>
        <el-button size="small" @click="copyReq">复制再来一单</el-button>
        <el-button
          v-if="hasPerm('issue:view') && r.status === 'APPROVED' && !r.issue_done"
          type="primary"
          size="small"
          @click="goIssueWorkbench"
        >前往出库配单</el-button>
        <el-button
          v-if="r.can_claim_issue"
          type="primary"
          plain
          size="small"
          :loading="claimBusy"
          :disabled="claimBusy"
          @click="doClaimIssue"
        >{{ r.issue_claimed_by ? '接管此单' : '接单开单' }}</el-button>
        <el-button
          v-if="r.can_release_issue"
          type="warning"
          plain
          size="small"
          :loading="claimBusy"
          :disabled="claimBusy"
          @click="doReleaseIssue"
        >释放接单</el-button>
        <el-button v-if="r.can_return_req" type="danger" plain size="small" @click="doReturnReq">退单打回</el-button>
        <el-button v-if="r.can_cancel" type="warning" plain size="small" @click="cancel">撤回申请</el-button>
        <el-button v-if="r.can_delete" type="danger" plain size="small" @click="remove">删除申请</el-button>
      </div>
    </div>

    <!-- 流程进度条 -->
    <div v-if="!mobile" class="card step-card">
      <el-steps :active="stepActive" :process-status="stepProcessStatus" finish-status="success" align-center>
        <el-step title="提交申请" :description="r.created_at?.slice(5, 16)" />
        <el-step
          title="节点审核"
          :description="r.decided_by ? `${r.decided_by} · ${decisionResult.label}` : (r.status === 'CANCELLED' ? '已撤回' : `待 ${r.approver} 审核`)"
        />
        <el-step
          title="出库配单"
          :description="r.status === 'RETURNED' ? `已退单（${r.returned_by || '专员'}）` : r.has_lines ? `已开齐 ${r.issued_item_count}/${r.total_item_count} 项` : (r.status === 'APPROVED' ? (r.issue_claimed_by ? `${r.issue_claimed_by} 处理中` : '待专员开单') : '等待审核')"
        />
        <el-step
          title="使用人签收"
          :description="signStepDesc"
        />
      </el-steps>
    </div>

    <!-- 状态提示条 -->
    <el-alert
      v-if="r.status === 'RETURNED'"
      type="error"
      show-icon
      :closable="false"
      style="margin-bottom: 12px"
      :title="`该申请已被领料对账员（${r.returned_by || '经办人'}）退单${r.returned_at ? ' · ' + r.returned_at : ''}：${r.return_note || '请核对申请内容'}。可点击右上角「修改并重提」重新提交审核，或直接「删除申请」。`"
    />
    <el-alert
      v-else-if="hasPerm('issue:claim') && r.status === 'APPROVED' && !r.issue_done && r.issue_claimed_by && r.issue_claimed_by_id !== store.user?.id"
      type="warning"
      show-icon
      :closable="false"
      style="margin-bottom: 12px"
      :title="r.can_claim_issue
        ? `该申请已由领料对账员 ${r.issue_claimed_by} 接单锁定；您作为系统管理员可点击右上角「接管此单」或「释放接单」后再处理。`
        : `该申请已由领料对账员 ${r.issue_claimed_by} 接单锁定，当前仅 ${r.issue_claimed_by}（或系统管理员）可绑单、释放接单或退单；如需由您处理，请联系 ${r.issue_claimed_by} 点击「释放接单」。`"
    />
    <el-alert
      v-else-if="r.status === 'APPROVED' && !r.has_lines"
      type="info"
      show-icon
      :closable="false"
      style="margin-bottom: 12px"
      :title="r.issue_claimed_by
        ? (r.issue_claimed_by_id === store.user?.id
          ? `该申请已通过审核，当前由您（${r.issue_claimed_by}）接单处理中；审核通过后不可直接修改或撤回，请点击「前往出库配单」绑定金蝶出库单，或点「退单打回」${isAdmin() ? '（系统管理员也可直接「删除申请」）' : ''}。`
          : `该申请已通过审核，当前由领料对账员 ${r.issue_claimed_by} 接单处理中；普通用户不可直接修改、撤回或删除，如需调整请联系经办人释放接单并「退单打回」${isAdmin() ? '（系统管理员可直接「删除申请」）' : ''}。`)
        : `该申请已通过审核，普通用户不可直接修改、撤回或删除；如需修改或删除请联系领料对账员「退单打回」回到提交申请节点后再处理${isAdmin() ? '（系统管理员可直接「删除申请」）' : ''}。`"
    />
    <el-alert
      v-else-if="r.has_lines"
      type="info"
      show-icon
      :closable="false"
      style="margin-bottom: 12px"
      :title="isAdmin()
        ? '该申请已生成领用行（已开单），不可修改或撤回；未签收的错绑行可撤销绑定，系统管理员也可点击右上角「删除申请」级联清理全部领用行、事件与分摊。'
        : '该申请已生成领用行（已开单），不可修改、撤回或删除；未签收的错绑行可由领料对账员撤销绑定。'"
    />

    <!-- 审核操作卡片（待审核且有审核权限时置顶） -->
    <div v-if="r.can_approve" class="card approve-card">
      <div class="section-head">
        <h3>节点审核</h3>
        <span class="muted">只能同意或驳回；如需调整数量请驳回后由申请人修改重提<template v-if="r.long_cycle">（同意即确认为长周期物料）</template></span>
      </div>
      <div class="approve-row">
        <el-input v-model="note" placeholder="审核意见（驳回必填，同意选填）" />
        <el-button type="primary" :loading="deciding" :disabled="deciding" @click="decide(true)">同意</el-button>
        <el-button type="danger" plain :loading="deciding" :disabled="deciding" @click="decide(false)">驳回</el-button>
      </div>
    </div>

    <!-- 信息双栏卡片：基础申请信息 + 审批与开单状态 -->
    <el-row :gutter="14">
      <el-col :md="14" :xs="24">
        <div class="card">
          <h3>申请基本信息</h3>
          <el-descriptions :column="mobile ? 1 : 2" border size="small">
            <el-descriptions-item label="使用人">
              <span>{{ r.user }}</span>
              <span v-if="r.created_by !== r.user" class="muted">（{{ r.created_by }} 代申请）</span>
            </el-descriptions-item>
            <el-descriptions-item label="预计归还日">
              <span class="num">{{ r.expected_return }}</span>
            </el-descriptions-item>
            <el-descriptions-item label="项目编码">
              <span class="inline-copy">
                <span class="mono">{{ r.project || '—' }}</span>
                <el-button v-if="r.project" link class="copy-ic-btn" title="复制项目编码" @click="doCopy(r.project, '项目编码')">
                  <el-icon><CopyDocument /></el-icon>
                </el-button>
              </span>
            </el-descriptions-item>
            <el-descriptions-item label="项目名称">
              <span class="inline-copy">
                <span>{{ r.project_name || '—' }}</span>
                <el-button v-if="r.project_name" link class="copy-ic-btn" title="复制项目名称" @click="doCopy(r.project_name, '项目名称')">
                  <el-icon><CopyDocument /></el-icon>
                </el-button>
              </span>
            </el-descriptions-item>
            <el-descriptions-item label="客户代码">
              <span class="inline-copy">
                <span class="mono">{{ r.customer_code || '—' }}</span>
                <el-button v-if="r.customer_code" link class="copy-ic-btn" title="复制客户代码" @click="doCopy(r.customer_code, '客户代码')">
                  <el-icon><CopyDocument /></el-icon>
                </el-button>
              </span>
            </el-descriptions-item>
            <el-descriptions-item label="领料原因">
              {{ dictName('REASON', r.reason_code) }}
            </el-descriptions-item>
            <el-descriptions-item label="领料原因明细备注" :span="2">
              <span class="inline-copy">
                <span>{{ r.remark || '—' }}</span>
                <el-button v-if="r.remark" link class="copy-ic-btn" title="复制备注" @click="doCopy(r.remark, '领料备注')">
                  <el-icon><CopyDocument /></el-icon>
                </el-button>
              </span>
            </el-descriptions-item>
          </el-descriptions>
        </div>
      </el-col>

      <el-col :md="10" :xs="24">
        <div class="card">
          <h3>审批与开单状态</h3>
          <el-descriptions :column="1" border size="small">
            <el-descriptions-item label="当前审核人">
              <span>{{ r.approver || '—' }}</span>
              <span v-if="r.escalated_to" class="muted">（已升级至 {{ r.escalated_to }}）</span>
            </el-descriptions-item>
            <el-descriptions-item label="审核结论">
              <el-tag :type="decisionResult.type" size="small">{{ decisionResult.label }}</el-tag>
            </el-descriptions-item>
            <el-descriptions-item v-if="r.decided_by" label="审核人 / 时间">
              <span>{{ r.decided_by }}{{ { DELEGATE: '（代理）', ESCALATED: '（升级审核）', ROLE: '（审核岗）', ADMIN: '（管理员）' }[r.decided_as] || '' }}</span>
              <span class="muted num" style="margin-left: 8px">{{ r.decided_at }}</span>
            </el-descriptions-item>
            <el-descriptions-item v-if="r.decision_note" label="审核意见">
              {{ r.decision_note }}
            </el-descriptions-item>
            <el-descriptions-item v-if="r.issue_claimed_by" label="开单接单人">
              <span>{{ r.issue_claimed_by }}</span>
              <span v-if="r.issue_claimed_at" class="muted num" style="margin-left: 8px">{{ r.issue_claimed_at }}</span>
            </el-descriptions-item>
            <el-descriptions-item v-if="r.returned_by" label="退单记录">
              <div class="cell-stack">
                <span>{{ r.returned_by }} <span class="muted num">{{ r.returned_at }}</span></span>
                <span class="cell-sub">{{ r.return_note }}</span>
              </div>
            </el-descriptions-item>
            <el-descriptions-item v-if="r.bound_docs?.length" label="已绑 ERP 单">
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
                  <el-button link class="copy-ic-btn" title="复制 ERP 单号" @click="doCopy(doc.no, 'ERP 单号')">
                    <el-icon><CopyDocument /></el-icon>
                  </el-button>
                </span>
              </div>
            </el-descriptions-item>
          </el-descriptions>
        </div>
      </el-col>
    </el-row>

    <!-- 物料明细表 -->
    <div class="card">
      <div class="section-head">
        <h3>
          物料明细
          <span class="count-pill">{{ r.items.length }} 项</span>
        </h3>
        <span v-if="r.status === 'APPROVED' || r.has_lines" class="muted">
          已开齐 {{ r.issued_item_count ?? 0 }}/{{ r.total_item_count ?? r.items.length }} 项
          <template v-if="r.bound_docs?.length"> · 已绑定 {{ r.bound_docs.length }} 张 ERP 单</template>
        </span>
      </div>
      <el-table :data="r.items" size="small" border>
        <el-table-column label="物料编码" width="160">
          <template #default="{ row }">
            <span class="inline-copy">
              <span class="mono">{{ row.material_code }}</span>
              <el-button v-if="row.material_code" link class="copy-ic-btn" title="复制物料编码" @click="doCopy(row.material_code, '物料编码')">
                <el-icon><CopyDocument /></el-icon>
              </el-button>
            </span>
          </template>
        </el-table-column>
        <el-table-column label="物料名称" min-width="140">
          <template #default="{ row }">
            <span class="inline-copy">
              <span>{{ row.material }}</span>
              <el-button v-if="row.material" link class="copy-ic-btn" title="复制物料名称" @click="doCopy(row.material, '物料名称')">
                <el-icon><CopyDocument /></el-icon>
              </el-button>
            </span>
          </template>
        </el-table-column>
        <el-table-column label="规格型号" min-width="170">
          <template #default="{ row }">
            <span class="inline-copy">
              <span class="muted">{{ row.spec || '—' }}</span>
              <el-button v-if="row.spec" link class="copy-ic-btn" title="复制规格型号" @click="doCopy(row.spec, '规格型号')">
                <el-icon><CopyDocument /></el-icon>
              </el-button>
            </span>
          </template>
        </el-table-column>
        <el-table-column label="申请数量" width="95" align="right">
          <template #default="{ row }"><span class="num">{{ row.qty }} {{ row.unit }}</span></template>
        </el-table-column>
        <el-table-column label="已开数量" width="115" align="right">
          <template #default="{ row }">
            <div class="cell-stack" style="align-items: flex-end">
              <b class="num">{{ row.issued_qty ?? 0 }} {{ row.unit }}</b>
              <el-tag v-if="row.issue_done" size="small" type="success" effect="plain">已开齐</el-tag>
              <el-tag v-else-if="+(row.issued_qty || 0) > 0" size="small" type="warning" effect="plain">待开 {{ row.remaining_qty }}</el-tag>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="绑定 ERP 单 / 领用行" min-width="260">
          <template #default="{ row }">
            <div v-if="row.lines?.length" class="line-list">
              <div v-for="l in row.lines" :key="l.id" class="line-card">
                <span v-if="l.erp_doc_no" class="mono"><b>{{ l.erp_doc_no }}</b><template v-if="l.erp_line_no"> #{{ l.erp_line_no }}</template></span>
                <span v-if="l.qty" class="num">{{ l.qty }} {{ row.unit }}</span>
                <router-link :to="`${mobile ? '/m' : ''}/line/${l.id}`" class="mono">{{ l.code }}</router-link>
                <el-tag v-if="l.erp_cancel_status === 'B'" size="small" type="danger">已作废</el-tag>
                <el-tag v-else-if="l.erp_approved === false" size="small" type="warning" effect="plain">{{ l.erp_doc_status_name || '未审核' }}</el-tag>
                <el-tag :type="l.signed ? 'success' : 'info'" size="small" effect="plain">{{ l.signed ? '已签收' : '待签收' }}</el-tag>
                <el-button v-if="l.can_unbind" size="small" link type="danger" @click="doUnbind(l)">撤销绑定</el-button>
              </div>
            </div>
            <span v-else class="muted">未开单</span>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <!-- 流转与审批记录 -->
    <div v-if="r.logs?.length" class="card">
      <h3>流转与审批记录</h3>
      <el-timeline>
        <el-timeline-item
          v-for="lg in [...r.logs].reverse()"
          :key="lg.id"
          :timestamp="lg.created_at"
          :type="logType(lg.action)"
          placement="top"
        >
          <div class="log-head">
            <b>{{ lg.action_name }}</b>
            <el-tag size="small" effect="plain" type="info">{{ lg.operator }}</el-tag>
          </div>
          <div v-if="lg.note" class="muted" style="margin-top: 3px">{{ lg.note }}</div>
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
  formatCascadeHint,
  getRequisition,
  releaseIssueRequisition,
  returnRequisition,
  unbindErpLine
} from '../apis/requisitions'
import ReqEditDialog from '../components/ReqEditDialog.vue'
import { hasPerm, isAdmin, store } from '../store'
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
const claimBusy = ref(false)
const editOpen = ref(false)

const decisionResult = computed(() => {
  if (!r.value?.decided_by) return { label: r.value?.status === 'CANCELLED' ? '已撤回' : '待审核', type: 'info' }
  if (r.value.status === 'REJECTED') return { label: '已驳回', type: 'danger' }
  return { label: '已通过', type: 'success' }
})

const totalLinesCount = computed(() => (r.value?.items || []).reduce((s, it) => s + (it.lines?.length || 0), 0))
const signedLinesCount = computed(() =>
  (r.value?.items || []).reduce((s, it) => s + (it.lines || []).filter(l => l.signed).length, 0)
)
const signStepDesc = computed(() => {
  if (!totalLinesCount.value) return '等待开单'
  if (signedLinesCount.value >= totalLinesCount.value && r.value?.issue_done) return `全部已签收 (${signedLinesCount.value}行)`
  return `已签收 ${signedLinesCount.value}/${totalLinesCount.value} 行`
})
const stepActive = computed(() => {
  if (!r.value) return 0
  if (r.value.status === 'PENDING' || r.value.status === 'REJECTED' || r.value.status === 'CANCELLED') return 1
  if (r.value.status === 'RETURNED') return 2
  if (!r.value.issue_done) return 2
  if (totalLinesCount.value && signedLinesCount.value >= totalLinesCount.value) return 4
  return 3
})
const stepProcessStatus = computed(() => {
  if (!r.value) return 'process'
  if (r.value.status === 'REJECTED' || r.value.status === 'RETURNED') return 'error'
  if (r.value.status === 'CANCELLED') return 'wait'
  return 'process'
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
  } finally { pushingTodo.value = false }
}

async function decide(approve) {
  if (deciding.value) return
  deciding.value = true
  try {
    await decideRequisition(r.value.id, { approve, note: note.value })
    ElMessage.success(approve ? '已同意' : '已驳回')
    await load()
  } finally { deciding.value = false }
}

function copyReq() { router.push(`${mobile.value ? '/m' : ''}/apply?copy=${r.value.id}`) }
function goIssueWorkbench() {
  sessionStorage.removeItem('rmlm_mobile')
  sessionStorage.setItem('rmlm_pc', '1')
  router.push(`/warehouse?tab=issue&req=${r.value.id}`)
}
async function doClaimIssue() {
  if (claimBusy.value) return
  claimBusy.value = true
  try {
    const takingOver = !!r.value?.issue_claimed_by
    await claimIssueRequisition(r.value.id)
    ElMessage.success(takingOver ? '已接管此单，可前往出库配单绑定金蝶领料单' : '已接单锁定，可前往出库配单绑定金蝶领料单')
    await load()
  } finally { claimBusy.value = false }
}
async function doReleaseIssue() {
  if (claimBusy.value) return
  claimBusy.value = true
  try {
    await releaseIssueRequisition(r.value.id)
    ElMessage.success('已释放接单，已重新推送给全体领料对账员')
    await load()
  } finally { claimBusy.value = false }
}

async function doReturnReq() {
  let reason = ''
  try {
    const res = await ElMessageBox.prompt(
      '请填写退单原因（如仓库无库存、物料禁用、项目或数量有误），提交后将打回给申请人修改重提或删除。',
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
  try {
    await ElMessageBox.confirm('确定撤回该待审核申请？', '撤回申请', { type: 'warning', confirmButtonText: '确认撤回' })
  } catch { return }
  await cancelRequisition(r.value.id)
  ElMessage.success('已撤回')
  load()
}

async function remove() {
  const row = r.value
  let msg = `确认删除申请「${row.no}」？删除后无法恢复。`
  let title = '删除申请'
  if (row.has_lines) {
    const docNos = (row.bound_docs || []).map(d => d.no).filter(Boolean)
    const docHint = docNos.length ? `（关联金蝶单据：${docNos.join('、')}）` : ''
    title = '强制删除已开单申请'
    msg = `申请「${row.no}」已开单生成领用行${docHint}。作为系统管理员强制删除将级联清理其全部领用台账行（含拆分子行）、流转事件、物料码、退库分摊与关联待办且无法恢复！金蝶只读单据镜像将保留并释放原绑定与分摊、自动刷新对账（若关联单据已逐单关账或所在月份已关账，请再次确认风险）。`
  } else if (row.status === 'APPROVED') {
    title = '删除已审核申请'
    msg = `申请「${row.no}」已通过审核${row.issue_claimed_by ? `（当前由 ${row.issue_claimed_by} 开单处理中）` : ''}。确认作为系统管理员直接删除并清理关联待开单待办？删除后无法恢复。`
  }
  try {
    await ElMessageBox.confirm(msg, title, { type: 'warning', confirmButtonText: '确认删除' })
  } catch { return }
  const res = await deleteRequisition(row.id)
  ElMessage.success(`已删除${formatCascadeHint(res)}`)
  if (!mobile.value) {
    closeTab('/req/:id', '')
    router.replace('/reqs')
  } else {
    router.replace('/m/reqs')
  }
}

function onEdited() { load() }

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
.step-card { padding: 14px 18px; }
.approve-card { border-color: #c8defc; background: #fafdff; }
.approve-row { display: flex; gap: 10px; align-items: center; }
.bound-docs-wrap { display: flex; flex-wrap: wrap; gap: 6px; }
.bound-doc-pill {
  display: inline-flex; align-items: center; gap: 5px;
  padding: 2px 8px; background: #f5f9ff; border: 1px solid #d7e5fb;
  border-radius: 6px; font-size: 12px;
}
.line-list { display: flex; flex-direction: column; gap: 6px; }
.line-card {
  display: inline-flex; align-items: center; gap: 8px; flex-wrap: wrap;
  padding: 4px 8px; background: var(--surface-sub); border: 1px solid var(--line-soft);
  border-radius: 6px; font-size: 12px;
}
.log-head { display: flex; align-items: center; gap: 8px; }
</style>
