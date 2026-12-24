<template>
  <div v-if="open" ref="panel" class="comparison">
    <ReconMaterialPanel v-if="detail" :key="detail.line ? 'receipt' : 'basis'"
      :row="row" :groups="data.groups" :items="data.items" :item="active"
      :doc="detail.doc" :line="detail.line" :only-issues="onlyIssues" :has-next-issue="hasNextIssue"
      :back-label="view === 'map' ? '返回连线' : '返回对照'"
      @select="openDetail" @open-basis="openBasis" @next-issue="nextDetail" @close="closeDetail" />
    <div v-show="!detail">
      <div class="compare-tools">
        <el-radio-group v-model="view" size="small" aria-label="单据对照方式">
          <el-radio-button value="map"><el-icon><Connection /></el-icon> 双单连线</el-radio-button>
          <el-radio-button value="pairs"><el-icon><Grid /></el-icon> 逐行对照</el-radio-button>
        </el-radio-group>
        <el-popover v-if="view === 'map'" placement="bottom" trigger="click" :width="225">
          <template #reference>
            <button type="button" class="help" aria-label="连线说明"><el-icon><QuestionFilled /></el-icon></button>
          </template>
          同字母表示同一物料。感叹号标注异常分录，虚线表示无法定位唯一出库行。
        </el-popover>
        <el-checkbox v-else v-model="compact" size="small" class="by-material">按物料汇总</el-checkbox>
        <span class="unit">{{ unit ? '单位（' + unit + '）' : '单位按行显示' }}</span>
        <button type="button" class="basis-btn" :aria-label="'查看' + active.material.material_name + '的核对依据'"
          @click="openBasis({ index: active.index, trigger: $event.currentTarget })">
          <ReconMaterialMark :index="active.index" /> 核对依据 <el-icon><ArrowRight /></el-icon>
        </button>
        <div class="issue-tools">
          <el-checkbox v-model="onlyIssues" size="small" :disabled="!data.issues.length">
            仅看异常物料（{{ data.issues.length }}）
          </el-checkbox>
          <el-button size="small" plain type="primary" :disabled="!data.issues.length" @click="nextIssue">
            下一项异常 <el-icon><ArrowRight /></el-icon>
          </el-button>
        </div>
      </div>
      <ReconConnections v-if="view === 'map'" v-bind="common" :row="row" :folded="folded" :filtered="onlyIssues"
        @toggle="toggle" @select="select" @open-material="openDetail" />
      <ReconPairs v-else v-bind="common" :compact="compact" @select="select"
        @open-material="openDetail" @open-basis="openBasis" />
    </div>
  </div>
</template>

<script setup>
import { computed, nextTick, ref, shallowRef, watch } from 'vue'
import { Grid } from '@element-plus/icons-vue'
import ReconConnections from './ReconConnections.vue'
import ReconMaterialMark from './ReconMaterialMark.vue'
import ReconMaterialPanel from './ReconMaterialPanel.vue'
import ReconPairs from './ReconPairs.vue'
import { comparisonData, comparisonUnit, detailIssues } from '../../utils/reconCompare'

const props = defineProps({ row: { type: Object, required: true }, open: Boolean })
const panel = ref(null)
const view = ref('map')
const compact = ref(false)
const onlyIssues = ref(false)
const selected = ref(null)
const folded = ref(new Set())
const detail = shallowRef(null)
const data = computed(() => comparisonData(props.row, onlyIssues.value))
const unit = computed(() => comparisonUnit(data.value.items))
const active = computed(() => data.value.items.find(item => item.index === selected.value)
  || data.value.issues[0] || data.value.items[0])
const common = computed(() => ({
  items: data.value.items, groups: data.value.groups, activeIndex: active.value.index, unit: unit.value
}))
const nextMaterial = computed(() => data.value.issues.find(item => item.index > active.value.index)
  || data.value.issues[0])
// 物料依据可覆盖无退库或缺单头的异常，分录详情只能在有原始分录和单头的异常之间切换。
const targets = computed(() => detailIssues(data.value))
const hasNextIssue = computed(() => detail.value?.line
  ? targets.value.some(({ line }) => line.ref !== detail.value.line.ref)
  : data.value.issues.some(item => item.index !== active.value.index))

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
  if (!nextMaterial.value) return
  select(nextMaterial.value.index)
  await nextTick()
  selectedNode()?.scrollIntoView({ block: 'nearest', inline: 'nearest' })
}

function openBasis({ index, trigger }) {
  selected.value = index
  detail.value = { trigger }
}

function openDetail({ doc, line, trigger }) {
  // 查阅详情不改变列表原有的退库单折叠状态。
  selected.value = line.index
  detail.value = { doc, line, trigger }
}

function nextDetail() {
  if (!hasNextIssue.value) return
  if (!detail.value.line) return openBasis(nextMaterial.value)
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
.comparison { padding: 0 12px 12px; color: var(--ink); container-type: inline-size; }
.compare-tools, .issue-tools { display: flex; align-items: center; flex-wrap: wrap; gap: 6px 10px; }
.compare-tools { padding: 10px 0; }
.compare-tools :deep(.el-radio-group) { --el-color-primary: var(--brand); }
.compare-tools :deep(.el-radio-button__inner) { display: inline-flex; align-items: center; gap: 5px; min-height: 30px; }
.compare-tools :deep(.el-button) { --el-button-text-color: #155bbd; min-height: 30px; }
.compare-tools :deep(.el-checkbox) { --el-checkbox-text-color: #516681; margin-right: 0; }
.help, .basis-btn {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  min-height: 30px;
  border: 0;
  border-radius: 4px;
  background: none;
  color: #155bbd;
  cursor: pointer;
  font: inherit;
  font-size: 12px;
  padding: 0 3px;
}
.help { font-size: 16px; color: #667e99; }
.help:hover, .basis-btn:hover { background: #edf5ff; color: var(--brand); }
.basis-btn :deep(.material-mark) { min-width: 19px; height: 19px; font-size: 11px; border-radius: 4px; }
.issue-tools { margin-left: auto; }
.unit { color: #516681; font-size: 12px; }
@container (max-width: 705px) {
  .issue-tools { width: 100%; justify-content: space-between; }
  .basis-btn { margin-left: auto; }
}
@container (max-width: 620px) {
  .comparison { padding: 0 7px 8px; }
  .compare-tools { gap: 5px 7px; }
  .compare-tools :deep(.el-radio-button__inner) { padding-inline: 7px; }
}
@container (max-width: 390px) {
  .compare-tools :deep(.el-radio-button__inner .el-icon) { display: none; }
  .unit { margin-left: auto; }
  .basis-btn { margin-left: 0; }
}
</style>
