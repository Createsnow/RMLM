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
        <ReconMaterialNumbers ref="numbers" :row="row" :material="material" :doc="currentDoc" :current="current"
          :related="related" @select="selected = $event" />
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
import { erpLink, linkTagType, materialAction, relatedReturns } from '../../utils/reconMaterials'
import ReconMaterialNumbers from './ReconMaterialNumbers.vue'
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
const orphan = computed(() => props.row.doc_type === 'TL')
const creditedLabel = computed(() => orphan.value ? '退库量' : '计入本单')
const allocatedLabel = computed(() => orphan.value ? '已核销' : '本单核销')
const related = computed(() => relatedReturns(props.row, material.value))
const action = computed(() => materialAction(props.row, material.value, hasPerm))

// 等页签可见后再读取行高，只滚动弹窗内的分录选择区或退库记录表。
const returnList = ref(null)
const numbers = ref(null)
function showCurrentReturn(name) {
  requestAnimationFrame(() => {
    if (name === 'numbers') numbers.value?.reveal()
    if (name !== 'returns') return
    const list = returnList.value
    const target = list?.querySelector('.ld-current-row')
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
.ld-scroll { position: relative; overflow: auto; max-height: 310px; border: 1px solid var(--line); border-radius: 6px; }
.ld-table { width: 100%; border-collapse: collapse; white-space: nowrap; text-align: left; font-size: 13px; }
.ld-table th, .ld-table td { padding: 12px 14px; }
.ld-table th { background: #f6f8fc; color: #526680; font-weight: 500; position: sticky; top: 0; }
.ld-table td { border-top: 1px solid #e4ebf5; color: #233b55; }
.ld-table tr.ld-current-row { background: var(--brand-soft); }
.ld-table .ld-current-row td:first-child { box-shadow: inset 3px 0 var(--brand); }
.ld-table .ld-num { text-align: right; }
.ld-table :is(td, th):last-child { text-align: center; }

@media (max-width: 570px) {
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
