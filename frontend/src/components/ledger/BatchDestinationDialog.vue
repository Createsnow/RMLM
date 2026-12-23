<template>
  <el-dialog v-model="visible" append-to-body align-center class="ledger-line-op pick-batch"
    width="min(1030px, 96vw)" :title="action.label" :close-on-click-modal="false"
    :show-close="!busy" :close-on-press-escape="!busy" @closed="emit('close')">
    <template #header>
      <div class="op-title">
        <el-icon :class="kind === 'scrap' ? 'scrap_whole' : kind" :size="19"><component :is="icons[kind]" /></el-icon>
        <h3>{{ review ? '整批核对 · ' : '' }}{{ action.label }}</h3>
        <el-tag size="small">{{ rows.length }} 行</el-tag>
        <el-tag v-if="proxyRows.length" size="small" type="warning" :title="proxyNames">
          {{ proxyRows.length }} 行代录，将通知持有人
        </el-tag>
        <span class="top-help">{{ review ? '确认后整批登记' : action.hint }}</span>
      </div>
    </template>

    <div ref="content" class="pick-content">
      <section v-show="!review" class="common">
        <div class="pick-heading"><strong>共同信息</strong><small>适用于全部 {{ rows.length }} 行</small></div>
        <el-form label-position="top" class="joint-form" @submit.prevent>
          <template v-if="kind === 'consume'">
            <el-form-item label="本次登记">
              <el-radio-group v-model="loss">
                <el-radio-button :value="false">耗用</el-radio-button>
                <el-radio-button :value="true">损耗</el-radio-button>
              </el-radio-group>
            </el-form-item>
            <el-form-item v-if="!loss" label="耗用去向" required>
              <el-select v-model="form.dest">
                <el-option v-for="d in destOptions" :key="d.code" :value="d.code" :label="d.name" />
              </el-select>
            </el-form-item>
            <el-form-item v-else label="损耗原因" required>
              <el-select v-model="form.loss_reason">
                <el-option v-for="d in dictOptions('LOSS_REASON')" :key="d.code" :value="d.code" :label="`${d.code} ${d.name}`" />
              </el-select>
            </el-form-item>
            <el-form-item v-if="!loss && form.dest === 'D01'" label="出货单号" required>
              <el-input v-model="form.ship_no" placeholder="交付出货对应的出货单号" />
            </el-form-item>
            <el-form-item v-if="!loss && form.dest === 'D03'" label="产线工位" required>
              <el-select v-model="form.location_id" filterable placeholder="选择产线工位位置码">
                <el-option v-for="l in locations" :key="l.id" :value="l.id" :label="`${l.code} ${l.name}`" />
              </el-select>
            </el-form-item>
          </template>
          <template v-if="kind === 'out'">
            <el-form-item label="外出去向" required>
              <el-radio-group v-model="form.dest">
                <el-radio-button v-for="d in destOptions" :key="d.code" :value="d.code">{{ d.name }}</el-radio-button>
              </el-radio-group>
            </el-form-item>
            <el-form-item label="临时位置" required>
              <el-input v-model="form.location_text" maxlength="128" placeholder="如：上海光博会 3 号馆 A12 / 东莞某某加工厂" />
            </el-form-item>
          </template>
          <template v-if="kind === 'hold' || kind === 'move'">
            <el-form-item v-if="kind === 'move' && rows.every(r => r.out_dest)" label="位置类型">
              <el-radio-group v-model="form.use_text">
                <el-radio-button :value="false">回到固定库位</el-radio-button>
                <el-radio-button :value="true">换临时位置</el-radio-button>
              </el-radio-group>
            </el-form-item>
            <el-form-item v-if="form.use_text" label="临时位置" required>
              <el-input v-model="form.location_text" maxlength="128" placeholder="如：深圳展会 B 馆 / 出差北京客户现场" />
            </el-form-item>
            <el-form-item v-else label="目标库位 / 工位" required>
              <el-select v-model="form.location_id" filterable>
                <el-option v-for="l in locations" :key="l.id" :value="l.id" :label="`${l.code} ${l.name}`" />
              </el-select>
            </el-form-item>
          </template>
          <template v-if="kind === 'transfer'">
            <el-form-item label="受让人来源">
              <el-radio-group v-model="form.external">
                <el-radio-button :value="false">从通讯录选</el-radio-button>
                <el-radio-button :value="true">不在通讯录（外部）</el-radio-button>
              </el-radio-group>
            </el-form-item>
            <el-form-item v-if="!form.external" label="受让人" required>
              <RemoteSelect v-model="form.to_user_id" kind="user" :exclude="holderIds" :initial-option="person" @picked="person = $event" />
            </el-form-item>
            <el-form-item v-else label="外部受让人" required>
              <el-input v-model="form.external_name" placeholder="姓名与单位，如：王工（供应商驻场）" />
            </el-form-item>
            <el-form-item label="转交原因" required><el-input v-model="form.reason" placeholder="请填写转交原因" maxlength="255" /></el-form-item>
          </template>
          <el-form-item v-if="kind === 'scrap'" label="报废原因" required>
            <el-select v-model="form.reason">
              <el-option v-for="d in dictOptions('SCRAP_REASON')" :key="d.code" :value="d.code" :label="d.name" />
            </el-select>
          </el-form-item>
          <el-form-item v-if="kind === 'scrap' && locations.length" label="暂存箱号（选填）">
            <el-select v-model="form.box" clearable filterable placeholder="选填，便于现场物理暂存">
              <el-option v-for="b in locations" :key="b.id" :value="b.code" :label="`${b.code} ${b.name}`" />
            </el-select>
          </el-form-item>
          <el-form-item v-if="kind !== 'transfer'" :label="requiredNote || '说明'" :required="!!requiredNote">
            <el-input v-model="form.note" :placeholder="requiredNote === '收样方' ? '填写收样单位和联系人' : requiredNote ? '请填写损耗说明' : '选填，适用于本批全部物料'" />
          </el-form-item>
        </el-form>
        <div v-if="loadFailed" role="alert" class="load-error">
          位置数据加载失败 <el-button type="primary" link @click="loadLocations">重试</el-button>
        </div>
      </section>
      <section v-if="review" class="verify-all">
        <strong>{{ summary }}</strong>
        <div v-if="proxyRows.length" class="proxy-note">含 {{ proxyRows.length }} 行代录，登记后将通知 {{ proxyNames }}。</div>
      </section>
      <div v-if="form.dest === 'D02'" class="op-tip">送实验室后 30 天内须逐行回填实验结论。</div>
      <div v-if="kind === 'transfer' && form.external" class="op-tip">外部受让人需先由领料对账员指派账号。</div>

      <div class="pick-heading grid-heading">
        <strong>{{ review ? '核对物料明细' : '物料清单' }}</strong>
        <small v-if="review || kind === 'transfer'">共 {{ rows.length }} 行</small>
        <small v-else>{{ action.deduct ? '逐行填写数量' : '结存不变' }}，照片{{ action.proof ? '必填' : '选填' }}，上传后自动加水印且不能删除</small>
        <el-button v-if="!review && action.deduct" type="primary" link :disabled="!hasBlanks"
          @click="fillBlankBalances(rows, details)">空白行按结存填满</el-button>
        <el-button v-if="!review && progress.issues.length" type="primary" link @click="locate">
          定位待补 {{ progress.issues.length }} 行<el-icon><ArrowRight /></el-icon>
        </el-button>
      </div>
      <PickingGrid ref="grid" :mode="review ? 'review' : 'inline'" :rows="rows" :index="index" :action="action"
        :details="details" :quantity-label="quantityLabel" :attempted="attempted"
        max-height="max(200px, calc(100dvh - 390px))" @select="emit('update:index', $event)" />
      <div v-if="review && action.deduct" class="summary-qty">
        本次扣减 <strong>{{ progress.totals.join(' · ') }}</strong><span>结存归零 {{ progress.cleared }} 行</span>
      </div>
    </div>

    <template #footer>
      <span class="op-feedback" :class="{ 'is-error': attempted && globalError }" aria-live="polite">
        <template v-if="review">任一行校验失败，整批不入账</template>
        <template v-else-if="attempted && globalError">{{ globalError }}</template>
        <template v-else-if="action.deduct || action.proof">
          <b>明细已齐 {{ rows.length - progress.issues.length }} / {{ rows.length }} 行</b>
          <span v-if="progress.totals.length">已填合计　{{ progress.totals.join(' · ') }}</span>
        </template>
        <template v-else>本批 {{ rows.length }} 行结存不变</template>
      </span>
      <el-button :disabled="busy" @click="review ? setReview(false) : visible = false">{{ review ? '返回修改' : '取消' }}</el-button>
      <el-button type="primary" :disabled="busy || loadFailed" :loading="saving" @click="proceed">
        {{ review ? '确认提交' : '核对 ' + rows.length + ' 行' }}
      </el-button>
    </template>
  </el-dialog>
</template>

<script setup>
import { computed, nextTick, ref } from 'vue'
import { Box, EditPen, House, Location, Switch, TopRight, Warning } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import { api } from '../../api'
import { store } from '../../store'
import { dictName, dictOptions } from '../../utils'
import { batchProgress, commonError, destinationError, destinationRequest, fillBlankBalances } from '../../ledgerBatch'
import RemoteSelect from '../RemoteSelect.vue'
import PickingGrid from './PickingGrid.vue'

const icons = { consume: EditPen, return: Box, scrap: Warning, hold: House, out: TopRight, move: Location, transfer: Switch }
const props = defineProps({
  index: { type: Number, required: true },
  rows: { type: Array, required: true },
  action: { type: Object, required: true }
})
const emit = defineEmits(['close', 'done', 'update:index'])
const visible = ref(true)
const saving = ref(false)
const loading = ref(false)
const loadFailed = ref(false)
const content = ref(null)
const grid = ref(null)
const review = ref(false)
const attempted = ref(false)
const kind = props.action.key
const locations = ref([])
const person = ref(null)
const holderIds = computed(() => [...new Set(props.rows.map(r => r.holder_id))])
const proxyRows = computed(() => props.rows.filter(r => r.holder_id !== store.user.id))
const proxyNames = computed(() => [...new Set(proxyRows.value.map(r => r.holder))].join('、'))
const destOptions = computed(() => {
  const codes = kind === 'out' ? ['D08', 'D09'] : ['D01', 'D02', 'D03', 'D10']
  return dictOptions('DEST', d => codes.includes(d.code))
})

const form = ref({
  note: '', dest: kind === 'consume' ? 'D01' : kind === 'out' ? 'D09' : '',
  ship_no: '', location_id: null, location_text: '', use_text: false,
  reason: '', box: '', loss_reason: '', external: false, external_name: '', to_user_id: null
})
const details = ref(Object.fromEntries(props.rows.map(row => [row.id, { qty: '', photos: [], busy: false }])))
const lastUse = ref(form.value.dest)
const loss = computed({
  get: () => form.value.dest === 'loss',
  set: value => {
    if (value) lastUse.value = form.value.dest
    form.value.dest = value ? 'loss' : lastUse.value
  }
})
const quantityLabel = computed(() => {
  if (kind === 'consume') return loss.value ? '损耗数量' : '耗用数量'
  return kind === 'return' ? '实退数量' : '报废退仓数量'
})
const progress = computed(() => batchProgress(props.action, props.rows, details.value))
const globalError = computed(() => commonError(props.action, form.value, props.rows))
const hasBlanks = computed(() => props.rows.some(row => !String(details.value[row.id].qty).trim()))
const busy = computed(() => saving.value || loading.value || Object.values(details.value).some(d => d.busy))
const requiredNote = computed(() => {
  if (form.value.dest === 'D10') return '收样方'
  if (form.value.dest === 'loss' && form.value.loss_reason === 'L5') return '损耗说明'
  return ''
})

const summary = computed(() => {
  const f = form.value
  const parts = [props.action.label]
  if (f.dest === 'loss') parts.push('损耗', dictName('LOSS_REASON', f.loss_reason))
  else if (f.dest) parts.push(dictName('DEST', f.dest))
  if (f.dest === 'D01') parts.push('出货单 ' + f.ship_no)
  if (kind === 'scrap') parts.push(dictName('SCRAP_REASON', f.reason), f.box)
  if (kind === 'out' || f.use_text) parts.push(f.location_text)
  else if (['move', 'hold'].includes(kind) || f.dest === 'D03') {
    const location = locations.value.find(l => l.id === f.location_id)
    if (location) parts.push(location.code + ' ' + location.name)
  }
  if (kind === 'transfer') {
    parts.push(f.external ? '外部受让人 ' + f.external_name : person.value?.name, f.reason)
  } else parts.push(f.note)
  return parts.filter(Boolean).join(' · ')
})

async function loadLocations() {
  const urls = { consume: '?kind=STATION', scrap: '?kind=SCRAP_BOX', hold: '', move: '' }
  if (!(kind in urls) || loading.value) return
  loading.value = true
  loadFailed.value = false
  try {
    const options = await api.get('/api/locations' + urls[kind])
    locations.value = kind === 'scrap' ? options : options.filter(l => l.kind !== 'SCRAP_BOX')
  } catch {
    loadFailed.value = true
  } finally {
    loading.value = false
  }
}
loadLocations()

function locate() {
  attempted.value = true
  const issue = progress.value.issues[0]
  if (issue) grid.value?.focusIssue(issue.index, issue.type)
}

function setReview(value) {
  review.value = value
  nextTick(() => { content.value.scrollTop = 0 })
}

async function proceed() {
  if (busy.value || loadFailed.value) return
  const problem = destinationError(props.action, form.value, props.rows, details.value)
  if (problem) {
    attempted.value = true
    if (globalError.value) content.value.scrollTop = 0
    else locate()
    return ElMessage.warning(problem)
  }
  if (!review.value) return setReview(true)

  saving.value = true
  try {
    const body = destinationRequest(props.action, form.value, props.rows, details.value)
    const result = await api.post('/api/lines/batch-destination', body)
    ElMessage.success(kind === 'transfer' ? `已发起 ${result.processed} 行转交，等待接收` : `已登记 ${result.processed} 行去向`)
    emit('done')
  } catch (err) {
    if (!err.status) ElMessage.error('未能确认提交结果，请刷新台账核对后再操作')
  } finally {
    saving.value = false
  }
}
</script>

<style scoped>
:global(.ledger-line-op.pick-batch .el-dialog__body) { display: flex; flex-direction: column; overflow: hidden; }
.top-help { margin-left: auto; color: var(--ink2); font-size: 12px; }
.pick-content { min-height: 0; overflow: auto; scrollbar-width: thin; overscroll-behavior: contain; padding: 0 var(--op-pad) var(--op-pad); }
.pick-heading, .summary-qty { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.pick-heading strong { font-weight: 600; font-size: 14px; display: inline-flex; align-items: center; gap: 7px; }
.pick-heading strong::before { content: ''; width: 3px; height: 14px; border-radius: 4px; background: var(--brand); }
.pick-heading small { font-size: 12px; color: var(--ink2); margin-right: auto; }
.pick-heading .el-button { font-size: 12px; padding: 2px 5px; margin: 0; }
.common { padding: 15px 0 17px; border-bottom: 1px solid var(--line); }
.common .joint-form { padding: 0; margin-top: 10px; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px 16px; overflow: visible; }
.common .joint-form > .el-form-item { grid-column: auto; }
.common .joint-form:has(> :nth-child(4)) { grid-template-columns: 1.04fr 1.12fr 1.2fr 1.45fr; }
.common .joint-form:has(> :nth-child(2):last-child) { grid-template-columns: 1fr 1.45fr; }
.common .joint-form:has(> :only-child) { grid-template-columns: 1fr; }
.grid-heading { margin: 15px 0 9px; }
.op-tip, .load-error { margin-top: 10px; color: var(--ink2); }
.load-error { color: var(--bad); }
.verify-all { background: var(--brand-soft); border-radius: 7px; padding: 12px 14px; margin-top: 15px; }
.proxy-note { margin-top: 5px; color: #92510d; }
.summary-qty { margin-top: 12px; font-variant-numeric: tabular-nums; }
.summary-qty strong { color: var(--brand); }
.summary-qty span { margin-left: auto; }
.op-feedback b { font-weight: 500; color: var(--ink); margin-right: 18px; }
@media (max-width: 930px) {
  .common .el-form.joint-form { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .common .joint-form > .el-form-item:only-child { grid-column: 1/-1; }
}
@media (max-width: 620px) {
  .common .el-form.joint-form { grid-template-columns: minmax(0, 1fr); }
  .op-feedback { width: 100%; }
}
</style>
