<template>
  <el-dialog v-model="visible" :title="t('scan.batch')" :width="mobile ? '94%' : '540px'"
    :top="mobile ? '5vh' : '10vh'" :close-on-click-modal="false" :close-on-press-escape="!locked"
    :show-close="!locked" append-to-body @closed="emit('close')">
    <div class="muted summary">
      <span class="mono">{{ docNo }}</span>
      <span>{{ t('scan.review', { count: lines.length }) }}</span>
    </div>
    <div class="review">
      <div v-for="l in lines" :key="l.id" class="review-line">
        <div class="description">
          <span class="muted">{{ t('scan.line', { number: l.line_no }) }}</span>
          <b>{{ l.material }}</b>
          <div class="muted">{{ l.material_code }} · {{ l.code }} · {{ l.holder }}</div>
        </div>
        <b>{{ l.qty }} {{ l.unit }}</b>
        <el-tag v-if="needsCodes" size="small" :type="tally(l) === +l.qty ? 'success' : 'warning'">
          {{ t('scan.scanned', { qty: tally(l), total: l.qty }) }}
        </el-tag>
      </div>
    </div>
    <div :inert="saving">
      <template v-if="needsCodes">
        <div class="label">{{ t('scan.codes') }}</div>
        <div class="muted hint">{{ t('scan.codeHint') }}</div>
        <ScanInput placeholder="扫描或输入仓储条码" @scan="addCode" />
        <div v-if="pending.size" class="muted" role="status">{{ t('scan.busy') }}</div>
        <div v-for="(c, i) in codes" :key="c.barcode" class="code-row">
          <span class="mono">{{ c.barcode }}</span>
          <span class="muted">{{ c.material_code }} · {{ t('scan.line', { number: c.lineNo }) }}</span>
          <span class="num">{{ c.qty }} {{ c.unit || '' }}</span>
          <el-button size="small" text type="danger" @click="codes.splice(i, 1)">移除</el-button>
        </div>
      </template>
      <div class="label">{{ t('scan.photo') }}</div>
      <PhotoPicker v-model="photos" @busy="uploading = $event" />
      <el-input v-model="note" placeholder="说明（选填）" class="note" />
    </div>
    <template #footer>
      <el-button :disabled="locked" @click="visible = false">{{ t('scan.back') }}</el-button>
      <el-button type="primary" :loading="saving" :disabled="!ready" @click="submit">
        {{ t('scan.submit', { count: lines.length }) }}
      </el-button>
    </template>
  </el-dialog>
</template>

<script setup>
import { computed, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { api } from '../api'
import { t } from '../i18n'
import { matchBarcode, scannedQty } from '../scanBatch'
import PhotoPicker from './PhotoPicker.vue'
import ScanInput from './ScanInput.vue'

// 每次打开使用独立的签收范围，退回修改后不复用旧条码、照片或正在返回的查码结果。
const props = defineProps({
  lines: { type: Array, required: true },
  docNo: { type: String, required: true },
  needsCodes: Boolean,
  mobile: Boolean
})
const emit = defineEmits(['close', 'signed'])
const visible = ref(true)
const photos = ref([])
const note = ref('')
const codes = ref([])
const pending = reactive(new Set())
const saving = ref(false)
const uploading = ref(false)
const locked = computed(() => saving.value || uploading.value)
const tally = line => scannedQty(codes.value, line.id)
const ready = computed(() => visible.value && !locked.value && !pending.size &&
  photos.value.length > 0 && props.lines.length > 0 &&
  (!props.needsCodes || props.lines.every(l => tally(l) === +l.qty)))

async function addCode(code) {
  if (!visible.value || saving.value) return
  if (pending.has(code) || codes.value.some(c => c.barcode === code)) {
    return ElMessage.warning(`条码 ${code} 已扫过`)
  }
  pending.add(code)
  try {
    const bc = await api.get(`/api/wms/barcodes/${encodeURIComponent(code)}`)
    if (!visible.value) return
    if (bc.used) return ElMessage.error(`条码 ${code} 已被其他领用行使用`)
    if (bc.status !== 'OUTBOUND') return ElMessage.error(`条码 ${code} 在仓储系统中为「${bc.status_name}」，不能签收`)
    if (!(+bc.qty > 0)) return ElMessage.error(t('scan.invalidQty', { code }))
    if (codes.value.some(c => c.barcode === bc.barcode)) return ElMessage.warning(`条码 ${bc.barcode} 已扫过`)
    const { line, error } = matchBarcode(props.lines, props.docNo, bc)
    if (error) return ElMessage.error(t(`scan.${error}`, { code }))
    const item = { ...bc, lineId: line.id, lineNo: line.line_no }
    if (scannedQty([...codes.value, item], line.id) > +line.qty) {
      return ElMessage.warning(t('scan.over', { number: line.line_no }))
    }
    codes.value.push(item)
  } catch (err) {
    if (!err.status && visible.value) ElMessage.error(t('scan.refreshFailed'))
  } finally {
    pending.delete(code)
  }
}

async function submit() {
  if (!ready.value) return
  saving.value = true
  try {
    const result = await api.post('/api/lines/batch-sign', {
      line_ids: props.lines.map(l => l.id),
      codes: codes.value.map(c => c.barcode),
      photos: photos.value,
      note: note.value
    })
    visible.value = false
    emit('signed', result.signed)
  } catch (err) {
    if (!err.status) ElMessage.error(t('scan.submitFail'))
  } finally {
    saving.value = false
  }
}
</script>

<style scoped>
.summary, .review-line, .code-row { display: flex; align-items: center; flex-wrap: wrap; gap: 5px 10px; overflow-wrap: anywhere; }
.review { margin-top: 10px; border-radius: 7px; background: var(--surface-sub); }
.review-line { padding: 10px 12px; font-size: 13px; color: var(--ink); }
.review-line + .review-line { border-top: 1px solid var(--line); }
.description { flex: 1; min-width: 120px; line-height: 1.55; }
.description b { margin-left: 8px; }
.label { font-size: 13px; font-weight: 600; margin: 16px 0 7px; color: var(--ink); }
.hint { margin-bottom: 7px; }
.note { margin-top: 10px; }
.code-row { padding: 5px 0; border-bottom: 1px dashed var(--line); font-size: 13px; }
.code-row .num { margin-left: auto; }
@media (max-width: 480px) {
  .review-line { padding: 8px; gap: 5px 7px; }
}
</style>
