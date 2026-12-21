<template>
  <el-drawer v-model="visible" append-to-body size="min(700px, 96vw)" class="batch-drawer"
    :close-on-click-modal="false" :close-on-press-escape="!busy" :show-close="!busy"
    :title="review ? '确认批量去向' : '批量去向处理'" @closed="emit('close')">
    <template #header="{ titleId, titleClass }">
      <div :id="titleId" :class="[titleClass, 'drawer-title']">
        {{ review ? '确认批量去向' : '批量去向处理' }}
        <span>{{ rows.length }} 行 · {{ rows[0]._dotStatus.label }}</span>
      </div>
    </template>

    <div ref="content">
      <div v-if="proxyRows.length" class="proxy-alert">
        <el-icon><WarningFilled /></el-icon>
        含 {{ proxyRows.length }} 行代录，登记后将通知持有人 {{ proxyNames }}。
      </div>
      <div v-show="!review">
        <div class="section-title">选择统一去向<span>仅显示所选行都能办理的操作</span></div>
        <div class="options">
          <button v-for="a in actions" :key="a.key" type="button" :disabled="busy"
            :aria-pressed="kind === a.key" @click="choose(a)">
            {{ a.label }}<el-icon v-if="kind === a.key"><CircleCheck /></el-icon>
          </button>
        </div>
      </div>
      <div v-if="action" class="hint">
        <div v-if="review" class="summary">{{ summary }}</div>
        {{ action.hint }}
        <span v-if="form.dest === 'D02'">送实验室后 30 天内须逐行回填实验结论。</span>
        <span v-if="kind === 'transfer' && form.external">外部受让人需先由领料对账员指派账号。</span>
      </div>

      <div v-show="!review" class="fields">
        <template v-if="kind === 'consume' || kind === 'out'">
          <label><em>*</em>{{ kind === 'out' ? '外出类型' : '使用去向' }}
            <el-select v-model="form.dest" placeholder="请选择">
              <el-option v-for="d in destOptions" :key="d.code" :label="d.name" :value="d.code" />
              <el-option v-if="kind === 'consume'" label="损耗" value="loss" />
            </el-select>
          </label>
          <label v-if="form.dest === 'D01'"><em>*</em>出货单号
            <el-input v-model="form.ship_no" placeholder="请输入出货单号" />
          </label>
          <label v-if="form.dest === 'loss'"><em>*</em>损耗原因
            <el-select v-model="form.loss_reason" placeholder="请选择损耗原因">
              <el-option v-for="d in dictOptions('LOSS_REASON')" :key="d.code" :label="d.name" :value="d.code" />
            </el-select>
          </label>
        </template>
        <template v-if="kind === 'scrap'">
          <label><em>*</em>报废原因
            <el-select v-model="form.reason" placeholder="请选择原因">
              <el-option v-for="d in dictOptions('SCRAP_REASON')" :key="d.code" :label="d.name" :value="d.code" />
            </el-select>
          </label>
          <label v-if="locations.length">暂存箱号（选填）
            <el-select v-model="form.box" clearable filterable placeholder="请选择暂存箱">
              <el-option v-for="l in locations" :key="l.id" :value="l.code" :label="l.code + ' ' + l.name" />
            </el-select>
          </label>
        </template>
        <div v-if="kind === 'move' && rows.every(r => r.out_dest)" class="mode">
          <el-radio-group v-model="form.use_text">
            <el-radio-button :value="false">回到固定库位</el-radio-button>
            <el-radio-button :value="true">换临时位置</el-radio-button>
          </el-radio-group>
        </div>
        <label v-if="kind === 'out' || form.use_text"><em>*</em>临时位置
          <el-input v-model="form.location_text" maxlength="128" placeholder="请填写外出位置" />
        </label>
        <label v-else-if="['hold', 'move'].includes(kind) || form.dest === 'D03'">
          <em>*</em>{{ kind === 'consume' ? '产线工位' : '库位 / 工位' }}
          <el-select v-model="form.location_id" :loading="loading" filterable placeholder="请选择位置">
            <el-option v-for="l in locations" :key="l.id" :value="l.id" :label="l.code + ' ' + l.name" />
          </el-select>
        </label>
        <template v-if="kind === 'transfer'">
          <div class="mode">
            <el-radio-group v-model="form.external">
              <el-radio-button :value="false">从通讯录选</el-radio-button>
              <el-radio-button :value="true">不在通讯录（外部）</el-radio-button>
            </el-radio-group>
          </div>
          <label v-if="form.external"><em>*</em>外部受让人
            <el-input v-model="form.external_name" placeholder="姓名与单位" />
          </label>
          <label v-else><em>*</em>受让人
            <RemoteSelect v-model="form.to_user_id" kind="user" :exclude="holderIds" @picked="person = $event" />
          </label>
          <label><em>*</em>转交原因
            <el-input v-model="form.reason" maxlength="255" placeholder="请填写转交原因" />
          </label>
        </template>
      </div>

      <div class="section-title">处理明细<span>共 {{ rows.length }} 行</span>
        <el-button v-if="action?.deduct && !review" link type="primary" @click="fillBalances">按各行结存填满</el-button>
      </div>
      <div class="detail-scroll">
        <table class="details">
          <thead>
            <tr>
              <th>物料 / 行码</th><th>持有人</th><th>结存</th>
              <th>{{ action?.deduct ? '处理数量' : '结存变化' }}</th>
              <th>{{ action?.deduct ? '剩余' : '处理后' }}</th>
              <th v-if="withPhotos">照片{{ action.proof ? ' *' : '（选填）' }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in rows" :key="row.id">
              <td><b>{{ row.material }}</b><small>{{ row.code }}</small></td>
              <td>{{ row.holder }}<small v-if="row.holder_id !== store.user.id" class="proxy">代录</small></td>
              <td>{{ row.balance }} {{ row.unit }}</td>
              <td>
                <el-input v-if="action?.deduct && !review" v-model.trim="details[row.id].qty" inputmode="decimal"
                  placeholder="填数量" :aria-label="row.material + ' ' + row.code + ' 数量'" />
                <span v-else>{{ action?.deduct ? details[row.id].qty + ' ' + row.unit : kind ? '不扣减' : '—' }}</span>
              </td>
              <td>{{ remaining(row) }}</td>
              <td v-if="withPhotos">
                <PhotoPicker v-show="!review" v-model="details[row.id].photos" compact :key="kind"
                  :label="row.material + ' ' + row.code + ' 添加照片'" @busy="details[row.id].busy = $event" />
                <span v-if="review">{{ details[row.id].photos.length ? details[row.id].photos.length + ' 张' : '—' }}</span>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <div v-if="withPhotos && !review" class="photo-note">照片按行上传并自动添加水印，保存后不能删除。</div>
      <label v-if="kind && kind !== 'transfer' && !review" class="note">
        <em v-if="requiredNote">*</em>{{ requiredNote || '共同说明（选填）' }}
        <el-input v-model="form.note" :placeholder="form.dest === 'D10' ? '填写收样方单位和联系人' : '适用于本次所选的全部物料行'" />
      </label>
    </div>

    <template #footer>
      <div class="footer">
        <span>任一行校验失败，整批不入账</span>
        <el-button :disabled="busy" @click="review ? setReview(false) : visible = false">{{ review ? '返回修改' : '取消' }}</el-button>
        <el-button type="primary" :loading="saving" :disabled="!kind || busy" @click="proceed">
          {{ review ? '确认提交' : '核对 ' + rows.length + ' 行' }}
        </el-button>
      </div>
    </template>
  </el-drawer>
</template>

<script setup>
import { computed, nextTick, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api } from '../../api'
import { store } from '../../store'
import { dictName, dictOptions } from '../../utils'
import { destinationError, destinationRequest, quantityValid } from '../../ledgerBatch'
import PhotoPicker from '../PhotoPicker.vue'
import RemoteSelect from '../RemoteSelect.vue'

const props = defineProps({
  rows: { type: Array, required: true },
  actions: { type: Array, required: true }
})
const emit = defineEmits(['close', 'done'])
const visible = ref(true)
const saving = ref(false)
const loading = ref(false)
const content = ref(null)
const review = ref(false)
const action = ref(null)
const kind = computed(() => action.value?.key)
const withPhotos = computed(() => !!kind.value && kind.value !== 'transfer')
const locations = ref([])
const person = ref(null)
const holderIds = computed(() => [...new Set(props.rows.map(r => r.holder_id))])
const proxyRows = computed(() => props.rows.filter(r => r.holder_id !== store.user.id))
const proxyNames = computed(() => [...new Set(proxyRows.value.map(r => r.holder))].join('、'))
const destOptions = computed(() => {
  const codes = kind.value === 'out' ? ['D08', 'D09'] : ['D01', 'D02', 'D03', 'D10']
  return dictOptions('DEST', d => codes.includes(d.code))
})

function emptyForm() {
  return {
    note: '', dest: '', ship_no: '', location_id: null, location_text: '', use_text: false,
    reason: '', box: '', loss_reason: '', external: false, external_name: '', to_user_id: null
  }
}
const form = ref(emptyForm())
function initialDetails() {
  return Object.fromEntries(props.rows.map(row => [row.id, { qty: '', photos: [], busy: false }]))
}
const details = ref(initialDetails())
const busy = computed(() => saving.value || loading.value || Object.values(details.value).some(d => d.busy))
const requiredNote = computed(() => {
  if (form.value.dest === 'D10') return '收样方'
  if (form.value.dest === 'loss' && form.value.loss_reason === 'L5') return '损耗说明'
  return ''
})

const summary = computed(() => {
  const f = form.value
  const parts = [action.value.label]
  if (f.dest === 'loss') parts.push('损耗', dictName('LOSS_REASON', f.loss_reason))
  else if (f.dest) parts.push(dictName('DEST', f.dest))
  if (f.dest === 'D01') parts.push('出货单 ' + f.ship_no)
  if (kind.value === 'scrap') parts.push(dictName('SCRAP_REASON', f.reason), f.box)
  if (kind.value === 'out' || f.use_text) parts.push(f.location_text)
  else if (['move', 'hold'].includes(kind.value) || f.dest === 'D03') {
    const location = locations.value.find(l => l.id === f.location_id)
    if (location) parts.push(location.code + ' ' + location.name)
  }
  if (kind.value === 'transfer') {
    parts.push(f.external ? '外部受让人 ' + f.external_name : person.value?.name, f.reason)
  } else parts.push(f.note)
  return parts.filter(Boolean).join(' · ')
})

async function choose(next) {
  if (busy.value || next.key === kind.value) return
  if (Object.values(details.value).some(d => d.photos.length)) {
    try {
      await ElMessageBox.confirm('切换去向会清空本次表单，已上传的照片不会带入其他去向。', '切换去向', {
        confirmButtonText: '切换', cancelButtonText: '取消'
      })
    } catch { return }
  }
  const urls = { consume: '?kind=STATION', scrap: '?kind=SCRAP_BOX', hold: '', move: '' }
  loading.value = true
  try {
    const options = next.key in urls ? await api.get('/api/locations' + urls[next.key]) : []
    locations.value = next.key === 'scrap' ? options : options.filter(l => l.kind !== 'SCRAP_BOX')
    form.value = emptyForm()
    person.value = null
    details.value = initialDetails()
    action.value = next
  } catch (err) {
    if (!err.status) ElMessage.error('位置数据加载失败，请重试')
  } finally {
    loading.value = false
  }
}

function fillBalances() {
  for (const row of props.rows) details.value[row.id].qty = String(row.balance)
}

function remaining(row) {
  if (!kind.value) return '—'
  if (!action.value.deduct) return row.balance + ' ' + row.unit
  const qty = details.value[row.id].qty
  if (!quantityValid(qty, row.balance)) return '—'
  return +(row.balance - qty).toFixed(3) + ' ' + row.unit
}

function setReview(value) {
  review.value = value
  nextTick(() => content.value?.scrollIntoView({ block: 'start' }))
}

async function proceed() {
  if (busy.value) return
  const problem = destinationError(action.value, form.value, props.rows, details.value)
  if (problem) return ElMessage.warning(problem)
  if (!review.value) return setReview(true)

  saving.value = true
  try {
    const body = destinationRequest(action.value, form.value, props.rows, details.value)
    const result = await api.post('/api/lines/batch-destination', body)
    ElMessage.success(kind.value === 'transfer' ? `已发起 ${result.processed} 行转交，等待接收` : `已登记 ${result.processed} 行去向`)
    emit('done')
  } catch (err) {
    if (!err.status) ElMessage.error('未能确认提交结果，请刷新台账核对后再操作')
  } finally {
    saving.value = false
  }
}
</script>

<style scoped>
:global(.batch-drawer .el-drawer__header) { padding: 19px 23px; margin: 0; border-bottom: 1px solid var(--line); }
:global(.batch-drawer .el-drawer__body) { padding: 20px 24px; }
:global(.batch-drawer .el-drawer__footer) { padding: 14px 24px; border-top: 1px solid var(--line); }
.drawer-title, .section-title, .footer, .proxy-alert { display: flex; align-items: center; gap: 10px; }
.drawer-title { font-size: 18px; font-weight: 700; color: var(--ink); }
.drawer-title span { color: #155db0; font-size: 12px; font-weight: 500; background: #e2eeff; border-radius: 5px; padding: 4px 9px; }
.proxy-alert, .hint { background: #fff7e8; color: #91530d; border-radius: 6px; padding: 11px 13px; font-size: 13px; line-height: 1.5; }
.hint { margin: 13px 0; background: var(--brand-soft); color: #1c569b; }
.summary { font-weight: 600; overflow-wrap: anywhere; margin-bottom: 5px; }
.section-title { font-size: 15px; color: var(--ink); font-weight: 700; margin: 20px 0 12px; }
.section-title > span, .footer > span { font-size: 12px; font-weight: 400; color: var(--ink2); margin-right: auto; }
.options { display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px; }
.options button {
  cursor: pointer; border: 1px solid #ced8e3; border-radius: 6px; background: white;
  padding: 11px 0; color: var(--ink); font: inherit; font-size: 14px; position: relative;
}
.options button:disabled { cursor: wait; }
.options button:hover, .options button[aria-pressed="true"] { background: var(--brand-soft); color: var(--brand); border-color: var(--brand); }
.options button[aria-pressed="true"] { font-weight: 700; box-shadow: 0 0 0 .5px var(--brand); }
.options .el-icon { position: absolute; right: 12px; top: 13px; }
.fields { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 11px 15px; }
.mode { grid-column: 1 / -1; }
label { font-size: 13px; line-height: 27px; color: #35475d; }
em { color: var(--bad); padding-right: 4px; }
.note { display: block; margin-top: 13px; }
.detail-scroll { overflow-x: auto; border: 1px solid var(--line); border-radius: 7px; }
.details { width: 100%; min-width: 575px; border-spacing: 0; table-layout: fixed; text-align: left; font-size: 13px; color: var(--ink); }
th, td { padding: 12px 6px; overflow-wrap: anywhere; font-variant-numeric: tabular-nums; }
th { background: var(--surface-sub); color: #5c6e82; font-weight: 500; font-size: 12px; padding-block: 10px; }
th:first-child, td:first-child { padding-left: 12px; width: 24%; }
th:nth-child(2) { width: 13%; }
th:nth-child(4) { width: 18%; }
th:nth-child(6) { width: 16%; }
td { border-top: 1px solid var(--line); }
td small { display: block; font-size: 11px; margin-top: 4px; color: var(--ink2); }
.proxy { color: #985807; font-size: 12px; }
.photo-note { color: var(--ink2); font-size: 12px; margin-top: 8px; }
.footer .el-button + .el-button { margin-left: 0; }
@media (max-height: 780px) {
  :global(.batch-drawer .el-drawer__body) { padding-block: 12px; }
  .section-title { margin: 12px 0 9px; }
  .options { gap: 8px; }
  .options button { padding-block: 8px; }
  .options .el-icon { top: 10px; }
  .hint, .proxy-alert { padding-block: 8px; }
  .hint { margin-block: 9px; }
  .note { margin-top: 6px; }
  td { padding-block: 9px; }
}
@media (max-width: 570px) {
  .options { grid-template-columns: repeat(2, 1fr); }
  .fields { grid-template-columns: 1fr; }
  .footer { flex-wrap: wrap; }
}
</style>
