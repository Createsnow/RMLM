<script setup>
import { computed, ref, watch } from 'vue'
import { listErpDocs } from '../../apis/requisitions'
import { fmtQty, toMilli } from '../../disposalFlow'
import { availableLines, outstanding, pairFor, references, reviewPlan, safeMatches } from './matching'

const props = defineProps({
  req: { type: Object, required: true },
  selected: Array,
  ambiguous: Set,
  keyword: String,
  focusLine: Number,
  canSync: Boolean,
  syncing: Boolean
})
const emit = defineEmits(['close', 'apply', 'sync'])
const visible = ref(true)
const search = ref(props.keyword || '')
const page = ref(1)
const size = 40
const total = ref(0)
const loading = ref(false)
const failed = ref(false)
const retry = ref(0)
const docs = ref([])
const chosen = ref([...props.selected])
const targets = ref({})
const choices = computed(() => new Map(chosen.value.map(pair => [pair.erp_line_id, pair])))
const review = computed(() => reviewPlan(props.req, chosen.value))
const byCode = computed(() => {
  const map = new Map()
  props.req.items.forEach((item, index) => {
    if (!outstanding(item)) return
    if (!map.has(item.material_code)) map.set(item.material_code, [])
    map.get(item.material_code).push({ ...item, position: index + 1 })
  })
  return map
})

watch(search, () => { page.value = 1 })
watch([search, page, retry], ([keyword, num], previous, onCleanup) => {
  let stale = false
  loading.value = true
  failed.value = false
  docs.value = []
  const timer = setTimeout(async () => {
    try {
      const result = await listErpDocs({
        doc_types: 'LL,AB', unbound_only: true, exclude_cancelled: true, exclude_closed: true,
        material_codes: [...byCode.value.keys()],
        q: keyword, page: num, page_size: size, line_id: props.focusLine
      })
      if (stale) return
      docs.value = result.items
      total.value = result.total
    } catch {
      if (!stale) {
        failed.value = true
        total.value = 0
      }
    } finally {
      if (!stale) loading.value = false
    }
  }, previous.length && previous[0] !== keyword ? 250 : 0)
  onCleanup(() => {
    stale = true
    clearTimeout(timer)
  })
}, { immediate: true })

const documents = computed(() => {
  const list = docs.value.map(doc => {
    const lines = availableLines(doc).filter(line => byCode.value.has(line.material_code)
      && (!props.focusLine || line.id === props.focusLine))
    return { ...doc, lines, matched: references(doc, props.req) }
  })
  return list.filter(doc => doc.lines.length).sort((a, b) => Number(b.matched) - Number(a.matched))
})

function targetId(line) {
  const items = byCode.value.get(line.material_code)
  return targets.value[line.id] || choices.value.get(line.id)?.req_item_id || (items.length === 1 ? items[0].id : null)
}

function toggle(doc, line, checked) {
  chosen.value = chosen.value.filter(pair => pair.erp_line_id !== line.id)
  const itemId = targetId(line)
  if (checked && itemId) chosen.value.push(pairFor(doc, line, itemId))
}

function setTarget(doc, line, itemId) {
  targets.value[line.id] = itemId
  toggle(doc, line, true)
}

function selectDoc(doc) {
  const pairs = doc.lines.filter(line => !choices.value.has(line.id))
    .map(line => pairFor(doc, line, targetId(line)))
  for (const pair of safeMatches(props.req, pairs, props.ambiguous)) {
    const review = reviewPlan(props.req, [...chosen.value, pair])
    if (!review.extra && !review.error) chosen.value.push(pair)
  }
}
</script>

<template>
  <el-dialog v-model="visible" append-to-body width="min(760px, 94vw)" top="7vh"
    title="选择出库单与物料行"
    :close-on-click-modal="false" :close-on-press-escape="!syncing" :show-close="!syncing" @closed="emit('close')">
    <p v-if="focusLine">仅显示待办对应的出库行，请核对物料和数量。</p>
    <div v-else class="tools">
      <el-input class="grow" v-model="search" clearable prefix-icon="Search" :disabled="syncing"
        placeholder="搜索单号、备注、项目或物料" />
      <el-button v-if="canSync" :loading="syncing" :disabled="!search.trim()" @click="emit('sync', search.trim(), chosen)">
        按单号同步
      </el-button>
    </div>
    <div class="pool" v-loading="loading || syncing">
      <div v-if="failed" class="empty">
        出库单加载失败 <el-button link type="primary" @click="retry++">重新加载</el-button>
      </div>
      <div v-else-if="!loading && !documents.length" class="empty">
        没有找到与本申请物料一致的可绑定行
        <small v-if="canSync && !focusLine">如单据尚未同步，请输入完整的金蝶出库单号，再点击「按单号同步」。</small>
      </div>
      <article v-for="doc in documents" :key="doc.id">
        <header>
          <b>{{ doc.no }}</b>
          <span :class="{ warn: !doc.erp_approved }">{{ doc.erp_approved ? '已审核' : '未审核' }}</span>
          <span v-if="doc.matched" class="blue">备注匹配</span>
          <span class="doc-date">{{ doc.doc_date }}</span>
          <el-button v-if="doc.lines.length > 1" link type="primary" :disabled="syncing"
            @click="selectDoc(doc)">勾选明确匹配行</el-button>
          <small v-if="doc.remark">{{ doc.remark }}</small>
        </header>
        <div v-for="line in doc.lines" :key="line.id" class="material">
          <label class="line-check">
            <input type="checkbox" :checked="choices.has(line.id)" :disabled="!targetId(line) || syncing"
              @change="toggle(doc, line, $event.target.checked)" />
            <span>#{{ line.line_no }}</span>
            <span><b>{{ line.material }}</b><small>{{ line.material_code }} {{ line.spec }}</small></span>
          </label>
          <b>{{ fmtQty(line.qty) }} {{ line.unit }}</b>
          <el-select v-if="byCode.get(line.material_code).length > 1" :model-value="targetId(line)"
            placeholder="选择同物料明细" :disabled="syncing" style="width: 170px"
            @change="id => setTarget(doc, line, id)">
            <el-option v-for="item in byCode.get(line.material_code)" :key="item.id" :value="item.id"
              :label="'第 ' + item.position + ' 项 · 待开 ' + fmtQty(item.remaining_qty) + ' ' + item.unit" />
          </el-select>
          <span v-else>待开 {{ fmtQty(byCode.get(line.material_code)[0].remaining_qty) }} {{ line.unit }}</span>
        </div>
      </article>
    </div>
    <div class="tools">
      <el-pagination v-if="total > size" small layout="prev, pager, next" v-model:current-page="page"
        :total="total" :page-size="size" :pager-count="5" :disabled="syncing" />
    </div>
    <template #footer>
      <div class="tools">
        <span>已选 {{ chosen.length }} 行</span>
        <span class="grow warn">{{ review.error || (review.extra ? '超出申请量，在允许上限内' : '') }}</span>
        <el-button link :disabled="syncing || !chosen.length" @click="chosen = []">清空</el-button>
        <el-button type="primary" :disabled="syncing || !!review.error || !chosen.length" @click="emit('apply', chosen)">带入配单明细</el-button>
      </div>
    </template>
  </el-dialog>
</template>

<style scoped>
.pool { min-height: 120px; max-height: 52vh; margin: 10px 0; overflow: auto; color: #43536d; }
.pool b { color: #152b49; font-weight: 600; }
.pool small { display: block; color: #64748b; font-size: 12px; margin-top: 4px; overflow-wrap: anywhere; }
.blue { color: var(--el-color-primary); }
.warn { color: #b35606; }
.empty { padding: 44px 0; color: #64748b; text-align: center; }
.grow { flex: 1; min-width: 0; text-align: left; }
.material, .line-check, .tools, header { display: flex; gap: 12px; align-items: center; flex-wrap: wrap; }
.material, header { padding: 12px; border: none; border-bottom: 1px solid #e6ecf4; }
.material:hover { background: #f6f9ff; }
article { border-radius: 8px; border: 1px solid #e6ecf4; overflow: hidden; }
article + article { margin-top: 12px; }
article .material:last-child { border: none; }
header { background: #f4f7fc; font-size: 13px; row-gap: 2px; }
.doc-date { flex: 1 0 auto; white-space: nowrap; }
header small { flex-basis: 100%; }
.line-check { cursor: pointer; flex: 1 1 200px; flex-wrap: nowrap; overflow-wrap: anywhere; }
.line-check input { width: 16px; height: 16px; flex-shrink: 0; accent-color: var(--el-color-primary); }
.tools { justify-content: space-between; font-size: 13px; }
.tools .el-button + .el-button { margin: 0; }
@media (max-width: 640px) {
  .material, .tools { gap: 8px; padding: 8px 2px; font-size: 12px; }
  .material { padding: 10px; }
}
</style>
