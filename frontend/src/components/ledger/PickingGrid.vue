<script setup>
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { store } from '../../store'
import { quantityValid } from '../../ledgerBatch'
import PhotoPicker from '../PhotoPicker.vue'

const props = defineProps({
  rows: { type: Array, required: true },
  index: { type: Number, default: 0 },
  mode: { type: String, required: true, validator: v => ['single', 'inline', 'review'].includes(v) },
  action: Object,
  details: Object,
  quantityLabel: String,
  attempted: Boolean,
  maxHeight: String
})
const emit = defineEmits(['select'])
const grid = ref(null)
const single = computed(() => props.mode === 'single')
const inline = computed(() => props.mode === 'inline')
const signing = computed(() => single.value && props.rows[0]?.status === 'S0')
const deduct = computed(() => !single.value && !!props.action?.deduct)
const withPhotos = computed(() => !single.value && props.action?.key !== 'transfer')

function statusLabel(row) {
  if (row.status === 'S5' || row.locked || row.lab_pending_count > 0) return row._dotStatus?.label || row.status_name
  if (row.out_dest === 'D08') return '外出 · 委外加工'
  if (row.out_dest === 'D09') return '外出 · 展会 / 出差'
  return row._dotStatus?.label || row.status_name || row.status || '—'
}

function quantityError(row) {
  if (!deduct.value) return ''
  const qty = props.details[row.id].qty
  if (quantityValid(qty, row.balance)) return ''
  if (!String(qty ?? '').trim()) return props.attempted ? '请填数量' : ''
  return +qty > +row.balance ? '超过结存' : '正数，最多 3 位小数'
}

function remaining(row) {
  if (!deduct.value) return row.balance + ' ' + row.unit
  const qty = props.details[row.id].qty
  if (!quantityValid(qty, row.balance)) return '—'
  return +(row.balance - qty).toFixed(3) + ' ' + row.unit
}

function select(n) {
  if (inline.value && n !== props.index) emit('select', n)
}

// 常规切行只滚动物料清单。窄屏下共同信息换行时，定位待补还需避开弹窗底栏。
function reveal(n, field) {
  const box = grid.value
  const tr = box?.querySelector('tr[data-no="' + n + '"]')
  if (!tr) return
  const bounds = box.getBoundingClientRect()
  const header = box.querySelector('thead').getBoundingClientRect().height
  const top = bounds.top + box.clientTop
  const row = tr.getBoundingClientRect()
  if (row.top < top + header) box.scrollTop += row.top - top - header
  else if (row.bottom > top + box.clientHeight) box.scrollTop += row.bottom - top - box.clientHeight
  if (!field) return

  const input = tr.querySelector(field === 'photo' ? '.photo-col .compact button' : '.qty-input input')
  if (!input) return
  const rect = input.closest('td').getBoundingClientRect()
  if (rect.left < bounds.left) box.scrollLeft += rect.left - bounds.left - 8
  else if (rect.right > bounds.left + box.clientWidth) box.scrollLeft += rect.right - bounds.left - box.clientWidth + 8
  input.scrollIntoView({ block: 'nearest', inline: 'nearest' })
  input.focus({ preventScroll: true })
  if (field === 'qty') input.select()
}

async function focusIssue(n, type = 'qty') {
  await nextTick()
  if (inline.value) reveal(n, type)
}

onMounted(() => { if (inline.value) reveal(props.index) })
watch(() => props.index, n => { if (inline.value) reveal(n) }, { flush: 'post' })
watch(() => props.mode, mode => {
  if (mode === 'review') grid.value?.scrollTo(0, 0)
  else if (inline.value) reveal(props.index)
}, { flush: 'post' })
defineExpose({ focusIssue })
</script>

<template>
  <div ref="grid" class="pick-grid" :class="'pick-' + mode" :style="{ maxHeight }">
    <table :aria-label="mode === 'review' ? '整批核对明细' : '领用物料行'">
      <thead>
        <tr>
          <th class="code-col">物料编码</th>
          <th>物料名称 / 规格</th>
          <th v-if="single" class="line-col">行码</th>
          <th class="who-col">{{ single ? '持有人' : '行码 / 持有人' }}</th>
          <th class="state-col">{{ single ? '状态' : '状态 / 预计归还日' }}</th>
          <th class="stock-col number">{{ signing ? '待签数量' : '当前结存' }}</th>
          <th v-if="single" class="due-col">预计归还日</th>
          <template v-else>
            <th class="amount-col number">{{ deduct ? quantityLabel || '本次数量' : '结存变化' }}</th>
            <th class="after-col number">登记后结存</th>
            <th v-if="withPhotos" class="photo-col">照片<em v-if="action.proof"> *</em><span v-else>（选填）</span></th>
          </template>
        </tr>
      </thead>
      <tbody>
        <tr v-for="(row, n) in rows" :key="row.id" :data-no="n" class="data-row"
          :class="{ chosen: inline && n === index }" :aria-current="inline && n === index ? 'true' : undefined"
          :tabindex="inline && !deduct && !withPhotos ? 0 : undefined"
          @click="select(n)" @focusin="select(n)" @keydown.enter.self.prevent="select(n)">
          <td class="code">{{ row.material_code || '—' }}</td>
          <td class="mat-col"><b>{{ row.material || '—' }}</b><small>{{ row.spec || '—' }}</small></td>
          <td v-if="single" class="code">{{ row.code }}</td>
          <td>
            <span v-if="!single" class="code">{{ row.code }}</span>
            <div>{{ row.holder || '—' }}<span v-if="row.holder_id && row.holder_id !== store.user?.id" class="proxy">代录</span></div>
          </td>
          <td>
            <span class="state" :class="{ danger: row.locked || row.status === 'S5', closed: row.status === 'S7' }">{{ statusLabel(row) }}</span>
            <small v-if="!single">{{ row.due_date || '—' }}</small>
          </td>
          <td class="number"><strong>{{ signing ? row.qty : row.balance }}</strong> {{ row.unit }}</td>
          <td v-if="single">{{ row.due_date || '—' }}</td>
          <template v-else>
            <td class="number">
              <span v-if="!deduct" class="muted">不扣减</span>
              <template v-else-if="inline">
                <el-input v-model.trim="details[row.id].qty" inputmode="decimal" size="small" placeholder="填数量"
                  class="qty-input" :class="{ invalid: quantityError(row) }"
                  :aria-label="row.material + ' ' + row.code + ' 数量'" :aria-invalid="!!quantityError(row)"
                  @keydown.enter.prevent="!$event.isComposing && focusIssue(n + 1)">
                  <template #suffix><span>{{ row.unit }}</span></template>
                </el-input>
                <small v-if="quantityError(row)" class="problem">{{ quantityError(row) }}</small>
              </template>
              <span v-else>{{ details[row.id].qty }} {{ row.unit }}</span>
            </td>
            <td class="number"><b :class="{ result: deduct }">{{ remaining(row) }}</b></td>
            <td v-if="withPhotos" class="photo-col">
              <!-- 核对后返回继续编辑时，保留各行上传组件及其照片列表。 -->
              <PhotoPicker v-show="inline" :key="action.key" v-model="details[row.id].photos" compact
                :label="row.material + ' ' + row.code + ' 添加照片'" @busy="details[row.id].busy = $event" />
              <small v-if="inline && attempted && action.proof && !details[row.id].photos.length && !details[row.id].busy" class="problem">请添加照片</small>
              <span v-if="!inline">{{ details[row.id].photos.length ? details[row.id].photos.length + ' 张' : '—' }}</span>
            </td>
          </template>
        </tr>
      </tbody>
    </table>
  </div>
</template>

<style scoped>
.pick-grid {
  min-width: 0;
  min-height: 0;
  width: 100%;
  overflow: auto;
  overscroll-behavior: contain;
  scrollbar-width: thin;
  scroll-padding-block: 40px 6px;
  container-type: inline-size;
  background: var(--surface);
  color: var(--ink);
  font-size: 13px;
  line-height: 1.45;
}
table {
  width: 100%;
  min-width: 810px;
  border-spacing: 0;
  table-layout: fixed;
  text-align: left;
  font-variant-numeric: tabular-nums;
}
.pick-single table { min-width: 700px; }
th, td { padding: 8px 9px; overflow-wrap: anywhere; vertical-align: middle; border-bottom: 1px solid var(--line); }
th {
  position: sticky;
  top: 0;
  z-index: 2;
  height: 35px;
  background: #f6f9fd;
  color: #556b84;
  font-size: 12px;
  font-weight: 500;
}
td { height: 54px; }
th:first-child, td:first-child { padding-left: 16px; }
th:last-child, td:last-child { padding-right: 16px; }
.pick-grid:not(.pick-single) { border: 1px solid var(--line); border-radius: 8px; }
.pick-grid:not(.pick-single) tr:last-child td { border-bottom: none; }
.pick-inline .data-row { cursor: pointer; }
.pick-inline .data-row:hover { background: #f6faff; }
.pick-inline .data-row:focus-visible { outline: 2px solid var(--brand); outline-offset: -2px; }
.pick-inline .chosen { background: var(--brand-soft); }
.chosen td:first-child { box-shadow: inset 3px 0 var(--brand); }
.chosen .mat-col b, .result { color: var(--brand); }
.number { text-align: right; }
.photo-col { text-align: center; }
.code-col, .who-col, th.photo-col { width: 12%; }
.state-col, .amount-col { width: 13%; }
.stock-col { width: 10%; }
.after-col { width: 11%; }
.pick-single .line-col, .pick-single .code-col, .due-col { width: 14%; }
.pick-single .state-col, .pick-single .stock-col { width: 12%; }
b, strong { font-weight: 600; }
small { display: block; margin-top: 2px; color: var(--ink2); font-size: 11px; }
.code { font-family: Consolas, 'SFMono-Regular', monospace; font-size: 12px; letter-spacing: -.15px; }
span.code { display: block; color: #4d637e; margin-bottom: 2px; }
.proxy, .state { display: inline-block; font-size: 11px; line-height: 1.6; padding: 1px 5px; border-radius: 4px; vertical-align: middle; }
.proxy { margin-left: 4px; color: #985306; background: #fff4dd; }
.state { background: #e7f1ff; color: #185eb1; }
.state.closed { background: #e7f7ef; color: var(--ok); }
.state.danger { background: #ffefec; color: var(--bad); }
.problem, .photo-col em { color: var(--bad); font-style: normal; }
.qty-input { width: 100%; max-width: 108px; --el-input-border-radius: 5px; --el-input-border-color: #c8d6e7; }
.qty-input :deep(.el-input__wrapper) { height: 30px; padding-inline: 8px; }
.qty-input :deep(.el-input__inner) { text-align: right; font-size: 13px; font-weight: 500; }
.qty-input :deep(input), .photo-col :deep(.compact button) { scroll-margin-block: 8px 32px; }
.qty-input :deep(.el-input__suffix-inner > *) { margin-left: 5px; }
.invalid :deep(.el-input__wrapper) { box-shadow: inset 0 0 0 1px var(--bad); }
.photo-col :deep(.compact) { justify-content: center; }
.photo-col :deep(.compact button) { min-height: 29px; padding: 4px 7px; border: 1px dashed #aacafa; border-radius: 6px; background: var(--brand-soft); font-size: 12px; }
.photo-col :deep(.compact .el-button--success) { color: #08794f; border: 1px solid #a8dec9; background: #ecfaf4; }
.photo-col :deep(.compact button:focus-visible) { outline: 2px solid var(--brand); outline-offset: 1px; }
@container (max-width: 880px) {
  th, td { font-size: 12px; padding: 7px 6px; }
  th { font-size: 11.5px; }
  th:first-child, td:first-child { padding-left: 10px; }
  th:last-child, td:last-child { padding-right: 10px; }
  .state-col { width: 14%; }
}
</style>
