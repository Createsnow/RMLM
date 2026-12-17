<template>
  <div v-if="l" class="line-detail-page">
    <!-- 0. 顶部导航与 5 步全生命周期进度条 -->
    <div class="card step-card">
      <div class="step-card-head">
        <div class="sc-left">
          <router-link :to="`${p}/ledger`" class="back-link">
            <el-icon><ArrowLeft /></el-icon>返回台账
          </router-link>
          <span class="sc-sep">·</span>
          <span class="sc-label">全生命周期进度</span>
          <el-tag :type="STATUS_TYPE[l.status]" size="small">{{ l.status_name }}</el-tag>
          <el-tag v-if="l.long_cycle" size="small" effect="plain">长周期</el-tag>
        </div>
        <div class="sc-right">
          <el-button
            v-if="l.actions?.delete"
            size="small"
            type="danger"
            plain
            @click="deleteLine"
          >删除领用行</el-button>
          <el-popover v-if="!mobile" placement="bottom-end" :width="600" trigger="click">
            <template #reference>
              <button type="button" class="guide-mini-btn">
                <el-icon :size="13"><QuestionFilled /></el-icon>
                <span>什么时候做什么？</span>
              </button>
            </template>
            <div class="fg-wrap">
              <div class="fg-head">
                <b>领用物料场景速查</b>
                <span class="muted">按当前实物状态选择对应操作</span>
              </div>
              <div class="fg-list">
                <div v-for="item in SCENARIO_CHEATSHEET" :key="item.when" class="fg-row">
                  <div class="fg-when">{{ item.when }}</div>
                  <div class="fg-act"><el-tag size="small" effect="plain">{{ item.action }}</el-tag></div>
                  <div class="fg-detail">{{ item.detail }}</div>
                </div>
              </div>
            </div>
          </el-popover>
        </div>
      </div>
      <LineLifecycleSteps :steps="flow.steps" :mobile="mobile" />
    </div>

    <!-- 1. 头部概览卡片：物料身份 + 结存数值 + 6项分栏统计 + 引导式场景操作中心 -->
    <div class="card">
      <div class="top">
        <div class="identity">
          <div class="head-row">
            <span class="name">{{ l.material }}</span>
            <span class="inline-copy">
              <el-tag size="small" effect="plain" type="info" class="mono">{{ l.material_code }}</el-tag>
              <el-button link class="copy-ic-btn" title="复制物料编码" @click="doCopy(l.material_code, '物料编码')">
                <el-icon><CopyDocument /></el-icon>
              </el-button>
            </span>
          </div>
          <div v-if="l.spec" class="muted" style="margin-top: 3px">规格型号：{{ l.spec }}</div>
          <div class="tag-group" style="margin-top: 8px">
            <el-tag :type="STATUS_TYPE[l.status]">{{ l.status_name }}</el-tag>
            <el-tag v-for="fl in l.flags" :key="fl" type="warning" size="small" effect="plain">{{ fl }}</el-tag>
            <span v-if="dueInfo.text !== l.due_date && dueInfo.text !== '—'" class="due-pill" :class="`d-${dueInfo.tone}`">
              归还日 {{ l.due_date }}（{{ dueInfo.text }}）
            </span>
          </div>
        </div>
        <div class="bal">
          <div class="muted">当前结存</div>
          <div class="balance-big num">{{ l.balance }} <small>{{ l.unit }}</small></div>
          <div class="muted num">结存金额 ¥{{ fmtMoney(l.balance_amount) }}</div>
        </div>
      </div>

      <div style="margin: 14px 0 8px"><BalanceBar :line="l" legend /></div>

      <!-- 6格分栏指标条 -->
      <div class="metric-strip">
        <div class="metric-cell">
          <div class="mk">初始领用</div>
          <div class="mv">{{ l.qty }} <small class="muted">{{ l.unit }}</small></div>
        </div>
        <div class="metric-cell">
          <div class="mk">正常耗用</div>
          <div class="mv">{{ l.consumed }}</div>
        </div>
        <div class="metric-cell" :class="{ warn: +l.loss > 0 }">
          <div class="mk">损耗</div>
          <div class="mv">{{ l.loss }}</div>
        </div>
        <div class="metric-cell">
          <div class="mk">拆分拆出</div>
          <div class="mv">{{ l.split_out }}</div>
        </div>
        <div class="metric-cell" :class="{ ok: +l.returned > 0 }">
          <div class="mk">已退库</div>
          <div class="mv">{{ l.returned }}</div>
        </div>
        <div class="metric-cell" :class="{ bad: +l.scrapped > 0 }">
          <div class="mk">整件报废</div>
          <div class="mv">{{ l.scrapped }}</div>
        </div>
      </div>

      <!-- 引导式当前环节说明 + 按场景分组的可执行操作（替代平铺按钮大杂烩） -->
      <div style="margin-top: 14px">
        <LineActionGuide :line="l" :flow="flow" :compact="mobile" @action="handleGuideAction" />
      </div>

      <!-- 特殊挂起与异常提醒（转交指派/撤回、延期审核中、D02 待补结论、金蝶下游退废单） -->
      <el-alert
        v-if="l.pending_transfer"
        :type="l.pending_transfer.external && !l.pending_transfer.to_user ? 'warning' : 'info'"
        :closable="false"
        style="margin-top: 12px"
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
        style="margin-top: 12px"
        :title="`已提交「${pendingRequestSummary(l.pending_request)}」申请（${l.pending_request.created_at}），等待直属上级审核`"
      >
        <div v-if="isAdmin()" style="margin-top: 6px">
          <el-button size="small" type="danger" plain @click="removePendingRequest">删除该延期申请</el-button>
        </div>
      </el-alert>

      <el-alert
        v-if="l.lab_pending?.length"
        type="warning"
        :closable="false"
        style="margin-top: 12px"
        :title="`有 ${l.lab_pending.length} 次可靠性实验（D02）尚未回填结论，送实验室 30 天内须回填`"
      >
        <div v-if="firstPendingLabEvent && l.actions.conclusion" style="margin-top: 6px">
          <el-button size="small" type="warning" plain @click="openConclusion(firstPendingLabEvent)">立即回填实验结论</el-button>
        </div>
      </el-alert>

      <el-alert
        v-if="+l.erp_downstream_unallocated > 0 && +l.balance > 0"
        type="warning"
        :closable="false"
        style="margin-top: 12px"
        :title="`金蝶已存在已审核的关联退库单（待核销 ${l.erp_downstream_unallocated} ${l.unit}），若实物已退仓或报废退库，请及时在本页登记退库或报废`"
      />
    </div>

    <!-- 2. 结构化归属与单据档案（字段拆清，零胶合） -->
    <el-row :gutter="14">
      <el-col :md="14" :xs="24">
        <div class="card">
          <h3>持有人与位置信息</h3>
          <el-descriptions :column="mobile ? 1 : 2" border size="small">
            <el-descriptions-item label="当前物料码">
              <span class="inline-copy">
                <span class="mono">{{ l.code }}</span>
                <el-button link class="copy-ic-btn" title="复制物料码" @click="doCopy(l.code, '物料码')">
                  <el-icon><CopyDocument /></el-icon>
                </el-button>
              </span>
            </el-descriptions-item>
            <el-descriptions-item label="码来源">
              <el-tag size="small" effect="plain" type="info">
                {{ { WMS: '仓储条码', LINE: '行号（待扫码签收）', RM: '系统临时码' }[l.code_kind] || l.code_kind }}
              </el-tag>
            </el-descriptions-item>
            <el-descriptions-item label="项目编码">
              <span class="inline-copy">
                <span class="mono">{{ l.project }}</span>
                <el-button v-if="l.project" link class="copy-ic-btn" title="复制项目编码" @click="doCopy(l.project, '项目编码')">
                  <el-icon><CopyDocument /></el-icon>
                </el-button>
              </span>
            </el-descriptions-item>
            <el-descriptions-item label="项目名称">
              {{ l.project_name || '—' }}
            </el-descriptions-item>
            <el-descriptions-item label="客户代码">
              <span class="mono">{{ l.customer_code || '—' }}</span>
            </el-descriptions-item>
            <el-descriptions-item label="参考单价">
              <span class="num">{{ l.unit_price ?? '—' }}</span>
            </el-descriptions-item>
            <el-descriptions-item label="领用人">{{ l.user }}</el-descriptions-item>
            <el-descriptions-item label="当前持有人"><b>{{ l.holder }}</b></el-descriptions-item>
            <el-descriptions-item label="当前位置" :span="2">{{ l.location || '—' }}</el-descriptions-item>
          </el-descriptions>
        </div>
      </el-col>

      <el-col :md="10" :xs="24">
        <div class="card">
          <h3>单据溯源与期限</h3>
          <el-descriptions :column="1" border size="small">
            <el-descriptions-item label="领料申请">
              <router-link v-if="l.requisition?.id" :to="`${p}/req/${l.requisition.id}`" class="mono">{{ l.requisition.no }}</router-link>
              <span v-else class="muted">—</span>
            </el-descriptions-item>
            <el-descriptions-item label="领料原因">
              {{ l.requisition ? dictName('REASON', l.requisition.reason_code) : '—' }}
            </el-descriptions-item>
            <el-descriptions-item label="关联 ERP 单">
              <template v-if="l.erp_doc_no">
                <span class="inline-copy">
                  <span class="mono">{{ l.erp_doc_no }}</span>
                  <span class="muted">第 {{ l.erp_line_no }} 行</span>
                  <el-button link class="copy-ic-btn" title="复制 ERP 单号" @click="doCopy(l.erp_doc_no, 'ERP 单号')">
                    <el-icon><CopyDocument /></el-icon>
                  </el-button>
                </span>
              </template>
              <span v-else class="muted">—</span>
            </el-descriptions-item>
            <el-descriptions-item v-if="l.erp_doc_no" label="单据状态">
              <div class="tag-group">
                <el-tag :type="l.erp_approved === false ? 'warning' : 'success'" size="small" effect="plain">
                  {{ l.erp_approved === false ? '金蝶未审核 / 作废' : '金蝶审核有效' }}
                </el-tag>
              </div>
            </el-descriptions-item>
            <el-descriptions-item label="预计归还日">
              <span class="num" :style="{ color: l.overdue ? '#c0392b' : '', fontWeight: l.overdue ? 600 : 400 }">
                {{ l.due_date }}
              </span>
              <el-tag v-if="l.overdue" type="danger" size="small" style="margin-left: 6px">{{ dueInfo.text }}</el-tag>
              <el-tag v-else-if="dueInfo.tone === 'warning'" type="warning" size="small" effect="plain" style="margin-left: 6px">{{ dueInfo.text }}</el-tag>
            </el-descriptions-item>
            <el-descriptions-item v-if="l.long_cycle_max" label="长周期上限">
              <span class="num">{{ l.long_cycle_max }}</span>
            </el-descriptions-item>
          </el-descriptions>
        </div>
      </el-col>
    </el-row>

    <!-- 2.5 金蝶关联退库单据（通过源单绑定关系动态穿透） -->
    <div v-if="l.erp_downstream_docs?.length" class="card">
      <div class="section-head">
        <h3>金蝶关联退库单据 <span class="count-pill">{{ l.erp_downstream_docs.length }}</span></h3>
        <span class="muted" style="font-size: 12px">通过金蝶源单绑定关系自动关联</span>
      </div>
      <el-table :data="l.erp_downstream_docs" size="small" border>
        <el-table-column label="退库单号" width="175">
          <template #default="{ row }">
            <span class="mono">{{ row.doc_no }}</span>
            <span class="muted"> #{{ row.line_no }}</span>
          </template>
        </el-table-column>
        <el-table-column label="类型" width="110">
          <template #default="{ row }">
            <el-tag size="small" effect="plain" type="success">
              {{ DOC_TYPES[row.doc_type] || row.doc_type }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="erp_bill_type" label="金蝶单据类型" min-width="130" show-overflow-tooltip>
          <template #default="{ row }">{{ row.erp_bill_type || '—' }}</template>
        </el-table-column>
        <el-table-column prop="doc_date" label="单据日期" width="105" />
        <el-table-column label="金蝶状态" width="100">
          <template #default="{ row }">
            <el-tag :type="row.erp_approved ? 'success' : 'warning'" size="small" effect="plain">
              {{ row.erp_approved ? '已审核' : (row.erp_doc_status_name || '未审核') }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="单据数量" width="95" align="right">
          <template #default="{ row }"><b class="num">{{ row.qty }}</b> {{ l.unit }}</template>
        </el-table-column>
        <el-table-column label="已核销 / 待核销" width="130" align="right">
          <template #default="{ row }">
            <span class="num">{{ row.allocated_qty }} / <b :style="{ color: +row.unallocated_qty > 0 ? '#b46a00' : '#1c7f47' }">{{ row.unallocated_qty }}</b></span>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <!-- 3. 事件流水（结构化卡片） -->
    <div class="card">
      <div class="section-head">
        <h3>事件流水（只增不改） <span class="count-pill">{{ l.events.length }}</span></h3>
        <span class="muted" style="font-size: 12px">如有误登，具备冲销发起或关账复核权限的人员可发起冲销，发起人不能自行复核。</span>
      </div>
      <el-timeline v-if="l.events.length">
        <el-timeline-item
          v-for="e in [...l.events].reverse()"
          :key="e.id"
          :timestamp="e.created_at"
          :type="evType(e)"
          placement="top"
        >
          <div class="ev-card">
            <div class="ev-head">
              <b>{{ e.etype_name }}</b>
              <el-tag v-if="+e.qty" size="small" effect="plain" class="num">{{ e.qty }} {{ l.unit }}</el-tag>
              <el-tag v-if="e.status !== 'EFFECTIVE'" size="small" :type="e.status === 'PENDING' ? 'warning' : 'info'">
                {{ eventStatusLabel(e) }}
              </el-tag>
              <el-tag v-if="e.reversed" size="small" type="info">已冲销</el-tag>
              <el-tag v-else-if="pendingReversalIds.has(e.id)" size="small" type="warning">冲销待复核</el-tag>
              <el-tag v-if="e.is_proxy" size="small" type="warning">代录</el-tag>
              <span class="grow" />
              <el-button v-if="l.lab_pending.includes(e.id) && l.actions.conclusion" size="small" type="warning" plain @click="openConclusion(e)">回填实验结论</el-button>
              <el-button v-if="canRequestReversal && canReverse(e)" size="small" link type="danger" @click="reverse(e)">发起冲销</el-button>
            </div>

            <div class="ev-meta">
              <span class="ev-pill"><b>经手：</b>{{ e.operator }}</span>
              <span v-if="e.dest" class="ev-pill"><b>去向：</b>{{ dictName('DEST', e.dest) }}</span>
              <span v-if="e.is_loss" class="ev-pill"><b>损耗原因：</b>{{ dictName('LOSS_REASON', e.loss_reason) }}</span>
              <span v-if="e.scrap_mode === 'WHOLE'" class="ev-pill"><b>整件报废：</b>{{ dictName('SCRAP_REASON', e.scrap_reason) }}（{{ e.box }}）</span>
              <span v-if="e.scrap_mode === 'RESIDUE'" class="ev-pill"><b>方式：</b>残料直接报废</span>
              <span v-if="e.location" class="ev-pill"><b>位置：</b>{{ e.location }}</span>
              <span v-if="e.to_user" class="ev-pill"><b>受让人：</b>{{ e.to_user }}</span>
              <span v-if="e.extra?.external && !e.to_user" class="ev-pill"><b>外部受让人：</b>{{ e.extra.external }}</span>
              <span v-if="e.extra?.ship_no" class="ev-pill"><b>出货单：</b><span class="mono">{{ e.extra.ship_no }}</span></span>
              <span v-if="e.etype === 'CONCLUSION'" class="ev-pill"><b>对应事件：</b>#{{ e.extra?.for }}</span>
              <span v-if="e.extra?.children" class="ev-pill"><b>拆分新码：</b><span class="mono">{{ e.extra.children.join('、') }}</span></span>
              <span v-if="e.etype === 'BIND_CODE'" class="ev-pill"><b>换码：</b>{{ e.extra.old }} → {{ e.extra.new }}</span>
            </div>

            <div v-if="e.reason || e.note" class="ev-note muted">
              <span v-if="e.reason">原因：{{ e.reason }}</span>
              <span v-if="e.reason && e.note"> ｜ </span>
              <span v-if="e.note">说明：{{ e.note }}</span>
            </div>

            <PhotoThumbs v-if="e.photos.length" :ids="e.photos" />
          </div>
        </el-timeline-item>
      </el-timeline>
      <div v-else class="muted" style="padding: 8px 0">暂无事件记录（等待使用人本人签收）</div>
    </div>

    <!-- 4. 物料码与拆分关系 -->
    <div v-if="l.codes.length || l.children.length || l.parent_id" class="card">
      <div class="section-head">
        <h3>物料码与拆分关系</h3>
        <router-link v-if="l.parent_id" :to="`${p}/line/${l.parent_id}`" style="font-size: 13px">查看父行 ›</router-link>
      </div>
      <el-table v-if="l.codes.length" :data="l.codes" size="small" border>
        <el-table-column label="物料码"><template #default="{ row }"><span class="mono">{{ row.code }}</span></template></el-table-column>
        <el-table-column prop="layer" label="层级" width="70" align="center" />
        <el-table-column label="上级码"><template #default="{ row }"><span class="mono">{{ row.parent_code || '—' }}</span></template></el-table-column>
        <el-table-column label="来源" width="110"><template #default="{ row }">{{ row.source === 'WMS' ? '仓储条码' : '旧 RM 码' }}</template></el-table-column>
        <el-table-column label="码状态" width="140"><template #default="{ row }">{{ dictName('CODE_STATUS', row.state) }}</template></el-table-column>
      </el-table>
      <div v-if="l.children.length" class="child-strip">
        <span class="muted">拆分出的子行：</span>
        <router-link v-for="c in l.children" :key="c.id" :to="`${p}/line/${c.id}`" class="child-pill mono">
          {{ c.code }}（{{ c.qty }}）<el-tag v-if="c.voided" size="small" type="info" style="margin-left: 4px">已作废</el-tag>
        </router-link>
      </div>
    </div>

    <LineOps ref="ops" :line="l" :mobile="mobile" @done="onDone" />

    <el-dialog v-model="cdlg" title="回填实验结论" :width="mobile ? '94%' : '480px'" append-to-body>
      <div class="muted" style="margin-bottom: 8px">{{ cEvent?.created_at }} 送可靠性实验 {{ cEvent?.qty }} {{ l.unit }}</div>
      <el-input v-model="cf.text" type="textarea" :rows="3" placeholder="实验项目、条件与结论，如：高低温 500 次循环后插损合格" />
      <div style="margin-top: 10px"><PhotoPicker v-model="cf.photos" /></div>
      <template #footer><el-button @click="cdlg = false">取消</el-button><el-button type="primary" @click="submitConclusion">提交</el-button></template>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api } from '../api'
import { deleteLedgerLine, deleteLineRequest, formatCascadeHint, unbindErpLine } from '../apis/requisitions'
import { hasPerm, isAdmin, store } from '../store'
import { closeTab } from '../tabs'
import { DOC_TYPES, STATUS_TYPE, copyText, dictName, fmtMoney } from '../utils'
import { SCENARIO_CHEATSHEET, describeLineFlow, eventStatusLabel, fmtDueCountdown, pendingRequestSummary } from '../ledgerFlow'
import LineOps from '../components/LineOps.vue'
import PhotoThumbs from '../components/PhotoThumbs.vue'
import PhotoPicker from '../components/PhotoPicker.vue'
import RemoteSelect from '../components/RemoteSelect.vue'
import BalanceBar from '../components/BalanceBar.vue'
import LineLifecycleSteps from '../components/ledger/LineLifecycleSteps.vue'
import LineActionGuide from '../components/ledger/LineActionGuide.vue'
import { useRefresh } from '../useRefresh'

const route = useRoute()
const router = useRouter()
const mobile = computed(() => route.path.startsWith('/m'))
const p = computed(() => mobile.value ? '/m' : '')
const l = ref(null)
const ops = ref()
const assignTo = ref(null)
const cdlg = ref(false)
const cEvent = ref(null)
const cf = reactive({ text: '', photos: [] })

const flow = computed(() => (l.value ? describeLineFlow(l.value, store.user, hasPerm) : { steps: [], urgency: 'normal' }))
const dueInfo = computed(() => fmtDueCountdown(l.value))
const firstPendingLabEvent = computed(() => {
  const ids = l.value?.lab_pending || []
  if (!ids.length) return null
  return (l.value?.events || []).find(e => e.id === ids[0]) || null
})

async function load() { l.value = await api.get(`/api/lines/${route.params.id}`) }
async function firstLoad() {
  await load()
  if ((route.query.sign_code || route.query.sign) && l.value.actions.sign && l.value.erp_approved !== false) {
    setTimeout(() => ops.value.open('sign', { code: route.query.sign_code ? String(route.query.sign_code) : '' }))
  }
}
function op(k) { ops.value.open(k) }

function handleGuideAction(key, act) {
  if (key === 'labels') {
    router.push(`/labels?ids=${l.value.id}`)
    return
  }
  if (key === 'go_dispose') {
    router.push(act?.route || '/warehouse?tab=return')
    return
  }
  if (key === 'accept_transfer') return decideTransfer(true)
  if (key === 'reject_transfer') return decideTransfer(false)
  if (key === 'cancel_transfer') return cancelTransfer()
  if (key === 'unbind') return unbindLine()
  if (key === 'unlock') return unlockLine()
  if (key === 'conclusion') {
    if (firstPendingLabEvent.value) return openConclusion(firstPendingLabEvent.value)
    return
  }
  op(key)
}

async function doCopy(val, label) {
  if (!val) return
  const ok = await copyText(val)
  ElMessage[ok ? 'success' : 'warning'](ok ? `已复制${label}：${val}` : '复制失败，请手动复制')
}

function onDone(res, kind) {
  l.value = res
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
  ElMessage.success('已回填实验结论')
}
const evType = e => ({ RETURN: 'success', SCRAP: 'danger', TRANSFER_OK: 'primary', HOLD: 'info', MOVE: 'info', CONCLUSION: 'success', UNLOCK: 'success' })[e.etype] || (e.is_loss ? 'warning' : '')
const canRequestReversal = computed(() => l.value?.actions?.reversal && hasPerm('reversal:request', 'recon:close'))
const pendingReversalIds = computed(() => new Set((l.value?.events || [])
  .filter(e => e.etype === 'REVERSAL' && e.status === 'PENDING')
  .map(e => e.reverses_id)))
const canReverse = e => ['CONSUME', 'RETURN', 'SCRAP', 'SPLIT_OUT'].includes(e.etype) && e.status === 'EFFECTIVE' && !e.reversed && !pendingReversalIds.value.has(e.id)
async function reverse(e) {
  const { value } = await ElMessageBox.prompt('请填写冲销原因。提交后须由其他具有关账复核权限的人员复核，通过后生效。', `冲销 ${e.etype_name} ${e.qty}`)
  await api.post('/api/reversals', { event_id: e.id, reason: value })
  ElMessage.success('冲销已提交，等待其他具有关账复核权限的人员复核')
  load()
}
async function unbindLine() {
  let reason = ''
  try {
    const res = await ElMessageBox.prompt(
      `确认撤销未签收领用行 ${l.value.code} 的开单绑定？撤销后可重新绑定正确的金蝶领料单行。`,
      '撤销绑定',
      { confirmButtonText: '确认撤销', inputPlaceholder: '选填：撤销原因' }
    )
    reason = res.value || ''
  } catch { return }
  const out = await unbindErpLine(l.value.id, reason)
  ElMessage.success(`已撤销 ${l.value.code} 的开单绑定`)
  router.replace(out.req_id ? `${p.value}/req/${out.req_id}` : `${p.value}/ledger`)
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
.step-card { padding: 12px 16px 14px; }
.step-card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
  margin-bottom: 12px;
  padding-bottom: 10px;
  border-bottom: 1px solid var(--line-soft);
}
.sc-left { display: flex; align-items: center; gap: 7px; flex-wrap: wrap; }
.sc-right { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.back-link {
  display: inline-flex; align-items: center; gap: 3px;
  font-size: 13px; font-weight: 500; color: var(--brand);
}
.sc-sep { color: var(--ink3); }
.sc-label { font-size: 13px; font-weight: 700; color: var(--ink); }
.guide-mini-btn {
  display: inline-flex; align-items: center; gap: 4px;
  height: 24px; padding: 0 9px; border-radius: 12px;
  border: 1px solid #d4e3f8; background: #f2f7ff; color: var(--brand);
  font: inherit; font-size: 12px; cursor: pointer;
}
.guide-mini-btn:hover { background: #e6f0ff; }

.top { display: flex; justify-content: space-between; align-items: flex-start; gap: 14px; flex-wrap: wrap; }
.identity { min-width: 0; flex: 1; }
.head-row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.name { font-size: 19px; font-weight: 700; color: var(--ink); }
.bal { text-align: right; flex-shrink: 0; }
.due-pill {
  font-size: 12px; padding: 2px 8px; border-radius: 6px;
  background: #f1f5f9; color: #475569; font-variant-numeric: tabular-nums;
}
.due-pill.d-danger { background: #fee2e2; color: #b91c1c; font-weight: 600; }
.due-pill.d-warning { background: #fef3c7; color: #b45309; font-weight: 600; }

.tr-ops { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; margin-top: 6px; }
.ev-card {
  background: var(--surface-sub); border: 1px solid var(--line-soft);
  border-radius: 8px; padding: 10px 12px;
}
.ev-head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; font-size: 13.5px; }
.ev-head .grow { flex: 1; }
.ev-meta { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px; }
.ev-pill {
  font-size: 12px; color: var(--ink); background: #fff;
  border: 1px solid var(--line); border-radius: 6px; padding: 2px 8px;
}
.ev-pill b { font-weight: 500; color: var(--ink2); }
.ev-note { margin-top: 6px; font-size: 12.5px; }
.child-strip { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-top: 12px; }
.child-pill {
  display: inline-flex; align-items: center; padding: 3px 10px;
  background: var(--surface-sub); border: 1px solid var(--line); border-radius: 6px; font-size: 12.5px;
}

/* 流程速查浮层 */
.fg-wrap { display: flex; flex-direction: column; gap: 10px; }
.fg-head { display: flex; flex-direction: column; gap: 3px; padding-bottom: 8px; border-bottom: 1px solid var(--line); }
.fg-head b { font-size: 14px; color: var(--ink); }
.fg-list { display: flex; flex-direction: column; gap: 7px; }
.fg-row {
  display: grid;
  grid-template-columns: 160px 104px minmax(0, 1fr);
  gap: 8px;
  align-items: start;
  font-size: 12px;
  line-height: 1.5;
  padding-bottom: 6px;
  border-bottom: 1px dashed var(--line-soft);
}
.fg-row:last-child { border-bottom: 0; padding-bottom: 0; }
.fg-when { font-weight: 600; color: var(--ink); }
.fg-detail { color: #475569; }
</style>
