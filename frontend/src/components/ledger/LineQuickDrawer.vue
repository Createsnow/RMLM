<template>
  <el-drawer
    v-model="open"
    :size="wide ? 'min(1120px, 100%)' : 'min(820px, 100%)'"
    title="物料办理"
    :close-on-press-escape="!activeBatchAction"
    :with-header="false"
    destroy-on-close
    append-to-body
    class="line-drawer"
  >
    <div v-if="failed" class="load-failed" role="alert">
      <span>{{ $t('drawer.loadError') }}</span>
      <el-button type="primary" plain @click="retry++">{{ $t('drawer.retry') }}</el-button>
      <el-button @click="open = false">{{ $t('drawer.close') }}</el-button>
    </div>
    <div v-else-if="detail" class="ld-shell" v-loading="loading">
      <LedgerMaterialHeader
        :rows="materials"
        :index="index"
        :line="detail"
        :wide="wide"
        @change="index = $event"
        @copy="doCopy"
        @resize="wide = !wide"
        @close="open = false"
        @delete="deleteLine"
        @labels="handleAction('labels')"
        @open-detail="openFullDetail"
      />

      <template v-if="!loading">
        <nav class="ld-tabs" :aria-label="$t('drawer.tabs')">
          <button
            v-for="item in tabs"
            :key="item.key"
            type="button"
            :aria-pressed="tab === item.key"
            @click="selectTab(item.key)"
          >
            {{ $t('drawer.' + item.key) }}
            <span v-if="item.todo" class="count-pill warn">{{ item.todo }}</span>
            <span v-if="item.count" class="count-pill">{{ item.count }}</span>
            <span v-if="item.labPending" class="lab-badge">待回填 {{ item.labPending }}</span>
          </button>
        </nav>

        <div :key="tab" class="ld-body" :class="{ 'flow-body': tab === 'timeline' }">
          <!-- Tab 1：流向办理 -->
          <template v-if="tab === 'actions'">
            <div v-if="batch" class="todo-strip primary">
              <b>批量办理</b> · 全部 {{ rows.length }} 行<template v-if="proxyCount">（含 {{ proxyCount }} 行代录）</template>
            </div>
            <div v-else-if="flow.isProxy" class="todo-strip">
              <b>代录提醒</b> · 正在为 {{ detail.holder }} 办理，登记后通知持有人
            </div>

            <div v-if="staleSelection" class="todo-strip bad" role="alert">
              <b>勾选行状态已变化</b> · 请刷新台账后重新勾选
              <span class="grow" />
              <el-button size="small" type="primary" plain @click="emit('done')">刷新台账</el-button>
            </div>

            <template v-else>
              <div v-if="!batch && detail.locked" class="todo-strip bad">
                <b>已锁定</b> · {{ detail.lock_reason || '结存异常' }}
                <span class="grow" />
                <el-button v-if="detail.actions?.unlock" size="small" type="danger" @click="handleAction('unlock')">管理员解锁</el-button>
              </div>

              <div v-if="!batch && detail.status === 'S0' && !detail.locked" class="todo-strip" :class="detail.erp_approved === false || detail.sign_mismatch ? 'bad' : 'primary'">
                <b>{{ flow.detailTitle }}</b>
                <span class="grow" />
                <el-button
                  v-if="detail.actions?.sign && detail.erp_approved !== false"
                  size="small" type="primary" :plain="!flow.ownerIsMe"
                  @click="handleAction('sign')"
                >{{ flow.ownerIsMe ? '立即本人签收' : '代签收' }}</el-button>
                <el-button v-if="detail.actions?.unbind" size="small" type="danger" plain @click="handleAction('unbind')">撤销绑定</el-button>
              </div>

              <div v-if="!batch && detail.pending_transfer" class="todo-strip">
                <b>{{ detail.pending_transfer.to_user ? `转交待确认 → ${detail.pending_transfer.to_user}` : `外部待认领 · ${detail.pending_transfer.external}` }}</b>
                <span class="grow" />
                <template v-if="detail.actions?.confirm_transfer">
                  <el-button size="small" type="primary" @click="handleAction('accept_transfer')">确认接收</el-button>
                  <el-button size="small" @click="handleAction('reject_transfer')">拒绝</el-button>
                </template>
                <template v-if="detail.actions?.assign_transfer">
                  <RemoteSelect v-model="assignTo" kind="user" :exclude="[detail.holder_id]" style="width: 170px" />
                  <el-button size="small" type="primary" :disabled="!assignTo" @click="assignTransfer(assignTo)">指派</el-button>
                </template>
                <el-button v-if="detail.actions?.cancel_transfer" size="small" @click="cancelTransfer">撤回转交</el-button>
              </div>

              <div v-if="!batch && detail.pending_request" class="todo-strip primary">
                <b>在途申请</b> · {{ pendingRequestSummary(detail.pending_request) }}（待审核）
                <span class="grow" />
                <el-button v-if="isAdmin()" size="small" type="danger" plain @click="removePendingRequest">删除申请</el-button>
              </div>

              <div v-if="!batch && detail.status === 'S5' && !detail.locked" class="todo-strip bad">
                <b>超期未结案</b> · 禁止暂存/外出，请清零或改期
              </div>

              <div v-for="labEv in pendingLabEvents" :key="labEv.id" class="todo-strip">
                <b>实验待回填</b> · #{{ labEv.id }} {{ labEv.note || '可靠性实验' }}（截止 {{ labDeadline(labEv.created_at) }}）
                <span class="grow" />
                <el-button size="small" type="warning" @click="openLabInFlow(labEv.id)">去流转记录回填 ›</el-button>
              </div>

              <div v-if="!batch && pendingRetNum > 0" class="todo-strip">
                <b>退仓待核销 {{ pendingQuantity }} {{ detail.unit }}</b>（良品 {{ detail.return_pending }} · 报废 {{ detail.scrap_pending }}）
                <span class="grow" />
                <el-button
                  v-if="flow.primaryAction?.key === 'go_dispose'"
                  size="small" type="primary"
                  @click="handleAction('go_dispose', flow.primaryAction)"
                >{{ flow.primaryAction.label }}<el-icon><TopRight /></el-icon></el-button>
                <el-button v-else size="small" link type="primary" @click="openNowInFlow">查看核销对照 ›</el-button>
              </div>

              <div v-if="!batch && +detail.erp_downstream_unallocated > 0 && +detail.balance > 0" class="todo-strip">
                <span>{{ $t('drawer.downstream', { qty: detail.erp_downstream_unallocated, unit: detail.unit }) }}</span>
                <span class="grow" />
                <el-button size="small" link type="primary" @click="openNowInFlow">查看对照 ›</el-button>
              </div>

              <LineActionGuide :line="detail" :flow="flow" :batch-actions="batch ? actions : null" @action="handleAction" />
            </template>
          </template>

          <!-- Tab 2：流转记录（F3 左侧箭头主干 + 结存推演 + 右侧节点信息与原地回填） -->
          <DrawerFlowView
            v-else-if="tab === 'timeline'"
            ref="flowView"
            :line="inspection"
            :flow="flow"
            :batch="batch"
            :can-reverse="canReverse"
            :saving-conclusion="savingConclusion"
            @action="handleAction"
            @reverse="reverse"
            @submit-conclusion="submitConclusion"
            @assign-transfer="assignTransfer"
            @cancel-transfer="cancelTransfer"
            @remove-request="removePendingRequest"
            @copy="doCopy"
            @close="open = false"
            @go-actions="selectTab('actions')"
          />
        </div>
      </template>

      <BatchDestinationDialog
        v-if="activeBatchAction"
        v-model:index="editIndex"
        :rows="rows"
        :action="activeBatchAction"
        @close="closeBatchAction"
        @done="emit('done')"
      />
      <LineOps v-if="!batch" ref="ops" :line="detail" ledger-drawer @done="onOpDone" />
    </div>
    <div v-else v-loading="loading" class="ld-shell" />
  </el-drawer>
</template>

<script setup>
import { computed, nextTick, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api } from '../../api'
import { deleteLedgerLine, deleteLineRequest, formatCascadeHint } from '../../apis/requisitions'
import { hasPerm, isAdmin, store } from '../../store'
import { copyText } from '../../utils'
import { describeLineFlow, pendingRequestSummary } from '../../ledgerFlow'
import { batchAction, selectionChanged } from '../../ledgerBatch'
import BatchDestinationDialog from './BatchDestinationDialog.vue'
import DrawerFlowView from './DrawerFlowView.vue'
import LedgerMaterialHeader from './LedgerMaterialHeader.vue'
import LineActionGuide from './LineActionGuide.vue'
import { labDeadline } from './drawerFlow'
import { pendingReturnQty } from './drawerReturns'
import { drawerTabs, defaultDrawerTab } from './drawerTabs'
import LineOps from '../LineOps.vue'
import RemoteSelect from '../RemoteSelect.vue'

const props = defineProps({
  modelValue: Boolean,
  lineId: { type: Number, default: null },
  initialLine: { type: Object, default: null },
  rows: { type: Array, default: () => [] },
  actions: { type: Array, default: () => [] }
})
const emit = defineEmits(['update:modelValue', 'updated', 'deleted', 'unbind', 'close', 'done'])

const router = useRouter()
const batch = computed(() => props.rows.length > 1)
const index = ref(0)
const editIndex = ref(0)
const activeBatchAction = ref(null)
const staleSelection = ref(false)
const wide = ref(false)
const open = computed({
  get: () => props.modelValue,
  set: v => {
    if (!batch.value) emit('update:modelValue', v)
    else if (!v) emit('close')
  }
})

const tab = ref('actions')
const flowView = ref(null)
const loading = ref(false)
const failed = ref(false)
const retry = ref(0)
const detail = ref(null)
const ops = ref()
const assignTo = ref(null)
const savingConclusion = ref(false)

const currentId = computed(() => batch.value ? props.rows[index.value]?.id : props.lineId)
const materials = computed(() => batch.value ? props.rows : [detail.value])
const proxyCount = computed(() => props.rows.filter(row => row.holder_id !== store.user.id).length)
// 批量查看流转记录时，仅展示当前行的明细，避免误办单行业务。
const inspection = computed(() => batch.value ? { ...detail.value, actions: {} } : detail.value)
const canReverse = computed(() => !batch.value && detail.value?.actions?.reversal && hasPerm('reversal:request', 'recon:close'))
const transferRecipient = computed(() => {
  const transfer = detail.value?.pending_transfer
  return transfer?.to_user_id === store.user?.id ? '您' : transfer?.to_user || '受让人'
})
const flow = computed(() => {
  const line = detail.value
  if (!line) return { steps: [], urgency: 'normal' }
  const result = describeLineFlow(line, store.user, hasPerm, { ledgerDrawer: true })
  if (line.status === 'S7' && line.lab_pending?.length && !line.locked) {
    result.detailGuide = '实物已结案，仍需在「流转记录」中按送检节点回填实验结论。回填不会再次扣减结存。'
  }
  if (result.primaryAction?.key === 'accept_transfer' && line.pending_transfer.to_user_id !== store.user?.id) {
    result.detailGuide = `当前持有人「${line.holder}」已发起转交（原因：${line.pending_transfer.reason || '—'}）。您正在代受让人确认，接收后${transferRecipient.value}将成为持有人并承接后续归还责任。`
  }
  return result
})
const pendingQuantity = computed(() => pendingReturnQty(detail.value) ?? '—')
const pendingRetNum = computed(() => +(pendingReturnQty(detail.value) || 0))
const pendingLabEvents = computed(() => {
  if (batch.value || !detail.value?.lab_pending?.length) return []
  const ids = new Set(detail.value.lab_pending)
  return (detail.value.events || []).filter(e => ids.has(e.id))
})
const tabs = computed(() => drawerTabs(detail.value))

function selectTab(key) {
  tab.value = key
}

async function openLabInFlow(eventId) {
  selectTab('timeline')
  await nextTick()
  flowView.value?.locateEvent(eventId)
}

async function openNowInFlow() {
  selectTab('timeline')
  await nextTick()
  flowView.value?.selectNode('now')
}

function openFullDetail() {
  if (!detail.value?.id) return
  open.value = false
  router.push(`/line/${detail.value.id}`)
}

watch(
  [() => props.modelValue, currentId, retry],
  async ([visible, id], _, onCleanup) => {
    if (!visible || !id) return
    let stale = false
    onCleanup(() => { stale = true })
    detail.value = batch.value ? props.rows[index.value] : props.initialLine?.id === id ? props.initialLine : null
    assignTo.value = null
    loading.value = true
    failed.value = false
    try {
      const line = await api.get(`/api/lines/${id}`)
      if (stale) return
      detail.value = line
      if (batch.value && selectionChanged(props.rows[index.value], line, props.actions)) staleSelection.value = true
      if (!batch.value || !tabs.value.some(t => t.key === tab.value)) selectTab(defaultDrawerTab(line))
    } catch {
      if (!stale) failed.value = true
    } finally {
      if (!stale) loading.value = false
    }
  },
  { immediate: true }
)

function closeBatchAction() {
  activeBatchAction.value = null
  index.value = editIndex.value
}

async function doCopy(val, label) {
  if (!val) return
  const ok = await copyText(val)
  ElMessage[ok ? 'success' : 'warning'](ok ? `已复制${label}：${val}` : '复制失败，请手动复制')
}

async function handleAction(key, act) {
  if (!detail.value || loading.value) return
  if (batch.value) {
    if (staleSelection.value || activeBatchAction.value) return
    editIndex.value = index.value
    activeBatchAction.value = batchAction(props.actions, key)
    return
  }
  if (key === 'labels') {
    open.value = false
    router.push(`/labels?ids=${detail.value.id}`)
    return
  }
  if (key === 'go_dispose') {
    if (!act?.route) return
    open.value = false
    router.push(act.route)
    return
  }
  if (key === 'accept_transfer') return decideTransfer(true)
  if (key === 'reject_transfer') return decideTransfer(false)
  if (key === 'cancel_transfer') return cancelTransfer()
  if (key === 'unbind') return emit('unbind', detail.value)
  if (key === 'unlock') return unlockLine()
  ops.value?.open(act?.kind || key, act)
}

function updateLine(res) {
  if (open.value && props.lineId === res.id) {
    detail.value = res
  }
  emit('updated', res)
}

function onOpDone(res, kind) {
  updateLine(res)
  if (kind === 'sign' && res.result?.lines) {
    ElMessageBox.alert(`扫了 ${res.result.lines.length} 个仓储条码，已分成 ${res.result.lines.length} 条领用行：${res.result.lines.map(x => `${x.code}（${x.qty}）`).join('、')}`, '签收完成')
  }
  if (kind === 'split' && res.result) {
    ElMessageBox.confirm(`已生成新码：${res.result.children.join('、')}${res.result.remainder_code ? '，余量新码 ' + res.result.remainder_code : ''}。请打印新标签贴在对应实物上，原标签撕下作废。`, '拆分完成', { confirmButtonText: '打印标签' })
      .then(() => {
        open.value = false
        router.push(`/labels?codes=${[...res.result.children, res.result.remainder_code].filter(Boolean).join(',')}`)
      }).catch(() => {})
  }
}

async function decideTransfer(accept) {
  const line = detail.value
  if (!line?.pending_transfer) return
  if (accept) {
    try {
      await ElMessageBox.confirm(
        `确认接收来自 ${line.holder} 的物料「${line.material}」（结存 ${line.balance} ${line.unit}）？接收后${transferRecipient.value}将成为持有人并承接后续归还期限。`,
        '确认接收转交',
        { confirmButtonText: '确认接收', cancelButtonText: '取消', type: 'info' }
      )
    } catch { return }
    if (!open.value || detail.value !== line) return
  }
  const res = await api.post(`/api/transfers/${line.pending_transfer.id}/decide?accept=${accept}`)
  ElMessage.success(accept ? (res.holder_id === store.user?.id ? '已接收，您现在是持有人' : `已确认接收，持有人变更为 ${res.holder}`) : '已拒绝')
  updateLine(res)
}

async function assignTransfer(toUserId) {
  const targetId = toUserId ?? assignTo.value
  if (!targetId || !detail.value?.pending_transfer) return
  const res = await api.post(`/api/transfers/${detail.value.pending_transfer.id}/assign?to_user_id=${targetId}`)
  if (props.lineId === res.id) assignTo.value = null
  ElMessage.success('已指派，等待受让人确认')
  updateLine(res)
}

async function cancelTransfer() {
  const line = detail.value
  if (!line?.pending_transfer) return
  try {
    await ElMessageBox.confirm(`确认撤回物料 ${line.code} 的待确认转交？`, '撤回转交', {
      type: 'warning', confirmButtonText: '确认撤回', cancelButtonText: '取消'
    })
  } catch { return }
  if (!open.value || detail.value !== line) return
  const res = await api.post(`/api/transfers/${line.pending_transfer.id}/cancel`)
  ElMessage.success('已撤回转交')
  updateLine(res)
}

async function submitConclusion({ event, text, photos }) {
  if (batch.value || savingConclusion.value || !event || !detail.value?.lab_pending?.includes(event.id)) return
  if (!String(text || '').trim()) {
    ElMessage.warning('请填写实验结论')
    return
  }
  savingConclusion.value = true
  try {
    const res = await api.post(`/api/events/${event.id}/conclusion`, { text: text.trim(), photos: photos || [] })
    ElMessage.success('已回填实验结论')
    flowView.value?.clearDraft(event.id)
    updateLine(res)
    const created = [...(res.events || [])].reverse().find(e => e.etype === 'CONCLUSION' && Number(e.extra?.for) === event.id)
    if (created) {
      await nextTick()
      flowView.value?.locateEvent(created.id)
    }
  } finally {
    savingConclusion.value = false
  }
}

async function unlockLine() {
  const line = detail.value
  let reason = ''
  try {
    const res = await ElMessageBox.prompt(
      `确认解锁领用行 ${line.code}？解锁前系统会校验结存已恢复在正常范围内。`,
      '管理员解锁',
      {
        confirmButtonText: '确认解锁',
        inputPlaceholder: '必填：解锁原因',
        inputValidator: v => (v || '').trim() ? true : '请填写解锁原因'
      }
    )
    reason = res.value
  } catch { return }
  if (!open.value || detail.value !== line) return
  const updated = await api.post(`/api/lines/${line.id}/unlock`, { reason })
  ElMessage.success(`已解锁 ${line.code}`)
  updateLine(updated)
}

async function reverse(event) {
  const line = detail.value
  if (!canReverse.value) return
  let reason
  try {
    const result = await ElMessageBox.prompt(
      '请填写冲销原因。冲销经复核通过后生效，具备关账复核权限时可自行复核。',
      `冲销 ${event.etype_name} ${event.qty}`
    )
    reason = result.value
  } catch { return }
  if (!open.value || detail.value !== line) return
  await api.post('/api/reversals', { event_id: event.id, reason })
  ElMessage.success(hasPerm('recon:close') ? '冲销已提交，可前往「冲销复核」处理' : '冲销已提交，等待关账复核员处理')
  if (open.value && detail.value === line) retry.value++
  emit('updated')
}

async function removePendingRequest() {
  const req = detail.value?.pending_request
  if (batch.value || !isAdmin() || !req) return
  try {
    await ElMessageBox.confirm(
      `确认作为系统管理员删除「${pendingRequestSummary(req)}」待审申请并清理关联待办？删除后无法恢复。`,
      '删除延期申请', { type: 'warning', confirmButtonText: '确认删除' }
    )
  } catch { return }
  if (!open.value || detail.value?.pending_request !== req) return
  await deleteLineRequest(req.id)
  ElMessage.success('已删除延期申请')
  if (open.value && detail.value?.pending_request === req) retry.value++
  emit('updated')
}

async function deleteLine() {
  const cur = detail.value
  if (batch.value || !cur?.actions?.delete) return
  const docHint = cur.erp_doc_no ? `（关联金蝶单据：${cur.erp_doc_no} #${cur.erp_line_no || ''}）` : ''
  const childHint = cur.children?.length ? `及其 ${cur.children.length} 条拆分子行、` : '（含拆分子行）、'
  try {
    await ElMessageBox.confirm(
      `确认作为系统管理员强制删除领用行「${cur.code}」（${cur.material}，状态：${cur.status_name}）${docHint}？删除后将级联清理该行${childHint}全部流转事件、物料码、退库分摊与关联待办且无法恢复！金蝶只读单据镜像将保留并释放原绑定与分摊、自动刷新对账（若关联单据已逐单关账或所在月份已关账，请再次确认风险）。`,
      '强制删除领用台账行',
      { type: 'warning', confirmButtonText: '确认删除' }
    )
  } catch { return }
  if (!open.value || detail.value !== cur) return
  const res = await deleteLedgerLine(cur.id)
  ElMessage.success(`已删除领用行 ${cur.code}${formatCascadeHint(res)}`)
  if (props.lineId === cur.id) open.value = false
  emit('deleted', cur)
}
</script>

<style scoped>
.ld-shell {
  height: 100%;
  display: flex;
  flex-direction: column;
  background: #fff;
  font-size: 13px;
  color: var(--ink);
  overflow: hidden;
}
.ld-tabs {
  flex: none;
  display: flex;
  align-items: center;
  padding: 0 18px;
  gap: 24px;
  border-bottom: 1px solid var(--line);
  background: var(--surface);
}
.ld-tabs button {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 40px;
  padding: 0 2px;
  background: transparent;
  color: var(--ink2);
  border: 0;
  border-bottom: 2.5px solid transparent;
  font: inherit;
  font-size: 13.5px;
  font-weight: 500;
  cursor: pointer;
}
.ld-tabs button[aria-pressed=true], .ld-tabs button:hover { color: var(--brand); }
.ld-tabs button[aria-pressed=true] { border-color: var(--brand); font-weight: 700; }
.lab-badge {
  padding: 1px 6px;
  border-radius: 5px;
  background: #fff7e8;
  border: 1px solid #f5d89e;
  color: var(--warn);
  font-size: 11px;
  font-weight: 600;
}
.ld-body {
  container-type: inline-size;
  flex: 1;
  min-height: 0;
  padding: 14px 18px;
  overflow-y: auto;
  background: var(--bg);
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.ld-body.flow-body {
  overflow: hidden;
  padding: 12px 16px;
}
.todo-strip {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  padding: 8px 12px;
  border-radius: 8px;
  font-size: 12px;
  background: #fff7e8;
  border: 1px solid #f5d89e;
  color: #8c4800;
  line-height: 1.5;
  overflow-wrap: anywhere;
}
.todo-strip.primary { background: var(--brand-soft); border-color: #c7defd; color: #184a9b; }
.todo-strip.bad { background: #fef1f0; border-color: #f7c7c3; color: #9c251e; }
.todo-strip .grow { flex: 1; min-width: 6px; }
.load-failed {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 10px;
  padding: 42px 18px;
  color: var(--ink2);
}
@media (max-width: 620px) {
  .ld-body, .ld-tabs { padding-inline: 12px; }
}
@media (pointer: coarse) {
  .ld-tabs button { min-height: 44px; }
}
</style>
<style>
.line-drawer .el-drawer__body { padding: 0 !important; }
</style>
