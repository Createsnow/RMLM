<template>
  <div v-if="open" ref="panel" class="comparison">
    <div class="compare-tools">
      <el-radio-group v-model="view" size="small" aria-label="单据对照方式">
        <el-radio-button value="map"><el-icon><Connection /></el-icon> 双单连线</el-radio-button>
        <el-radio-button value="table"><el-icon><Grid /></el-icon> 逐行对照</el-radio-button>
        <el-radio-button value="review"><el-icon><Finished /></el-icon> 逐料复核</el-radio-button>
      </el-radio-group>
      <span v-if="view === 'map'" class="help">点字母选物料，点名称复核，点退库行看分录</span>
      <el-switch v-if="view === 'table'" v-model="compact" size="small" active-text="按物料汇总" />
      <div class="issue-tools">
        <el-checkbox v-model="onlyIssues" size="small" :disabled="!data.issues.length">
          仅看异常物料（{{ data.issues.length }}）
        </el-checkbox>
        <el-button size="small" plain type="primary" :disabled="!data.issues.length" @click="nextIssue">
          下一项异常 <el-icon><ArrowRight /></el-icon>
        </el-button>
      </div>
    </div>
    <ReconReview v-if="view === 'review'" v-bind="common" :seen="seen"
      @mark="mark" @select="select" @open-material="emit('open-material', $event)">
      <ReconProof v-bind="active" :row="row" :groups="data.groups" review
        @open-material="emit('open-material', $event)" />
    </ReconReview>
    <template v-else>
      <ReconConnections v-if="view === 'map'" v-bind="common"
        @select="select" @review="review" @open-material="emit('open-material', $event)" />
      <ReconPairs v-else v-bind="common" :compact="compact"
        @select="select" @review="review" @open-material="emit('open-material', $event)" />
      <ReconProof v-bind="active" :row="row" :groups="data.groups" @review="review(active.index)"
        @open-material="emit('open-material', $event)" />
    </template>
  </div>
</template>

<script setup>
import { computed, nextTick, ref, watch } from 'vue'
import { Grid } from '@element-plus/icons-vue'
import ReconConnections from './ReconConnections.vue'
import ReconPairs from './ReconPairs.vue'
import ReconReview from './ReconReview.vue'
import ReconProof from './ReconProof.vue'
import { comparisonData } from '../../utils/reconCompare'

const props = defineProps({ row: { type: Object, required: true }, open: Boolean })
const emit = defineEmits(['open-material'])
const panel = ref(null)
const view = ref('map')
const compact = ref(false)
const onlyIssues = ref(false)
const seen = ref(new Set())
const selected = ref(null)
const data = computed(() => comparisonData(props.row, onlyIssues.value))
const active = computed(() => data.value.items.find(item => item.index === selected.value)
  || data.value.issues[0] || data.value.items[0])
const common = computed(() => ({
  row: props.row, items: data.value.items, groups: data.value.groups, activeIndex: active.value.index
}))

// 收起单据时只卸载明细，保留浏览进度。重新拉取结果后下标可能改变，已看标记不能沿用。
watch(() => props.row, (row, before) => {
  const id = before.materials[selected.value]?.material_id
  selected.value = id ? row.materials.findIndex(m => m.material_id === id) : null
  seen.value.clear()
  if (onlyIssues.value && !data.value.issues.length) onlyIssues.value = false
})

function select(index) {
  selected.value = index
}

function mark(index) {
  if (seen.value.has(index)) seen.value.delete(index)
  else seen.value.add(index)
}

async function review(index) {
  select(index)
  view.value = 'review'
  await nextTick()
  panel.value?.scrollIntoView({ block: 'nearest' })
}

async function nextIssue() {
  const { issues } = data.value
  if (!issues.length) return
  select((issues.find(item => item.index > active.value.index) || issues[0]).index)
  await nextTick()
  panel.value?.querySelector('[data-material-index="' + active.value.index + '"]')?.scrollIntoView({ block: 'nearest' })
}
</script>

<style scoped>
.comparison { border-top: 1px solid var(--line); padding: 0 14px 12px; }
.compare-tools, .issue-tools { display: flex; align-items: center; flex-wrap: wrap; gap: 6px 14px; }
.compare-tools { padding: 11px 0; justify-content: space-between; }
.compare-tools :deep(.el-radio-group) { --el-color-primary: var(--brand); }
.compare-tools :deep(.el-radio-button__inner) { display: inline-flex; align-items: center; gap: 5px; min-height: 30px; }
.compare-tools :deep(.el-button) { --el-button-text-color: #155bbd; min-height: 30px; }
.compare-tools :deep(.el-checkbox) { --el-checkbox-text-color: #516681; }
.issue-tools { margin-left: auto; }
.help { color: #516681; margin-left: auto; }
@container (max-width: 940px) {
  .help { display: none; }
}
@container (max-width: 660px) {
  .comparison { padding: 0 8px 8px; }
  .compare-tools :deep(.el-radio-button__inner) { padding-inline: 7px; }
  .issue-tools { margin-left: 0; width: 100%; justify-content: space-between; }
}
</style>
