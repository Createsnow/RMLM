<template>
  <el-drawer
    v-model="open"
    size="min(640px, 100%)"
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
      <header class="ld-head">
        <div class="ld-head-main">
          <div class="ld-title-row">
            <h3 class="ld-name">{{ detail.material }}</h3>
            <el-tag :type="STATUS_TYPE[detail.status]" size="small">{{ detail.status === 'S6' ? '退库待核销' : detail.status_name }}</el-tag>
            <el-tag v-for="fl in detail.flags" :key="fl" size="small" type="warning" effect="plain">{{ fl }}</el-tag>
          </div>
          <div class="ld-code-row">
            <span v-for="field in codeFields" :key="field.label" class="inline-copy">
              <span class="muted">{{ field.label }}</span>
              <span class="mono" :title="field.value">{{ field.value || '—' }}</span>
              <el-button
                v-if="field.value" link class="copy-ic-btn"
                :title="'复制' + field.label" :aria-label="'复制' + field.label"
                @click="doCopy(field.value, field.label)"
              >
                <el-icon><CopyDocument /></el-icon>
              </el-button>
            </span>
            <span v-if="detail.spec" class="muted ld-spec" :title="detail.spec">{{ detail.spec }}</span>
          </div>
        </div>
        <div class="ld-head-ops">
          <el-button v-if="!loading && detail.actions?.delete" size="small" type="danger" plain @click="deleteLine">
            删除
          </el-button>
          <el-button size="small" type="primary" plain @click="openFull">
            完整详情<el-icon style="margin-left: 3px"><TopRight /></el-icon>
          </el-button>
          <el-button size="small" circle text :aria-label="$t('drawer.close')" @click="open = false">
            <el-icon><Close /></el-icon>
          </el-button>
        </div>
      </header>
      <div class="ld-summary">
        <div>
          <small>{{ detail.status === 'S0' ? $t('drawer.unsigned') : $t('drawer.balance') }}</small>
          <div class="amount num">
            <strong v-if="detail.voided">—</strong>
            <strong v-else :class="{ negative: +detail.balance < 0 }">{{ detail.status === 'S0' ? detail.qty : detail.balance }} <span>{{ detail.unit }}</span></strong>
            <small v-if="detail.status !== 'S0' && !detail.voided">／ {{ detail.qty }} {{ detail.unit }}</small>
          </div>
          <small v-if="detail.voided">已作废，仅供追溯</small>
          <small v-else-if="detail.status === 'S0'">{{ detail.erp_approved === false ? (detail.erp_cancel_status === 'B' ? '金蝶已作废' : '等待金蝶审核') : '金蝶审核有效' }}</small>
          <small v-else>{{ $t('drawer.value') }}　¥{{ fmtMoney(detail.balance_amount) }}</small>
        </div>
        <div>
          <small>{{ finished ? $t('drawer.lastHolder') : $t('drawer.holder') }}</small>
          <b>{{ detail.holder || '—' }}</b>
          <small>{{ detail.location || '—' }}</small>
        </div>
        <div v-if="detail.status === 'S6'">
          <small>{{ $t('drawer.pending') }}</small>
          <b class="num warning">{{ pendingQuantity }} {{ detail.unit }}</b>
          <small>{{ $t('drawer.pendingKinds', { good: detail.return_pending, scrap: detail.scrap_pending }) }}</small>
        </div>
        <div v-else-if="detail.status === 'S7' && detail.lab_pending?.length">
          <small>{{ $t('drawer.labs') }}</small>
          <b class="warning">{{ $t('drawer.labCount', { count: detail.lab_pending.length }) }}</b>
          <small>{{ $t('drawer.labTerm') }}</small>
        </div>
        <div v-else>
          <small>{{ $t('drawer.due') }}</small>
          <b class="num">{{ detail.due_date || '—' }}</b>
          <small v-if="dueInfo.text !== detail.due_date && dueInfo.text !== '—'" :class="dueInfo.tone">{{ dueInfo.text }}</small>
        </div>
      </div>

      <template v-if="!loading">
        <nav class="ld-tabs" :aria-label="$t('drawer.tabs')">
          <button v-for="item in tabs" :key="item.key" type="button" :aria-pressed="tab === item.key"
            @click="selectTab(item.key)">
            {{ $t('drawer.' + item.key) }}
            <span v-if="item.count" class="count-pill">{{ item.count }}</span>
          </button>
        </nav>
        <div :key="tab" class="ld-body" :class="{ 'actions-page': tab === 'actions' }">
          <template v-if="tab === 'actions'">
            <div v-if="flow.isProxy" class="proxy-note">
              <strong>代录提醒</strong>
              <span v-if="detail.pending_transfer">如果代录使用或损耗，系统会通知当前持有人 {{ detail.holder }}。</span>
              <span v-else>您正在为 {{ detail.holder }} 办理，登记后将通知持有人。</span>
            </div>
            <el-alert
              v-if="detail.pending_transfer"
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
              v-if="detail.pending_request"
              type="info"
              :closable="false"
              :title="`已提交「${pendingRequestSummary(detail.pending_request)}」申请（${detail.pending_request.created_at}），等待直属上级审核`"
            />
            <div v-if="detail.lab_pending?.length" class="reminder">
              <span>{{ $t('drawer.labCount', { count: detail.lab_pending.length }) }} · {{ $t('drawer.labTerm') }}</span>
              <el-button link type="primary" @click="selectTab('labs')">{{ $t('drawer.labs') }} ›</el-button>
            </div>
            <div v-if="+detail.erp_downstream_unallocated > 0 && +detail.balance > 0" class="reminder">
              <span>{{ $t('drawer.downstream', { qty: detail.erp_downstream_unallocated, unit: detail.unit }) }}</span>
              <el-button v-if="hasReturns" link type="primary" @click="selectTab('returns')">{{ $t('drawer.returns') }} ›</el-button>
            </div>
            <LineActionGuide :line="detail" :flow="flow" @action="handleAction" />
          </template>

          <DrawerQuantity v-else-if="tab === 'quantity'" v-model:part="part" :line="detail"
            @event="showEvent" @timeline="selectTab('timeline')" @trace="selectTab('trace')" />
          <DrawerTimeline v-else-if="tab === 'timeline'" :line="detail" :event-id="eventId"
            @quantity="showQuantity" @trace="selectTab('trace')" @conclusion="openConclusion" />
          <DrawerTrace v-else-if="tab === 'trace'" :line="detail" @event="showEvent" />
          <DrawerReturns v-else-if="tab === 'returns'" :line="detail" />
          <DrawerLabs v-else-if="tab === 'labs'" :line="detail" @event="showEvent" @conclusion="openConclusion" />

          <template v-else-if="tab === 'archive'">
            <section class="ld-sec">
              <LineLifecycleSteps :steps="flow.steps" compact />
            </section>
            <section class="ld-sec">
              <div class="kv-grid">
                <div class="kv-item">
                  <span class="kv-k">{{ finished ? '最后持有人' : '当前持有人' }}</span>
                  <span class="kv-v"><b>{{ detail.holder }}</b><span v-if="detail.user && detail.user !== detail.holder" class="muted">（领用人 {{ detail.user }}）</span></span>
                </div>
                <div class="kv-item">
                  <span class="kv-k">{{ finished ? '最后位置' : '当前位置' }}</span>
                  <span class="kv-v">{{ detail.location || '—' }}</span>
                </div>
                <div class="kv-item">
                  <span class="kv-k">研发项目</span>
                  <span class="kv-v"><span class="mono">{{ detail.project }}</span> <span class="muted">{{ detail.project_name || '' }}</span></span>
                </div>
                <div class="kv-item">
                  <span class="kv-k">客户代码</span>
                  <span class="kv-v mono">{{ detail.customer_code || '—' }}</span>
                </div>
                <div class="kv-item">
                  <span class="kv-k">领料申请</span>
                  <span class="kv-v">
                    <router-link v-if="detail.requisition?.id || detail.requisition_id" :to="`/req/${detail.requisition?.id || detail.requisition_id}`" class="mono" @click="open = false">
                      {{ detail.requisition?.no || detail.requisition_no }}
                    </router-link>
                    <span v-else class="muted">—</span>
                  </span>
                </div>
                <div class="kv-item">
                  <span class="kv-k">关联 ERP 单</span>
                  <span class="kv-v">
                    <template v-if="detail.erp_doc_no">
                      <router-link v-if="hasPerm('erp:view')" class="mono" :to="{ path: '/erp', query: { q: detail.erp_doc_no, exact: '1' } }" @click="open = false">{{ detail.erp_doc_no }}</router-link>
                      <span v-else class="mono">{{ detail.erp_doc_no }}</span>
                      <span class="muted"> #{{ detail.erp_line_no }}</span>
                    </template>
                    <span v-else class="muted">—</span>
                  </span>
                </div>
                <div class="kv-item">
                  <span class="kv-k">规格型号</span>
                  <span class="kv-v">{{ detail.spec || '—' }}</span>
                </div>
                <div class="kv-item">
                  <span class="kv-k">预计归还日</span>
                  <span class="kv-v">{{ detail.due_date || '—' }}</span>
                </div>
              </div>
            </section>
          </template>
        </div>

        <footer v-if="detail.status === 'S6' && !detail.locked" class="ld-foot">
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

      <LineOps ref="ops" :line="detail" ledger-drawer @done="onOpDone" />

      <el-dialog v-model="cdlg" title="回填实验结论" width="min(480px, 94%)" append-to-body>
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
import { computed, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api } from '../../api'
import { deleteLedgerLine, formatCascadeHint } from '../../apis/requisitions'
import { hasPerm, store } from '../../store'
import { STATUS_TYPE, copyText, dictName, fmtMoney } from '../../utils'
import { describeLineFlow, eventStatusLabel, fmtDueCountdown, pendingRequestSummary } from '../../ledgerFlow'
import { ledgerCodeLabel } from '../../ledgerGroups'
import DrawerQuantity from './DrawerQuantity.vue'
import DrawerTimeline from './DrawerTimeline.vue'
import DrawerTrace from './DrawerTrace.vue'
import DrawerReturns from './DrawerReturns.vue'
import DrawerLabs from './DrawerLabs.vue'
import { pendingReturnQty } from './drawerReturns'
import { drawerTabs, defaultDrawerTab } from './drawerTabs'
import { eventTitle } from './lineQuantity'
import LineOps from '../LineOps.vue'
import PhotoPicker from '../PhotoPicker.vue'
import RemoteSelect from '../RemoteSelect.vue'
import LineLifecycleSteps from './LineLifecycleSteps.vue'
import LineActionGuide from './LineActionGuide.vue'

const props = defineProps({
  modelValue: Boolean,
  lineId: { type: Number, default: null },
  initialLine: { type: Object, default: null }
})
const emit = defineEmits(['update:modelValue', 'updated', 'deleted', 'unbind'])

const router = useRouter()
const open = computed({
  get: () => props.modelValue,
  set: v => emit('update:modelValue', v)
})

const tab = ref('actions')
const part = ref('balance')
const eventId = ref(null)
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

const codeFields = computed(() => detail.value ? [
  { label: '物料编码', value: detail.value.material_code },
  { label: ledgerCodeLabel(detail.value), value: detail.value.code }
] : [])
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
const dueInfo = computed(() => fmtDueCountdown(detail.value))
const finished = computed(() => ['S6', 'S7'].includes(detail.value?.status))
const pendingQuantity = computed(() => pendingReturnQty(detail.value) ?? '—')
const latest = computed(() => detail.value?.events?.at(-1))
const tabs = computed(() => drawerTabs(detail.value, hasPerm('erp:view')))
const hasReturns = computed(() => tabs.value.some(item => item.key === 'returns'))

function selectTab(key) {
  tab.value = key
  eventId.value = null
}

function showEvent(id) {
  selectTab('timeline')
  eventId.value = id
}

function showQuantity(key) {
  part.value = key
  selectTab('quantity')
}

watch(
  () => [props.modelValue, props.lineId, retry.value],
  async ([visible, id], _, onCleanup) => {
    if (!visible || !id) return
    let stale = false
    onCleanup(() => { stale = true })
    // 列表快照只供加载时展示摘要，操作、单据和流水等详情返回后再开放。
    detail.value = props.initialLine?.id === id ? { ...props.initialLine } : null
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
      selectTab(defaultDrawerTab(line))
    } catch {
      if (!stale) failed.value = true
    } finally {
      if (!stale) loading.value = false
    }
  },
  { immediate: true }
)

function openFull() {
  if (!detail.value?.id) return
  open.value = false
  router.push(`/line/${detail.value.id}`)
}

async function doCopy(val, label) {
  if (!val) return
  const ok = await copyText(val)
  ElMessage[ok ? 'success' : 'warning'](ok ? `已复制${label}：${val}` : '复制失败，请手动复制')
}

async function handleAction(key, act) {
  if (!detail.value) return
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
  if (!detail.value.actions?.conclusion || !detail.value.lab_pending?.includes(e.id)) return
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

async function deleteLine() {
  const cur = detail.value
  if (!cur) return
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
.ld-head {
  flex: none;
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  padding: 14px 18px;
  background: #fff;

}
.ld-head-main { min-width: 0; flex: 1; }
.ld-title-row { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.ld-name { margin: 0; font-size: 18px; font-weight: 700; color: var(--ink); line-height: 1.3; overflow-wrap: anywhere; }
.ld-code-row {
  margin-top: 4px;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px 12px;
  font-size: 12.5px;
  color: var(--ink);
  min-width: 0;
}
.ld-code-row .inline-copy { max-width: 100%; }
.ld-code-row .inline-copy .muted { white-space: nowrap; }
.ld-code-row .mono { overflow-wrap: anywhere; }
.ld-code-row .inline-copy:first-child .mono { font-weight: 600; }
.ld-spec { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.ld-head-ops { display: flex; align-items: center; gap: 6px; flex: none; }
@media (max-width: 580px) {
  .ld-head { flex-direction: column; align-items: stretch; gap: 8px; }
  .ld-head-ops { justify-content: flex-end; }
}


.ld-summary {
  flex: none;
  display: grid;
  grid-template-columns: 1.2fr .92fr 1fr;
  gap: 12px;
  background: var(--surface-sub);
  margin: 0 18px;
  padding: 11px 14px;
  border-radius: 9px;
  overflow-wrap: anywhere;
}
.ld-summary > div { display: flex; flex-direction: column; gap: 4px; min-width: 0; justify-content: center; }
.ld-summary > div + div { padding-left: 16px; border-left: 1px solid var(--line); }
.ld-summary small { font-size: 12px; line-height: 1.5; color: var(--ink2); }
.ld-summary b { font-size: 15px; line-height: 1.35; }
.amount { display: flex; align-items: baseline; gap: 7px; flex-wrap: wrap; }
.amount strong { font-size: 26px; line-height: 1.1; color: var(--brand); }
.amount strong span { font-size: 14px; font-weight: 500; }
.ld-summary .warning { color: #a95400; }
.ld-summary .danger, .amount .negative { color: var(--bad); }
.ld-tabs {
  flex: none;
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  padding: 8px 18px 0;
  gap: 0 18px;
  border-bottom: 1px solid var(--line);
}
.ld-tabs button {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 10px 0;
  background: transparent;
  color: var(--ink2);
  border: 0;
  border-bottom: 2px solid transparent;
  font: inherit;
  cursor: pointer;
}
.ld-tabs button[aria-pressed=true], .ld-tabs button:hover { color: var(--brand); }
.ld-tabs button[aria-pressed=true] { border-color: var(--brand); font-weight: 600; }
.ld-body { flex: 1 0 170px; min-height: 0; padding: 14px 18px; overflow: auto; background: var(--bg); }
.ld-body.actions-page { background: white; padding-block: 18px; }
.ld-sec { background: #fff; border: 1px solid var(--line); border-radius: 10px; padding: 14px; }
.ld-sec + .ld-sec { margin-top: 12px; }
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
.kv-grid { display: grid; grid-template-columns: repeat(2, minmax(0,1fr)); gap: 14px; }
.kv-item { display: flex; flex-direction: column; gap: 4px; overflow-wrap: anywhere; }
.kv-k { font-size: 12px; color: var(--ink2); }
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
@media (max-width: 500px) {
  .ld-head, .ld-body, .ld-foot, .ld-tabs { padding-inline: 12px; }
  .ld-tabs { gap: 0 14px; }
  .ld-summary { grid-template-columns: 1fr 1fr; margin-inline: 12px; gap: 8px; padding: 10px; }
  .ld-summary > div:first-child { grid-column: 1/-1; flex-flow: row wrap; gap: 8px; justify-content: flex-start; align-items: center; }
  .ld-summary > div:nth-child(2) { padding-left: 0; border: 0; }
  .ld-summary b { font-size: 14px; }
  .amount strong { font-size: 22px; }
  .kv-grid { grid-template-columns: 1fr; }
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
