<template>
  <el-dialog v-model="visible" class="recon-material-dialog" modal-class="recon-material-mask"
    width="808px" align-center append-to-body title="物料详情" @opened="showCurrentReturn(tab)" @closed="emit('closed')">
    <template #header="{ titleId }">
      <div :id="titleId" class="ld-title">物料详情</div>
      <div class="ld-identity">
        <ReconMaterialMark v-if="!orphan" :index="line.index" active />
        <strong>{{ material.material_name }}</strong>
        <code>{{ material.material_code }}</code>
        <span v-if="material.spec" class="ld-spec">{{ material.spec }}</span>
      </div>
    </template>

    <el-tabs v-model="tab" class="ld-tabs" @tab-change="showCurrentReturn">
      <el-tab-pane label="数量核对" name="numbers">
        <div class="ld-pane">
          <div v-if="!orphan && related.length > 1" ref="switchList" class="ld-switch" role="group" aria-label="切换退库分录">
            <button v-for="entry in related" :key="entry.ref.doc_id + '-' + entry.ref.line_no" type="button"
              :aria-pressed="entry.ref === current" :disabled="!entry.doc" @click="selected = entry">
              <code>{{ entry.ref.doc_no }}</code> 第 {{ entry.ref.line_no }} 行
              <span v-if="!entry.doc">（单头缺失）</span>
            </button>
          </div>
          <div :class="{ 'ld-paper': !orphan }" aria-live="polite">
            <div class="ld-head">
              <b>本次退库</b>
              <router-link v-if="hasPerm('erp:view')" :to="erpLink(currentDoc.doc_no)"><code>{{ currentDoc.doc_no }}</code></router-link>
              <code v-else>{{ currentDoc.doc_no }}</code>
              <span>第 {{ current.line_no }} 行</span>
              <span>{{ currentDoc.doc_date }}</span>
              <el-tag class="ld-end" size="small" effect="plain" :type="linkTagType(currentDoc.link_status)">
                {{ orphan ? '' : '单据 · ' }}{{ currentDoc.link_status_name }}
              </el-tag>
            </div>
            <div class="ld-current">
              <div v-if="!orphan || (current.doc_line_qty != null && current.doc_line_qty !== current.qty)">
                <span>原单行量</span><b>{{ current.doc_line_qty ?? '—' }}</b> {{ material.unit }}
              </div>
              <div><span>{{ creditedLabel }}</span><b>{{ current.qty ?? '—' }}</b> {{ material.unit }}</div>
              <div>
                <span>{{ allocatedLabel }}</span>
                <b :class="{ 'ld-warn': !orphan && qtyDiff(current.qty, current.allocated_qty) !== '0' }">
                  {{ current.allocated_qty ?? '—' }}
                </b> {{ material.unit }}
              </div>
              <div v-if="orphan" class="ld-orphan-source">
                <span>行源单号</span>
                <code :class="{ 'ld-danger': !current.src_matched }">{{ current.src_bill_no || '未填源单号' }}</code>
              </div>
            </div>
            <div v-if="!orphan" class="ld-head">
              行源单号
              <code :class="{ 'ld-warn': !current.src_matched }">{{ current.src_bill_no || '未填源单号' }}</code>
              <span v-if="source !== warning">{{ source }}</span>
              <span class="ld-end ld-result" :class="{ 'is-warning': warning }">本行 · {{ warning || '一致' }}</span>
            </div>
          </div>
          <template v-if="!orphan">
            <div class="ld-head">
              <b>当前物料合计</b>
              <router-link v-if="hasPerm('erp:view')" :to="erpLink(row.erp_doc_no)"><code>{{ row.erp_doc_no }}</code></router-link>
              <code v-else>{{ row.erp_doc_no }}</code>
              <span>单位（{{ material.unit }}）</span>
              <el-tag class="ld-end" size="small" :type="checkTagType(material.status)">{{ material.status_name }}</el-tag>
            </div>
            <div class="ld-metrics">
              <div v-for="[key, label] in metrics" :key="key">
                <span>{{ label }}</span>
                <b :class="{
                  'ld-warn': key === 'in_qty' && material.status === 'UNALLOCATED',
                  'ld-danger': key === 'out_minus_in' && +material.out_minus_in < 0
                }">{{ material[key] ?? '—' }}</b>
                <small v-if="key === 'out_qty' && material.out_line_nos?.length">
                  出库行 {{ material.out_line_nos.map(n => '#' + n).join('、') }}
                </small>
                <small v-if="key === 'consumed_qty' && +material.loss_qty > 0">含损耗 {{ material.loss_qty }}</small>
                <small v-if="key === 'reg_return_qty' && +material.reg_return_qty > 0">
                  良品 {{ material.reg_good_return_qty || 0 }} · 报废 {{ material.reg_scrap_return_qty || 0 }}
                </small>
                <small v-if="key === 'in_qty'">{{ related.length }} 条退库记录</small>
              </div>
            </div>
            <div v-if="related.length > 1" class="ld-totals">
              <span>{{ related.length }} 笔退库合计</span>
              <span>计入 {{ totalText('qty', material.in_qty) }}</span>
              <span>核销 {{ totalText('allocated_qty', material.allocated_qty) }}</span>
            </div>
          </template>
          <p v-else class="ld-alert">这张退库单没有对应的出库单，无法核对出库量与结存。</p>
        </div>
      </el-tab-pane>

      <el-tab-pane :label="'退库记录（' + related.length + '）'" name="returns">
        <div class="ld-pane">
          <div ref="returnList" class="ld-scroll">
            <table class="ld-table">
              <thead>
                <tr>
                  <th>退库单号</th><th>退库行</th><th>日期</th>
                  <th class="ld-num">{{ creditedLabel }}</th><th class="ld-num">{{ allocatedLabel }}</th><th>单据结论</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="{ ref, doc: bill } in related" :key="ref.doc_id + '-' + ref.line_no"
                  :class="{ 'ld-current-row': ref === current }">
                  <td>
                    <router-link v-if="(orphan || bill) && hasPerm('erp:view')" :to="erpLink(ref.doc_no)"><code>{{ ref.doc_no }}</code></router-link>
                    <code v-else>{{ ref.doc_no }}</code>
                  </td>
                  <td>#{{ ref.line_no }}</td><td>{{ ref.doc_date || bill?.doc_date || '—' }}</td>
                  <td class="ld-num" :data-label="creditedLabel">{{ ref.qty }} {{ material.unit }}</td>
                  <td class="ld-num" :data-label="allocatedLabel">{{ ref.allocated_qty ?? '—' }} {{ material.unit }}</td>
                  <td>
                    <el-tag v-if="bill" size="small" effect="plain" :type="linkTagType(bill.link_status)">
                      {{ bill.link_status_name }}
                    </el-tag>
                    <span v-else>—</span>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </el-tab-pane>

      <el-tab-pane label="单据溯源" name="trace">
        <div class="ld-pane">
          <ReconMaterialTrace class="dialog-trace" :row="row" :material="material" :return-no="currentDoc.doc_no" />
        </div>
      </el-tab-pane>
    </el-tabs>

    <template #footer>
      <el-button class="ld-close" @click="visible = false">关闭</el-button>
      <el-button v-if="action" type="primary" @click="router.push(action.to)">{{ action.label }}</el-button>
    </template>
  </el-dialog>
</template>

<script setup>
import { computed, ref, shallowRef, watch } from 'vue'
import { useRouter } from 'vue-router'
import { hasPerm } from '../../store'
import { checkTagType, erpLink, linkTagType, materialAction, qtyColumns, relatedReturns } from '../../utils/reconMaterials'
import { qtyDiff, qtySum, returnWarning, sourceLabel } from '../../utils/reconCompare'
import ReconMaterialMark from './ReconMaterialMark.vue'
import ReconMaterialTrace from './ReconMaterialTrace.vue'

const props = defineProps({
  row: { type: Object, required: true },
  doc: { type: Object, required: true },
  line: { type: Object, required: true }
})
const emit = defineEmits(['closed'])
const router = useRouter()
const visible = ref(true)
const tab = ref('numbers')

// 当前分录与物料汇总共用列表中的原始对象，同编码多行也能定位到点击的那一行。
const material = computed(() => props.line.material)
const selected = shallowRef(null)
watch(() => props.line, () => { selected.value = null })
const current = computed(() => selected.value ? selected.value.ref : props.line.ref)
const currentDoc = computed(() => selected.value ? selected.value.doc : props.doc)
const source = computed(() => sourceLabel(material.value, current.value))
const warning = computed(() => returnWarning(material.value, current.value))
const orphan = computed(() => props.row.doc_type === 'TL')
const creditedLabel = computed(() => orphan.value ? '退库量' : '计入本单')
const allocatedLabel = computed(() => orphan.value ? '已核销' : '本单核销')
const related = computed(() => relatedReturns(props.row, material.value))
const action = computed(() => materialAction(props.row, material.value, hasPerm))
const metrics = qtyColumns.flatMap(col => col[0] === 'in_qty'
  ? [['in_qty', '计入本单'], ['allocated_qty', '本单核销']] : [col])

// 合计沿用对账快照。只在分录不多且能验证相等时展示完整算式。
function totalText(key, total) {
  if (related.value.length <= 5) {
    const values = related.value.map(({ ref }) => ref[key])
    if (qtyDiff(qtySum(values), total) === '0') return values.join(' + ') + ' = ' + total
  }
  return total ?? '—'
}

// 等页签可见后再读取行高，只滚动弹窗内的分录选择区或退库记录表。
const returnList = ref(null)
const switchList = ref(null)
function showCurrentReturn(name) {
  const numbers = name === 'numbers'
  if (!numbers && name !== 'returns') return
  requestAnimationFrame(() => {
    const list = numbers ? switchList.value : returnList.value
    const target = list?.querySelector(numbers ? '[aria-pressed="true"]' : '.ld-current-row')
    if (target) list.scrollTop = target.offsetTop - (list.clientHeight - target.offsetHeight) / 2
  })
}
</script>

<style>
.recon-material-dialog.el-dialog {
  --el-dialog-padding-primary: 0px;
  --el-color-primary: #1b65d4;
  --el-text-color-regular: #354860;
  --el-border-radius-base: 6px;
  display: flex;
  flex-direction: column;
  max-width: calc(100vw - 30px);
  max-height: calc(100dvh - 42px);
  overflow: hidden;
  border-radius: 12px;
  border: 1px solid #e1e7f0;
  box-shadow: 0 16px 64px #0d234238;
  text-align: left;
  font-size: 13px;
  line-height: 1.5;
  color: #20344f;
  font-variant-numeric: tabular-nums;
  overflow-wrap: anywhere;
}
.el-overlay.recon-material-mask { background: rgba(14,32,57,.38); }
.recon-material-dialog .el-dialog__header { padding: 22px 56px 12px 24px; flex-shrink: 0; }
.recon-material-dialog .el-dialog__body { padding: 0 24px; font-size: 13px; overflow: auto; min-height: 0; }
.recon-material-dialog .el-dialog__footer { border-top: 1px solid var(--line); padding: 14px 24px; flex-shrink: 0; }
.recon-material-dialog .el-dialog__headerbtn { top: 8px; right: 7px; height: 48px; width: 48px; font-size: 20px; }
.recon-material-dialog .el-dialog__footer .el-button { font-size: 13px; min-width: 78px; }
.recon-material-dialog code { font: 13px Consolas,Menlo,monospace; }
.recon-material-dialog .ld-tabs .el-tabs__item { font-weight: 500; font-size: 14px; color: #495d76; padding-inline: 15px; height: 42px; }
.recon-material-dialog .ld-tabs .el-tabs__item.is-active { font-weight: 600; color: var(--brand); }
.recon-material-dialog .ld-tabs .el-tabs__nav-wrap::after { height: 1px; background: #dce5f0; }
.recon-material-dialog .ld-tabs .el-tabs__header { margin-bottom: 0; }

@media (max-width: 570px) {
  .recon-material-dialog.el-dialog { max-width: calc(100vw - 18px); max-height: calc(100dvh - 20px); }
  .recon-material-dialog .el-dialog__header { padding: 15px 42px 8px 14px; }
  .recon-material-dialog .el-dialog__headerbtn { right: 0; top: 4px; }
  .recon-material-dialog .el-dialog__body { padding: 0 14px; }
  .recon-material-dialog .el-dialog__footer { padding: 12px 14px; }
  .recon-material-dialog .ld-tabs .el-tabs__item { font-size: 13px; padding-inline: 9px; }
}
</style>

<style scoped>
.ld-title { font-weight: 650; font-size: 19px; color: var(--ink); }
.ld-identity { display: flex; gap: 6px 12px; align-items: center; color: var(--ink2); flex-wrap: wrap; margin-top: 8px; }
.ld-identity strong { font-weight: 600; color: var(--ink); font-size: 16px; }
.ld-spec { padding-left: 12px; border-left: 1px solid #dce4ee; line-height: 1.1; }
.ld-pane { padding: 21px 0 23px; min-height: 270px; }
.ld-head { display: flex; align-items: center; flex-wrap: wrap; gap: 4px 12px; color: var(--ink2); }
.ld-head b { font-size: 14px; font-weight: 600; color: var(--ink); }
.ld-head .ld-end { margin-left: auto; }
.ld-switch { display: flex; flex-wrap: wrap; gap: 6px; position: relative; max-height: 112px; overflow: auto; margin-bottom: 12px; }
.ld-switch button { max-width: 100%; padding: 6px 9px; border-radius: 5px; border: 1px solid var(--line); background: white; color: var(--ink); font: inherit; overflow-wrap: anywhere; cursor: pointer; }
.ld-switch button:disabled { color: var(--ink2); cursor: not-allowed; }
.ld-switch button:hover:enabled, .ld-switch button[aria-pressed="true"] { background: #edf5ff; border-color: #387eef; color: #145bbf; }
.ld-switch button[aria-pressed="true"] { font-weight: 600; }
.ld-switch button:focus-visible { outline: 2px solid #145bbf; outline-offset: -2px; }
.ld-current { display: grid; grid-template-columns: repeat(auto-fit,minmax(154px,1fr)); gap: 12px; background: #f4f8fe; padding: 13px 16px; margin: 11px 0 21px; border: 1px solid #dfeafa; border-radius: 7px; }
.ld-current > div { display: flex; flex-wrap: wrap; align-items: baseline; gap: 5px; color: #425671; }
.ld-current > div > span { margin-right: 5px; color: #526780; }
.ld-current > div > b { font-size: 18px; font-weight: 600; color: #162c4c; }
.ld-current code { color: #203852; font-size: 14px; }
.ld-paper { background: #f2effc; padding: 13px 16px; margin-bottom: 20px; border-radius: 7px; }
.ld-paper .ld-head code { color: #6046ac; font-weight: 600; }
.ld-paper .ld-current { padding: 0; margin: 10px 0; background: none; border: none; grid-template-columns: repeat(3,minmax(0,1fr)); }
.ld-paper .ld-current > div { grid-column: auto; }
.ld-paper .ld-current > div > span { width: 100%; }
.ld-result { padding: 2px 7px; border-radius: 4px; font-size: 12px; color: #087567; background: #e8f7f3; }
.ld-result.is-warning { background: #fff3e7; color: #ac4108; }
.ld-paper .ld-head .ld-warn, .ld-paper .ld-current .ld-warn { color: #ac4108; }
.ld-metrics { display: grid; grid-template-columns: repeat(7,minmax(0,1fr)); row-gap: 16px; margin: 15px 0 0; }
.ld-metrics > div { padding-inline: 15px 4px; border-left: 1px solid #e6ecf5; display: grid; gap: 1px; align-content: start; }
.ld-metrics > div:first-child { border: none; padding-left: 0; }
.ld-metrics span { color: #62738b; }
.ld-metrics b { font-size: 22px; font-weight: 600; color: #192f4b; }
.ld-metrics small { display: block; color: #64748b; font-size: 12px; }
.ld-metrics b.ld-warn { color: #ac5b04; }
.ld-totals { display: flex; flex-wrap: wrap; gap: 4px 18px; color: #526780; font-size: 12px; margin-top: 14px; }
.ld-alert { margin-top: 24px; padding: 14px 16px; color: #9b4732; background: #fff6f0; border-radius: 6px; }
.ld-current .ld-danger, .ld-metrics b.ld-danger { color: var(--bad); }
.ld-scroll { position: relative; overflow: auto; max-height: 310px; border: 1px solid var(--line); border-radius: 6px; }
.ld-table { width: 100%; border-collapse: collapse; white-space: nowrap; text-align: left; font-size: 13px; }
.ld-table th, .ld-table td { padding: 12px 14px; }
.ld-table th { background: #f6f8fc; color: #526680; font-weight: 500; position: sticky; top: 0; }
.ld-table td { border-top: 1px solid #e4ebf5; color: #233b55; }
.ld-table tr.ld-current-row { background: var(--brand-soft); }
.ld-table .ld-current-row td:first-child { box-shadow: inset 3px 0 var(--brand); }
.ld-table .ld-num { text-align: right; }
.ld-table :is(td, th):last-child { text-align: center; }

@media (max-width: 765px) {
  .ld-metrics { grid-template-columns: repeat(4,minmax(0,1fr)); }
  .ld-metrics > div:nth-child(5) { border: none; padding-left: 0; }
  .ld-current { grid-template-columns: repeat(2,minmax(0,1fr)); }
}

@media (max-width: 570px) {
  .ld-head { gap: 6px 10px; }
  .ld-current > div { gap: 2px 4px; }
  .ld-current { padding: 9px; gap: 8px 4px; }
  .ld-current > .ld-orphan-source { grid-column: 1/-1; }
  .ld-current > div > b { font-size: 16px; }
  .ld-head .ld-end { margin-left: 0; }
  .ld-paper { padding: 10px; }
  .ld-paper .ld-current { gap: 5px; }
  .ld-paper .ld-current > div > span { margin-right: 0; font-size: 12px; }
  .ld-metrics > div { padding-left: 8px; }
  .ld-metrics span { font-size: 12px; }
  .ld-metrics b { font-size: 18px; }
  .ld-title { font-size: 17px; }
  .ld-identity strong { font-size: 15px; }
  .ld-identity { gap: 6px 8px; }
  .ld-spec { padding-left: 0; border: 0; }
  .ld-pane { padding: 14px 0 18px; }
}

@media (max-width: 685px) {
  .ld-table, .ld-table tbody { display: block; }
  .ld-table thead { display: none; }
  .ld-table tr { display: grid; grid-template-columns: repeat(2,1fr); padding: 7px 10px; row-gap: 3px; border-top: 1px solid var(--line); }
  .ld-table tr:first-child { border-top: 0; }
  .ld-table .ld-current-row { box-shadow: inset 3px 0 var(--brand); }
  .ld-table td { padding: 3px 2px; white-space: normal; border: none; }
  .ld-table td:nth-child(2) { text-align: right; }
  .ld-table td:nth-child(3) { grid-row: 3; grid-column: 1; }
  .ld-table td:nth-child(4) { text-align: left; }
  .ld-table td[data-label]::before { content: attr(data-label) ' '; color: #64748b; }
  .ld-table .ld-current-row td:first-child { box-shadow: none; }
  .ld-table td:last-child { text-align: right; }
}
</style>
