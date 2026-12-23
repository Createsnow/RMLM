<template>
  <el-dialog v-model="visible" :title="dialogTitle" :width="mobile ? '94%' : '520px'" :align-center="!!forecast" destroy-on-close append-to-body>
    <div class="head">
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

      <template v-if="kind === 'consume'">
        <el-form-item label="本次登记">
          <el-radio-group v-model="f.is_loss">
            <el-radio-button :value="false">耗用</el-radio-button>
            <el-radio-button :value="true">损耗</el-radio-button>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="数量" required>
          <el-input-number v-model="f.qty" :min="0" :max="+line.balance" :precision="3" :step="1" class="qty-input" />
          <el-button v-if="detail" class="qty-all" plain type="primary" @click="f.qty = +line.balance">全部</el-button>
        </el-form-item>
        <el-form-item v-if="!f.is_loss" label="去向" required>
          <el-radio-group v-model="f.dest">
            <el-radio-button v-for="d in dictOptions('DEST', d => USE_DESTS.includes(d.code))" :key="d.code" :value="d.code">{{ d.name }}</el-radio-button>
          </el-radio-group>
        </el-form-item>
        <el-form-item v-else label="损耗原因" required>
          <el-select v-model="f.loss_reason" style="width: 100%">
            <el-option v-for="d in dictOptions('LOSS_REASON')" :key="d.code" :value="d.code" :label="`${d.code} ${d.name}`" />
          </el-select>
        </el-form-item>
        <el-form-item v-if="!f.is_loss && f.dest === 'D01'" label="出货单号" required>
          <el-input v-model="f.ship_no" placeholder="交付出货对应的出货单号" />
        </el-form-item>
        <el-form-item v-if="!f.is_loss && f.dest === 'D03'" label="产线工位" required>
          <el-select v-model="f.station_id" filterable style="width: 100%" placeholder="选择产线工位位置码">
            <el-option v-for="l in stations" :key="l.id" :value="l.id" :label="`${l.code} ${l.name}`" />
          </el-select>
        </el-form-item>
        <div v-if="!f.is_loss && f.dest === 'D02'" class="muted">送实验室后 30 天内须在物料详情里回填实验结论，超期进预警。</div>
        <div v-if="!f.is_loss && f.dest === 'D10'" class="muted">外部送样不再收回，扣减结存；请在下方说明里写收样方（客户 / 单位、联系人）。</div>
        <div v-if="!f.is_loss" class="muted">委外加工、展会 / 出差不扣结存，请用「外出」登记。</div>
      </template>

      <template v-if="kind === 'split'">
        <el-form-item label="拆出份数（每份生成新码，需打印标签）" required>
          <div v-for="(p, i) in f.pieces" :key="i" class="piece">
            <el-input-number v-model="f.pieces[i]" :min="0" :precision="3" style="flex: 1" />
            <el-button v-if="f.pieces.length > 1" :icon="'Close'" circle @click="f.pieces.splice(i, 1)" />
          </div>
          <el-button size="small" @click="f.pieces.push(0)"><el-icon><Plus /></el-icon>再拆一份</el-button>
        </el-form-item>
        <el-form-item label="损耗（可为 0）">
          <el-input-number v-model="f.loss_qty" :min="0" :precision="3" style="width: 100%" />
        </el-form-item>
        <el-form-item v-if="f.loss_qty > 0" label="损耗原因" required>
          <el-select v-model="f.loss_reason" style="width: 100%">
            <el-option v-for="d in dictOptions('LOSS_REASON')" :key="d.code" :value="d.code" :label="`${d.code} ${d.name}`" />
          </el-select>
        </el-form-item>
        <el-alert :type="remainder < 0 ? 'error' : 'info'" :closable="false" show-icon
                  :title="`守恒：拆出 ${sumPieces} + 损耗 ${f.loss_qty || 0} + 余量 ${remainder} = 结存 ${line.balance}`" />
        <div class="muted" style="margin-top: 6px">原码提交后立即失效，余量也会换新码；物料码最多三层。</div>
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
        <div class="muted">外出不扣结存，只改位置，持有人仍是你；回来后用「更新位置」选回固定库位，或直接登记使用 / 退库 / 报废。</div>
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
        <el-form-item v-else label="库位 / 工位" required>
          <el-select v-model="f.location_id" filterable style="width: 100%">
            <el-option v-for="l in locations" :key="l.id" :value="l.id" :label="`${l.code} ${l.name}`" />
          </el-select>
        </el-form-item>
        <div class="muted">暂存只改位置，不扣结存。库位只能从库位码中选；自定义临时位置只用于外出（委外加工、展会 / 出差）。</div>
      </template>

      <template v-if="kind === 'transfer'">
        <el-form-item label="受让人">
          <el-radio-group v-model="f.external">
            <el-radio-button :value="false">从通讯录选</el-radio-button>
            <el-radio-button :value="true">不在通讯录（外部）</el-radio-button>
          </el-radio-group>
        </el-form-item>
        <el-form-item v-if="!f.external" label="受让人" required><RemoteSelect v-model="f.to_user_id" kind="user" :exclude="[line.holder_id]" /></el-form-item>
        <el-form-item v-else label="外部受让人" required>
          <el-input v-model="f.external_name" placeholder="姓名与单位，如：王工（供应商驻场）" />
          <div class="muted">登记为“外部·待认领”，持有人不变；由领料对账员指派到系统账号后，再由受让人确认。</div>
        </el-form-item>
        <el-form-item label="转交原因" required><el-input v-model="f.reason" /></el-form-item>
        <div class="muted">受让人确认前不生效，原持有人仍担责；确认后超期责任随新持有人。</div>
      </template>

      <template v-if="kind === 'return'">
        <el-form-item label="实退数量" required>
          <el-input-number v-model="f.qty" :min="0" :max="+line.balance" :precision="3" class="qty-input" />
          <el-button v-if="detail" class="qty-all" plain type="primary" @click="f.qty = +line.balance">全部</el-button>
        </el-form-item>
        <div v-if="!detail" class="muted">完好物料退回仓库（良品退库）。登记后由领料对账员在金蝶开具退库单（其他入库单）并核销。</div>
      </template>

      <template v-if="kind === 'scrap'">
        <el-form-item v-if="!scrapAction" label="报废方式" required>
          <el-radio-group v-model="f.mode">
            <el-radio-button value="RESIDUE">{{ detail ? '残料清零' : '残料（用完后剩余）' }}</el-radio-button>
            <el-radio-button value="WHOLE">{{ detail ? '报废退仓（整件）' : '报废退库（整件）' }}</el-radio-button>
          </el-radio-group>
        </el-form-item>
        <template v-if="scrapMode === 'RESIDUE'">
          <el-alert v-if="scrapAction || detail" type="warning" :closable="false"
            :title="`将全部剩余的 ${line.balance} ${line.unit} 记为残料损耗（L2）。请确认这些残料均无法回收。`" />
          <el-alert v-else type="info" :closable="false" :title="`将按损耗（L2 残料无法回收）清零 ${line.balance} ${line.unit}，直接结案、不开退库单`" />
        </template>
        <template v-else>
          <el-form-item :label="scrapAction || detail ? '报废退仓数量' : '报废退库数量'" required>
            <el-input-number v-model="f.qty" :min="0" :max="+line.balance" :precision="3" class="qty-input" />
            <el-button v-if="detail" class="qty-all" plain type="primary" @click="f.qty = +line.balance">全部</el-button>
          </el-form-item>
          <el-form-item label="报废原因" required>
            <el-select v-model="f.reason" style="width: 100%">
              <el-option v-for="d in dictOptions('SCRAP_REASON')" :key="d.code" :value="d.code" :label="d.name" />
            </el-select>
          </el-form-item>
          <el-form-item v-if="boxes.length" label="暂存箱号（选填）">
            <el-select v-model="f.box" clearable style="width: 100%" placeholder="选填，便于现场物理暂存">
              <el-option v-for="b in boxes" :key="b.id" :value="b.code" :label="`${b.code} ${b.name}`" />
            </el-select>
          </el-form-item>
          <div v-if="scrapAction" class="muted">请将报废实物交回仓库，领料对账员会在金蝶开具退库单（其他入库单）并办理核销。</div>
          <div v-else-if="!detail" class="muted">退库与报废在金蝶统一开具「退库单（其他入库单）」，登记后直接进入退库核销队列，由领料对账员核销退库单结案。</div>
        </template>
      </template>

      <template v-if="kind === 'renew'">
        <el-form-item label="续期月数（1–12）" required><el-input-number v-model="f.months" :min="1" :max="12" /></el-form-item>
        <el-form-item label="原因" required><el-input v-model="f.reason" /></el-form-item>
        <div class="muted">由持有人的直属上级审核。</div>
      </template>

      <template v-if="kind === 'due_change'">
        <el-form-item label="新的预计归还日" required><el-date-picker v-model="f.new_date" value-format="YYYY-MM-DD" style="width: 100%" /></el-form-item>
        <el-form-item label="原因" required><el-input v-model="f.reason" /></el-form-item>
        <div class="muted">由持有人的直属上级审核。</div>
      </template>

      <el-form-item v-if="['consume','split','hold','out','move','return','scrap','qconfirm','sign'].includes(kind)" label="说明"
                    :required="kind === 'consume' && !f.is_loss && f.dest === 'D10'">
        <el-input v-model="f.note" :placeholder="notePlaceholder" />
      </el-form-item>
      <el-form-item v-if="needPhoto || ['move','return','qconfirm'].includes(kind)" :label="needPhoto ? '现场照片（必拍）' : '现场照片（选填）'" :required="needPhoto">
        <PhotoPicker v-model="f.photos" />
      </el-form-item>
      <div v-if="forecast" class="forecast" aria-live="polite">
        <span>当前结存<b>{{ line.balance }} {{ line.unit }}</b></span>
        <span>−</span>
        <span>本次扣减<b>{{ forecast.qty }} {{ line.unit }}</b></span>
        <span>=</span>
        <span>登记后结存<b>{{ forecast.balance }} {{ line.unit }}</b></span>
      </div>
    </el-form>
    <template #footer>
      <el-button @click="visible = false">取消</el-button>
      <el-button type="primary" :loading="saving" :disabled="forecast && !forecast.qty" @click="submit">确认提交</el-button>
    </template>
  </el-dialog>
</template>

<script setup>
import { computed, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { api } from '../api'
import { store } from '../store'
import { dictOptions } from '../utils'
import PhotoPicker from './PhotoPicker.vue'
import RemoteSelect from './RemoteSelect.vue'
import ScanInput from './ScanInput.vue'

const props = defineProps({ line: { type: Object, required: true }, mobile: Boolean, detail: Boolean })
const emit = defineEmits(['done'])
const visible = ref(false)
const kind = ref('')
const saving = ref(false)
const locations = ref([])
const boxes = ref([])
const stations = ref([])
const f = reactive({})
// 台账抽屉固定报废方式。完整详情和移动端仍使用原表单中的单选项。
const scrapAction = ref(null)
const scrapMode = computed(() => scrapAction.value?.scrapMode ?? f.mode)
const USE_DESTS = ['D01', 'D02', 'D03', 'D10']
const titles = { sign: '签收', consume: '使用登记', split: '拆分换码', hold: 'WIP 暂存', out: '外出（委外加工 / 展会 / 出差）', move: '更新位置', transfer: '转交他人',
  return: '良品退库', scrap: '报废退库 / 残料', qconfirm: '季度在用确认', renew: '长周期续期', due_change: '申请改归还日' }
const dialogTitle = computed(() => {
  if (scrapAction.value) return scrapAction.value.label
  if (props.detail && kind.value === 'consume') return '使用 / 损耗'
  if (props.detail && kind.value === 'scrap') return scrapMode.value === 'WHOLE' ? '报废退仓' : '残料清零'
  return titles[kind.value]
})
// 清零按本行全部余量计算；切换方式时保留用户填过的整件数量。
const detailResidue = computed(() => props.detail && kind.value === 'scrap' && scrapMode.value === 'RESIDUE')
const deductionQty = computed(() => detailResidue.value ? +props.line.balance : f.qty)
const forecast = computed(() => {
  if (!props.detail || !['consume', 'return', 'scrap'].includes(kind.value)) return null
  const qty = deductionQty.value || 0
  return { qty, balance: +(+props.line.balance - qty).toFixed(3) }
})
const needPhoto = computed(() => ['sign', 'consume', 'split', 'hold', 'out', 'scrap'].includes(kind.value))
const isProxy = computed(() => store.user && props.line.holder_id !== store.user.id)
const sumPieces = computed(() => +(f.pieces || []).reduce((a, b) => a + (+b || 0), 0).toFixed(3))
const remainder = computed(() => +(+props.line.balance - sumPieces.value - (+f.loss_qty || 0)).toFixed(3))
const needCodes = computed(() => !!props.line.actions?.sign_needs_codes)
const notePlaceholder = computed(() => kind.value === 'consume' && !f.is_loss && f.dest === 'D10' ? '必填：收样方（客户 / 单位、联系人）'
  : f.loss_reason === 'L5' ? '损耗原因为「其他」时必须写说明' : '选填')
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
