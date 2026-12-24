<template>
  <section class="material-panel" :aria-label="title" @click.stop @keydown.esc.stop.prevent="emit('close')">
    <div class="split">
      <button class="toggle" type="button" :aria-expanded="showList" @click="toggleList">
        {{ listTitle }} · {{ countLabel }}{{ onlyIssues ? '（仅异常物料）' : '' }}
        <el-icon><ArrowUp v-if="showList" /><ArrowDown v-else /></el-icon>
      </button>
      <div class="receipt-list" :class="{ expanded: showList }">
        <div class="row lead">
          <el-icon><Box /></el-icon>
          <strong>出库单 <code>{{ row.erp_doc_no }}</code></strong>
          <span v-if="onlyIssues" class="filter">仅异常物料</span>
        </div>
        <div class="summary">
          <span v-if="row.applicants?.length">{{ row.applicants.join('、') }} · </span>
          {{ onlyIssues ? '全单 ' : '' }}{{ row.materials.length }} 种物料 · {{ row.in_docs?.length || 0 }} 张退库单
        </div>
        <div class="row list-heading"><strong>{{ listTitle }}</strong><span>{{ countLabel }}</span></div>
        <ReconMaterialEntries v-if="basis" ref="sidebar" outbound :entries="items" :current="item" @select="inspect" />
        <ReconMaterialEntries v-else ref="sidebar" :entries="entries" :current="line.ref" @select="inspect" />
        <div v-if="!basis" class="mini-proof">
          <ReconMaterialFields outbound />
          <ReconMaterialFields :line="line" outbound active />
          <div class="row">
            <span v-if="material.out_line_nos?.length">出库行 {{ material.out_line_nos.join('、') }}</span>
            <span v-else-if="!material.in_out_doc">无同编码出库行</span>
            <span>计入 {{ material.in_qty ?? '—' }} {{ material.unit }}</span>
            <span>核销 {{ material.allocated_qty ?? '—' }} {{ material.unit }}</span>
          </div>
        </div>
      </div>

      <aside ref="fragment" class="fragment" :aria-label="title">
        <header class="row">
          <strong>{{ title }}</strong>
          <span>出库单
            <router-link v-if="hasPerm('erp:view')" :to="erpLink(row.erp_doc_no)"><code>{{ row.erp_doc_no }}</code></router-link>
            <code v-else>{{ row.erp_doc_no }}</code>
          </span>
          <button ref="closeButton" type="button" class="quit" :aria-label="'关闭' + title" @click="emit('close')">
            <el-icon :size="19"><Close /></el-icon>
          </button>
        </header>
        <ReconProof v-if="basis" v-bind="item" :row="row" :groups="groups" @open-material="select" />
        <div v-else aria-live="polite">
          <ReconMaterialFields />
          <ReconMaterialFields :line="line" active />
          <div class="spec">
            <span v-if="material.spec">{{ material.spec }} · </span>
            {{ doc.doc_no }} 第 {{ line.ref.line_no }} 行
          </div>
        </div>
        <el-tabs v-if="!basis" v-model="tab" class="detail-tabs">
          <el-tab-pane label="数量核对" name="numbers">
            <ReconMaterialNumbers v-if="tab === 'numbers'" inline :row="row" :doc="doc" :material="material"
              :current="line.ref" :related="related" @select="select" />
          </el-tab-pane>
          <el-tab-pane :label="'退库记录（' + related.length + '）'" name="returns">
            <template v-if="tab === 'returns'">
              <div>同一物料 · {{ related.length }} 笔退库</div>
              <ReconMaterialEntries :entries="related" :current="line.ref" show-doc @select="inspect" />
            </template>
          </el-tab-pane>
          <el-tab-pane label="单据溯源" name="trace">
            <div class="row trace-source">
              退库行 {{ line.ref.line_no }} · 行源单号
              <code :class="{ warning: !line.ref.src_matched }">{{ line.ref.src_bill_no || '未填源单号' }}</code>
            </div>
            <ReconMaterialTrace class="dialog-trace" :row="row" :material="material" :return-no="doc.doc_no" />
          </el-tab-pane>
        </el-tabs>
        <footer class="row">
          <el-button size="small" @click="emit('close')"><el-icon><ArrowLeft /></el-icon>{{ backLabel }}</el-button>
          <el-button v-if="action" size="small" type="primary" :plain="hasNextIssue" @click="router.push(action.to)">
            {{ action.label }}
          </el-button>
          <el-button v-if="hasNextIssue" size="small" type="primary" @click="nextIssue">
            下一项异常 <el-icon><ArrowRight /></el-icon>
          </el-button>
        </footer>
      </aside>
    </div>
  </section>
</template>

<script setup>
import { computed, nextTick, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ArrowDown, ArrowLeft, ArrowRight, ArrowUp, Box, Close } from '@element-plus/icons-vue'
import { hasPerm } from '../../store'
import { erpLink, materialAction } from '../../utils/reconMaterials'
import { returnEntries, returnWarning } from '../../utils/reconCompare'
import ReconMaterialEntries from './ReconMaterialEntries.vue'
import ReconMaterialFields from './ReconMaterialFields.vue'
import ReconMaterialNumbers from './ReconMaterialNumbers.vue'
import ReconMaterialTrace from './ReconMaterialTrace.vue'
import ReconProof from './ReconProof.vue'

const props = defineProps({
  row: { type: Object, required: true },
  groups: { type: Array, required: true },
  items: { type: Array, required: true },
  item: { type: Object, required: true },
  doc: Object,
  line: Object,
  backLabel: { type: String, required: true },
  onlyIssues: Boolean,
  hasNextIssue: Boolean
})
const emit = defineEmits(['select', 'open-basis', 'next-issue', 'close'])
const router = useRouter()
const tab = ref('numbers')
const showList = ref(false)
const sidebar = ref(null)
const fragment = ref(null)
const closeButton = ref(null)
// 物料依据按主单物料定位，查看退库详情时再依赖具体分录。
const basis = computed(() => !props.line)
const title = computed(() => basis.value ? '核对依据' : '物料详情')
const listTitle = computed(() => basis.value ? '出库物料' : '关联退库分录')
const countLabel = computed(() => basis.value ? props.items.length + ' 种' : entries.value.length + ' 行')
const material = computed(() => props.item.material)
const action = computed(() => !basis.value && materialAction(props.row, material.value, hasPerm))
const entries = computed(() => returnEntries(props.items, props.groups).map(entry => ({
  ...entry, warning: entry.doc ? returnWarning(entry.line.material, entry.ref) : '单头缺失'
})))
const related = computed(() => entries.value.filter(entry => entry.line.index === props.item.index))

function focusDetail() {
  closeButton.value?.focus({ preventScroll: true })
  fragment.value?.scrollIntoView({ block: 'nearest', inline: 'nearest' })
}
onMounted(focusDetail)

function toggleList() {
  showList.value = !showList.value
  if (showList.value) nextTick(() => sidebar.value?.reveal())
}

function select({ doc, line }) {
  if (doc) emit('select', { doc, line })
}
function inspect(entry) {
  if (basis.value) emit('open-basis', entry)
  else select(entry)
  showList.value = false
  tab.value = 'numbers'
  nextTick(focusDetail)
}
function nextIssue() {
  showList.value = false
  tab.value = 'numbers'
  emit('next-issue')
  nextTick(focusDetail)
}
</script>

<style scoped>
.material-panel {
  container: detail-panel / inline-size;
  color: #536781;
  font-size: 12px;
  line-height: 1.48;
  font-variant-numeric: tabular-nums;
  overflow-wrap: anywhere;
  text-align: left;
}
.split { display: grid; grid-template-columns: minmax(0,1fr) min(450px,56%); border-radius: 0 0 8px 8px; overflow: hidden; }
.row { display: flex; align-items: center; flex-wrap: wrap; gap: 5px 10px; }
.row code { font: 600 13px Consolas, Menlo, monospace; }
.toggle, .quit { border: 0; color: inherit; font: inherit; background: none; cursor: pointer; }
.toggle { display: none; }
.quit { display: grid; place-items: center; margin-left: auto; width: 30px; height: 30px; border-radius: 5px; }
.quit:hover { color: #145bbf; background: #edf5ff; }
.receipt-list { padding: 18px 20px; background: #f6f8fc; container-type: inline-size; }
.lead { font-size: 14px; color: #145bbf; gap: 6px; }
.lead .filter { margin-left: auto; padding: 2px 5px; font-size: 12px; color: #ac4108; background: #fff3e7; border-radius: 4px; }
.summary { margin: 7px 0 12px; }
.list-heading { padding: 8px; color: #6046ac; background: #f2effc; justify-content: space-between; }
.list-heading strong { font-size: 13px; }
.mini-proof { margin-top: 10px; padding-top: 6px; border-top: 1px solid var(--line); }
.mini-proof .row { margin-top: 8px; }
.fragment {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 550px;
  padding: 15px 18px;
  background: #fff;
  box-shadow: -5px 0 19px #1023430d;
  border-left: 1px solid var(--line);
  container-type: inline-size;
}
.fragment header { margin-bottom: 5px; }
.fragment header strong { font-size: 16px; color: var(--ink); }
.fragment header code { color: #145bbf; }
.spec { margin: 6px 0; }
.fragment > .proof-body, .detail-tabs { flex: 1; padding-bottom: 14px; }
.detail-tabs :deep(.el-tabs__item) { padding-inline: 9px; font-size: 13px; }
.detail-tabs :deep(.el-tabs__item.is-active) { font-weight: 600; color: #145bbf; }
.detail-tabs :deep(.el-tabs__nav-wrap::after) { height: 1px; }
.detail-tabs :deep(.el-tabs__header) { margin: 0 0 14px; }
.fragment .dialog-trace { grid-template-columns: 28% minmax(0, 1fr); font-size: 13px; }
.trace-source { border-bottom: 1px solid var(--line-soft); padding: 4px 4px 10px; }
.trace-source .warning { color: #ac4108; }
footer { border-top: 1px solid var(--line); padding-top: 14px; }
footer .el-button { margin: 0; min-height: 30px; }
footer .el-button:first-child { margin-right: auto; }
@container detail-panel (max-width: 840px) {
  .receipt-list { padding: 15px 11px; }
  .fragment { padding: 14px; }
}
@container detail-panel (max-width: 640px) {
  .split { grid-template-columns: minmax(0,1fr); }
  .receipt-list:not(.expanded) { display: none; }
  .toggle { display: flex; gap: 6px; align-items: center; justify-content: space-between; padding: 8px 12px; background: #f2effc; color: #6046ac; }
  .fragment { border: 0; box-shadow: none; min-height: auto; padding: 11px; }
}
@container (max-width: 370px) {
  .detail-tabs :deep(.el-tabs__item) { padding-inline: 5px; font-size: 12px; }
  footer.row { gap: 6px; }
  footer .el-button { padding-inline: 6px; }
}
@media (prefers-reduced-motion: no-preference) {
  .fragment { animation: open-detail .18s ease-out; }
  @keyframes open-detail { from { transform: translateX(24px); opacity: .55; } }
}
</style>
