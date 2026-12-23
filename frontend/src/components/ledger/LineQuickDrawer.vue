<template>
  <el-drawer
    v-model="open"
    :size="wide ? 'min(1120px, 100%)' : 'min(780px, 100%)'"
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
      <LedgerMaterialHeader :rows="materials" :index="index" :line="detail" :wide="wide"
        @change="index = $event" @copy="doCopy" @resize="wide = !wide" @close="open = false"
        @step="openStep" @labs="selectTab('labs')" />

      <template v-if="!loading">
        <nav class="ld-tabs" :aria-label="$t('drawer.tabs')">
          <button v-for="item in tabs" :key="item.key" type="button" :aria-pressed="tab === item.key"
            @click="selectTab(item.key)">
            {{ $t('drawer.' + item.key) }}
            <span v-if="item.count" class="count-pill">{{ item.count }}</span>
          </button>
        </nav>
        <div :key="tab" class="ld-body" :class="{ 'actions-page': tab === 'actions', 'flow-body': tab === 'timeline' }">
          <template v-if="tab === 'actions'">
            <div v-if="batch" class="scope-message">
              <el-icon><InfoFilled /></el-icon>
              <span>本次办理全部 <strong>{{ rows.length }} 行</strong><template v-if="proxyCount">，含 {{ proxyCount }} 行代录</template>。高亮行仅用于查看明细。</span>
            </div>
            <div v-else-if="flow.isProxy" class="proxy-note">
              <strong>代录提醒</strong>
              <span v-if="detail.pending_transfer">如果代录使用或损耗，系统会通知当前持有人 {{ detail.holder }}。</span>
              <span v-else>您正在为 {{ detail.holder }} 办理，登记后将通知持有人。</span>
            </div>
            <el-alert
              v-if="!batch && detail.pending_transfer"
              :type="detail.pending_transfer.external && !detail.pending_transfer.to_user ? 'warning' : 'info'"
              :closable="false"
              :title="detail.pending_transfer.to_user
                ? `已发起转交给 ${detail.pending_transfer.to_user}${detail.pending_transfer.external ? `（外部：${detail.pending_transfer.external}）` : ''}，等待对方确认`
                : `外部·待认领：${detail.pending_transfer.external}。等待领料对账员指派系统账号`"
            >
              <div v-if="detail.actions?.assign_transfer || detail.actions?.cancel_transfer" class="tr-ops">
                <template v-if="detail.actions?.assign_transfer">
                  <RemoteSelect v-model="assignTo" kind="user" :exclude="[detail.holder_id]" style="width: 190px" />
                  <el-button size="small" type="primary" :disabled="!assignTo" @click="assignTransfer">指派受让人</el-button>
                </template>
                <el-button v-if="detail.actions?.cancel_transfer" size="small" @click="cancelTransfer">撤回转交</el-button>
              </div>
            </el-alert>

            <el-alert
              v-if="!batch && detail.pending_request"
              type="info"
              :closable="false"
              :title="`已提交「${pendingRequestSummary(detail.pending_request)}」申请（${detail.pending_request.created_at}），等待直属上级审核`"
            >
              <el-button v-if="isAdmin()" size="small" type="danger" plain @click="removePendingRequest">删除该延期申请</el-button>
            </el-alert>
            <div v-if="+detail.erp_downstream_unallocated > 0 && +detail.balance > 0" class="reminder">
              <span>{{ $t('drawer.downstream', { qty: detail.erp_downstream_unallocated, unit: detail.unit }) }}</span>
              <el-button v-if="hasReturns" link type="primary" @click="selectTab('returns')">{{ $t('drawer.returns') }} ›</el-button>
            </div>
            <div v-if="staleSelection" class="reminder" role="alert">
              所选行的状态、持有人、结存或权限已变化，请刷新台账后重新勾选。
              <el-button type="primary" plain @click="emit('done')">刷新台账</el-button>
            </div>
            <LineActionGuide v-else :line="detail" :flow="flow" :batch-actions="batch ? actions : null" @action="handleAction" />
          </template>

          <DrawerQuantity v-else-if="tab === 'quantity'" v-model:part="part" :line="detail"
            @event="showEvent" @timeline="selectTab('timeline')" @trace="selectTab('trace')" />
          <LineTimeline v-else-if="tab === 'timeline'" ref="timeline" :line="inspection" ledger-drawer
            :can-reverse="canReverse" @reverse="reverse" @quantity="showQuantity"
            @trace="selectTab('trace')" @conclusion="openConclusion" />
          <DrawerTrace v-else-if="tab === 'trace'" :line="detail" @event="showEvent" @close="open = false" />
          <DrawerReturns v-else-if="tab === 'returns'" :line="detail" />
          <DrawerLabs v-else-if="tab === 'labs'" :line="inspection" @event="showEvent" @conclusion="openConclusion" />
          <DrawerArchive v-else-if="tab === 'archive'" :line="detail" :batch="batch"
            @copy="doCopy" @delete="deleteLine" @close="open = false" />
        </div>

        <footer v-if="!batch && detail.status === 'S6' && !detail.locked" class="ld-foot">
          <span>{{ flow.primaryAction?.key === 'go_dispose' ? $t('drawer.pending') + ' ' + pendingQuantity + ' ' + detail.unit : $t('drawer.waiting') }}</span>
          <el-button v-if="flow.primaryAction?.key === 'go_dispose'" type="primary"
            @click="handleAction('go_dispose', flow.primaryAction)">
            {{ flow.primaryAction.label }}<el-icon><TopRight /></el-icon>
          </el-button>
          <el-button v-else-if="tab !== 'returns'" link type="primary" @click="selectTab('returns')">{{ $t('drawer.returns') }} ›</el-button>
        </footer>
        <footer v-else-if="tab === 'actions' && latest" class="ld-foot">
          <span>{{ $t('drawer.latest') }}　{{ latest.created_at?.slice(5, 16) }}　{{ latest.operator }} · {{ eventTitle(latest, dictName) }}
            <template v-if="+latest.qty">{{ latest.qty }} {{ detail.unit }}</template>
            <template v-if="latest.reversed"> · 已冲销</template>
            <template v-else-if="latest.status !== 'EFFECTIVE'"> · {{ eventStatusLabel(latest) }}</template>
          </span>
          <el-button link type="primary" @click="showEvent(latest.id)">{{ $t('drawer.history') }} ›</el-button>
        </footer>
        <footer v-else-if="tab !== 'actions'" class="ld-foot">
          <span>{{ flow.ownerLabel }}</span>
          <el-button type="primary" plain size="small" @click="selectTab('actions')">
            <el-icon><ArrowLeft /></el-icon>{{ $t('drawer.actions') }}
          </el-button>
        </footer>
      </template>

      <BatchDestinationDialog v-if="activeBatchAction" v-model:index="editIndex" :rows="rows" :action="activeBatchAction"
        @close="closeBatchAction" @done="emit('done')" />
      <LineOps v-if="!batch" ref="ops" :line="detail" ledger-drawer @done="onOpDone" />

      <el-dialog v-if="!batch" v-model="cdlg" title="回填实验结论" width="min(480px, 94%)" append-to-body>
        <div class="muted" style="margin-bottom: 8px"> #{{ cEvent?.id }} · {{ cEvent?.created_at }} 送可靠性实验 {{ cEvent?.qty }} {{ detail.unit }}</div>
        <div v-if="cEvent?.note" class="lab-note">{{ cEvent.note }}</div>
        <el-input v-model="cf.text" type="textarea" :rows="3" placeholder="实验项目、条件与结论，如：高低温 500 次循环后插损合格" />
        <div style="margin-top: 10px"><PhotoPicker v-model="cf.photos" /></div>
        <template #footer>
          <el-button @click="cdlg = false">取消</el-button>
          <el-button type="primary" :loading="savingConclusion" @click="submitConclusion">提交</el-button>
        </template>
      </el-dialog>
    </div>
    <div v-else v-loading="loading" class="ld-shell" />
  </el-drawer>
</template>

<script setup>
import { computed, nextTick, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api } from '../../api'
import { deleteLedgerLine, deleteLineRequest, formatCascadeHint } from '../../apis/requisitions'
import { hasPerm, isAdmin, store } from '../../store'
import { copyText, dictName } from '../../utils'
import { describeLineFlow, eventStatusLabel, pendingRequestSummary } from '../../ledgerFlow'
import { batchAction, selectionChanged } from '../../ledgerBatch'
import DrawerQuantity from './DrawerQuantity.vue'
import LineTimeline from './LineTimeline.vue'
import DrawerArchive from './DrawerArchive.vue'
import BatchDestinationDialog from './BatchDestinationDialog.vue'
import DrawerTrace from './DrawerTrace.vue'
import DrawerReturns from './DrawerReturns.vue'
import DrawerLabs from './DrawerLabs.vue'
import { pendingReturnQty } from './drawerReturns'
import { drawerTabs, defaultDrawerTab } from './drawerTabs'
import { eventTitle } from './lineQuantity'
import LineOps from '../LineOps.vue'
import PhotoPicker from '../PhotoPicker.vue'
import RemoteSelect from '../RemoteSelect.vue'
import LedgerMaterialHeader from './LedgerMaterialHeader.vue'
import LineActionGuide from './LineActionGuide.vue'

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
const part = ref('balance')
const timeline = ref(null)
const loading = ref(false)
const failed = ref(false)
const retry = ref(0)
const detail = ref(null)
const ops = ref()
const assignTo = ref(null)
const cdlg = ref(false)
const cEvent = ref(null)
const savingConclusion = ref(false)
const cf = reactive({ text: '', photos: [] })

const currentId = computed(() => batch.value ? props.rows[index.value]?.id : props.lineId)
const materials = computed(() => batch.value ? props.rows : [detail.value])
const proxyCount = computed(() => props.rows.filter(row => row.holder_id !== store.user.id).length)
// 批量查看流水和实验记录时，仅展示当前行的明细，避免误办单行业务。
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
    result.detailGuide = '实物已结案，仍需在「实验待办」中按送检记录回填结论。回填不会再次扣减结存。'
  }
  if (result.primaryAction?.key === 'accept_transfer' && line.pending_transfer.to_user_id !== store.user?.id) {
    result.detailGuide = `当前持有人「${line.holder}」已发起转交（原因：${line.pending_transfer.reason || '—'}）。您正在代受让人确认，接收后${transferRecipient.value}将成为持有人并承接后续归还责任。`
  }
  return result
})
const pendingQuantity = computed(() => pendingReturnQty(detail.value) ?? '—')
const latest = computed(() => detail.value?.events?.at(-1))
const tabs = computed(() => drawerTabs(detail.value, hasPerm('erp:view')))
const hasReturns = computed(() => tabs.value.some(item => item.key === 'returns'))

function selectTab(key) {
  tab.value = key
}

async function showEvent(id, filter = 'all') {
  selectTab('timeline')
  await nextTick()
  timeline.value?.show(filter, id)
}

function showQuantity(key) {
  part.value = key
  selectTab('quantity')
}

watch(
  [() => props.modelValue, currentId, retry],
  async ([visible, id], _, onCleanup) => {
    if (!visible || !id) return
    let stale = false
    onCleanup(() => { stale = true })
    // 列表快照仅用于加载期间显示清单。办理及单据入口需等待真实详情。
    detail.value = batch.value ? props.rows[index.value] : props.initialLine?.id === id ? props.initialLine : null
    assignTo.value = null
    cdlg.value = false
    cEvent.value = null
    loading.value = true
    failed.value = false
    try {
      const line = await api.get(`/api/lines/${id}`)
      if (stale) return
      detail.value = line
      part.value = !line.signed ? 'qty' : +line.consumed > 0 ? 'consumed' : 'balance'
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

// 表内录入只切换焦点，关闭弹窗后再同步高亮行，避免每次换格都请求详情。
function closeBatchAction() {
  activeBatchAction.value = null
  index.value = editIndex.value
}

async function openStep(step) {
  if (loading.value) return
  const line = detail.value
  if (step === 0) return selectTab('archive')
  if (step === 1 || step === 2) return showEvent(null, step === 1 ? 'sign' : 'flow')
  if (step === 3) {
    if (hasReturns.value) return selectTab('returns')
    return ElMessage.info('本行没有退仓记录。登记良品退库或报废退仓后，可在这里核对。')
  }

  const pending = line.status === 'S6'
  let message = `本行尚余 ${line.balance} ${line.unit}，请按实际去向办理。`
  if (line.locked) message = '当前行已锁定，需先核查结存。'
  else if (line.voided) message = '本行已作废，仅供追溯。'
  else if (!line.signed) message = '尚未签收，请先确认实物。'
  else if (pending) message = `本行已退仓，仍有 ${pendingQuantity.value} ${line.unit} 待核销。无需重复退仓。`
  else if (line.status === 'S7') message = '已结案，可继续追溯本行历史记录。'
  if (line.lab_pending?.length) message += ` 另有 ${line.lab_pending.length} 次实验待回填。`
  try {
    await ElMessageBox.confirm(message, '结案状态 · ' + line.code, {
      confirmButtonText: pending ? '查看退库对照' : '查看数量收支', cancelButtonText: '关闭'
    })
  } catch { return }
  if (!open.value || detail.value !== line) return
  if (pending) selectTab('returns')
  else showQuantity(line.signed ? 'balance' : 'qty')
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
    const changed = detail.value.status !== res.status
    detail.value = res
    if (changed || !tabs.value.some(item => item.key === tab.value)) selectTab(defaultDrawerTab(res))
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

async function assignTransfer() {
  const res = await api.post(`/api/transfers/${detail.value.pending_transfer.id}/assign?to_user_id=${assignTo.value}`)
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

function openConclusion(e) {
  if (batch.value || !detail.value.actions?.conclusion || !detail.value.lab_pending?.includes(e.id)) return
  cEvent.value = e
  cf.text = ''
  cf.photos = []
  cdlg.value = true
}

async function submitConclusion() {
  const target = cEvent.value
  if (savingConclusion.value || !target || !detail.value.lab_pending.includes(target.id)) return
  savingConclusion.value = true
  try {
    const res = await api.post(`/api/events/${target.id}/conclusion`, { text: cf.text, photos: cf.photos })
    if (cEvent.value === target) cdlg.value = false
    ElMessage.success('已回填实验结论')
    updateLine(res)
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
    const result = await ElMessageBox.prompt('请填写冲销原因。提交后须由其他具有关账复核权限的人员复核，通过后生效。',
      `冲销 ${event.etype_name} ${event.qty}`)
    reason = result.value
  } catch { return }
  if (!open.value || detail.value !== line) return
  await api.post('/api/reversals', { event_id: event.id, reason })
  ElMessage.success('冲销已提交，等待其他具有关账复核权限的人员复核')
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
  overflow: auto;
}
.ld-tabs {
  flex: none;
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  padding: 6px 18px 0;
  gap: 0 22px;
  border-bottom: 1px solid var(--line);
}
.ld-tabs button {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 10px 0 11px;
  background: transparent;
  color: var(--ink2);
  border: 0;
  border-bottom: 2px solid transparent;
  font: inherit;
  font-size: 14px;
  cursor: pointer;
}
.ld-tabs button[aria-pressed=true], .ld-tabs button:hover { color: var(--brand); }
.ld-tabs button[aria-pressed=true] { border-color: var(--brand); font-weight: 600; }
.ld-body { container-type: inline-size; flex: 1 0 170px; min-height: 0; padding: 14px 18px; overflow: auto; background: var(--bg); }
.ld-body.actions-page { background: white; padding-block: 18px; }
.ld-body.flow-body { display: flex; flex-direction: column; padding: 12px; }
.flow-body :deep(.timeline-board) { flex: 1; min-height: 250px; gap: 10px; }
.scope-message {
  display: flex; align-items: center; gap: 8px; padding: 10px 12px;
  background: var(--brand-soft); border-radius: 7px; color: #355c91; margin-bottom: 16px;
}
.scope-message strong, .scope-message .el-icon { color: var(--brand); }
.scope-message .el-icon { font-size: 16px; }
.proxy-note, .reminder {
  display: flex;
  gap: 12px;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 12px;
  padding: 9px 12px;
  border-radius: 8px;
  background: #fff8e6;
  color: #92400e;
  line-height: 1.55;
  overflow-wrap: anywhere;
}
.proxy-note { justify-content: flex-start; }
.proxy-note strong { flex: none; }
.tr-ops { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; margin-top: 6px; }
.actions-page > .el-alert { margin-bottom: 12px; }
.ld-foot, .load-failed {
  display: flex;
  flex: none;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
  padding: 12px 18px;
  border-top: 1px solid var(--line);
  min-height: 56px;
  font-size: 12px;
  color: var(--ink2);
  overflow-wrap: anywhere;
}
.ld-foot .el-icon { margin-inline: 3px; }
.load-failed { justify-content: center; padding-block: 42px; }
.lab-note { margin-bottom: 10px; overflow-wrap: anywhere; }
@media (max-height: 810px) {
  .ld-foot { min-height: 40px; padding-block: 9px; }
  .ld-tabs { padding-top: 4px; }
  .ld-body.actions-page { padding-block: 12px; }
  .scope-message { margin-bottom: 12px; padding: 7px 10px; }
}
@media (max-width: 620px) {
  .ld-body, .ld-foot, .ld-tabs { padding-inline: 12px; }
  .ld-tabs { gap: 0 10px; }
  .ld-tabs button { font-size: 12px; }
  .reminder { flex-wrap: wrap; }
}
@media (max-height: 600px), (max-width: 460px) {
  .ld-body { flex: 1 0 auto; overflow: visible; }
}
@media (pointer: coarse) { .ld-tabs button { min-height: 44px; } }
</style>
<style>
.line-drawer .el-drawer__body { padding: 0 !important; }
</style>
