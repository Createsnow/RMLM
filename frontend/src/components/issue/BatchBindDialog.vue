<script setup>
import { computed, ref, watch } from 'vue'
import { listErpDocs } from '../../apis/requisitions'
import { fmtQty, fromMilli, toMilli } from '../../disposalFlow'
import { availableLines, outstanding, pairFor, references, restoreManualRows, reviewPlan, safeMatches } from './matching'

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
const changed = ref(false)
const targets = ref({})
const choices = computed(() => new Map(chosen.value.map(pair => [pair.erp_line_id, pair])))
const review = computed(() => reviewPlan(props.req, chosen.value))
const items = computed(() => props.req.items.map((item, index) => ({ ...item, position: index + 1 })).filter(outstanding))
const byCode = computed(() => {
  const map = new Map()
  for (const item of items.value) {
    if (!map.has(item.material_code)) map.set(item.material_code, [])
    map.get(item.material_code).push(item)
  }
  return map
})
const summary = computed(() => items.value
  .filter(item => items.value.length === 1 || review.value.totals.has(item.id))
  .map(item => {
    const qty = review.value.totals.get(item.id) || 0
    return { item, qty: fromMilli(qty), left: fromMilli(toMilli(item.remaining_qty) - qty) }
  }))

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
      // 搜索、翻页后只复核本页出现的单据。其他页的选择保留到提交时由服务端复核。
      const ids = new Set(result.items.map(doc => doc.id))
      const previousRows = chosen.value.filter(row => ids.has(row.erp_doc_id))
      if (previousRows.length) {
        const restored = restoreManualRows(previousRows, result.items, props.req.items)
        const byId = new Map(restored.map(row => [row.erp_line_id, row]))
        if (restored.length !== previousRows.length) changed.value = true
        chosen.value = chosen.value.map(row => ids.has(row.erp_doc_id) ? byId.get(row.erp_line_id) : row).filter(Boolean)
      }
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
    const lines = availableLines(doc).filter(line => !props.focusLine || line.id === props.focusLine)
    const matching = lines.filter(line => byCode.value.has(line.material_code))
    const others = lines.filter(line => !byCode.value.has(line.material_code))
    return { ...doc, lines: matching, others, matched: references(doc, props.req) }
  })
  return list.filter(doc => doc.lines.length || doc.others.length).sort((a, b) => Number(b.matched) - Number(a.matched))
})

function targetId(line) {
  const items = byCode.value.get(line.material_code)
  const id = targets.value[line.id] || choices.value.get(line.id)?.req_item_id
  return items.length === 1 ? items[0].id : items.find(item => item.id === id)?.id
}

function toggle(doc, line, checked) {
  const itemId = targetId(line)
  chosen.value = chosen.value.filter(pair => pair.erp_line_id !== line.id)
  if (checked && itemId) chosen.value.push(pairFor(doc, line, itemId))
}

function setTarget(doc, line, itemId) {
  targets.value[line.id] = itemId
  toggle(doc, line, true)
}

function selectDoc(doc) {
  const pairs = doc.lines.filter(line => !choices.value.has(line.id))
    .map(line => pairFor(doc, line, targetId(line)))
  for (const pair of safeMatches(props.req, pairs, props.ambiguous, chosen.value)) {
    const review = reviewPlan(props.req, [...chosen.value, pair])
    if (!review.error) chosen.value.push(pair)
  }
}
</script>

<template>
  <el-dialog v-model="visible" append-to-body width="min(760px, 94vw)" top="7vh"
    title="选择出库单与物料行"
    :close-on-click-modal="false" :close-on-press-escape="!syncing" :show-close="!syncing" @closed="emit('close')">
    <section class="request">
      <div class="request-line">
        <strong>{{ req.no }}</strong>
        <span>{{ req.user }}</span>
        <span>{{ req.project_name }}<template v-if="req.project"> · {{ req.project }}</template></span>
      </div>
      <div class="request-items">
        <div v-for="item in items" :key="item.id" class="request-line">
          <span><template v-if="items.length > 1">#{{ item.position }}　</template><b>{{ item.material_code }}</b>　{{ item.material }}<template v-if="item.spec"> · {{ item.spec }}</template></span>
          <span class="request-qty">
            申请 {{ fmtQty(item.qty) }} {{ item.unit }}　已开 {{ fmtQty(item.issued_qty) }} {{ item.unit }}
            <strong>待开 {{ fmtQty(item.remaining_qty) }} {{ item.unit }}</strong>
          </span>
        </div>
      </div>
    </section>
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
          <small>{{ doc.remark ? '备注 ' + doc.remark : '未填写备注' }}</small>
        </header>
        <div v-for="line in doc.lines" :key="line.id" class="material" :class="{ selected: choices.has(line.id) }">
          <label class="line-check">
            <input type="checkbox" :checked="choices.has(line.id)" :disabled="!targetId(line) || syncing"
              @change="toggle(doc, line, $event.target.checked)" />
            <span>#{{ line.line_no }}</span>
            <span><b>{{ line.material_code }}</b>　{{ line.material }}
              <small>项目 {{ line.project_code || '—' }}<template v-if="line.spec">　·　{{ line.spec }}</template></small>
            </span>
          </label>
          <b>{{ fmtQty(line.qty) }} {{ line.unit }}</b>
          <el-select v-if="byCode.get(line.material_code).length > 1" :model-value="targetId(line)"
            placeholder="选择同物料明细" :disabled="syncing" style="width: 170px"
            @change="id => setTarget(doc, line, id)">
            <el-option v-for="item in byCode.get(line.material_code)" :key="item.id" :value="item.id"
              :label="'第 ' + item.position + ' 项 · 待开 ' + fmtQty(item.remaining_qty) + ' ' + item.unit" />
          </el-select>
          <span v-else-if="items.length > 1" class="target">申请项次 #{{ byCode.get(line.material_code)[0].position }}</span>
        </div>
        <details v-if="doc.others.length" :open="!doc.lines.length || doc.others.length === 1">
          <summary v-show="doc.lines.length && doc.others.length > 1">其他未绑行（{{ doc.others.length }}）</summary>
          <div v-for="line in doc.others" :key="line.id" class="material">
            <label class="line-check">
              <input type="checkbox" disabled />
              <span>#{{ line.line_no }}</span>
              <span>{{ line.material_code }}　{{ line.material }}
                <small class="danger">{{ req.items.some(item => item.material_code === line.material_code) ? '已开齐' : '物料编码不符，无法绑定' }}</small>
              </span>
            </label>
            <b>{{ fmtQty(line.qty) }} {{ line.unit }}</b>
          </div>
        </details>
      </article>
    </div>
    <div class="tools">
      <el-pagination v-if="total > size" small layout="prev, pager, next" v-model:current-page="page"
        :total="total" :page-size="size" :pager-count="5" :disabled="syncing" />
    </div>
    <template #footer>
      <div class="tools footer">
        <div class="grow" aria-live="polite">
          <div v-if="changed" class="warn">部分勾选行已变化或无法核实，请重新核对</div>
          <div class="totals">
            <div v-for="{ item, qty, left } in summary" :key="item.id" :class="{ danger: left < 0 }">
              <span v-if="items.length > 1">#{{ item.position }} {{ item.material_code }}　</span>
              <b>本次绑定　{{ qty }} / {{ fmtQty(item.remaining_qty) }} {{ item.unit }}</b>
              <span v-if="qty && left >= 0 && !review.error" class="ok">
                <template v-if="left">编码一致，可分批绑定，剩余 {{ left }} {{ item.unit }}</template>
                <template v-else>编码一致，本次可开齐</template>
              </span>
            </div>
          </div>
          <div v-if="review.error" class="danger">{{ review.error }}</div>
          <div v-else-if="!chosen.length" class="target">请选择出库行</div>
        </div>
        <el-button link :disabled="syncing || !chosen.length" @click="chosen = []">清空</el-button>
        <el-button type="primary" :disabled="syncing || loading || !!review.error || !chosen.length" @click="emit('apply', chosen)">
          带入配单明细{{ chosen.length ? ' ' + chosen.length + ' 行' : '' }}
        </el-button>
      </div>
    </template>
  </el-dialog>
</template>

<style scoped>
.request { background: #f3f7ff; color: #425470; font-size: 13px; padding: 10px 12px; border: 1px solid #d8e5f8; border-radius: 8px; margin-bottom: 12px; }
.request-line { display: flex; align-items: baseline; flex-wrap: wrap; gap: 4px 12px; overflow-wrap: anywhere; }
.request strong, .selected b { color: #1b65d4; }
.request-items, .totals { max-height: 14dvh; overflow: auto; font-variant-numeric: tabular-nums; }
.request-items .request-line { margin-top: 6px; }
.request-qty { margin-left: auto; }
.request-qty strong { margin-left: 12px; }
.pool { min-height: 120px; max-height: clamp(150px, 88dvh - 350px, 50dvh); margin: 10px 0; overflow: auto; color: #43536d; }
.pool b { color: #152b49; font-weight: 600; }
.pool small { display: block; color: #64748b; font-size: 12px; margin-top: 4px; overflow-wrap: anywhere; }
.pool .selected { background: #f3f7ff; }
.pool .selected > b { color: #1b65d4; }
.pool summary { cursor: pointer; font-size: 12px; color: #64748b; padding: 8px 12px; }
.pool details .line-check { cursor: default; }
.totals > div + div { margin-top: 4px; }
.footer { line-height: 1.6; overflow-wrap: anywhere; }
.ok { color: #117745; display: block; font-size: 12px; }
.target { font-size: 12px; color: #5d7088; }
.danger, .pool .danger { color: #b32f26; }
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
  .material, .tools, .request { gap: 8px; font-size: 12px; }
  .request { padding: 8px; margin-bottom: 8px; }
  .request-qty { margin-left: 0; }
  .line-check { flex-basis: 150px; }
  .footer { justify-content: flex-end; }
  .footer .grow { flex-basis: 100%; }
  .pool { max-height: clamp(150px, 90dvh - 410px, 42dvh); }
  .material { padding: 10px; }
}
</style>
