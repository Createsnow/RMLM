<template>
  <div v-if="l">
    <!-- 1. 头部概览卡片：物料身份 + 结存数值 + 6项分栏统计 + 可执行动作 -->
    <div class="card">
      <div class="top">
        <div class="identity">
          <div class="head-row">
            <span class="name">{{ l.material }}</span>
            <el-tag size="small" effect="plain" type="info" class="mono">{{ l.material_code }}</el-tag>
          </div>
          <div v-if="l.spec" class="muted" style="margin-top: 3px">规格型号：{{ l.spec }}</div>
          <div class="tag-group" style="margin-top: 8px">
            <el-tag :type="STATUS_TYPE[l.status]">{{ l.status_name }}</el-tag>
            <el-tag v-for="fl in l.flags" :key="fl" type="warning" size="small" effect="plain">{{ fl }}</el-tag>
          </div>
        </div>
        <div class="bal">
          <div class="muted">当前结存</div>
          <div class="balance-big num">{{ l.balance }} <small>{{ l.unit }}</small></div>
          <div class="muted num">结存金额 ¥{{ fmtMoney(l.balance_amount) }}</div>
        </div>
      </div>

      <div style="margin: 14px 0 8px"><BalanceBar :line="l" legend /></div>

      <!-- 6格分栏指标条，替代原来的中点拼接长文本 -->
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

      <el-alert
        v-if="l.locked"
        type="error"
        :closable="false"
        :title="`${l.lock_reason ? `该行已锁定（${l.lock_reason}）` : '该行已锁定（结存异常）'}${l.actions.unlock ? '，系统管理员可在核查或冲销修正结存后解锁' : '，请联系 IT 处理'}`"
        style="margin-top: 12px"
      >
        <div v-if="l.actions.unlock" style="margin-top: 6px">
          <el-button size="small" type="danger" plain @click="unlockLine">管理员解锁</el-button>
        </div>
      </el-alert>

      <el-alert
        v-if="l.pending_transfer"
        :type="l.pending_transfer.external && !l.pending_transfer.to_user ? 'warning' : 'info'"
        :closable="false"
        style="margin-top: 12px"
        :title="l.pending_transfer.to_user
          ? `已发起转交给 ${l.pending_transfer.to_user}${l.pending_transfer.external ? `（外部：${l.pending_transfer.external}）` : ''}，等待对方确认`
          : `外部·待认领：${l.pending_transfer.external}。持有人不变，等待领料专员指派到系统账号`"
      >
        <div class="tr-ops">
          <template v-if="l.actions.assign_transfer">
            <RemoteSelect v-model="assignTo" kind="user" :exclude="[l.holder_id]" style="width: 200px" />
            <el-button size="small" type="primary" :disabled="!assignTo" @click="assignTransfer">指派受让人</el-button>
          </template>
          <el-button v-if="l.actions.cancel_transfer" size="small" @click="cancelTransfer">撤回转交</el-button>
        </div>
      </el-alert>

      <el-alert
        v-if="l.lab_pending.length"
        type="warning"
        :closable="false"
        style="margin-top: 12px"
        :title="`有 ${l.lab_pending.length} 次可靠性实验（D02）尚未回填结论，送实验室 30 天内须回填`"
      />

      <el-alert
        v-if="+l.erp_downstream_unallocated > 0 && +l.balance > 0"
        type="warning"
        :closable="false"
        style="margin-top: 12px"
        :title="`金蝶已存在已审核的关联退废单（待核销 ${l.erp_downstream_unallocated} ${l.unit}），若实物已退仓或报废，请及时在本页登记退库或报废`"
      />

      <div class="actions-bar" style="margin-bottom: 0; padding-top: 12px; border-top: 1px solid var(--line-soft)">
        <el-button v-if="l.actions.sign" type="primary" @click="op('sign')">{{ l.holder_id === store.user?.id ? '本人签收' : '代签收' }}</el-button>
        <el-button v-if="l.actions.confirm_transfer" type="primary" @click="decideTransfer(true)">确认接收转交</el-button>
        <el-button v-if="l.actions.confirm_transfer" @click="decideTransfer(false)">拒绝转交</el-button>
        <el-button v-if="l.actions.consume" type="primary" @click="op('consume')">使用 / 损耗</el-button>
        <el-button v-if="l.actions.split" @click="op('split')">拆分换码</el-button>
        <el-button v-if="l.actions.hold" @click="op('hold')">WIP 暂存</el-button>
        <el-button v-if="l.actions.go_out" @click="op('out')">外出（委外 / 展会 / 出差）</el-button>
        <el-button v-if="l.actions.move" @click="op('move')">更新位置</el-button>
        <el-button v-if="l.actions.transfer" @click="op('transfer')">转交</el-button>
        <el-button v-if="l.actions.return" @click="op('return')">退库</el-button>
        <el-button v-if="l.actions.scrap" type="danger" plain @click="op('scrap')">报废</el-button>
        <el-button v-if="l.actions.qconfirm" @click="op('qconfirm')">季度在用确认</el-button>
        <el-button v-if="l.actions.renew" @click="op('renew')">续期</el-button>
        <el-button v-if="l.actions.due_change && !l.long_cycle_max" @click="op('due_change')">改归还日</el-button>
        <el-button v-if="l.actions.unbind" type="danger" plain @click="unbindLine">撤销绑定</el-button>
        <el-button v-if="l.signed || !l.actions.sign_needs_codes" @click="$router.push(`/labels?ids=${l.id}`)">
          <el-icon><Printer /></el-icon>打印标签
        </el-button>
      </div>
    </div>

    <!-- 2. 结构化归属与单据档案（字段拆清，零胶合） -->
    <el-row :gutter="14">
      <el-col :md="14" :xs="24">
        <div class="card">
          <h3>持有人与位置信息</h3>
          <el-descriptions :column="mobile ? 1 : 2" border size="small">
            <el-descriptions-item label="当前物料码">
              <span class="mono">{{ l.code }}</span>
            </el-descriptions-item>
            <el-descriptions-item label="码来源">
              <el-tag size="small" effect="plain" type="info">
                {{ { WMS: '仓储条码', LINE: '行号（待扫码签收）', RM: '系统临时码' }[l.code_kind] || l.code_kind }}
              </el-tag>
            </el-descriptions-item>
            <el-descriptions-item label="项目编码">
              <span class="mono">{{ l.project }}</span>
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
              <router-link :to="`${p}/req/${l.requisition.id}`" class="mono">{{ l.requisition.no }}</router-link>
            </el-descriptions-item>
            <el-descriptions-item label="领料原因">
              {{ dictName('REASON', l.requisition.reason_code) }}
            </el-descriptions-item>
            <el-descriptions-item label="关联 ERP 单">
              <template v-if="l.erp_doc_no">
                <span class="mono">{{ l.erp_doc_no }}</span>
                <span class="muted"> 第 {{ l.erp_line_no }} 行</span>
              </template>
              <span v-else class="muted">—</span>
            </el-descriptions-item>
            <el-descriptions-item v-if="l.erp_doc_no" label="单据状态">
              <div class="tag-group">
                <el-tag :type="l.erp_approved === false ? 'warning' : 'success'" size="small" effect="plain">
                  {{ l.erp_approved === false ? '金蝶未审核 / 作废' : '金蝶审核有效' }}
                </el-tag>
                <el-tag v-if="l.erp_posted" type="success" size="small" effect="plain">对账已过账</el-tag>
              </div>
            </el-descriptions-item>
            <el-descriptions-item label="预计归还日">
              <span class="num" :style="{ color: l.overdue ? '#c0392b' : '', fontWeight: l.overdue ? 600 : 400 }">
                {{ l.due_date }}
              </span>
              <el-tag v-if="l.overdue" type="danger" size="small" style="margin-left: 6px">已超期</el-tag>
            </el-descriptions-item>
            <el-descriptions-item v-if="l.long_cycle_max" label="长周期上限">
              <span class="num">{{ l.long_cycle_max }}</span>
            </el-descriptions-item>
          </el-descriptions>
        </div>
      </el-col>
    </el-row>

    <!-- 2.5 金蝶关联退废单据（通过源单绑定关系动态穿透） -->
    <div v-if="l.erp_downstream_docs?.length" class="card">
      <div class="section-head">
        <h3>金蝶关联退废单据 <span class="count-pill">{{ l.erp_downstream_docs.length }}</span></h3>
        <span class="muted" style="font-size: 12px">通过金蝶源单绑定关系自动关联</span>
      </div>
      <el-table :data="l.erp_downstream_docs" size="small" border>
        <el-table-column label="退废单号" width="175">
          <template #default="{ row }">
            <span class="mono">{{ row.doc_no }}</span>
            <span class="muted"> #{{ row.line_no }}</span>
          </template>
        </el-table-column>
        <el-table-column label="类型" width="110">
          <template #default="{ row }">
            <el-tag size="small" effect="plain" :type="row.doc_type === 'BF' ? 'danger' : 'success'">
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

    <!-- 3. 事件流水（结构化卡片，告别超长中点句） -->
    <div class="card">
      <div class="section-head">
        <h3>事件流水（只增不改） <span class="count-pill">{{ l.events.length }}</span></h3>
      </div>
      <el-timeline>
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
                {{ { PENDING: e.etype === 'TRANSFER_REQ' && !e.to_user ? '待认领' : '待确认', ASSIGNED: '已指派', CANCELLED: '已撤回' }[e.status] || '已拒绝' }}
              </el-tag>
              <el-tag v-if="e.reversed" size="small" type="info">已冲销</el-tag>
              <el-tag v-if="e.is_proxy" size="small" type="warning">代录</el-tag>
              <span class="grow" />
              <el-button v-if="l.lab_pending.includes(e.id) && l.actions.conclusion" size="small" type="warning" plain @click="openConclusion(e)">回填实验结论</el-button>
              <el-button v-if="l.actions.reversal && canReverse(e)" size="small" link type="danger" @click="reverse(e)">发起冲销</el-button>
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
import { unbindErpLine } from '../apis/requisitions'
import { store } from '../store'
import { DOC_TYPES, STATUS_TYPE, dictName, fmtMoney } from '../utils'
import LineOps from '../components/LineOps.vue'
import PhotoThumbs from '../components/PhotoThumbs.vue'
import PhotoPicker from '../components/PhotoPicker.vue'
import RemoteSelect from '../components/RemoteSelect.vue'
import BalanceBar from '../components/BalanceBar.vue'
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

async function load() { l.value = await api.get(`/api/lines/${route.params.id}`) }
async function firstLoad() {
  await load()
  if ((route.query.sign_code || route.query.sign) && l.value.actions.sign) {
    setTimeout(() => ops.value.open('sign', { code: route.query.sign_code ? String(route.query.sign_code) : '' }))
  }
}
function op(k) { ops.value.open(k) }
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
const canReverse = e => ['CONSUME', 'RETURN', 'SCRAP', 'SPLIT_OUT'].includes(e.etype) && e.status === 'EFFECTIVE' && !e.reversed
async function reverse(e) {
  const { value } = await ElMessageBox.prompt('冲销原因（提交后由 IT 复核生效）', `冲销 ${e.etype_name} ${e.qty}`)
  await api.post('/api/reversals', { event_id: e.id, reason: value })
  ElMessage.success('已提交冲销，等待 IT 复核')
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
useRefresh(load, firstLoad)
</script>

<style scoped>
.top { display: flex; justify-content: space-between; align-items: flex-start; gap: 14px; flex-wrap: wrap; }
.identity { min-width: 0; flex: 1; }
.head-row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.name { font-size: 19px; font-weight: 700; color: var(--ink); }
.bal { text-align: right; flex-shrink: 0; }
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
</style>
