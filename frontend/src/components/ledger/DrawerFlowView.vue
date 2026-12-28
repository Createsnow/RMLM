<script setup>
import { computed, nextTick, reactive, ref, watch } from 'vue'
import { hasPerm, isAdmin } from '../../store'
import { dictName, fmtMoney } from '../../utils'
import { eventStatusLabel, fmtDueCountdown, pendingRequestSummary } from '../../ledgerFlow'
import { ledgerCodeLabel } from '../../ledgerGroups'
import { buildFlowNodes, labDeadline } from './drawerFlow'
import { lineReturnRows, pendingReturnQty, returnDocStatus } from './drawerReturns'
import { traceRows } from './lineQuantity'
import PhotoPicker from '../PhotoPicker.vue'
import PhotoThumbs from '../PhotoThumbs.vue'
import RemoteSelect from '../RemoteSelect.vue'

const props = defineProps({
  line: { type: Object, required: true },
  flow: { type: Object, required: true },
  batch: Boolean,
  canReverse: Boolean,
  savingConclusion: Boolean
})
const emit = defineEmits([
  'action', 'reverse', 'submit-conclusion', 'assign-transfer',
  'cancel-transfer', 'remove-request', 'copy', 'close', 'go-actions'
])

const nodes = computed(() => buildFlowNodes(props.line, dictName))
const selectedKey = ref('now')
const trunkEl = ref(null)
const assignTo = ref(null)
const drafts = reactive({})

function ensureDraft(eventId) {
  if (!drafts[eventId]) drafts[eventId] = { text: '', photos: [] }
  return drafts[eventId]
}

const activeIndex = computed(() => {
  const idx = nodes.value.findIndex(n => n.key === selectedKey.value)
  if (idx >= 0) return idx
  const nowIdx = nodes.value.findIndex(n => n.isNow)
  return nowIdx >= 0 ? nowIdx : 0
})
const activeNode = computed(() => nodes.value[activeIndex.value] || null)

const canViewErp = computed(() => hasPerm('erp:view'))
const returnRows = computed(() => lineReturnRows(props.line))
const pendingRet = computed(() => pendingReturnQty(props.line))
const pendingRetNum = computed(() => +(pendingRet.value || 0))
const downstreamDocs = computed(() => (props.line.erp_downstream_docs || []).map(doc => ({
  ...doc, status: returnDocStatus(doc)
})))
const pendingLabEvents = computed(() => {
  const ids = new Set(props.line.lab_pending || [])
  return (props.line.events || []).filter(e => ids.has(e.id))
})
const splitTrace = computed(() => traceRows(props.line))
const splitChildren = computed(() => splitTrace.value.filter(r => !r.own && r.child))
const dueInfo = computed(() => fmtDueCountdown(props.line))
const reqId = computed(() => props.line.requisition?.id || props.line.requisition_id)
const reqNo = computed(() => props.line.requisition?.no || props.line.requisition_no)
const erpStatus = computed(() => {
  if (props.line.erp_cancel_status === 'B') return { label: '已作废', type: 'danger' }
  if (props.line.erp_approved === true) return { label: '审核有效', type: 'success' }
  if (props.line.erp_approved === false) return { label: '未审核', type: 'warning' }
  return null
})

const closeChecks = computed(() => {
  const l = props.line
  const labCount = l.lab_pending?.length || 0
  return [
    {
      ok: l.status !== 'S0',
      label: '本人交接签收',
      val: l.status === 'S0' ? '未签收' : '已完成',
      tone: 'warn',
      act: l.status === 'S0' ? { text: '看当前节点', key: 'now' } : null
    },
    {
      ok: +l.balance === 0 && !l.locked,
      label: '实物结存归零',
      val: l.locked ? '异常锁定' : +l.balance === 0 ? '已归零' : `尚余 ${l.balance} ${l.unit}`,
      tone: l.locked || l.status === 'S5' ? 'bad' : 'warn',
      act: +l.balance > 0 && !props.batch ? { text: '流向办理', goActions: true } : null
    },
    {
      ok: pendingRetNum.value === 0,
      label: '退库 / 报废核销满额',
      val: pendingRetNum.value === 0 ? '单据齐全' : `待核销 ${pendingRet.value} ${l.unit}`,
      tone: 'warn',
      act: pendingRetNum.value > 0 ? { text: '看核销明细', key: 'now' } : null
    },
    {
      ok: labCount === 0,
      label: 'D02 可靠性实验结论回填',
      val: labCount === 0 ? '已全部回填' : `待回填 ${labCount} 项`,
      tone: 'warn',
      act: labCount > 0 ? { text: '去回填', key: `ev:${l.lab_pending[0]}` } : null
    }
  ]
})

function stemColor(next) {
  if (!next) return '#94a3b8'
  if (next.isNow) {
    if (next.tone === 'bad') return '#c9332b'
    if (next.tone === 'warn') return '#d97706'
    if (next.tone === 'ok') return '#137f52'
    return '#1b65d4'
  }
  if (next.isFuture) return '#c4cfde'
  return '#5cb892'
}

async function selectNode(key) {
  selectedKey.value = key
  await nextTick()
  const btn = trunkEl.value?.querySelector(`[data-node-key="${CSS.escape(key)}"]`)
  btn?.scrollIntoView({ block: 'nearest', behavior: 'smooth' })
}

function locateEvent(eventId) {
  selectNode(`ev:${eventId}`)
}

function stepMove(delta) {
  const next = nodes.value[activeIndex.value + delta]
  if (next) selectNode(next.key)
}

function submitLab(event) {
  if (props.batch || props.savingConclusion) return
  const d = ensureDraft(event.id)
  emit('submit-conclusion', { event, text: d.text, photos: d.photos })
}

function clearDraft(eventId) {
  if (drafts[eventId]) {
    drafts[eventId].text = ''
    drafts[eventId].photos = []
  }
}

watch(() => props.line.id, () => {
  selectedKey.value = 'now'
  assignTo.value = null
})

defineExpose({ selectNode, locateEvent, clearDraft })
</script>

<template>
  <div class="f3-split">
    <!-- 左侧：F3 箭头主干 + 结存推演 + 当前节点脉冲 -->
    <aside class="f3-pane f3-left">
      <div class="f3-pane-h">
        <b>流向主干</b>
        <button type="button" class="link-btn" @click="selectNode('now')">定位当前</button>
      </div>
      <div ref="trunkEl" class="trunk-list" role="listbox" aria-label="全流程流向节点">
        <div v-for="(node, i) in nodes" :key="node.key" class="trunk-row">
          <div class="trunk-axis" aria-hidden="true">
            <span class="t-dot" :class="[node.tone, { now: node.isNow, future: node.isFuture }]">
              <template v-if="node.isNow">今</template>
              <template v-else-if="node.isFuture">○</template>
              <template v-else>{{ i + 1 }}</template>
            </span>
            <div v-if="i < nodes.length - 1" class="t-stem">
              <svg width="14" height="22" viewBox="0 0 14 22" fill="none">
                <line
                  x1="7" y1="0" x2="7" y2="17"
                  :stroke="stemColor(nodes[i + 1])"
                  stroke-width="1.6"
                  :stroke-dasharray="nodes[i + 1].isFuture ? '2.5 2.5' : undefined"
                />
                <path
                  d="M3.2 15.5 L7 20.5 L10.8 15.5"
                  :stroke="stemColor(nodes[i + 1])"
                  stroke-width="1.6"
                  stroke-linecap="round"
                  stroke-linejoin="round"
                />
              </svg>
            </div>
          </div>

          <button
            type="button"
            class="trunk-btn"
            :data-node-key="node.key"
            :class="[node.tone, { 'is-now': node.isNow, future: node.isFuture, viewing: activeNode?.key === node.key }]"
            :aria-selected="activeNode?.key === node.key"
            @click="selectNode(node.key)"
          >
            <div class="tb-r1">
              <b class="truncate">{{ node.title }}</b>
              <span v-if="node.isNow" class="now-pill" :class="node.tone"><i class="pulse-dot" />当前</span>
              <span v-else-if="node.statusTag" class="mini-tag" :class="node.isLabPending || node.isPendingRev ? 'warn' : 'muted'">{{ node.statusTag }}</span>
              <span v-if="node.event?.is_proxy" class="mini-tag muted">代录</span>
              <span class="bal-flow num">{{ node.balText }}</span>
            </div>
            <div class="tb-r2 truncate">{{ node.sub }}</div>
          </button>
        </div>
      </div>
    </aside>

    <!-- 右侧：节点信息与原地回填面板 -->
    <section v-if="activeNode" class="f3-pane f3-right" aria-live="polite">
      <div class="f3-pane-h">
        <div class="rh-left">
          <span class="step-idx num">第 {{ activeIndex + 1 }} / {{ nodes.length }} 步</span>
          <b>{{ activeNode.title }}</b>
          <span v-if="activeNode.isNow" class="now-pill" :class="activeNode.tone"><i class="pulse-dot" />当前</span>
        </div>
        <div class="rh-nav">
          <button type="button" class="step-btn" :disabled="activeIndex === 0" @click="stepMove(-1)">‹ 上一步</button>
          <button type="button" class="step-btn" :disabled="activeIndex === nodes.length - 1" @click="stepMove(1)">下一步 ›</button>
        </div>
      </div>

      <div class="f3-pane-b">
        <!-- 1. 源头节点：申请与开单绑定 / 父行拆分生成 -->
        <template v-if="activeNode.kind === 'bind'">
          <div class="info-card">
            <div class="info-h">
              <span>{{ line.parent_id ? '拆分子行来源' : '申请与金蝶出库单' }}</span>
              <el-tag v-if="erpStatus" :type="erpStatus.type" size="small" effect="plain">{{ erpStatus.label }}</el-tag>
            </div>
            <dl class="kv-grid">
              <div v-if="line.parent_id">
                <dt>来源父行</dt>
                <dd><router-link :to="`/line/${line.parent_id}`" class="mono" @click="emit('close')">查看父行 #{{ line.parent_id }} ›</router-link></dd>
              </div>
              <div>
                <dt>领料申请</dt>
                <dd>
                  <router-link v-if="reqId" :to="`/req/${reqId}`" class="mono" @click="emit('close')">{{ reqNo || '#' + reqId }}</router-link>
                  <span v-else>{{ reqNo || '—' }}</span>
                </dd>
              </div>
              <div>
                <dt>金蝶出库单</dt>
                <dd v-if="line.erp_doc_no">
                  <router-link v-if="canViewErp" class="mono" :to="{ path: '/erp', query: { q: line.erp_doc_no, exact: '1' } }" @click="emit('close')">{{ line.erp_doc_no }}</router-link>
                  <span v-else class="mono">{{ line.erp_doc_no }}</span>
                  <span v-if="line.erp_line_no != null"> #{{ line.erp_line_no }}</span>
                  <button type="button" class="ic-copy" title="复制 ERP 单号" @click="emit('copy', line.erp_doc_no, 'ERP 单号')"><el-icon><CopyDocument /></el-icon></button>
                </dd>
                <dd v-else>—</dd>
              </div>
              <div><dt>{{ line.parent_id ? '初始拆入' : '初始领用' }}</dt><dd class="num">{{ line.qty }} {{ line.unit }}</dd></div>
              <div><dt>研发项目</dt><dd>{{ [line.project, line.project_name].filter(Boolean).join(' · ') || '—' }}</dd></div>
              <div><dt>客户代码</dt><dd>{{ line.customer_code || '—' }}</dd></div>
              <div><dt>领料原因</dt><dd>{{ dictName('REASON', line.requisition?.reason_code || line.reason_code) || '—' }}</dd></div>
              <div>
                <dt>物料编码</dt>
                <dd>
                  <button v-if="line.material_code" type="button" class="copy-txt mono" @click="emit('copy', line.material_code, '物料编码')">{{ line.material_code }} <el-icon><CopyDocument /></el-icon></button>
                  <span v-else>—</span>
                </dd>
              </div>
              <div><dt>规格型号</dt><dd>{{ line.spec || '—' }}</dd></div>
              <div><dt>参考单价</dt><dd class="num">{{ line.unit_price != null ? '¥' + line.unit_price : '—' }}</dd></div>
            </dl>
          </div>
        </template>

        <!-- 2. 历史事件节点：完整结构化信息 + 凭证照片 + 原地实验回填 / 拆分 / 退库对照 / 冲销 -->
        <template v-else-if="activeNode.kind === 'event'">
          <div class="bal-banner">
            <span class="mini-tag" :class="activeNode.tone">{{ activeNode.title }}</span>
            <span class="num">
              结存：<b>{{ activeNode.beforeBal }} {{ line.unit }}</b> → <b class="brand">{{ activeNode.afterBal }} {{ line.unit }}</b>
            </span>
            <span class="muted num">（{{ activeNode.delta === '不扣量' ? '不扣减' : `${activeNode.delta} ${line.unit}` }}）</span>
            <span class="mono muted right-id">#{{ activeNode.event.id }}</span>
          </div>

          <div class="info-card">
            <div class="info-h">
              <span>节点流向信息</span>
              <span class="muted num" style="font-weight: 400">{{ activeNode.event.created_at?.slice(0, 19) }}</span>
            </div>
            <dl class="kv-grid">
              <div><dt>经手人</dt><dd>{{ activeNode.event.operator || '—' }}<span v-if="activeNode.event.is_proxy" class="muted">（代录）</span></dd></div>
              <div><dt>当时持有人</dt><dd>{{ activeNode.event.holder || '—' }}</dd></div>
              <div><dt>{{ ledgerCodeLabel(line) }}</dt><dd class="mono">{{ activeNode.event.code || '—' }}</dd></div>
              <div>
                <dt>记录状态</dt>
                <dd>
                  <el-tag v-if="activeNode.event.reversed" type="info" size="small">已冲销</el-tag>
                  <el-tag v-else-if="activeNode.isPendingRev" type="warning" size="small">冲销待复核</el-tag>
                  <el-tag v-else-if="activeNode.event.status !== 'EFFECTIVE'" :type="activeNode.event.status === 'PENDING' ? 'warning' : 'info'" size="small">{{ eventStatusLabel(activeNode.event) }}</el-tag>
                  <el-tag v-else-if="activeNode.isLabPending" type="warning" size="small">待回填结论</el-tag>
                  <el-tag v-else type="success" size="small">有效</el-tag>
                </dd>
              </div>
              <div v-if="activeNode.event.location"><dt>存放位置</dt><dd>{{ activeNode.event.location }}</dd></div>
              <div v-if="activeNode.event.to_user"><dt>受让人</dt><dd>{{ activeNode.event.to_user }}</dd></div>
              <div v-if="activeNode.event.extra?.external"><dt>外部受让人</dt><dd>{{ activeNode.event.extra.external }}</dd></div>
              <div v-if="activeNode.event.extra?.ship_no"><dt>出货单号</dt><dd class="mono">{{ activeNode.event.extra.ship_no }}</dd></div>
              <div v-if="activeNode.event.reverses_id || activeNode.event.extra?.for">
                <dt>{{ activeNode.event.etype === 'CONCLUSION' ? '对应送检记录' : '冲销原记录' }}</dt>
                <dd>
                  <button type="button" class="link-btn mono" @click="locateEvent(activeNode.event.reverses_id || activeNode.event.extra.for)">
                    #{{ activeNode.event.reverses_id || activeNode.event.extra.for }} ›
                  </button>
                </dd>
              </div>
              <div class="wide"><dt>业务去向 / 细项</dt><dd>{{ activeNode.brief }}</dd></div>
              <div v-if="activeNode.event.reason" class="wide"><dt>原因</dt><dd>{{ activeNode.event.reason }}</dd></div>
              <div v-if="activeNode.event.note" class="wide"><dt>登记说明</dt><dd class="pre">{{ activeNode.event.note }}</dd></div>
            </dl>
            <div v-if="activeNode.event.photos?.length" class="photo-sec">
              <div class="photo-lbl">现场留证（{{ activeNode.event.photos.length }} 张）</div>
              <PhotoThumbs :key="activeNode.event.id" :ids="activeNode.event.photos" />
            </div>
          </div>

          <!-- D02 送检节点：已回填结论展示 或 原地回填表单 -->
          <div v-for="cEv in activeNode.conclusions" :key="cEv.id" class="fill-box done">
            <div class="fill-h">
              <span>实验结论已回填 · #{{ cEv.id }}</span>
              <span class="num">{{ cEv.created_at?.slice(0, 16) }} · {{ cEv.operator }}</span>
            </div>
            <div class="fill-b">
              <div class="pre">{{ cEv.note || '—' }}</div>
              <PhotoThumbs v-if="cEv.photos?.length" :key="cEv.id" :ids="cEv.photos" />
            </div>
          </div>

          <div v-if="activeNode.isLabPending && !batch && line.actions?.conclusion && !line.voided" class="fill-box">
            <div class="fill-h">
              <span>回填实验结论（30 天内）· #{{ activeNode.event.id }}</span>
              <span class="num">截止 {{ labDeadline(activeNode.event.created_at) }}</span>
            </div>
            <div class="fill-b">
              <el-input
                v-model="ensureDraft(activeNode.event.id).text"
                type="textarea"
                :rows="3"
                placeholder="实验项目、条件与结论，如：高低温 500 次循环后插损合格"
              />
              <PhotoPicker v-model="ensureDraft(activeNode.event.id).photos" />
              <div class="fill-foot">
                <span class="muted">回填后将作为新节点记入左侧流向，不再扣减结存</span>
                <el-button type="warning" size="small" :loading="savingConclusion" @click="submitLab(activeNode.event)">提交实验结论</el-button>
              </div>
            </div>
          </div>

          <!-- 拆分事件：内联换码谱系与子行/父行跳转 -->
          <div v-if="['SPLIT_OUT', 'SPLIT_IN'].includes(activeNode.event.etype)" class="info-card">
            <div class="info-h">
              <span>拆分换码关系</span>
              <router-link v-if="line.parent_id" :to="`/line/${line.parent_id}`" class="link-btn" @click="emit('close')">查看父行 #{{ line.parent_id }} ›</router-link>
            </div>
            <div class="split-body">
              <div v-if="activeNode.event.extra?.new_code" class="split-line">
                <span class="muted">余量新码</span>
                <b class="mono">{{ activeNode.event.extra.new_code }}</b>
                <span v-if="activeNode.event.extra?.remainder != null" class="num muted">余量 {{ activeNode.event.extra.remainder }} {{ line.unit }}</span>
              </div>
              <div v-if="activeNode.event.extra?.children?.length" class="split-children">
                <template v-for="(code, idx) in activeNode.event.extra.children" :key="code">
                  <router-link
                    v-if="splitChildren.find(c => c.code === code)?.child?.id"
                    :to="`/line/${splitChildren.find(c => c.code === code).child.id}`"
                    class="child-pill"
                    @click="emit('close')"
                  >
                    <span class="mono">{{ code }}</span>
                    <span v-if="activeNode.event.extra?.pieces?.[idx] != null" class="num">{{ activeNode.event.extra.pieces[idx] }} {{ line.unit }}</span>
                    <span>子行 #{{ splitChildren.find(c => c.code === code).child.id }} ›</span>
                  </router-link>
                  <span v-else class="child-pill muted">
                    <span class="mono">{{ code }}</span>
                    <span v-if="activeNode.event.extra?.pieces?.[idx] != null" class="num">{{ activeNode.event.extra.pieces[idx] }} {{ line.unit }}</span>
                  </span>
                </template>
              </div>
            </div>
          </div>

          <!-- 退库/报废事件：内联核销进度与金蝶退库单对照 -->
          <div v-if="['RETURN', 'SCRAP'].includes(activeNode.event.etype)" class="info-card">
            <div class="info-h">
              <span>退仓核销对照</span>
              <el-button
                v-if="!batch && flow.primaryAction?.key === 'go_dispose'"
                type="primary" size="small" link
                @click="emit('action', 'go_dispose', flow.primaryAction)"
              >前往退库核销 ›</el-button>
            </div>
            <table class="mini-tbl num">
              <thead><tr><th>退仓类型</th><th class="r">已登记</th><th class="r">已核销</th><th class="r">待核销</th></tr></thead>
              <tbody>
                <tr v-for="r in returnRows" :key="r.label">
                  <td>{{ r.label }}</td>
                  <td class="r">{{ r.registered ?? '—' }}</td>
                  <td class="r">{{ r.allocated ?? '—' }}</td>
                  <td class="r" :class="{ warn: +r.pending > 0 }"><b>{{ r.pending ?? '—' }}</b></td>
                </tr>
              </tbody>
            </table>
            <template v-if="canViewErp && downstreamDocs.length">
              <div class="sub-h">金蝶关联退库单</div>
              <table class="mini-tbl num">
                <thead><tr><th>单号 / 行号</th><th>审核状态</th><th class="r">单行量</th><th class="r">未分摊</th></tr></thead>
                <tbody>
                  <tr v-for="doc in downstreamDocs" :key="doc.erp_line_id">
                    <td class="mono">{{ doc.doc_no }}<span v-if="doc.line_no != null"> #{{ doc.line_no }}</span></td>
                    <td :class="doc.status.tone">{{ doc.status.label }}</td>
                    <td class="r">{{ doc.qty ?? '—' }}</td>
                    <td class="r"><b>{{ doc.status.unallocated ?? '—' }}</b></td>
                  </tr>
                </tbody>
              </table>
            </template>
          </div>

          <!-- 发起冲销入口 -->
          <div v-if="canReverse && activeNode.reversible" class="rev-foot">
            <span class="muted">流水只增不改，错登请走冲销复核</span>
            <el-button size="small" type="danger" plain @click="emit('reverse', activeNode.event)">发起冲销</el-button>
          </div>
        </template>

        <!-- 3. 当前节点：实时态势 + 原地待办处理与回填 -->
        <template v-else-if="activeNode.kind === 'now'">
          <div class="info-card">
            <div class="info-h">
              <span>当前实时状态</span>
              <span class="muted" style="font-weight: 400">持有人 {{ line.holder || '—' }}</span>
            </div>
            <dl class="kv-grid">
              <div><dt>{{ line.status === 'S0' ? '待签数量' : '当前结存' }}</dt><dd class="num brand">{{ line.status === 'S0' ? line.qty : line.balance }} / {{ line.qty }} {{ line.unit }}</dd></div>
              <div><dt>当前位置</dt><dd>{{ line.location || '—' }}</dd></div>
              <div><dt>预计归还日</dt><dd class="num" :class="{ bad: line.overdue }">{{ line.due_date || '—' }}<span v-if="dueInfo.text !== line.due_date">（{{ dueInfo.text }}）</span></dd></div>
              <div><dt>结存金额</dt><dd class="num">{{ line.voided || line.balance_amount == null ? '—' : '¥' + fmtMoney(line.balance_amount) }}</dd></div>
              <div><dt>当前行码</dt><dd class="mono">{{ line.code || '—' }}</dd></div>
              <div><dt>流转进度</dt><dd>{{ flow.ownerLabel }}</dd></div>
            </dl>
          </div>

          <!-- 锁行解锁 -->
          <div v-if="line.locked" class="fill-box bad-box">
            <div class="fill-h"><span>该行已锁定（{{ line.lock_reason || '结存异常' }}）</span></div>
            <div class="fill-b">
              <div class="muted">{{ flow.detailGuide }}</div>
              <div v-if="!batch && line.actions?.unlock">
                <el-button type="danger" size="small" @click="emit('action', 'unlock')">管理员解锁</el-button>
              </div>
            </div>
          </div>

          <!-- S0 待签收操作 -->
          <div v-else-if="line.status === 'S0'" class="fill-box">
            <div class="fill-h">
              <span>{{ flow.detailTitle }}</span>
              <el-tag v-if="erpStatus" :type="erpStatus.type" size="small" effect="plain">{{ erpStatus.label }}</el-tag>
            </div>
            <div class="fill-b">
              <div class="muted">{{ flow.detailGuide }}</div>
              <div v-if="!batch" class="btn-row">
                <el-button
                  v-if="line.actions?.sign && line.erp_approved !== false"
                  type="primary" size="small" :plain="!flow.ownerIsMe"
                  @click="emit('action', 'sign')"
                >{{ flow.ownerIsMe ? '立即本人签收' : '代签收' }}</el-button>
                <el-button v-if="line.actions?.unbind" type="danger" plain size="small" @click="emit('action', 'unbind')">撤销绑定</el-button>
              </div>
            </div>
          </div>

          <!-- 待确认转交 -->
          <div v-if="!batch && line.pending_transfer" class="fill-box">
            <div class="fill-h">
              <span>{{ line.pending_transfer.to_user ? `转交待确认 → ${line.pending_transfer.to_user}` : `外部待认领 · ${line.pending_transfer.external}` }}</span>
            </div>
            <div class="fill-b">
              <div v-if="line.pending_transfer.reason" class="muted">原因：{{ line.pending_transfer.reason }}</div>
              <div class="btn-row">
                <template v-if="line.actions?.confirm_transfer">
                  <el-button type="primary" size="small" @click="emit('action', 'accept_transfer')">确认接收转交</el-button>
                  <el-button size="small" @click="emit('action', 'reject_transfer')">拒绝转交</el-button>
                </template>
                <template v-if="line.actions?.assign_transfer">
                  <RemoteSelect v-model="assignTo" kind="user" :exclude="[line.holder_id]" style="width: 180px" />
                  <el-button type="primary" size="small" :disabled="!assignTo" @click="emit('assign-transfer', assignTo); assignTo = null">指派受让人</el-button>
                </template>
                <el-button v-if="line.actions?.cancel_transfer" size="small" @click="emit('cancel-transfer')">撤回转交</el-button>
              </div>
            </div>
          </div>

          <!-- 待审核延期 -->
          <div v-if="!batch && line.pending_request" class="info-card">
            <div class="info-h">
              <span>在途延期申请 · {{ pendingRequestSummary(line.pending_request) }}</span>
              <el-button v-if="isAdmin()" type="danger" link size="small" @click="emit('remove-request')">删除延期申请</el-button>
            </div>
            <div class="pad-note muted">提交于 {{ line.pending_request.created_at }}，等待直属上级审核</div>
          </div>

          <!-- D02 实验待回填（原地直接回填！） -->
          <div v-for="labEv in pendingLabEvents" :key="labEv.id" class="fill-box">
            <div class="fill-h">
              <span>待回填实验结论 · #{{ labEv.id }}（{{ labEv.qty }} {{ line.unit }}）</span>
              <span class="num">截止 {{ labDeadline(labEv.created_at) }}</span>
            </div>
            <div class="fill-b">
              <div class="muted">送检记录：{{ labEv.note || '可靠性实验' }}</div>
              <template v-if="!batch && line.actions?.conclusion && !line.voided">
                <el-input
                  v-model="ensureDraft(labEv.id).text"
                  type="textarea"
                  :rows="2"
                  placeholder="输入实验项目、条件与结论，提交后自动记入左侧流向"
                />
                <PhotoPicker v-model="ensureDraft(labEv.id).photos" />
                <div class="fill-foot">
                  <button type="button" class="link-btn" @click="locateEvent(labEv.id)">查看送检记录 #{{ labEv.id }} ›</button>
                  <el-button type="warning" size="small" :loading="savingConclusion" @click="submitLab(labEv)">提交实验结论</el-button>
                </div>
              </template>
            </div>
          </div>

          <!-- 退仓待核销进度 + 金蝶退库单对照 -->
          <div v-if="pendingRetNum > 0 || (canViewErp && downstreamDocs.length)" class="info-card">
            <div class="info-h">
              <span>退仓核销进度<template v-if="pendingRetNum > 0">（待核销 {{ pendingRet }} {{ line.unit }}）</template></span>
              <el-button
                v-if="!batch && flow.primaryAction?.key === 'go_dispose'"
                type="primary" size="small"
                @click="emit('action', 'go_dispose', flow.primaryAction)"
              >{{ flow.primaryAction.label }}<el-icon><TopRight /></el-icon></el-button>
            </div>
            <table class="mini-tbl num">
              <thead><tr><th>退仓类型</th><th class="r">已登记</th><th class="r">已核销</th><th class="r">待核销</th></tr></thead>
              <tbody>
                <tr v-for="r in returnRows" :key="r.label">
                  <td>{{ r.label }}</td>
                  <td class="r">{{ r.registered ?? '—' }}</td>
                  <td class="r">{{ r.allocated ?? '—' }}</td>
                  <td class="r" :class="{ warn: +r.pending > 0 }"><b>{{ r.pending ?? '—' }}</b></td>
                </tr>
              </tbody>
            </table>
            <template v-if="canViewErp && downstreamDocs.length">
              <div class="sub-h">金蝶关联退库单</div>
              <table class="mini-tbl num">
                <thead><tr><th>单号 / 行号</th><th>审核状态</th><th class="r">单行量</th><th class="r">未分摊</th></tr></thead>
                <tbody>
                  <tr v-for="doc in downstreamDocs" :key="doc.erp_line_id">
                    <td class="mono">{{ doc.doc_no }}<span v-if="doc.line_no != null"> #{{ doc.line_no }}</span></td>
                    <td :class="doc.status.tone">{{ doc.status.label }}</td>
                    <td class="r">{{ doc.qty ?? '—' }}</td>
                    <td class="r"><b>{{ doc.status.unallocated ?? '—' }}</b></td>
                  </tr>
                </tbody>
              </table>
            </template>
          </div>

          <!-- 快捷跳转至流向办理 -->
          <div v-if="['S1', 'S2', 'S3', 'S4', 'S5'].includes(line.status) && !line.locked" class="now-foot">
            <el-button type="primary" size="small" @click="emit('go-actions')">前往流向办理（登记下一步）›</el-button>
          </div>
        </template>

        <!-- 4. 后续待达成节点：结案达标核对清单 -->
        <template v-else>
          <div class="check-list">
            <div v-for="item in closeChecks" :key="item.label" class="check-row" :class="item.ok ? 'ok' : item.tone">
              <div class="cr-left">
                <span class="mini-tag" :class="item.ok ? 'ok' : item.tone">{{ item.ok ? '已达标' : '未达标' }}</span>
                <b>{{ item.label }}</b>
              </div>
              <div class="cr-right">
                <span class="muted num">{{ item.val }}</span>
                <button
                  v-if="item.act"
                  type="button"
                  class="step-btn"
                  @click="item.act.goActions ? emit('go-actions') : selectNode(item.act.key)"
                >{{ item.act.text }} ›</button>
              </div>
            </div>
          </div>
        </template>
      </div>
    </section>
  </div>
</template>

<style scoped>
.f3-split {
  display: grid;
  grid-template-columns: 274px minmax(0, 1fr);
  gap: 12px;
  flex: 1;
  min-height: 0;
  height: 100%;
  font-size: 13px;
  color: var(--ink);
}
.f3-pane {
  background: var(--surface);
  border: 1px solid var(--line);
  border-radius: 10px;
  display: flex;
  flex-direction: column;
  min-height: 0;
  overflow: hidden;
}
.f3-pane-h {
  flex: none;
  padding: 9px 13px;
  background: var(--surface-sub);
  border-bottom: 1px solid var(--line-soft);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}
.f3-pane-h b { font-size: 13px; }
.f3-pane-b {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 12px 14px;
  display: flex;
  flex-direction: column;
  gap: 11px;
  scrollbar-width: thin;
}
.rh-left, .rh-nav, .btn-row { display: flex; align-items: center; gap: 7px; flex-wrap: wrap; }
.step-idx {
  padding: 1px 6px;
  border-radius: 5px;
  background: #f1f5f9;
  color: var(--ink2);
  font-size: 11px;
  font-weight: 600;
}
.step-btn {
  height: 24px;
  padding: 0 8px;
  border-radius: 5px;
  border: 1px solid #d5dfec;
  background: #fff;
  color: var(--ink);
  font-size: 11.5px;
  font-weight: 600;
  cursor: pointer;
}
.step-btn:hover:not(:disabled) { border-color: var(--brand); color: var(--brand); background: var(--brand-soft); }
.step-btn:disabled { opacity: .4; cursor: default; }
.link-btn {
  border: 0;
  background: none;
  padding: 0;
  color: var(--brand);
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
}
.link-btn:hover { text-decoration: underline; }

/* 左侧有向箭头主干 */
.trunk-list {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 8px 8px 12px;
  display: flex;
  flex-direction: column;
  scrollbar-width: thin;
}
.trunk-row {
  display: grid;
  grid-template-columns: 24px minmax(0, 1fr);
  gap: 6px;
  align-items: stretch;
}
.trunk-axis { display: flex; flex-direction: column; align-items: center; }
.t-dot {
  width: 19px;
  height: 19px;
  border-radius: 50%;
  flex: none;
  margin-top: 8px;
  display: grid;
  place-items: center;
  font-size: 10px;
  font-weight: 700;
  background: #f1f5f9;
  border: 1.5px solid #cbd5e1;
  color: var(--ink2);
}
.t-dot.ok { background: #ebf8f2; border-color: #5bc096; color: var(--ok); }
.t-dot.primary { background: var(--brand-soft); border-color: var(--brand); color: var(--brand); }
.t-dot.warn { background: #fff7e8; border-color: #e69524; color: var(--warn); }
.t-dot.bad { background: #fef1f0; border-color: var(--bad); color: var(--bad); }
.t-dot.purple { background: #f4efff; border-color: #7c56cc; color: #6c46bf; }
.t-dot.teal { background: #ebfbf7; border-color: #2aa388; color: #0f766e; }
.t-dot.indigo { background: #eef2ff; border-color: #6366f1; color: #4338ca; }
.t-dot.now { background: var(--brand); border-color: var(--brand); color: #fff; box-shadow: 0 0 0 4px var(--brand-soft); }
.t-dot.now.warn { background: #d97706; border-color: #d97706; box-shadow: 0 0 0 4px #fff7e8; }
.t-dot.now.bad { background: var(--bad); border-color: var(--bad); box-shadow: 0 0 0 4px #fef1f0; }
.t-dot.now.ok { background: var(--ok); border-color: var(--ok); box-shadow: 0 0 0 4px #ebf8f2; }
.t-stem { flex: 1; min-height: 18px; display: flex; justify-content: center; }

.trunk-btn {
  text-align: left;
  padding: 7px 9px;
  margin: 2px 0;
  border-radius: 7px;
  border: 1px solid transparent;
  background: transparent;
  color: inherit;
  font: inherit;
  cursor: pointer;
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
  transition: .12s;
}
.trunk-btn:hover { background: var(--surface-sub); border-color: var(--line); }
.trunk-btn.future { color: var(--ink2); border-style: dashed; }
.trunk-btn.is-now { background: #eef5ff; border-color: #c7defd; }
.trunk-btn.is-now.warn { background: #fff7e8; border-color: #f5d89e; }
.trunk-btn.is-now.bad { background: #fef1f0; border-color: #f7c7c3; }
.trunk-btn.is-now.ok { background: #ebf8f2; border-color: #bce5d3; }
.trunk-btn.viewing { background: var(--brand-soft); border-color: var(--brand); box-shadow: inset 3px 0 0 var(--brand); }

.tb-r1 { display: flex; align-items: center; gap: 4px; min-width: 0; }
.tb-r1 b { font-size: 12.5px; }
.tb-r2 { font-size: 11px; color: var(--ink3); }
.truncate { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.bal-flow { margin-left: auto; font-size: 11px; font-weight: 700; color: var(--brand); white-space: nowrap; }

.now-pill {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 1px 6px;
  border-radius: 99px;
  background: var(--brand);
  color: #fff;
  font-size: 10.5px;
  font-weight: 700;
  line-height: 15px;
  white-space: nowrap;
  flex: none;
}
.now-pill.warn { background: #d97706; }
.now-pill.bad { background: var(--bad); }
.now-pill.ok { background: var(--ok); }
.pulse-dot { width: 6px; height: 6px; border-radius: 50%; background: #fff; position: relative; }
.pulse-dot::after {
  content: '';
  position: absolute;
  inset: -3px;
  border-radius: 50%;
  border: 1.5px solid rgba(255, 255, 255, .85);
  animation: f3-pulse 1.6s infinite;
}
@keyframes f3-pulse {
  0% { transform: scale(.7); opacity: 1; }
  100% { transform: scale(1.7); opacity: 0; }
}

.mini-tag {
  display: inline-flex;
  align-items: center;
  padding: 1px 6px;
  border-radius: 4px;
  font-size: 10.5px;
  font-weight: 600;
  white-space: nowrap;
  flex: none;
  background: #f1f5f9;
  color: #54667d;
}
.mini-tag.primary { background: var(--brand-soft); color: var(--brand); }
.mini-tag.ok { background: #ebf8f2; color: var(--ok); }
.mini-tag.warn { background: #fff7e8; color: var(--warn); }
.mini-tag.bad { background: #fef1f0; color: var(--bad); }
.mini-tag.purple { background: #f4efff; color: #6c46bf; }
.mini-tag.teal { background: #ebfbf7; color: #0f766e; }
.mini-tag.indigo { background: #eef2ff; color: #4338ca; }

/* 右侧信息与回填卡 */
.bal-banner {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  padding: 9px 12px;
  border-radius: 8px;
  background: #f5f9ff;
  border: 1px solid #c7defd;
  font-size: 12.5px;
}
.brand { color: var(--brand); }
.bad { color: var(--bad); }
.warn { color: var(--warn); }
.ok { color: var(--ok); }
.right-id { margin-left: auto; font-size: 12px; }

.info-card {
  border: 1px solid var(--line);
  border-radius: 9px;
  overflow: hidden;
  background: var(--surface);
}
.info-h {
  padding: 8px 12px;
  background: var(--surface-sub);
  border-bottom: 1px solid var(--line-soft);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-size: 12.5px;
  font-weight: 700;
}
.sub-h {
  padding: 7px 12px;
  background: var(--surface-sub);
  border-top: 1px solid var(--line);
  border-bottom: 1px solid var(--line-soft);
  font-size: 12px;
  font-weight: 600;
  color: var(--ink2);
}
.kv-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px 14px;
  padding: 11px 12px;
  margin: 0;
  font-size: 12.5px;
}
.kv-grid dt { font-size: 11px; color: var(--ink3); }
.kv-grid dd { margin: 2px 0 0; font-weight: 600; color: var(--ink); overflow-wrap: anywhere; }
.kv-grid .wide { grid-column: 1 / -1; }
.pre { white-space: pre-wrap; }
.ic-copy, .copy-txt {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  border: 0;
  background: none;
  padding: 0;
  font: inherit;
  color: inherit;
  cursor: pointer;
}
.ic-copy:hover, .copy-txt:hover { color: var(--brand); }

.photo-sec { padding: 0 12px 12px; }
.photo-lbl { font-size: 11.5px; color: var(--ink2); margin-bottom: 6px; }
.photo-sec :deep(.pt .img) { width: 82px; height: 58px; border-radius: 6px; border: 1px solid var(--line); }

.fill-box {
  border: 1px solid #f5d89e;
  border-radius: 9px;
  background: #fffcf5;
  overflow: hidden;
}
.fill-box.done { border-color: #bce5d3; background: #f6fcf9; }
.fill-box.bad-box { border-color: #f7c7c3; background: #fff7f6; }
.fill-h {
  padding: 8px 12px;
  background: #fff7e8;
  border-bottom: 1px solid #f6e1b8;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
  font-size: 12.5px;
  font-weight: 700;
  color: var(--warn);
}
.fill-box.done .fill-h { background: #ebf8f2; border-color: #bce5d3; color: var(--ok); }
.fill-box.bad-box .fill-h { background: #fef1f0; border-color: #f7c7c3; color: var(--bad); }
.fill-b { padding: 11px 12px; display: flex; flex-direction: column; gap: 9px; }
.fill-foot { display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; }

.split-body { padding: 10px 12px; display: flex; flex-direction: column; gap: 8px; }
.split-line { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; font-size: 12.5px; }
.split-children { display: flex; flex-wrap: wrap; gap: 7px; }
.child-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 4px 9px;
  border-radius: 6px;
  border: 1px solid #d8c7fa;
  background: #f8f5ff;
  color: #5b37ad;
  font-size: 12px;
}
.child-pill:hover { border-color: #7c56cc; text-decoration: none; }

.mini-tbl { width: 100%; border-collapse: collapse; font-size: 12px; }
.mini-tbl th, .mini-tbl td { padding: 7px 10px; border-bottom: 1px solid var(--line-soft); text-align: left; }
.mini-tbl th { background: var(--surface-sub); color: var(--ink2); font-size: 11.5px; font-weight: 600; }
.mini-tbl .r { text-align: right; }

.pad-note { padding: 9px 12px; font-size: 12px; }
.rev-foot, .now-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}
.now-foot { justify-content: flex-end; }

.check-list { display: flex; flex-direction: column; gap: 8px; }
.check-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
  padding: 9px 11px;
  border-radius: 8px;
  border: 1px solid var(--line);
  background: var(--surface);
  font-size: 12.5px;
}
.check-row.ok { border-color: #bce5d3; background: #f6fcf9; }
.check-row.warn { border-color: #f5d89e; background: #fffcf5; }
.check-row.bad { border-color: #f7c7c3; background: #fff7f6; }
.cr-left, .cr-right { display: flex; align-items: center; gap: 8px; }

@container (max-width: 640px) {
  .f3-split { grid-template-columns: minmax(0, 1fr); }
  .f3-left { max-height: 260px; }
  .kv-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
</style>
