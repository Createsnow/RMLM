<template>
  <el-drawer
    v-model="open"
    size="min(640px, 100%)"
    :with-header="false"
    destroy-on-close
    append-to-body
    class="line-drawer"
  >
    <div v-if="detail" class="ld-shell" v-loading="loading">
      <!-- 1. 顶部身份栏 + 完整详情跳转 -->
      <header class="ld-head">
        <div class="ld-head-main">
          <div class="ld-title-row">
            <h3 class="ld-name">{{ detail.material }}</h3>
            <el-tag :type="STATUS_TYPE[detail.status]" size="small">{{ detail.status_name }}</el-tag>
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
          <el-button v-if="detail.actions?.delete" size="small" type="danger" plain @click="deleteLine">
            删除
          </el-button>
          <el-button size="small" type="primary" plain @click="openFull">
            完整详情<el-icon style="margin-left: 3px"><TopRight /></el-icon>
          </el-button>
          <el-button size="small" circle text @click="open = false">
            <el-icon><Close /></el-icon>
          </el-button>
        </div>
      </header>

      <!-- 2. 可滚动主体 -->
      <div class="ld-body">
        <!-- 5 步全生命周期进度 -->
        <section class="ld-sec">
          <LineLifecycleSteps :steps="flow.steps" compact />
        </section>

        <!-- 当前环节指引 + 按场景分组操作 -->
        <section class="ld-sec-plain">
          <div v-if="flow.isProxy" class="proxy-note">
            <strong>代录提醒</strong>
            <span v-if="detail.pending_transfer">如果代录使用或损耗，系统会通知当前持有人 {{ detail.holder }}。</span>
            <span v-else>您正在为 {{ detail.holder }} 办理，登记后将通知持有人。</span>
          </div>
          <LineActionGuide :line="detail" :flow="flow" compact ledger-drawer @action="handleAction" />
          <el-button v-if="canPrintLocked" class="locked-print" size="small" @click="handleAction('labels')">
            <el-icon><Printer /></el-icon>打印标签
          </el-button>
        </section>

        <!-- 特殊挂起提示（转交指派/撤回、延期审核中、D02 待补结论、金蝶下游退废单） -->
        <section v-if="hasSpecialAlerts" class="ld-sec ld-alerts">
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

          <el-alert
            v-if="detail.lab_pending?.length"
            type="warning"
            :closable="false"
            :title="`有 ${detail.lab_pending.length} 次可靠性实验（D02）尚未回填结论，送实验室 30 天内须回填`"
          >
            <div v-if="firstPendingLabEvent && detail.actions?.conclusion" style="margin-top: 6px">
              <el-button size="small" type="warning" plain @click="openConclusion(firstPendingLabEvent)">立即回填实验结论</el-button>
            </div>
          </el-alert>

          <el-alert
            v-if="+(detail.erp_downstream_unallocated || 0) > 0 && +detail.balance > 0"
            type="warning"
            :closable="false"
            :title="`金蝶已存在已审核的关联退库单（待核销 ${detail.erp_downstream_unallocated} ${detail.unit}），若实物已交仓，请及时登记「良品退库」或「报废退仓」。`"
          />
        </section>

        <!-- 结存概览与分布 -->
        <section class="ld-sec ld-box">
          <div class="bal-head">
            <div>
              <span class="muted">当前结存</span>
              <div class="bal-val num">
                <b>{{ detail.balance }}</b> <small>{{ detail.unit }}</small>
                <span class="muted bal-amt">¥{{ fmtMoney(detail.balance_amount) }}</span>
              </div>
            </div>
            <div class="bal-due">
              <span class="muted">预计归还日</span>
              <div class="num due-line" :class="`due-${dueInfo.tone}`">
                {{ detail.due_date || '—' }}
                <span v-if="dueInfo.text !== detail.due_date && dueInfo.text !== '—'" class="due-chip">
                  {{ dueInfo.text }}
                </span>
              </div>
            </div>
          </div>
          <BalanceBar :line="detail" legend style="margin-top: 8px" />
          <div class="mini-metrics">
            <div class="mm"><span>领用</span><b class="num">{{ detail.qty }}</b></div>
            <div class="mm"><span>耗用</span><b class="num">{{ detail.consumed }}</b></div>
            <div class="mm" :class="{ warn: +detail.loss > 0 }"><span>损耗</span><b class="num">{{ detail.loss }}</b></div>
            <div class="mm"><span>拆出</span><b class="num">{{ detail.split_out }}</b></div>
            <div class="mm" :class="{ ok: +detail.returned > 0 }"><span>退库</span><b class="num">{{ detail.returned }}</b></div>
            <div class="mm" :class="{ bad: +detail.scrapped > 0 }"><span>报废</span><b class="num">{{ detail.scrapped }}</b></div>
          </div>
        </section>

        <!-- 关键归属与单据信息 -->
        <section class="ld-sec">
          <div class="kv-grid">
            <div class="kv-item">
              <span class="kv-k">当前持有人</span>
              <span class="kv-v"><b>{{ detail.holder }}</b><span v-if="detail.user && detail.user !== detail.holder" class="muted">（领用人 {{ detail.user }}）</span></span>
            </div>
            <div class="kv-item">
              <span class="kv-k">当前位置</span>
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
          </div>
        </section>

        <!-- 最近事件流水 -->
        <section v-if="detail.events" class="ld-sec">
          <div class="sec-bar">
            <span class="sec-title">最近事件流水 <span class="count-pill">{{ detail.events.length }}</span></span>
            <el-button v-if="detail.events.length > 5" size="small" link type="primary" @click="openFull">
              查看全部 {{ detail.events.length }} 条 ›
            </el-button>
          </div>
          <div v-if="recentEvents.length" class="ev-list">
            <div v-for="e in recentEvents" :key="e.id" class="ev-row">
              <div class="ev-top">
                <b>{{ e.etype_name }}</b>
                <el-tag v-if="+e.qty" size="small" effect="plain" class="num">{{ e.qty }} {{ detail.unit }}</el-tag>
                <el-tag v-if="e.status !== 'EFFECTIVE'" size="small" :type="e.status === 'PENDING' ? 'warning' : 'info'">
                  {{ eventStatusLabel(e) }}
                </el-tag>
                <el-tag v-if="e.reversed" size="small" type="info">已冲销</el-tag>
                <el-tag v-if="e.is_proxy" size="small" type="warning">代录</el-tag>
                <span class="grow" />
                <el-button
                  v-if="detail.lab_pending?.includes(e.id) && detail.actions?.conclusion"
                  size="small"
                  type="warning"
                  plain
                  @click="openConclusion(e)"
                >回填结论</el-button>
                <span class="muted num ev-time">{{ e.created_at }}</span>
              </div>
              <div class="ev-sub">
                <span>经手：{{ e.operator }}</span>
                <span v-if="e.dest"> · 去向：{{ dictName('DEST', e.dest) }}</span>
                <span v-if="e.is_loss"> · 损耗：{{ dictName('LOSS_REASON', e.loss_reason) }}</span>
                <span v-if="e.location"> · 位置：{{ e.location }}</span>
                <span v-if="e.to_user"> · 受让人：{{ e.to_user }}</span>
                <span v-if="e.reason"> · {{ e.reason }}</span>
                <span v-if="e.note"> · {{ e.note }}</span>
              </div>
            </div>
          </div>
          <div v-else class="muted" style="padding: 8px 0">暂无流转记录（尚未签收）</div>
        </section>
      </div>

      <LineOps ref="ops" :line="detail" @done="onOpDone" />

      <el-dialog v-model="cdlg" title="回填实验结论" width="480px" append-to-body>
        <div class="muted" style="margin-bottom: 8px">{{ cEvent?.created_at }} 送可靠性实验 {{ cEvent?.qty }} {{ detail.unit }}</div>
        <el-input v-model="cf.text" type="textarea" :rows="3" placeholder="实验项目、条件与结论，如：高低温 500 次循环后插损合格" />
        <div style="margin-top: 10px"><PhotoPicker v-model="cf.photos" /></div>
        <template #footer>
          <el-button @click="cdlg = false">取消</el-button>
          <el-button type="primary" :loading="savingConclusion" @click="submitConclusion">提交</el-button>
        </template>
      </el-dialog>
    </div>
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
import { buildActionGroups, describeLineFlow, eventStatusLabel, fmtDueCountdown, pendingRequestSummary } from '../../ledgerFlow'
import { ledgerCodeLabel } from '../../ledgerGroups'
import BalanceBar from '../BalanceBar.vue'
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

const loading = ref(false)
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
  if (result.primaryAction?.key === 'accept_transfer' && line.pending_transfer.to_user_id !== store.user?.id) {
    result.detailGuide = `当前持有人「${line.holder}」已发起转交（原因：${line.pending_transfer.reason || '—'}）。您正在代受让人确认，接收后${transferRecipient.value}将成为持有人并承接后续归还责任。`
  }
  return result
})
// 锁定行不展示整组流转操作，单独保留原来允许的标签打印。
const canPrintLocked = computed(() => detail.value?.locked &&
  buildActionGroups(detail.value).some(group => group.items.some(item => item.key === 'labels'))
)
const dueInfo = computed(() => fmtDueCountdown(detail.value))
const recentEvents = computed(() => [...(detail.value?.events || [])].reverse().slice(0, 5))
const firstPendingLabEvent = computed(() => {
  const ids = detail.value?.lab_pending || []
  if (!ids.length) return null
  return (detail.value?.events || []).find(e => e.id === ids[0]) || null
})
const hasSpecialAlerts = computed(() => Boolean(
  detail.value?.pending_transfer ||
  detail.value?.pending_request ||
  detail.value?.lab_pending?.length ||
  (+(detail.value?.erp_downstream_unallocated || 0) > 0 && +detail.value?.balance > 0)
))

watch(
  () => [props.modelValue, props.lineId],
  async ([visible, id], _, onCleanup) => {
    if (!visible || !id) return
    let stale = false
    onCleanup(() => { stale = true })
    detail.value = props.initialLine?.id === id ? { ...props.initialLine } : null
    assignTo.value = null
    loading.value = true
    try {
      const line = await api.get(`/api/lines/${id}`)
      if (!stale) detail.value = line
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
    open.value = false
    router.push(act?.route || '/returns?view=pending')
    return
  }
  if (key === 'accept_transfer') return decideTransfer(true)
  if (key === 'reject_transfer') return decideTransfer(false)
  if (key === 'cancel_transfer') return cancelTransfer()
  if (key === 'unbind') return emit('unbind', detail.value)
  if (key === 'unlock') return unlockLine()
  if (key === 'conclusion') {
    if (firstPendingLabEvent.value) return openConclusion(firstPendingLabEvent.value)
    return openFull()
  }
  ops.value?.open(act?.kind || key, act)
}

function updateLine(res) {
  if (open.value && props.lineId === res.id) detail.value = res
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
  cEvent.value = e
  cf.text = ''
  cf.photos = []
  cdlg.value = true
}

async function submitConclusion() {
  savingConclusion.value = true
  try {
    const res = await api.post(`/api/events/${cEvent.value.id}/conclusion`, { text: cf.text, photos: cf.photos })
    cdlg.value = false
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
  background: var(--bg);
}
.ld-head {
  flex: none;
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  padding: 14px 18px;
  background: #fff;
  border-bottom: 1px solid var(--line);
}
.ld-head-main { min-width: 0; flex: 1; }
.ld-title-row { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.ld-name { margin: 0; font-size: 16px; font-weight: 700; color: var(--ink); line-height: 1.3; overflow-wrap: anywhere; }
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

.ld-body {
  flex: 1;
  min-height: 0;
  overflow: auto;
  padding: 14px 18px 22px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.ld-sec {
  background: #fff;
  border: 1px solid var(--line);
  border-radius: 10px;
  padding: 12px 14px;
}
.ld-sec-plain {
  padding: 0;
}
.proxy-note {
  display: flex;
  gap: 12px;
  margin-bottom: 8px;
  padding: 8px 12px;
  border: 1px solid #f6e1b9;
  border-radius: 8px;
  background: #fff8e6;
  color: #92400e;
  font-size: 13px;
  line-height: 19px;
  overflow-wrap: anywhere;
}
.proxy-note strong { flex: none; }
.locked-print { margin-top: 8px; }
.locked-print .el-icon { margin-right: 3px; }
.ld-alerts {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 0;
  border: 0;
  background: transparent;
}
.tr-ops { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; margin-top: 6px; }

.bal-head { display: flex; justify-content: space-between; align-items: flex-end; gap: 12px; flex-wrap: wrap; }
.bal-val { font-size: 22px; color: var(--brand); line-height: 1.2; margin-top: 2px; }
.bal-val small { font-size: 12.5px; font-weight: 500; color: var(--ink2); }
.bal-amt { margin-left: 8px; font-size: 12px; }
.bal-due { text-align: right; }
.due-line { margin-top: 2px; font-size: 13.5px; font-weight: 600; color: var(--ink); display: inline-flex; align-items: center; gap: 6px; }
.due-chip { font-size: 11px; padding: 1px 6px; border-radius: 9px; font-weight: 600; background: #f1f5f9; color: #475569; }
.due-danger { color: #b91c1c; }
.due-danger .due-chip { background: #fee2e2; color: #b91c1c; }
.due-warning { color: #b45309; }
.due-warning .due-chip { background: #fef3c7; color: #b45309; }

.mini-metrics {
  display: grid;
  grid-template-columns: repeat(6, minmax(0, 1fr));
  gap: 6px;
  margin-top: 10px;
}
.mm {
  background: var(--surface-sub);
  border: 1px solid var(--line-soft);
  border-radius: 7px;
  padding: 6px 8px;
  display: flex;
  flex-direction: column;
  gap: 1px;
}
.mm span { font-size: 11px; color: var(--ink2); }
.mm b { font-size: 13.5px; color: var(--ink); }
.mm.warn b { color: var(--warn); }
.mm.ok b { color: var(--ok); }
.mm.bad b { color: var(--bad); }

.kv-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 9px 14px;
}
.kv-item { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.kv-k { font-size: 11.5px; color: var(--ink2); }
.kv-v { font-size: 13px; color: var(--ink); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }

.sec-bar { display: flex; align-items: center; justify-content: space-between; margin-bottom: 8px; }
.sec-title { font-size: 13.5px; font-weight: 700; color: var(--ink); display: inline-flex; align-items: center; gap: 6px; }
.ev-list { display: flex; flex-direction: column; gap: 7px; }
.ev-row {
  padding: 8px 10px;
  border-radius: 7px;
  background: var(--surface-sub);
  border: 1px solid var(--line-soft);
}
.ev-top { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; font-size: 13px; }
.ev-top .grow { flex: 1; }
.ev-time { font-size: 11.5px; }
.ev-sub { margin-top: 4px; font-size: 12px; color: var(--ink2); line-height: 1.45; }
</style>
<style>
.line-drawer .el-drawer__body {
  padding: 0 !important;
}
</style>
