<template>
  <div v-if="l" class="line-detail-page" :class="{ mobile }">
    <div class="detail-nav">
      <router-link :to="p + '/ledger'" class="back-link"><el-icon><ArrowLeft /></el-icon>返回台账</router-link>
      <el-popover v-if="!mobile" placement="bottom-end" :width="500" trigger="click">
        <template #reference>
          <button type="button" class="help"><el-icon><QuestionFilled /></el-icon>操作说明</button>
        </template>
        <div v-for="item in guide" :key="item.action" class="guide-item">
          <b>{{ item.action }}</b><span>{{ item.detail }}</span>
        </div>
      </el-popover>
      <el-button v-if="l.actions.delete" size="small" type="danger" link @click="deleteLine">删除领用行</el-button>
    </div>

    <section class="overview card" aria-label="物料概览">
      <div class="headline">
        <h1>{{ l.material }}</h1>
        <el-tag :type="STATUS_TYPE[l.status] || 'primary'" size="small">{{ l.status === 'S6' ? '退库待核销' : l.status_name }}</el-tag>
        <el-tag v-for="flag in flags" :key="flag" type="warning" size="small" effect="plain">{{ flag }}</el-tag>
        <span v-if="dueInfo.text !== l.due_date && dueInfo.text !== '—'" class="due-pill" :class="'d-' + dueInfo.tone">
          {{ l.due_date }} 到期 · {{ dueInfo.text }}
        </span>
      </div>
      <LineDetailActions :line="l" :mobile="mobile" @action="handleGuideAction" />
      <div class="identity">
        <span v-for="item in codes" :key="item.label">
          {{ item.label }}
          <button class="copy-value" type="button" :title="'复制' + item.label" @click="doCopy(item.value, item.label)">
            <b class="mono">{{ item.value }}</b><el-icon><CopyDocument /></el-icon>
          </button>
        </span>
        <span>{{ finished ? '最后持有人' : '持有人' }} <b>{{ l.holder }}</b></span>
        <span>{{ finished ? '最后位置' : '位置' }} <b>{{ l.location || '—' }}</b></span>
      </div>
      <div class="amounts">
        <button type="button" class="initial" @click="openQuantity('qty')">
          初始领用 <b>{{ l.qty }} <small>{{ l.unit }}</small></b>
        </button>
        <div class="distribution">
          <div class="segments" aria-hidden="true">
            <span v-for="item in segments" :key="item.key" :style="{ flex: +l[item.key], background: item.color }" />
          </div>
          <div class="legend">
            <button v-for="item in outflows" :key="item.key" type="button" @click="openQuantity(item.key)"
              :aria-pressed="tab === 'quantity' && part === item.key">
              <i :style="{ background: item.color }" />{{ item.label }} <b>{{ l[item.key] }}</b>
            </button>
          </div>
        </div>
        <button type="button" class="balance" @click="openQuantity('balance')">
          <span><i />本行结存</span>
          <b :class="{ negative: +l.balance < 0 }">{{ l.balance }} <small>{{ l.unit }}</small></b>
          <span class="price">¥{{ fmtMoney(l.balance_amount) }}</span>
        </button>
      </div>
    </section>

    <section class="process card" aria-label="领用进度">
      <div class="steps">
        <template v-for="step in steps" :key="step.key">
          <i v-if="step.no > 1" :class="{ done: steps[step.no - 2].status === 'done' }" />
          <button type="button" class="step" :class="step.status" :title="step.desc" @click="openStep(step.key)">
            <span class="circle"><el-icon v-if="step.status === 'done'"><Check /></el-icon><template v-else>{{ step.no }}</template></span>
            <span><b>{{ step.title }}</b><small>{{ step.desc }}</small></span>
          </button>
        </template>
      </div>
      <div v-if="l.locked || l.status === 'VOID' || (l.status === 'S0' && (l.sign_mismatch || l.erp_approved === false))" class="notice danger">
        <el-icon><Warning /></el-icon><span>{{ flow.detailTitle }}。{{ flow.detailGuide }}</span>
      </div>
      <div v-else-if="l.status === 'S6'" class="notice">
        <el-icon><Clock /></el-icon><span>本行结存已归零，已有退库记录待领料对账员核销。无需重复登记。</span>
        <router-link v-if="!mobile && flow.primaryAction?.key === 'go_dispose'" :to="flow.primaryAction.route">前往退库核销 ›</router-link>
      </div>
      <div v-else-if="flow.isProxy" class="notice">
        <el-icon><Warning /></el-icon>您正在代 {{ l.holder }} 办理，请核实持有人和实物。
      </div>
      <el-alert
        v-if="l.pending_transfer"
        :type="l.pending_transfer.external && !l.pending_transfer.to_user ? 'warning' : 'info'"
        :closable="false"
        :title="l.pending_transfer.to_user
          ? `已发起转交给 ${l.pending_transfer.to_user}${l.pending_transfer.external ? `（外部：${l.pending_transfer.external}）` : ''}，等待对方确认`
          : `外部·待认领：${l.pending_transfer.external}。持有人不变，等待领料对账员指派到系统账号`"
      >
        <div v-if="l.actions.assign_transfer || l.actions.cancel_transfer" class="tr-ops">
          <template v-if="l.actions.assign_transfer">
            <RemoteSelect v-model="assignTo" kind="user" :exclude="[l.holder_id]" style="width: 200px" />
            <el-button size="small" type="primary" :disabled="!assignTo" @click="assignTransfer">指派受让人</el-button>
          </template>
          <el-button v-if="l.actions.cancel_transfer" size="small" @click="cancelTransfer">撤回转交</el-button>
        </div>
      </el-alert>

      <el-alert
        v-if="l.pending_request"
        type="info"
        :closable="false"
        :title="`已提交「${pendingRequestSummary(l.pending_request)}」申请（${l.pending_request.created_at}），等待审核`"
      >
        <div v-if="isAdmin()" style="margin-top: 6px">
          <el-button size="small" type="danger" plain @click="removePendingRequest">删除该延期申请</el-button>
        </div>
      </el-alert>
    </section>

    <div class="tab-bar">
      <nav aria-label="物料详情栏目">
        <button v-for="item in tabs" :key="item.key" type="button" :aria-pressed="tab === item.key" @click="tab = item.key">
          <el-icon><component :is="item.icon" /></el-icon>{{ item.label }}
        </button>
      </nav>
      <span class="muted">领用行 #{{ l.id }}</span>
    </div>

    <LineTimeline v-show="tab === 'timeline'" ref="timeline" :line="l" :can-reverse="canRequestReversal"
      @quantity="openQuantity" @trace="tab = 'trace'" @conclusion="openConclusion" @reverse="reverse" />
    <LineQuantity v-if="tab === 'quantity'" v-model:part="part" :line="l"
      @event="openTimeline('all', $event)" @timeline="openTimeline()" @trace="tab = 'trace'" />
    <LineTrace v-if="tab === 'trace'" :line="l" :mobile="mobile" @event="openTimeline('all', $event)" />
    <div v-if="tab === 'archive'" class="archive">
      <section class="card">
        <h3>物料与持有人</h3>
        <dl>
          <div v-for="item in codes" :key="item.label">
            <dt>{{ item.label }}</dt><dd><button type="button" class="copy-value" :title="'复制' + item.label" @click="doCopy(item.value, item.label)">
              <b class="mono">{{ item.value }}</b><el-icon><CopyDocument /></el-icon>
            </button></dd>
          </div>
          <div><dt>规格型号</dt><dd>{{ l.spec || '—' }}</dd></div>
          <div><dt>领用人 / {{ finished ? '最后持有人' : '当前持有人' }}</dt><dd>{{ l.user }} / {{ l.holder }}</dd></div>
          <div><dt>{{ finished ? '最后位置' : '当前位置' }}</dt><dd>{{ l.location || '—' }}</dd></div>
          <div><dt>初始领用 / 结存</dt><dd>{{ l.qty }} {{ l.unit }} / {{ l.balance }} {{ l.unit }}</dd></div>
          <div><dt>参考单价 / 结存金额</dt><dd>{{ l.unit_price ?? '—' }} / ¥{{ fmtMoney(l.balance_amount) }}</dd></div>
        </dl>
      </section>
      <section class="card">
        <h3>项目与单据</h3>
        <dl>
          <div><dt>项目编码</dt><dd>
            <button v-if="l.project" type="button" class="copy-value" title="复制项目编码" @click="doCopy(l.project, '项目编码')">
              <b class="mono">{{ l.project }}</b><el-icon><CopyDocument /></el-icon>
            </button><span v-else>—</span>
          </dd></div>
          <div><dt>项目名称</dt><dd>{{ l.project_name || '—' }}</dd></div>
          <div><dt>客户代码</dt><dd>{{ l.customer_code || '—' }}</dd></div>
          <div><dt>领料申请</dt><dd>
            <router-link v-if="l.requisition?.id" :to="p + '/req/' + l.requisition.id" class="mono">{{ l.requisition.no }}</router-link>
            <span v-else>—</span>
          </dd></div>
          <div><dt>领料原因</dt><dd>{{ dictName('REASON', l.requisition?.reason_code) || '—' }}</dd></div>
          <div><dt>预计归还日</dt><dd :class="{ negative: l.overdue }">{{ l.due_date || '—' }}</dd></div>
          <div v-if="l.long_cycle_max"><dt>长周期上限</dt><dd>{{ l.long_cycle_max }}</dd></div>
          <div><dt>金蝶出库单</dt><dd v-if="l.erp_doc_no">
            <router-link v-if="!mobile && hasPerm('erp:view')" class="mono" :to="{ path: '/erp', query: { q: l.erp_doc_no, exact: '1' } }">{{ l.erp_doc_no }}</router-link>
            <span v-else class="mono">{{ l.erp_doc_no }}</span> #{{ l.erp_line_no }}
            <el-button link class="copy-ic-btn" title="复制 ERP 单号" @click="doCopy(l.erp_doc_no, 'ERP 单号')"><el-icon><CopyDocument /></el-icon></el-button>
            <el-tag :type="l.erp_approved === false ? 'warning' : 'success'" size="small" effect="plain">{{ l.erp_approved === false ? '未审核 / 作废' : '审核有效' }}</el-tag>
          </dd><dd v-else>—</dd></div>
        </dl>
      </section>
    </div>

    <LineOps ref="ops" :line="l" :mobile="mobile" detail @done="onDone" />
    <el-dialog v-model="showClosing" title="结案状态" :width="mobile ? '94%' : '420px'" append-to-body>
      <p class="closing">{{ closingText }}</p>
      <el-button link type="primary" @click="showClosing = false; openQuantity('balance')">本行结存 {{ l.balance }} {{ l.unit }} · 查看数量收支 ›</el-button>
      <p v-if="l.lab_pending.length">还有 {{ l.lab_pending.length }} 次实验待回填。回填独立跟进，不会再次扣量。</p>
    </el-dialog>
    <el-dialog v-model="cdlg" title="回填实验结论" :width="mobile ? '94%' : '480px'" append-to-body>
      <el-select v-if="pendingLabs.length > 1" v-model="cEvent" value-key="id" aria-label="送实验记录"
        :disabled="!!cf.text || !!cf.photos.length" style="margin-bottom: 10px">
        <el-option v-for="e in pendingLabs" :key="e.id" :value="e" :label="'#' + e.id + ' · ' + e.created_at.slice(0, 16) + ' · ' + e.qty + ' ' + l.unit" />
      </el-select>
      <div v-else class="muted" style="margin-bottom: 8px">{{ cEvent?.created_at }} 送可靠性实验 {{ cEvent?.qty }} {{ l.unit }}</div>
      <p v-if="cEvent?.note" class="lab-note">{{ cEvent.note }}</p>
      <el-input v-model="cf.text" type="textarea" :rows="3" placeholder="实验项目、条件与结论，如：高低温 500 次循环后插损合格" />
      <div style="margin-top: 10px"><PhotoPicker v-model="cf.photos" /></div>
      <template #footer><el-button @click="cdlg = false">取消</el-button><el-button type="primary" @click="submitConclusion">提交</el-button></template>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, nextTick, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api } from '../api'
import { deleteLedgerLine, deleteLineRequest, formatCascadeHint } from '../apis/requisitions'
import { useIssueUnbind } from '../useIssueUnbind'
import { hasPerm, isAdmin, store } from '../store'
import { closeTab } from '../tabs'
import { STATUS_TYPE, copyText, dictName, fmtMoney } from '../utils'
import { LEDGER_SCENARIOS, describeLineFlow, fmtDueCountdown, pendingRequestSummary } from '../ledgerFlow'
import LineOps from '../components/LineOps.vue'
import PhotoPicker from '../components/PhotoPicker.vue'
import RemoteSelect from '../components/RemoteSelect.vue'
import { ledgerCodeLabel } from '../ledgerGroups'
import { materialSteps } from '../components/ledger/lineTimeline'
import { quantityItems } from '../components/ledger/lineQuantity'
import LineDetailActions from '../components/ledger/LineDetailActions.vue'
import LineTimeline from '../components/ledger/LineTimeline.vue'
import LineQuantity from '../components/ledger/LineQuantity.vue'
import LineTrace from '../components/ledger/LineTrace.vue'
import { useRefresh } from '../useRefresh'

const route = useRoute()
const router = useRouter()
const mobile = computed(() => route.path.startsWith('/m'))
const p = computed(() => mobile.value ? '/m' : '')
const l = ref(null)
const { unbindLine } = useIssueUnbind()
const ops = ref()
const assignTo = ref(null)
const cdlg = ref(false)
const cEvent = ref(null)
const cf = reactive({ text: '', photos: [] })

const tab = ref('timeline')
const timeline = ref()
const part = ref('consumed')
const showClosing = ref(false)
const tabs = [
  { key: 'timeline', label: '流转时间线', icon: 'Clock' },
  { key: 'quantity', label: '数量收支', icon: 'DataAnalysis' },
  { key: 'trace', label: '拆分追溯', icon: 'Connection' },
  { key: 'archive', label: '基础档案', icon: 'User' }
]
const guide = LEDGER_SCENARIOS.filter(item => !item.ledgerOnly).map(item => {
  if (item.action === '良品退库') return { ...item, detail: '可继续使用的余料交回仓库，按实退数量登记。登记时扣减结存。' }
  if (item.action === '报废退仓') return { ...item, detail: '整件判废时填写数量、选择原因并拍照，将实物交回仓库。' }
  if (item.action === '残料清零') return { ...item, detail: '在报废退仓中选择残料清零，拍照后全部余量计入 L2 损耗，无需退仓。' }
  return item
})
const steps = computed(() => materialSteps(l.value))
const finished = computed(() => ['S6', 'S7'].includes(l.value.status))
const flags = computed(() => l.value.flags.filter(flag => flag !== '待开单'))
const codes = computed(() => [
  { label: '物料编码', value: l.value.material_code },
  { label: ledgerCodeLabel(l.value), value: l.value.code }
])
const outflows = quantityItems.filter(item => !['qty', 'balance'].includes(item.key))
const segments = computed(() => quantityItems.filter(item => item.key !== 'qty' && +l.value[item.key] > 0))
const closingText = computed(() => {
  if (l.value.locked) return '该行已锁定，请先核查结存异常。'
  return {
    S0: '该行尚未签收，请先确认实物。',
    S6: '本行结存已归零，等待领料对账员完成核销后自动结案。无需重复登记。',
    S7: '本行已结案，历史流转记录可继续查看。',
    VOID: '该行已作废，仅留档追溯。'
  }[l.value.status] || '本行还有剩余物料，请按实际去向登记。'
})

function openQuantity(key) {
  part.value = key
  tab.value = 'quantity'
}
function openTimeline(filter = 'all', id) {
  tab.value = 'timeline'
  timeline.value?.show(filter, id)
}
function openStep(key) {
  if (key === 'archive') tab.value = 'archive'
  else if (key === 'close') showClosing.value = true
  else openTimeline(key)
}

const flow = computed(() => (l.value ? describeLineFlow(l.value, store.user, hasPerm) : { steps: [], urgency: 'normal' }))
const dueInfo = computed(() => fmtDueCountdown(l.value))
const pendingLabs = computed(() => {
  const ids = new Set(l.value.lab_pending)
  return l.value.events.filter(e => ids.has(e.id))
})

async function load() { l.value = await api.get(`/api/lines/${route.params.id}`) }
async function firstLoad() {
  await load()
  if ((route.query.sign_code || route.query.sign) && l.value.actions.sign && l.value.erp_approved !== false) {
    await nextTick()
    ops.value.open('sign', { code: route.query.sign_code ? String(route.query.sign_code) : '' })
  }
}
function handleGuideAction(key) {
  if (key === 'labels') {
    router.push(`/labels?ids=${l.value.id}`)
    return
  }
  if (key === 'accept_transfer') return decideTransfer(true)
  if (key === 'reject_transfer') return decideTransfer(false)
  if (key === 'cancel_transfer') return cancelTransfer()
  if (key === 'unbind') return unbindLine(l.value)
  if (key === 'unlock') return unlockLine()
  if (key === 'conclusion') {
    if (pendingLabs.value.length) openConclusion(pendingLabs.value[0])
    return
  }
  ops.value.open(key)
}

async function doCopy(val, label) {
  if (!val) return
  const ok = await copyText(val)
  ElMessage[ok ? 'success' : 'warning'](ok ? `已复制${label}：${val}` : '复制失败，请手动复制')
}

function onDone(res, kind) {
  l.value = res
  openTimeline()
  if (kind === 'sign' && res.result?.lines) {
    ElMessageBox.alert(`扫了 ${res.result.lines.length} 个仓储条码，已分成 ${res.result.lines.length} 条领用行：${res.result.lines.map(x => `${x.code}（${x.qty}）`).join('、')}`, '签收完成')
  }
  if (kind === 'split' && res.result) {
    ElMessageBox.confirm(`已生成新码：${res.result.children.join('、')}${res.result.remainder_code ? '，余量新码 ' + res.result.remainder_code : ''}。请打印新标签贴在对应实物上，原标签撕下作废。`, '拆分完成', { confirmButtonText: '打印标签' })
      .then(() => router.push(`/labels?codes=${[...res.result.children, res.result.remainder_code].filter(Boolean).join(',')}`)).catch(() => {})
  }
}
async function decideTransfer(accept) {
  l.value = await api.post(`/api/transfers/${l.value.pending_transfer.id}/decide?accept=${accept}`)
  ElMessage.success(accept ? (l.value.holder_id === store.user?.id ? '已接收，您现在是持有人' : `已确认接收，持有人变更为 ${l.value.holder}`) : '已拒绝')
}
async function assignTransfer() {
  l.value = await api.post(`/api/transfers/${l.value.pending_transfer.id}/assign?to_user_id=${assignTo.value}`)
  assignTo.value = null
  ElMessage.success('已指派，等待受让人确认')
}
async function cancelTransfer() {
  l.value = await api.post(`/api/transfers/${l.value.pending_transfer.id}/cancel`)
  ElMessage.success('已撤回转交')
}
function openConclusion(e) { cEvent.value = e; cf.text = ''; cf.photos = []; cdlg.value = true }
async function submitConclusion() {
  l.value = await api.post(`/api/events/${cEvent.value.id}/conclusion`, { text: cf.text, photos: cf.photos })
  cdlg.value = false
  openTimeline()
  ElMessage.success('已回填实验结论')
}
const canRequestReversal = computed(() => l.value?.actions?.reversal && hasPerm('reversal:request', 'recon:close'))
async function reverse(e) {
  if (!canRequestReversal.value) return
  const { value } = await ElMessageBox.prompt('请填写冲销原因。冲销经复核通过后生效，具备关账复核权限时可自行复核。', `冲销 ${e.etype_name} ${e.qty}`)
  await api.post('/api/reversals', { event_id: e.id, reason: value })
  ElMessage.success(hasPerm('recon:close') ? '冲销已提交，可前往「冲销复核」处理' : '冲销已提交，等待关账复核员处理')
  load()
}
async function unlockLine() {
  let reason = ''
  try {
    const res = await ElMessageBox.prompt(
      `确认解锁领用行 ${l.value.code}？解锁前系统会校验结存已恢复在正常范围内，解锁记录将记入事件流水并通知持有人。`,
      '管理员解锁',
      {
        confirmButtonText: '确认解锁',
        inputPlaceholder: '必填：解锁原因（如已核查结存并完成修正）',
        inputValidator: v => (v || '').trim() ? true : '请填写解锁原因'
      }
    )
    reason = res.value
  } catch { return }
  l.value = await api.post(`/api/lines/${l.value.id}/unlock`, { reason })
  ElMessage.success(`已解锁 ${l.value.code}`)
}
async function removePendingRequest() {
  const reqEv = l.value?.pending_request
  if (!reqEv) return
  try {
    await ElMessageBox.confirm(
      `确认作为系统管理员删除「${pendingRequestSummary(reqEv)}」待审申请并清理关联待办？删除后无法恢复。`,
      '删除延期申请',
      { type: 'warning', confirmButtonText: '确认删除' }
    )
  } catch { return }
  await deleteLineRequest(reqEv.id)
  ElMessage.success('已删除延期申请')
  await load()
}
async function deleteLine() {
  const cur = l.value
  const docHint = cur.erp_doc_no ? `（关联金蝶单据：${cur.erp_doc_no} #${cur.erp_line_no || ''}）` : ''
  const childHint = cur.children?.length ? `及其 ${cur.children.length} 条拆分子行、` : '（含拆分子行）、'
  try {
    await ElMessageBox.confirm(
      `确认作为系统管理员强制删除领用行「${cur.code}」（${cur.material}，状态：${cur.status_name}）${docHint}？删除后将级联清理该行${childHint}全部流转事件、物料码、退库分摊与关联待办且无法恢复！金蝶只读单据镜像将保留并释放原绑定与分摊、自动刷新对账（若关联单据已逐单关账或所在月份已关账，请再次确认风险）。`,
      '强制删除领用台账行',
      { type: 'warning', confirmButtonText: '确认删除' }
    )
  } catch { return }
  const res = await deleteLedgerLine(cur.id)
  ElMessage.success(`已删除领用行 ${cur.code}${formatCascadeHint(res)}`)
  if (!mobile.value) {
    closeTab('/line/:id', '')
    router.replace('/ledger')
  } else {
    router.replace('/m/ledger')
  }
}
useRefresh(load, firstLoad)
</script>

<style scoped>
.line-detail-page {
  height: 100%; min-width: 0; display: flex; flex-direction: column; gap: 10px;
  container-type: inline-size; color: var(--ink); font-size: 13px; line-height: 1.5;
  font-variant-numeric: tabular-nums;
}
.line-detail-page.mobile { height: auto; }
.line-detail-page > :not(.timeline-board) { flex: none; }
.card { margin-bottom: 0; padding: 14px 16px; }
button { cursor: pointer; font: inherit; border: 0; background: transparent; padding: 0; color: inherit; }
button:hover, .copy-value:hover b, .amounts button:hover b { color: var(--brand); }
.detail-nav, .back-link, .help, .headline, .identity, .identity > span, .copy-value,
.amounts, .legend, .legend button, .steps, .step, .notice, .tab-bar, nav, nav button, .tr-ops {
  display: flex; align-items: center; gap: 8px;
}
.detail-nav { gap: 16px; min-height: 20px; }
.back-link { gap: 3px; margin-right: auto; }
.help { color: var(--ink2); font-size: 12px; gap: 4px; }
.guide-item { display: grid; grid-template-columns: 114px minmax(0, 1fr); gap: 8px; font-size: 13px; padding: 7px 0; }
.guide-item + .guide-item { border-top: 1px solid var(--line); }
.overview {
  display: grid; grid-template-columns: minmax(0, 1fr) auto; align-items: center;
  gap: 7px 12px; padding-block: 13px 11px;
}
.headline { flex-wrap: wrap; gap: 6px 8px; min-width: 0; }
h1 { margin: 0; font-size: 20px; line-height: 1.4; overflow-wrap: anywhere; }
.due-pill { font-size: 12px; background: #f1f5f9; color: #475569; border-radius: 5px; padding: 2px 7px; }
.due-pill.d-danger { background: #fee2e2; color: #b91c1c; font-weight: 600; }
.due-pill.d-warning { background: #fff5e5; color: #984b00; font-weight: 600; }
.identity, .amounts { grid-column: 1/-1; }
.identity { flex-wrap: wrap; gap: 4px 0; color: var(--ink2); font-size: 12px; margin-bottom: 4px; }
.identity > span { min-width: 0; gap: 6px; overflow-wrap: anywhere; }
.identity > span + span::before { content: ''; border-left: 1px solid var(--line); height: 13px; margin: 0 8px 0 14px; }
.identity b, .copy-value b { color: var(--ink); font-weight: 550; }
.copy-value { display: inline-flex; color: var(--ink2); gap: 5px; min-width: 0; max-width: 100%; overflow-wrap: anywhere; }
.copy-value b { white-space: normal; }
.copy-value .el-icon { opacity: .7; flex: none; }
.amounts { border-top: 1px solid var(--line-soft); padding-top: 10px; gap: 20px; color: var(--ink2); font-size: 12px; }
.amounts b { color: var(--ink); font-size: 14px; font-weight: 600; }
.amounts small { font-size: 12px; font-weight: 500; }
.initial { text-align: left; flex: none; }
.initial b { display: block; font-size: 19px; }
.distribution { flex: 1; min-width: 0; }
.segments { height: 8px; display: flex; gap: 2px; border-radius: 3px; overflow: hidden; background: var(--line-soft); }
.legend { justify-content: space-between; gap: 3px 14px; flex-wrap: wrap; margin-top: 6px; }
.legend button { gap: 5px; border-radius: 4px; }
.legend button[aria-pressed=true], .amounts button:hover { background: var(--brand-soft); color: var(--brand); }
.amounts i { display: inline-block; width: 8px; height: 8px; border-radius: 2px; background: var(--brand); }
.balance {
  flex: none; display: grid; align-items: baseline; grid-template-columns: auto auto;
  gap: 0 7px; border-left: 1px solid var(--line); padding-left: 18px; text-align: right;
}
.balance i { margin-right: 5px; }
.balance b { font-size: 27px; color: var(--brand); line-height: 1.25; }
.price { grid-column: 1/-1; }
.balance b.negative, .negative { color: var(--bad); }
.process { padding: 0; }
.steps { padding: 9px 14px; justify-content: space-between; gap: 10px; }
.step { min-width: 0; text-align: left; border-radius: 5px; padding: 2px 5px; }
.step > span:last-child { min-width: 0; }
.step b, .step small { display: block; }
.step small { font-size: 12px; color: var(--ink2); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.step:hover { background: var(--brand-soft); }
.steps > i { height: 1px; background: var(--line); flex: 1 0 12px; }
.steps > i.done { background: #89c2a9; }
.circle {
  width: 23px; height: 23px; flex: none; display: grid; place-items: center;
  border-radius: 50%; border: 1px solid var(--line); font-size: 12px; font-weight: 650;
}
.done .circle { color: var(--ok); background: #eaf8f1; border-color: #a4d6c0; }
.active .circle { background: var(--brand); border-color: var(--brand); color: white; box-shadow: 0 0 0 3px var(--brand-soft); }
.active b { color: var(--brand); }
.wait { color: var(--ink2); }
.warning, .warning small { color: #984b00; }
.warning .circle { background: #fff5e5; border-color: #f7ca91; }
.error, .error small { color: var(--bad); }
.error .circle { background: #fee2e2; }
.notice { padding: 8px 14px; background: #fff5e5; color: #984b00; flex-wrap: wrap; border-radius: 0 0 var(--radius) var(--radius); }
.notice.danger { color: var(--bad); background: #fff1f1; }
.notice span { flex: 1; min-width: 180px; }
.tr-ops { flex-wrap: wrap; margin-top: 6px; }
.tab-bar { justify-content: space-between; padding-inline: 4px; border-bottom: 1px solid var(--line); }
nav { gap: 28px; }
nav button { color: #516581; padding: 6px 0 10px; font-size: 14px; font-weight: 500; gap: 6px; border-bottom: 3px solid transparent; }
nav .el-icon { font-size: 16px; }
nav button[aria-pressed=true] { color: var(--brand); border-bottom-color: currentColor; font-weight: 650; }
.archive { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
.archive dl { margin: 0; }
.archive dl > div { display: flex; justify-content: space-between; align-items: baseline; gap: 10px; padding: 10px 0; }
.archive dl > div + div { border-top: 1px solid var(--line-soft); }
.archive dt { color: var(--ink2); flex: none; }
.archive dd { margin: 0; text-align: right; min-width: 0; overflow-wrap: anywhere; }
.closing { margin: 0 0 10px; }
.lab-note { margin: 0 0 12px; padding: 8px 12px; background: var(--surface-sub); overflow-wrap: anywhere; }
@container (max-width: 900px) {
  .amounts { gap: 12px; }
  .balance { padding-left: 12px; }
  .steps { gap: 5px; padding-inline: 9px; }
  .step { padding-inline: 3px; }
  .identity > span + span::before { margin: 0 3px 0 9px; }
  .legend { gap: 3px 6px; }
}
@container (max-width: 800px) {
  .overview { grid-template-columns: minmax(0, 1fr); padding: 12px; }
  .identity { grid-row: 2; gap: 4px 14px; }
  .identity > span + span::before { display: none; }
  .overview .detail-actions { justify-content: flex-start; }
  nav { gap: 18px; }
  .archive { grid-template-columns: minmax(0, 1fr); }
}
@container (max-width: 720px) {
  .steps { gap: 4px; }
  .step { flex-direction: column; gap: 3px; }
  .step small, .tab-bar > span, .price { display: none; }
  .steps > i { margin-bottom: 20px; }
  .tab-bar { padding: 0; }
  nav { width: 100%; gap: 4px; justify-content: space-between; }
  nav button { gap: 4px; font-size: 13px; }
  .amounts { display: grid; grid-template-columns: 1fr auto; gap: 6px; padding-top: 6px; }
  .distribution { grid-row: 2; grid-column: 1/-1; }
  .initial, .balance { display: flex; align-items: baseline; gap: 6px; padding: 0; border: none; }
  .initial b, .balance b { font-size: 17px; }
  .legend { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); }
  .legend button { flex-wrap: wrap; gap: 2px 4px; min-height: 28px; overflow-wrap: anywhere; }
  .identity > span { gap: 3px 5px; flex-wrap: wrap; }
}
@container (max-width: 520px) {
  h1 { font-size: 17px; }
  .overview { padding: 10px; }
  .identity { gap: 4px 10px; }
  .headline { gap: 4px 6px; }
  nav .el-icon { display: none; }
  .step { font-size: 12px; padding-inline: 2px; }
  .archive .card { padding: 12px; }
  .balance, .initial { flex-wrap: wrap; }
  .archive dl > div { flex-wrap: wrap; gap: 5px; }
  .archive dd { margin-left: auto; }
}
@container (max-width: 365px) {
  nav button { font-size: 12px; }
  .legend { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .step { font-size: 11.5px; }
  .balance b, .initial b { font-size: 15px; }
  .amounts { grid-template-columns: repeat(2, minmax(0,1fr)); }
  .balance { justify-content: flex-end; }
}
</style>
