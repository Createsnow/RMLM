<template>
  <el-dialog v-model="visible" :title="dialogTitle" :class="{ 'ledger-line-op': drawerMode }"
    :width="drawerMode ? 'min(700px, 96%)' : mobile ? '94%' : '520px'" :align-center="drawerMode || !!forecast"
    destroy-on-close append-to-body>
    <template v-if="drawerMode" #header>
      <div class="op-title">
        <el-icon :class="actionKey" :size="19"><component :is="actionIcon" /></el-icon>
        <h3>{{ dialogTitle }}</h3>
        <el-tag v-if="isProxy" type="warning" size="small">代录，将通知持有人</el-tag>
      </div>
    </template>
    <div v-if="drawerMode" class="op-context">
      <b>{{ line.material }}</b>
      <span class="mono">{{ line.code }}</span>
      <el-tag v-if="line.status_name" :type="STATUS_TYPE[line.status]" size="small">{{ statusLabel }}</el-tag>
      <el-tag v-if="line.long_cycle" size="small" type="warning">{{ line.long_cycle_lapsed ? '长周期（已按标准类）' : '长周期' }}</el-tag>
      <span class="op-holder">持有人 <strong>{{ line.holder }}</strong></span>
      <span>结存 <b class="num">{{ line.balance }} {{ line.unit }}</b></span>
    </div>
    <div v-else class="head">
      <div class="head-line">
        <b>{{ line.material }}</b>
        <span class="mono">{{ line.code }}</span>
        <el-tag v-if="isProxy" type="warning" size="small">代录，将通知持有人</el-tag>
      </div>
      <div class="muted">结存 <b class="num">{{ line.balance }}</b> {{ line.unit }} · 持有人 {{ line.holder }}</div>
      <div v-if="outcomeHint" class="outcome-hint">{{ outcomeHint }}</div>
    </div>
    <el-form label-position="top" @submit.prevent>
      <template v-if="kind === 'sign' && needCodes">
        <el-form-item label="扫描实物上的仓储条码（一个码一条领用行，数量合计须等于本行数量）" required>
          <ScanInput placeholder="扫描或输入仓储条码" @scan="addCode" />
        </el-form-item>
        <div v-for="(c, i) in f.codes" :key="c.barcode" class="code-row">
          <span class="mono">{{ c.barcode }}</span>
          <span class="num">{{ c.qty }} {{ c.unit || line.unit }}</span>
          <el-button size="small" text type="danger" @click="f.codes.splice(i, 1)">移除</el-button>
        </div>
        <el-alert :type="codeSum === +line.qty ? 'success' : 'warning'" :closable="false" show-icon style="margin-bottom: 10px"
                  :title="`已扫 ${f.codes.length} 个码，合计 ${codeSum} / 本行 ${line.qty} ${line.unit}`" />
      </template>

      <el-form-item v-if="kind === 'consume'" label="本次登记" class="op-half">
        <el-radio-group v-model="f.is_loss">
          <el-radio-button :value="false">耗用</el-radio-button>
          <el-radio-button :value="true">损耗</el-radio-button>
        </el-radio-group>
      </el-form-item>
      <el-form-item v-if="kind === 'scrap' && !scrapAction" label="报废方式" required>
        <el-radio-group v-model="f.mode">
          <el-radio-button value="RESIDUE">{{ detail ? '残料清零' : '残料（用完后剩余）' }}</el-radio-button>
          <el-radio-button value="WHOLE">{{ detail ? '报废退仓（整件）' : '报废退库（整件）' }}</el-radio-button>
        </el-radio-group>
      </el-form-item>
      <el-form-item v-if="quantityLabel" :label="quantityLabel" :class="{ 'op-half': kind !== 'return' }" required>
        <el-input-number v-model="f.qty" :min="0" :max="+line.balance" :precision="3" :controls="!drawerMode" class="qty-input">
          <template v-if="drawerMode" #suffix>{{ line.unit }}</template>
        </el-input-number>
        <el-button v-if="detail || drawerMode" class="qty-all" plain type="primary" @click="f.qty = +line.balance">全部</el-button>
      </el-form-item>

      <template v-if="kind === 'consume'">
        <el-form-item v-if="!f.is_loss" :label="drawerMode ? '耗用去向' : '去向'" :class="{ 'op-half': ['D01', 'D03'].includes(f.dest) }" required>
          <el-select v-if="drawerMode" v-model="f.dest">
            <el-option v-for="d in useDestinations" :key="d.code" :value="d.code" :label="d.name" />
          </el-select>
          <el-radio-group v-else v-model="f.dest">
            <el-radio-button v-for="d in useDestinations" :key="d.code" :value="d.code">{{ d.name }}</el-radio-button>
          </el-radio-group>
        </el-form-item>
        <el-form-item v-else label="损耗原因" required>
          <el-select v-model="f.loss_reason" style="width: 100%">
            <el-option v-for="d in dictOptions('LOSS_REASON')" :key="d.code" :value="d.code" :label="`${d.code} ${d.name}`" />
          </el-select>
        </el-form-item>
        <el-form-item v-if="!f.is_loss && f.dest === 'D01'" label="出货单号" class="op-half" required>
          <el-input v-model="f.ship_no" placeholder="交付出货对应的出货单号" />
        </el-form-item>
        <el-form-item v-if="!f.is_loss && f.dest === 'D03'" label="产线工位" class="op-half" required>
          <el-select v-model="f.station_id" filterable style="width: 100%" placeholder="选择产线工位位置码">
            <el-option v-for="l in stations" :key="l.id" :value="l.id" :label="`${l.code} ${l.name}`" />
          </el-select>
        </el-form-item>
        <template v-if="!drawerMode && !f.is_loss">
          <div v-if="f.dest === 'D02'" class="muted">送实验室后 30 天内须在物料详情里回填实验结论，超期进预警。</div>
          <div v-if="f.dest === 'D10'" class="muted">外部送样不再收回，扣减结存；请在下方说明里写收样方（客户 / 单位、联系人）。</div>
          <div class="muted">委外加工、展会 / 出差不扣结存，请用「外出」登记。</div>
        </template>
      </template>

      <template v-if="kind === 'split'">
        <el-form-item :label="drawerMode ? '拆出数量' : '拆出份数（每份生成新码，需打印标签）'" required>
          <div v-for="(p, i) in f.pieces" :key="i" class="piece">
            <span v-if="drawerMode" class="op-piece-no">第 {{ i + 1 }} 份</span>
            <el-input-number v-model="f.pieces[i]" :min="0" :precision="3" :controls="!drawerMode"
              :aria-label="`第 ${i + 1} 份数量`" style="flex: 1">
              <template v-if="drawerMode" #suffix>{{ line.unit }}</template>
            </el-input-number>
            <el-button v-if="f.pieces.length > 1" :icon="'Close'" circle :aria-label="`移除第 ${i + 1} 份`" @click="f.pieces.splice(i, 1)" />
          </div>
          <el-button size="small" :link="drawerMode" :type="drawerMode ? 'primary' : 'default'" @click="f.pieces.push(0)">
            <el-icon><Plus /></el-icon>再拆一份
          </el-button>
        </el-form-item>
        <el-form-item label="损耗（可为 0）" :class="{ 'op-half': f.loss_qty > 0 }">
          <el-input-number v-model="f.loss_qty" :min="0" :precision="3" :controls="!drawerMode" :value-on-clear="drawerMode ? 0 : null" style="width: 100%">
            <template v-if="drawerMode" #suffix>{{ line.unit }}</template>
          </el-input-number>
        </el-form-item>
        <el-form-item v-if="f.loss_qty > 0" label="损耗原因" class="op-half" required>
          <el-select v-model="f.loss_reason" style="width: 100%">
            <el-option v-for="d in dictOptions('LOSS_REASON')" :key="d.code" :value="d.code" :label="`${d.code} ${d.name}`" />
          </el-select>
        </el-form-item>
        <el-alert v-if="!drawerMode" :type="remainder < 0 ? 'error' : 'info'" :closable="false" show-icon
                  :title="`守恒：拆出 ${sumPieces} + 损耗 ${f.loss_qty || 0} + 余量 ${remainder} = 结存 ${line.balance}`" />
        <div v-if="!drawerMode" class="muted" style="margin-top: 6px">原码提交后立即失效，余量也会换新码；物料码最多三层。</div>
      </template>

      <template v-if="kind === 'out'">
        <el-form-item label="外出去向" required>
          <el-radio-group v-model="f.out_dest">
            <el-radio-button v-for="d in dictOptions('DEST', d => ['D08','D09'].includes(d.code))" :key="d.code" :value="d.code">{{ d.name }}</el-radio-button>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="临时位置" required>
          <el-input v-model="f.location_text" maxlength="128" placeholder="如：上海光博会 3 号馆 A12 / 东莞某某加工厂" />
        </el-form-item>
        <div v-if="!drawerMode" class="muted">外出不扣结存，只改位置，持有人仍是你；回来后用「更新位置」选回固定库位，或直接登记使用 / 退库 / 报废。</div>
      </template>

      <template v-if="kind === 'hold' || kind === 'move'">
        <el-form-item v-if="kind === 'move' && line.out_dest" label="位置类型">
          <el-radio-group v-model="f.use_text">
            <el-radio-button :value="false">回到固定库位</el-radio-button>
            <el-radio-button :value="true">换临时位置</el-radio-button>
          </el-radio-group>
        </el-form-item>
        <el-form-item v-if="f.use_text" label="临时位置" required>
          <el-input v-model="f.location_text" maxlength="128" placeholder="如：深圳展会 B 馆 / 出差北京客户现场" />
        </el-form-item>
        <el-form-item v-else :label="drawerMode ? '目标库位 / 工位' : '库位 / 工位'" required>
          <el-select v-model="f.location_id" filterable style="width: 100%">
            <el-option v-for="l in locations" :key="l.id" :value="l.id" :label="`${l.code} ${l.name}`" />
          </el-select>
        </el-form-item>
        <div v-if="!drawerMode" class="muted">暂存只改位置，不扣结存。库位只能从库位码中选；自定义临时位置只用于外出（委外加工、展会 / 出差）。</div>
      </template>

      <template v-if="kind === 'transfer'">
        <el-form-item :label="drawerMode ? '受让人来源' : '受让人'">
          <el-radio-group v-model="f.external">
            <el-radio-button :value="false">从通讯录选</el-radio-button>
            <el-radio-button :value="true">不在通讯录（外部）</el-radio-button>
          </el-radio-group>
        </el-form-item>
        <el-form-item v-if="!f.external" label="受让人" required>
          <RemoteSelect v-model="f.to_user_id" kind="user" :exclude="[line.holder_id]" :initial-option="drawerMode ? recipient : null" @picked="recipient = $event" />
        </el-form-item>
        <el-form-item v-else label="外部受让人" required>
          <el-input v-model="f.external_name" placeholder="姓名与单位，如：王工（供应商驻场）" />
          <div v-if="!drawerMode" class="muted">登记为“外部·待认领”，持有人不变；由领料对账员指派到系统账号后，再由受让人确认。</div>
        </el-form-item>
        <el-form-item label="转交原因" required><el-input v-model="f.reason" :type="drawerMode ? 'textarea' : 'text'" /></el-form-item>
        <div v-if="!drawerMode" class="muted">受让人确认前不生效，原持有人仍担责；确认后超期责任随新持有人。</div>
      </template>

      <div v-if="kind === 'return' && !detail && !drawerMode" class="muted">完好物料退回仓库（良品退库）。登记后由领料对账员在金蝶开具退库单（其他入库单）并核销。</div>

      <template v-if="kind === 'scrap'">
        <template v-if="scrapMode === 'RESIDUE'">
          <el-alert v-if="scrapAction || detail" type="warning" :closable="false"
            :title="`将全部剩余的 ${line.balance} ${line.unit} 记为残料损耗（L2）。请确认这些残料均无法回收。`" />
          <el-alert v-else type="info" :closable="false" :title="`将按损耗（L2 残料无法回收）清零 ${line.balance} ${line.unit}，直接结案、不开退库单`" />
        </template>
        <template v-else>
          <el-form-item label="报废原因" class="op-half" required>
            <el-select v-model="f.reason" style="width: 100%">
              <el-option v-for="d in dictOptions('SCRAP_REASON')" :key="d.code" :value="d.code" :label="d.name" />
            </el-select>
          </el-form-item>
          <el-form-item v-if="boxes.length" label="暂存箱号（选填）">
            <el-select v-model="f.box" clearable style="width: 100%" placeholder="选填，便于现场物理暂存">
              <el-option v-for="b in boxes" :key="b.id" :value="b.code" :label="`${b.code} ${b.name}`" />
            </el-select>
          </el-form-item>
          <div v-if="!drawerMode && !detail" class="muted">退库与报废在金蝶统一开具「退库单（其他入库单）」，登记后直接进入退库核销队列，由领料对账员核销退库单结案。</div>
        </template>
      </template>

      <template v-if="kind === 'renew' || kind === 'due_change'">
        <el-form-item v-if="kind === 'renew'" label="续期月数（1–12）" required>
          <el-input-number v-model="f.months" :min="1" :max="12" />
        </el-form-item>
        <el-form-item v-else label="新的预计归还日" required>
          <el-date-picker v-model="f.new_date" value-format="YYYY-MM-DD" style="width: 100%" />
        </el-form-item>
        <el-form-item :label="drawerMode ? (kind === 'renew' ? '续期原因' : '改期原因') : '原因'" required>
          <el-input v-model="f.reason" :type="drawerMode ? 'textarea' : 'text'" />
        </el-form-item>
        <div v-if="!drawerMode" class="muted">由持有人的直属上级审核。</div>
      </template>
      <el-alert v-if="drawerMode && kind === 'qconfirm'" type="info" :closable="false" show-icon
        :title="`确认 ${line.holder} 本季度仍在使用本行物料。`" />

      <el-form-item v-if="['consume','split','hold','out','move','return','scrap','qconfirm','sign'].includes(kind)" class="op-note"
        :label="drawerMode && sample ? '说明 · 收样方' : '说明'" :required="sample || (drawerMode && otherLoss)">
        <el-input v-model="f.note" :placeholder="notePlaceholder" />
      </el-form-item>
      <el-form-item v-if="needPhoto || ['move','return','qconfirm'].includes(kind)" :label="needPhoto ? '现场照片（必拍）' : '现场照片（选填）'" :required="needPhoto">
        <PhotoPicker v-model="f.photos" @busy="uploading = $event" />
      </el-form-item>
      <div v-if="forecast && !drawerMode" class="forecast" aria-live="polite">
        <span>当前结存<b>{{ line.balance }} {{ line.unit }}</b></span>
        <span>−</span>
        <span>本次扣减<b>{{ forecast.qty }} {{ line.unit }}</b></span>
        <span>=</span>
        <span>登记后结存<b>{{ forecast.balance }} {{ line.unit }}</b></span>
      </div>
    </el-form>
    <aside v-if="review" class="op-review" :class="{ 'is-error': review.error }" aria-label="办理结果预览" aria-live="polite">
      <div>
        <span>{{ review.label }}</span>
        <div class="op-value" :class="{ 'is-qty': remaining != null }">{{ review.value }} <small>{{ review.unit }}</small></div>
        <el-progress v-if="remaining != null && !review.error" :percentage="remainingPercent" :show-text="false" color="var(--brand)" />
      </div>
      <dl>
        <div v-for="[label, value] in review.rows" :key="label"><dt>{{ label }}</dt><dd>{{ value }}</dd></div>
      </dl>
      <div class="op-next"><b>{{ review.title }}</b>{{ review.hint }}</div>
    </aside>
    <template #footer>
      <span v-if="drawerMode" class="op-feedback" :class="{ 'is-error': showIssue }" aria-live="polite">
        {{ showIssue ? issue : uploading ? '现场照片上传中…' : f.photos.length ? `已附 ${f.photos.length} 张现场照片` : '' }}
      </span>
      <el-button @click="visible = false">取消</el-button>
      <el-button :type="drawerMode && actionKey === 'scrap_residue' ? 'danger' : 'primary'" :loading="saving"
        :disabled="drawerMode ? uploading : forecast && !forecast.qty" @click="submit">{{ submitLabel }}</el-button>
    </template>
  </el-dialog>
</template>

<script setup>
import { computed, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { Box, Calendar, CircleCheck, Clock, Connection, Delete, EditPen, House, Location, Switch, TopRight, Warning } from '@element-plus/icons-vue'
import { api } from '../api'
import { store } from '../store'
import { dictOptions, STATUS_TYPE } from '../utils'
import { lineOpReview } from './ledger/lineOpReview.js'
import PhotoPicker from './PhotoPicker.vue'
import RemoteSelect from './RemoteSelect.vue'
import ScanInput from './ScanInput.vue'

const props = defineProps({ line: { type: Object, required: true }, mobile: Boolean, detail: Boolean, ledgerDrawer: Boolean })
const emit = defineEmits(['done'])
const visible = ref(false)
const kind = ref('')
const saving = ref(false)
const uploading = ref(false)
const attempted = ref(false)
const recipient = ref(null)
const locations = ref([])
const boxes = ref([])
const stations = ref([])
const f = reactive({})
// 台账抽屉固定报废方式。完整详情和移动端仍使用原表单中的单选项。
const scrapAction = ref(null)
const scrapMode = computed(() => scrapAction.value?.scrapMode ?? f.mode)
const USE_DESTS = ['D01', 'D02', 'D03', 'D10']
const useDestinations = computed(() => dictOptions('DEST', d => USE_DESTS.includes(d.code)))
// 单行快捷办理独立展示，签收、完整详情和移动端保留原来的表单与默认值。
const drawerActions = {
  consume: [EditPen, '登记耗用'], return: [Box, '登记退库'], scrap_whole: [Warning, '登记报废退仓'],
  scrap_residue: [Delete, '确认清零'], split: [Connection, '确认拆分'], hold: [House, '确认暂存'],
  out: [TopRight, '登记外出'], move: [Location, '更新位置'], transfer: [Switch, '发起转交'],
  due_change: [Calendar, '提交改期申请'], renew: [Clock, '提交续期申请'], qconfirm: [CircleCheck, '确认仍在使用']
}
const actionKey = computed(() => kind.value === 'scrap' ? (scrapMode.value === 'WHOLE' ? 'scrap_whole' : 'scrap_residue') : kind.value)
const drawerMode = computed(() => props.ledgerDrawer && !!drawerActions[actionKey.value])
const statusLabel = computed(() => {
  if (!props.line.out_dest) return props.line.status_name
  return props.line.out_dest === 'D08' ? '外出 · 委外加工' : '外出 · 展会 / 出差'
})
const actionIcon = computed(() => drawerActions[actionKey.value]?.[0])
const submitLabel = computed(() => {
  if (!drawerMode.value) return '确认提交'
  if (kind.value === 'consume' && f.is_loss) return '登记损耗'
  return drawerActions[actionKey.value][1]
})
const quantityLabel = computed(() => {
  if (kind.value === 'consume') return drawerMode.value ? (f.is_loss ? '损耗数量' : '耗用数量') : '数量'
  if (kind.value === 'return') return '实退数量'
  if (actionKey.value === 'scrap_whole') return scrapAction.value || props.detail ? '报废退仓数量' : '报废退库数量'
  return ''
})
const titles = { sign: '签收', consume: '使用登记', split: '拆分换码', hold: 'WIP 暂存', out: '外出（委外加工 / 展会 / 出差）', move: '更新位置', transfer: '转交他人',
  return: '良品退库', scrap: '报废退库 / 残料', qconfirm: '季度在用确认', renew: '长周期续期', due_change: '申请改归还日' }
const dialogTitle = computed(() => {
  if (scrapAction.value) return scrapAction.value.label
  if ((props.detail || drawerMode.value) && kind.value === 'consume') return '使用 / 损耗'
  if (drawerMode.value && kind.value === 'out') return '外出登记'
  if (drawerMode.value && kind.value === 'due_change') return '改归还日'
  if (props.detail && kind.value === 'scrap') return scrapMode.value === 'WHOLE' ? '报废退仓' : '残料清零'
  return titles[kind.value]
})
// 清零按本行全部余量计算；切换方式时保留用户填过的整件数量。
const detailResidue = computed(() => props.detail && actionKey.value === 'scrap_residue')
const deductionQty = computed(() => detailResidue.value ? +props.line.balance : f.qty)
const forecast = computed(() => {
  if (!(props.detail || drawerMode.value) || !['consume', 'return', 'scrap'].includes(kind.value)) return null
  const qty = actionKey.value === 'scrap_residue' ? +props.line.balance : deductionQty.value || 0
  return { qty, balance: +(+props.line.balance - qty).toFixed(3) }
})
const needPhoto = computed(() => ['sign', 'consume', 'split', 'hold', 'out', 'scrap'].includes(kind.value))
const isProxy = computed(() => store.user && props.line.holder_id !== store.user.id)
const sumPieces = computed(() => +(f.pieces || []).reduce((a, b) => a + (+b || 0), 0).toFixed(3))
const remainder = computed(() => +(+props.line.balance - sumPieces.value - (+f.loss_qty || 0)).toFixed(3))
const remaining = computed(() => kind.value === 'split' ? remainder.value : forecast.value?.balance)
const remainingPercent = computed(() => +props.line.balance > 0 ? Math.min(100, Math.max(0, remaining.value / +props.line.balance * 100)) : 0)
const review = computed(() => drawerMode.value ? lineOpReview({
  kind: kind.value, line: props.line, form: f, scrapMode: scrapMode.value, recipient: recipient.value,
  locations: locations.value, forecast: forecast.value, sumPieces: sumPieces.value, remainder: remainder.value
}) : null)
const needCodes = computed(() => !!props.line.actions?.sign_needs_codes)
const sample = computed(() => kind.value === 'consume' && !f.is_loss && f.dest === 'D10')
const otherLoss = computed(() => kind.value === 'consume' && f.is_loss && f.loss_reason === 'L5')
const notePlaceholder = computed(() => {
  if (sample.value) return '必填：收样方（客户 / 单位、联系人）'
  if (otherLoss.value || (!drawerMode.value && f.loss_reason === 'L5')) return '损耗原因为「其他」时必须写说明'
  return '选填'
})
// 提交时就地提示缺失字段。权限、最新结存、日期及审批状态由服务端最终判定。
const issue = computed(() => {
  if (review.value?.error) return review.value.hint
  if (forecast.value && !forecast.value.qty) return '请输入大于 0 的数量'
  if (kind.value === 'consume') {
    if (f.is_loss && !f.loss_reason) return '请选择损耗原因'
    if (otherLoss.value && !f.note.trim()) return '请填写损耗说明'
    if (!f.is_loss && f.dest === 'D01' && !f.ship_no.trim()) return '请填写出货单号'
    if (!f.is_loss && f.dest === 'D03' && !f.station_id) return '请选择产线工位'
    if (sample.value && !f.note.trim()) return '请填写收样方'
  }
  if (actionKey.value === 'scrap_whole' && !f.reason) return '请选择报废原因'
  if (kind.value === 'split') {
    if (!sumPieces.value) return '请至少拆出一份'
    if (f.loss_qty > 0 && !f.loss_reason) return '请选择损耗原因'
  }
  if (kind.value === 'out' || (kind.value === 'move' && f.use_text)) {
    if (!f.location_text.trim()) return '请填写临时位置'
  } else if (['hold', 'move'].includes(kind.value) && !f.location_id) return '请选择库位或工位'
  if (kind.value === 'transfer' && (f.external ? !f.external_name.trim() : !f.to_user_id)) return '请指定受让人'
  if (kind.value === 'due_change' && !f.new_date) return '请选择新归还日'
  if (['renew', 'due_change', 'transfer'].includes(kind.value) && !f.reason.trim()) return '请填写原因'
  if (needPhoto.value && !f.photos.length) return '请添加现场照片'
  return ''
})
const showIssue = computed(() => attempted.value && !uploading.value && !!issue.value)
const codeSum = computed(() => +(f.codes || []).reduce((a, c) => a + (+c.qty || 0), 0).toFixed(3))
const outcomeHint = computed(() => {
  const k = kind.value
  if (props.detail) {
    if (k === 'consume') return '按实际耗用或损耗数量扣减本行结存。'
    if (k === 'return') return '请将完好物料退回仓库，按实退数量登记。'
    if (k === 'scrap') return scrapMode.value === 'WHOLE' ? '请将整件报废物料交回仓库，按实际退仓数量登记。' : '残料清零无需退仓。'
  }
  if (k === 'sign') return '效果：确认实物已收到，状态进入「在制未使用」，解锁后续流转操作。'
  if (k === 'consume') return '效果：扣减当前结存；若结存归零且无待核销退库单，本行将自动结案。'
  if (k === 'split') return '效果：拆出部分生成独立子行与新码，原码失效；有余量时原行同步换发新码。'
  if (k === 'hold') return '效果：仅记录存放库位、不扣结存，状态变为「WIP 暂存」（超 30 天进周报）。'
  if (k === 'out') return '效果：不扣结存、持有人不变，状态标记为「外出」；返回后更新位置或直接登记使用 / 退库。'
  if (k === 'move') return '效果：仅更新存放位置，不扣结存。'
  if (k === 'transfer') return '效果：对方确认接收后持有人与超期责任同步转移；确认前原持有人仍担责。'
  if (k === 'return') return '效果：立即扣减结存；结存归零后进入「待退库核销」，由领料对账员匹配金蝶退库单（其他入库单）结案。'
  if (scrapAction.value) return scrapMode.value === 'RESIDUE'
    ? '本次无需退仓或开单。结存归零且没有待核销退库单时，系统会自动结案。'
    : '按实际退仓数量扣减结存，并生成退库核销待办。'
  if (k === 'scrap') return scrapMode.value === 'RESIDUE'
    ? '效果：按残料损耗（L2）一次性清零结存，直接结案，无需开退库单。'
    : '效果：扣减结存并标记为「报废退库」，由领料对账员统一匹配金蝶退库单（其他入库单）核销结案。'
  if (k === 'qconfirm') return '效果：完成本季度在用确认，保留长周期管控规则并通知直属上级。'
  if (k === 'renew') return '效果：提交直属上级审核，通过后延长长周期最长期限与预计归还日。'
  if (k === 'due_change') return '效果：提交直属上级审核，通过后更新预计归还日（超期行审批后解除超期）。'
  return ''
})

async function addCode(code) {
  if (f.codes.some(c => c.barcode === code)) return ElMessage.warning(`条码 ${code} 已扫过`)
  const bc = await api.get(`/api/wms/barcodes/${encodeURIComponent(code)}`)
  if (bc.used) return ElMessage.error(`条码 ${code} 已被其他领用行使用`)
  if (bc.material_code !== props.line.material_code) return ElMessage.error(`条码 ${code} 是物料 ${bc.material_code}，与本行物料不符`)
  if (bc.status !== 'OUTBOUND') return ElMessage.error(`条码 ${code} 在仓储系统中为「${bc.status_name}」，不能签收`)
  f.codes.push(bc)
}

async function open(k, preset = {}) {
  attempted.value = false
  uploading.value = false
  recipient.value = null
  kind.value = k
  scrapAction.value = k === 'scrap' && preset.scrapMode ? preset : null
  Object.keys(f).forEach(key => delete f[key])
  Object.assign(f, { qty: +props.line.balance, dest: 'D01', is_loss: false, loss_reason: null, note: '', photos: [],
    pieces: [0], loss_qty: 0, location_id: null, to_user_id: null, reason: '', mode: 'RESIDUE', box: null, months: 6, new_date: null,
    codes: [], ship_no: '', station_id: null, external: false, external_name: '', out_dest: 'D09', location_text: '', use_text: false })
  if (k === 'sign' && preset.code && needCodes.value) addCode(preset.code).catch(() => {})
  if (k === 'consume') f.qty = 0
  if (props.detail && (k === 'return' || k === 'scrap')) {
    f.qty = Math.min(1, +props.line.balance)
    if (k === 'scrap') f.mode = 'WHOLE'
  }
  visible.value = true
  if (k === 'hold' || k === 'move') locations.value = (await api.get('/api/locations')).filter(l => l.kind !== 'SCRAP_BOX')
  if (k === 'scrap' && scrapAction.value?.scrapMode !== 'RESIDUE') boxes.value = await api.get('/api/locations?kind=SCRAP_BOX')
  if (k === 'consume') stations.value = await api.get('/api/locations?kind=STATION')
}

async function submit() {
  if (drawerMode.value) {
    attempted.value = true
    if (saving.value || uploading.value || issue.value) return
  }
  const id = props.line.id
  const body = {
    sign: () => ['sign', { photos: f.photos, note: f.note, codes: f.codes.map(c => c.barcode) }],
    consume: () => ['consume', { qty: f.qty, dest: f.is_loss ? null : f.dest, is_loss: f.is_loss, loss_reason: f.loss_reason, note: f.note, photos: f.photos,
      ship_no: f.dest === 'D01' ? f.ship_no : null, location_id: f.dest === 'D03' ? f.station_id : null }],
    split: () => ['split', { pieces: f.pieces.filter(p => +p > 0), loss_qty: f.loss_qty, loss_reason: f.loss_reason, note: f.note, photos: f.photos }],
    hold: () => ['hold', { location_id: f.location_id, note: f.note, photos: f.photos }],
    out: () => ['hold', { dest: f.out_dest, location_text: f.location_text, note: f.note, photos: f.photos }],
    move: () => ['move', f.use_text ? { location_text: f.location_text, note: f.note, photos: f.photos }
      : { location_id: f.location_id, note: f.note, photos: f.photos }],
    transfer: () => ['transfer', f.external ? { external_name: f.external_name, reason: f.reason } : { to_user_id: f.to_user_id, reason: f.reason }],
    return: () => ['return', { qty: f.qty, note: f.note, photos: f.photos }],
    scrap: () => ['scrap', { mode: scrapMode.value, qty: deductionQty.value, note: f.note, photos: f.photos,
      reason: detailResidue.value ? null : f.reason, box: detailResidue.value ? null : f.box }],
    qconfirm: () => ['qconfirm', { note: f.note, photos: f.photos }],
    renew: () => ['renew', { months: f.months, reason: f.reason }],
    due_change: () => ['due-change', { new_date: f.new_date, reason: f.reason }]
  }[kind.value]()
  saving.value = true
  try {
    const res = await api.post(`/api/lines/${id}/${body[0]}`, body[1])
    ElMessage.success(kind.value === 'transfer' ? (f.external ? '已登记外部转交，等待领料对账员认领指派' : '已发起转交，等待对方确认') : (kind.value === 'renew' || kind.value === 'due_change') ? '已提交，等待直属上级审核' : '已登记')
    visible.value = false
    emit('done', res, kind.value)
  } finally { saving.value = false }
}

defineExpose({ open })
</script>

<style scoped>
.head { background: #f7f9fc; border: 1px solid var(--line); border-radius: 8px; padding: 10px 12px; margin-bottom: 12px; font-size: 13px; }
.head-line { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; margin-bottom: 2px; }
.outcome-hint { margin-top: 6px; padding-top: 6px; border-top: 1px dashed var(--line); font-size: 12px; color: #1e40af; line-height: 1.45; }
.piece { display: flex; gap: 6px; width: 100%; margin-bottom: 6px; align-items: center; }
.qty-input { flex: 1; min-width: 0; }
.qty-all { margin-left: 8px; }
.forecast {
  display: flex; align-items: center; justify-content: space-around; gap: 5px;
  background: var(--surface-sub); border-radius: 8px; color: var(--ink2);
  padding: 12px 6px; font-size: 12px; text-align: center; overflow-wrap: anywhere;
}
.forecast b { display: block; margin-top: 5px; font-size: 14px; color: var(--ink); }
.forecast span:last-child b { color: var(--brand); }
.code-row { display: flex; gap: 12px; align-items: center; padding: 4px 0; border-bottom: 1px dashed var(--line); font-size: 13px; }
.code-row .num { margin-left: auto; }
</style>

<style>
/* 弹窗挂载在 body，样式只作用于领用台账的单行快捷办理。 */
.el-dialog.ledger-line-op {
  --el-dialog-padding-primary: 0px;
  --el-dialog-border-radius: 12px;
  --el-color-primary: var(--brand);
  --el-border-radius-base: 6px;
  --el-component-size: 36px;
  --op-pad: 20px;
  display: flex;
  flex-direction: column;
  max-height: calc(100vh - 32px);
  max-height: calc(100dvh - 32px);
  overflow: hidden;
  overflow-wrap: anywhere;
}
.ledger-line-op .el-dialog__header { padding: 14px 55px 14px var(--op-pad); border-bottom: 1px solid var(--line); }
.ledger-line-op .el-dialog__headerbtn { top: 8px; right: 7px; }
.ledger-line-op .op-title { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.ledger-line-op .op-title h3 { color: var(--ink); font-size: 17px; font-weight: 600; line-height: 1.45; margin: 0; }
.ledger-line-op .op-title .el-icon {
  width: 32px; height: 32px; background: var(--brand-soft); color: var(--brand); border-radius: 8px;
}
.ledger-line-op .op-title .return { background: #e9f7f2; color: var(--ok); }
.ledger-line-op .op-title .scrap_whole { background: #fcecec; color: var(--bad); }
.ledger-line-op .op-title .scrap_residue { background: #fdf4e8; color: var(--warn); }
.ledger-line-op .el-dialog__body {
  display: grid;
  grid-template-columns: minmax(0, 1.88fr) minmax(200px, 1fr);
  grid-template-rows: auto minmax(0, 1fr);
  min-height: 0;
  color: var(--ink);
  font-size: 13px;
  line-height: 1.55;
}
.ledger-line-op .op-context {
  grid-column: 1 / -1;
  padding: 11px var(--op-pad);
  display: flex; flex-wrap: wrap; align-items: center; gap: 5px 12px;
  background: var(--surface-sub); border-bottom: 1px solid var(--line);
  color: var(--ink2); font-size: 12px;
}
.ledger-line-op .op-context b { color: var(--ink); font-size: 14px; }
.ledger-line-op .op-context strong { color: var(--ink); font-size: 13px; font-weight: 500; }
.ledger-line-op .op-holder { margin-left: auto; }
.ledger-line-op .el-form {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  align-content: start;
  gap: 14px 16px;
  padding: var(--op-pad);
  min-height: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
}
.ledger-line-op .el-form > * { grid-column: 1 / -1; min-width: 0; }
.ledger-line-op .el-form > .op-half { grid-column: auto; }
.ledger-line-op .el-form .el-form-item { margin: 0; }
.ledger-line-op .el-form .el-form-item__label {
  margin: 0 0 6px; padding: 0; color: var(--ink); font-size: 13px; line-height: 1.5;
}
.ledger-line-op .el-form .op-note { padding-top: 14px; border-top: 1px solid var(--line); }
.ledger-line-op .el-input-number { width: 100%; min-width: 0; }
.ledger-line-op .el-select__wrapper { min-height: var(--el-component-size); }
.ledger-line-op .el-select__placeholder.is-transparent, .ledger-line-op .el-input__inner::placeholder { color: var(--ink2); }
.ledger-line-op .el-input-number.is-without-controls .el-input__inner { text-align: left; font-weight: 600; }
.ledger-line-op .el-input__inner, .ledger-line-op .el-select__wrapper, .ledger-line-op .el-textarea__inner { font-size: 13px; color: var(--ink); }
.ledger-line-op .op-piece-no { font-size: 12px; color: var(--ink2); white-space: nowrap; }
.ledger-line-op .qty-all { padding: 0 10px; font-size: 12px; }
.ledger-line-op .el-radio-group {
  display: grid; width: 100%; grid-template-columns: repeat(2, minmax(0, 1fr));
  background: var(--surface-sub); border-radius: 6px; padding: 3px;
}
.ledger-line-op .el-radio-button .el-radio-button__inner {
  display: block; border: 1px solid transparent; background: transparent; color: var(--ink2);
  padding: 5px; line-height: 18px; font-size: 13px; white-space: normal; border-radius: 5px;
}
.ledger-line-op .el-radio-button {
  --el-radio-button-checked-bg-color: var(--surface);
  --el-radio-button-checked-text-color: var(--brand);
  --el-radio-button-checked-border-color: #b8d2fa;
}
.ledger-line-op .el-radio-button.is-active .el-radio-button__inner { font-weight: 600; }
.ledger-line-op .el-alert--warning.is-light { color: #94530d; }
.ledger-line-op .el-alert--info.is-light { color: var(--brand); background: var(--brand-soft); }
.ledger-line-op .pp { width: 100%; }
.ledger-line-op .pp .add, .ledger-line-op .pp .thumb { height: 50px; }
.ledger-line-op .pp .add {
  width: 92px; flex-direction: row; gap: 6px; border-color: #aacafa;
  background: var(--brand-soft); color: var(--brand);
}
.ledger-line-op .pp .tip { flex: 1 1 180px; font-size: 12px; line-height: 1.55; }
.ledger-line-op .op-review {
  display: flex; flex-direction: column; gap: 16px;
  overflow-y: auto; padding: var(--op-pad); background: var(--surface-sub);
  border-left: 1px solid var(--line); color: var(--ink2); font-size: 12px;
}
.ledger-line-op .op-value { font-size: 19px; font-weight: 600; color: var(--brand); margin: 3px 0; line-height: 1.45; }
.ledger-line-op .op-value.is-qty { font-size: 30px; margin-bottom: 10px; }
.ledger-line-op .op-value small { font-size: 16px; }
.ledger-line-op .op-review dl { display: grid; gap: 10px; margin: 0; font-size: 13px; }
.ledger-line-op .op-review dl div { display: flex; justify-content: space-between; gap: 8px; }
.ledger-line-op .op-review dt { flex: none; }
.ledger-line-op .op-review dd { margin: 0; color: var(--ink); text-align: right; }
.ledger-line-op .op-next { border-top: 1px solid var(--line); padding-top: 14px; line-height: 1.75; }
.ledger-line-op .op-next b { display: block; font-size: 13px; color: var(--ink); margin-bottom: 5px; }
.ledger-line-op .el-dialog__footer {
  display: flex; align-items: center; justify-content: flex-end; flex-wrap: wrap; gap: 9px;
  border-top: 1px solid var(--line); padding: 12px var(--op-pad);
}
.ledger-line-op .el-dialog__footer .el-button { margin: 0; font-size: 13px; height: 34px; }
.ledger-line-op .el-dialog__footer .el-button--primary { background-color: var(--brand); border-color: var(--brand); }
.ledger-line-op .el-dialog__footer .el-button--danger { background-color: var(--bad); border-color: var(--bad); }
.ledger-line-op .el-dialog__footer .el-button--primary:hover { filter: brightness(1.08); }
.ledger-line-op .el-dialog__footer .el-button.is-disabled { opacity: .6; }
.ledger-line-op .op-feedback { margin-right: auto; color: var(--ink2); text-align: left; font-size: 12px; }
.ledger-line-op .op-feedback.is-error, .ledger-line-op .is-error .op-value, .ledger-line-op .is-error .op-next b { color: var(--bad); }
@media (max-width: 650px), (max-height: 460px) {
  .el-dialog.ledger-line-op { --op-pad: 14px; }
  .ledger-line-op .el-dialog__body { display: block; overflow-y: auto; }
  .ledger-line-op .el-form { overflow: visible; }
  .ledger-line-op .op-review { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); border: 0; border-top: 1px solid var(--line); gap: 12px; }
  .ledger-line-op .op-next { grid-column: 1/-1; padding-top: 8px; }
  .ledger-line-op .op-review dl { gap: 5px; font-size: 12px; }
  .ledger-line-op .op-review dl div { flex-wrap: wrap; gap: 4px; }
}
@media (max-width: 460px) {
  .ledger-line-op .el-form > .op-half { grid-column: 1/-1; }
  .ledger-line-op .op-holder { margin-left: 0; }
  .ledger-line-op .op-feedback:not(:empty) { width: 100%; }
}
</style>
