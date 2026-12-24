<template>
  <div v-if="open" ref="panel" class="comparison">
    <ReconMaterialPanel v-if="detail" :row="row" :groups="data.groups" :items="data.items"
      :doc="detail.doc" :line="detail.line" :only-issues="onlyIssues" :has-next-issue="hasNextIssue"
      @select="openDetail" @next-issue="nextDetail" @close="closeDetail" />
    <div v-show="!detail">
      <div class="compare-tools">
        <strong><el-icon><Connection /></el-icon> 双单连线</strong>
        <span class="unit">{{ totals ? '单位（' + totals.unit + '）' : '按行核对单位，不合计' }}</span>
        <div class="issue-tools">
          <el-checkbox v-model="onlyIssues" size="small" :disabled="!data.issues.length">
            仅看异常物料（{{ data.issues.length }}）
          </el-checkbox>
          <el-button size="small" plain type="primary" :disabled="!data.issues.length" @click="nextIssue">
            下一项异常 <el-icon><ArrowRight /></el-icon>
          </el-button>
        </div>
      </div>
      <ReconConnections :row="row" :items="data.items" :groups="data.groups" :active-index="active.index"
        :totals="totals" :folded="folded" :filtered="onlyIssues"
        @toggle="toggle" @select="select" @open-material="openDetail" />
      <ReconProof v-bind="active" :row="row" :groups="data.groups" @open-material="openDetail" />
    </div>
  </div>
</template>

<script setup>
import { computed, nextTick, ref, shallowRef, watch } from 'vue'
import ReconConnections from './ReconConnections.vue'
import ReconMaterialPanel from './ReconMaterialPanel.vue'
import ReconProof from './ReconProof.vue'
import { comparisonData, comparisonTotals, detailIssues } from '../../utils/reconCompare'

const props = defineProps({ row: { type: Object, required: true }, open: Boolean })
const panel = ref(null)
const onlyIssues = ref(false)
const selected = ref(null)
const folded = ref(new Set())
const detail = shallowRef(null)
const data = computed(() => comparisonData(props.row, onlyIssues.value))
const totals = computed(() => comparisonTotals(data.value.items))
const active = computed(() => data.value.items.find(item => item.index === selected.value)
  || data.value.issues[0] || data.value.items[0])
const targets = computed(() => detailIssues(data.value))
const hasNextIssue = computed(() => targets.value.some(({ line }) => line.ref !== detail.value?.line.ref))

// 刷新后定位同一物料，丢弃旧单头、分录及触发元素的引用。
watch(() => props.row, (row, before) => {
  const id = before.materials[selected.value]?.material_id
  selected.value = id ? row.materials.findIndex(m => m.material_id === id) : null
  folded.value.clear()
  detail.value = null
  if (!data.value.issues.length) onlyIssues.value = false
})
watch(() => props.open, open => {
  if (!open) detail.value = null
})
watch(onlyIssues, enabled => {
  if (enabled && selected.value !== active.value.index) select(active.value.index)
})

function toggle(id) {
  if (folded.value.has(id)) folded.value.delete(id)
  else folded.value.add(id)
}

function select(index) {
  selected.value = index
  for (const doc of data.value.groups) {
    if (doc.lines.some(line => line.index === index)) folded.value.delete(doc.doc_id)
  }
}

function selectedNode() {
  return panel.value?.querySelector('[data-material-index="' + active.value.index + '"]')
}

async function nextIssue() {
  const { issues } = data.value
  if (!issues.length) return
  select((issues.find(item => item.index > active.value.index) || issues[0]).index)
  await nextTick()
  selectedNode()?.scrollIntoView({ block: 'nearest', inline: 'nearest' })
}

function openDetail({ doc, line, trigger }) {
  // 查阅详情不改变列表原有的退库单折叠状态。
  selected.value = line.index
  detail.value = { doc, line, trigger }
}

function nextDetail() {
  if (!hasNextIssue.value) return
  openDetail(targets.value.find(({ line }) => line.index > active.value.index) || targets.value[0])
}

async function closeDetail() {
  const trigger = detail.value?.trigger
  detail.value = null
  await nextTick()
  const target = trigger?.isConnected ? trigger : selectedNode()
  target?.focus({ preventScroll: true })
  target?.scrollIntoView({ block: 'nearest', inline: 'nearest' })
}
</script>

<style scoped>
.comparison { padding: 0 12px 12px; color: var(--ink); }
.compare-tools, .issue-tools, .compare-tools strong { display: flex; align-items: center; flex-wrap: wrap; gap: 6px 12px; }
.compare-tools { padding: 10px 0; }
.compare-tools strong { gap: 6px; font-size: 14px; }
.compare-tools .el-icon { color: var(--brand); }
.compare-tools :deep(.el-button) { --el-button-text-color: #155bbd; min-height: 30px; }
.compare-tools :deep(.el-checkbox) { --el-checkbox-text-color: #516681; }
.issue-tools { margin-left: auto; }
.unit { color: #516681; font-size: 12px; }
@container (max-width: 620px) {
  .comparison { padding: 0 7px 8px; }
  .unit { margin-left: auto; }
  .issue-tools { width: 100%; justify-content: space-between; }
}
</style>
