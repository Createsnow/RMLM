<script setup>
import { computed, onDeactivated, ref, shallowRef } from 'vue'
import { ElMessage } from 'element-plus'
import { api } from '../api'
import { listErpDocs } from '../apis/requisitions'
import { bestEventMatchTier, countMatchedEvents, docQtyStats, fmtQty, simulateAllocation, srcScopeMeta, toMilli } from '../disposalFlow'
import { hasPerm } from '../store'
import { copyText, dictName } from '../utils'
import ReceiveQueue from '../components/warehouse/ReceiveQueue.vue'

defineProps({ mode: { type: String, default: 'pending' } })
const emit = defineEmits(['mode', 'stats', 'changed', 'open-fetch', 'select'])
const rows = shallowRef([])
const docs = shallowRef([])
const loading = ref(false)
const failed = ref(false)
const allocating = ref(false)
const receiveQueue = ref(null)
const detail = ref(null)
const receipt = ref(null)
const query = ref('')
const filter = ref('ALL')
const checked = ref(new Set())
const pinnedId = ref(null)
const alsoReceive = ref(true)
const picking = ref(false)
const docQuery = ref('')
const includeHistory = ref(false)
const canAllocate = computed(() => hasPerm('disposal:allocate'))

const filters = [
  { value: 'ALL', label: '全部' },
  { value: 'GOOD', label: '良品' },
  { value: 'SCRAP', label: '报废' },
  { value: 'OVERDUE', label: '超期' }
]
const overdueCount = computed(() => rows.value.filter(e => e.overdue_diff).length)
const visible = computed(() => {
  const keyword = query.value.trim().toLowerCase()
  return rows.value.filter(e => {
    if (filter.value === 'OVERDUE' && !e.overdue_diff) return false
    if (['GOOD', 'SCRAP'].includes(filter.value) && e.return_kind !== filter.value) return false
    return !keyword || [e.material, e.material_code, e.spec, e.code, e.holder, e.source_doc, e.project_code, e.return_kind_name]
      .some(text => String(text || '').toLowerCase().includes(keyword))
  })
})
const selected = computed(() => rows.value.filter(e => checked.value.has(e.event_id)))
const selectedVisible = computed(() => visible.value.filter(e => checked.value.has(e.event_id)))
const hiddenCount = computed(() => selected.value.length - selectedVisible.value.length)
const all = computed(() => visible.value.length > 0 && selectedVisible.value.length === visible.value.length)

function selectRows(events) {
  checked.value = new Set(events.map(e => e.event_id))
}

function toggleAll(on) {
  for (const e of visible.value) {
    if (on) checked.value.add(e.event_id)
    else checked.value.delete(e.event_id)
  }
}

function resetFilters() {
  filter.value = 'ALL'
  query.value = ''
}

const waiting = computed(() => docs.value.filter(d => d.erp_approved && !d.received))
const unallocated = computed(() => docs.value.filter(d => d.allocState !== 'DONE'))
const managed = computed(() => unallocated.value.filter(d => !d.history_source_only))

// 自动推荐只看在管范围。弹窗搜索和历史源单开关仅影响候选列表，不改变试算中的单据。
function ranked(list) {
  const events = selected.value.length ? selected.value : rows.value
  return list.map(doc => ({ doc, ...countMatchedEvents(doc, events) }))
    .sort((a, b) => b.sourceMatched - a.sourceMatched || b.total - a.total ||
      Number(b.doc.erp_approved) - Number(a.doc.erp_approved) || b.doc.id - a.doc.id)
}
const candidates = computed(() => ranked(managed.value))
const options = computed(() => {
  const keyword = docQuery.value.trim().toLowerCase()
  const pool = includeHistory.value ? ranked(unallocated.value) : candidates.value
  return pool.filter(({ doc }) => doc.searchText.includes(keyword))
})
const doc = computed(() => pinnedId.value == null ? candidates.value[0]?.doc :
  unallocated.value.find(d => d.id === pinnedId.value))
const sameSource = computed(() => rows.value.filter(e => bestEventMatchTier(doc.value, e) <= 1))
const compatible = computed(() => rows.value.filter(e => bestEventMatchTier(doc.value, e) <= 2))
const sim = computed(() => simulateAllocation(doc.value, selected.value))
const tierNames = ['同源单行', '同源单号', '同料跨单', '不匹配']
const preview = e => sim.value.eventPreviews[e.event_id]
const canReceive = computed(() => hasPerm('wh:receive') && doc.value?.erp_approved && !doc.value.received)
const blocked = computed(() => {
  if (!canAllocate.value) return '当前仅可查看和试算'
  if (!doc.value) return '暂无待分摊退库单'
  if (doc.value.erp_cancel_status === 'B') return '退库单已作废，请更换单据'
  if (!doc.value.erp_approved) return '金蝶未审核，仅可试算'
  if (!selected.value.length) return '请勾选退库记录'
  if (!sim.value.allocCount) return '物料不匹配，请更换单据'
  return ''
})

function approvalStatus(d) {
  return d.erp_cancel_status === 'B' ? '已作废' : d.erp_approved ? '已审核' : d.erp_doc_status_name || '未审核'
}

function showDocs() {
  docQuery.value = ''
  includeHistory.value = !!doc.value?.history_source_only
  picking.value = true
}

function choose(d, fromDoc = false) {
  pinnedId.value = d.id
  picking.value = false
  if (fromDoc || !selected.value.length) {
    resetFilters()
    selectRows(sameSource.value.length ? sameSource.value : compatible.value)
  }
  emit('select')
  if (detail.value) detail.value.scrollTop = 0
}

function selectMatches(events) {
  // 锁定当前单据，避免勾选同源或同物料后重新排序而切换到另一张单。
  pinnedId.value = doc.value.id
  selectRows(events)
  emit('select')
}

async function copyRows() {
  const lines = selected.value.map(e => [
    e.material_code, e.material, fmtQty(e.rest) + e.unit, e.return_kind_name,
    e.source_doc && ('源单 ' + e.source_doc + (e.source_line_no ? ' #' + e.source_line_no : ''))
  ].filter(Boolean).join(' '))
  const ok = await copyText(lines.join('\n'))
  if (ok) ElMessage.success('已复制 ' + lines.length + ' 条退库开单明细')
  else ElMessage.warning('复制失败')
}

let version = 0
let initialized = false
async function loadDocs(request) {
  const result = new Map()
  for (let page = 1; request === version; page++) {
    const data = await listErpDocs({ doc_type: 'TL', biz_state: 'RETURN_WORK', page, page_size: 1000 })
    const items = Array.isArray(data) ? data : data.items
    for (const d of items) {
      const lines = d.lines || []
      const sources = d.src_bill_nos || []
      result.set(d.id, {
        ...d, lines,
        allocState: docQtyStats(d).allocState,
        sourceNos: sources.join('、') || '—',
        searchText: [d.no, d.remark, ...sources, ...lines.flatMap(l => [l.material_code, l.material, l.spec])].join(' ').toLowerCase()
      })
    }
    if (Array.isArray(data) || !items.length || page * (data.page_size || 1000) >= (data.total || 0)) break
  }
  return [...result.values()]
}

async function load() {
  const request = ++version
  loading.value = true
  try {
    const [pending, incoming] = await Promise.all([api.get('/api/returns/pending'), loadDocs(request)])
    if (request !== version) return
    failed.value = false
    rows.value = pending.filter(e => !e.reversed && toMilli(e.rest) > 0)
    docs.value = incoming
    const first = rows.value[0]
    if (!initialized && first) {
      selectRows(first.source_doc ? rows.value.filter(e => e.source_doc === first.source_doc) : [first])
    } else {
      selectRows(selected.value)
    }
    initialized = true
    if (pinnedId.value != null && !doc.value) pinnedId.value = null
    if (receipt.value && waiting.value.every(d => d.id !== receipt.value.id)) receipt.value.pendingReceive = false
    emit('stats', {
      unallocDocs: managed.value.length,
      pendingEvents: rows.value.length,
      pendingReceive: waiting.value.filter(d => !d.history_source_only).length
    })
  } catch {
    if (request === version) {
      failed.value = true
      picking.value = false
      emit('stats', {})
    }
  } finally {
    if (request === version) loading.value = false
  }
}

async function refreshAfterWrite() {
  await load()
  emit('changed')
}

async function allocate() {
  if (loading.value || failed.value || allocating.value || blocked.value) return
  const d = doc.value
  const wantReceive = canReceive.value && alsoReceive.value
  allocating.value = true
  try {
    const result = await api.post('/api/returns/allocate', {
      erp_doc_id: d.id,
      event_ids: selected.value.map(e => e.event_id)
    })
    let receivedNow = false
    if (wantReceive && result.allocations > 0) {
      try {
        await api.post('/api/erp/docs/' + d.id + '/receive', {}, { silent: true })
        receivedNow = true
      } catch {
        ElMessage.warning('核销已成功，实物收货未确认，请在「待收货」中核对')
      }
    }
    receipt.value = {
      id: d.id, no: d.no, count: result.allocations, sourceMatched: result.source_matched,
      leftover: result.leftover || [], receivedNow, pendingReceive: !d.received && !receivedNow
    }
    if (!result.allocations) ElMessage.warning('退库记录已变化，本次未产生核销，请重新核对')
    else if (!wantReceive || receivedNow) {
      ElMessage.success('已核销 ' + result.allocations + ' 笔' + (receivedNow ? '并确认实物收货' : ''))
    }
    checked.value.clear()
    pinnedId.value = null
    if (detail.value) detail.value.scrollTop = 0
    await refreshAfterWrite()
  } catch (error) {
    if (!error.status) ElMessage.error('核销结果暂时无法确认，请刷新后核对')
  } finally {
    allocating.value = false
  }
}

async function openReceiveQueue(id) {
  emit('mode', 'receive')
  if (!id) return
  if (!docs.value.some(d => d.id === id)) await load()
  if (failed.value) return
  const target = waiting.value.find(d => d.id === id)
  if (target) receiveQueue.value?.focus(target)
  else ElMessage.info('该退库单暂不需要确认收货')
}

async function focusDoc(id) {
  if (!docs.value.some(d => d.id === id)) await load()
  if (failed.value) return
  const target = unallocated.value.find(d => d.id === id)
  if (target && !target.history_source_only) {
    emit('mode', 'pending')
    choose(target, true)
  } else if (waiting.value.some(d => d.id === id)) {
    await openReceiveQueue(id)
  } else {
    ElMessage.info('该退库单暂无在管待办')
  }
}

onDeactivated(() => { picking.value = false })
defineExpose({ load, focusDoc, openReceiveQueue, showDocs })
</script>

<template>
  <div class="returns" v-loading="loading || allocating">
    <div v-if="failed" class="empty">
      <span v-if="receipt">最近一次核销 · {{ receipt.no }} 已核销 {{ receipt.count }} 笔</span>
      退库数据加载失败，请重新加载后核对。
      <button class="btn" @click="load">重新加载</button>
    </div>
    <div v-show="mode === 'pending' && !failed" class="split">
      <aside class="queue">
        <div class="tools">
          <label class="search">
            <el-icon><Search /></el-icon>
            <input type="search" v-model="query" aria-label="搜索待核销退库记录" placeholder="搜索物料、持有人、源出库单" />
          </label>
          <div class="filters">
            <button v-for="f in filters" :key="f.value" :class="{ on: filter === f.value }" :aria-pressed="filter === f.value"
              @click="filter = f.value">
              {{ f.label }}<template v-if="f.value === 'OVERDUE'"> {{ overdueCount }}</template>
            </button>
          </div>
        </div>
        <div class="all">
          <label class="check">
            <input type="checkbox" :checked="all" :disabled="!visible.length" :indeterminate="!all && !!selectedVisible.length"
              @change="toggleAll($event.target.checked)" />全选当前 {{ visible.length }} 条
          </label>
          <button v-if="selected.length" class="link" @click="checked.clear()">清空已选</button>
        </div>
        <div class="scroll">
          <label class="row event" :class="{ selected: checked.has(e.event_id) }" v-for="e in visible" :key="e.event_id">
            <input type="checkbox" v-model="checked" :value="e.event_id" />
            <span class="grow">
              <span class="line">
                <strong :title="[e.material, e.material_code, e.spec].filter(Boolean).join(' · ')">{{ e.material }}</strong>
                <span class="kind" :class="e.return_kind === 'SCRAP' ? 'warn' : 'ok'">{{ e.return_kind === 'SCRAP' ? '报废' : '良品' }}</span>
                <b class="num">{{ fmtQty(e.rest) }} {{ e.unit }}</b>
              </span>
              <span class="line">
                <span class="code" :title="e.source_doc || e.code">{{ e.source_doc || e.code }}<template v-if="e.source_line_no"> #{{ e.source_line_no }}</template></span>
                <span class="muted">{{ e.holder }}</span>
                <span v-if="e.overdue_diff" class="danger">超期</span>
              </span>
            </span>
          </label>
          <div v-if="!visible.length && !loading" class="empty">
            {{ rows.length ? '没有匹配的退库记录' : '暂无待核销记录' }}
            <button v-if="rows.length" class="link" @click="resetFilters">清空筛选</button>
          </div>
        </div>
        <footer class="compact-toolbar">
          <button class="primary" @click="emit('select')">查看试算（{{ selected.length }} 条）</button>
        </footer>
      </aside>

      <section class="detail">
        <div ref="detail" class="detail-scroll">
          <div class="title-row">
            <h2>核销明细</h2><span class="tag blue">已选 {{ selected.length }} 条</span>
            <div class="spacer"></div>
            <button class="link" @click="copyRows" :disabled="!selected.length">
              <el-icon :size="15"><CopyDocument /></el-icon>复制开单明细
            </button>
          </div>
          <div v-if="receipt" class="info receipt" :class="{ caution: receipt.leftover.length || receipt.pendingReceive }" role="status">
            <div class="grow">
              <b>{{ receipt.no }}</b> 已核销 {{ receipt.count }} 笔，同源 {{ receipt.sourceMatched }} 笔
              <template v-if="receipt.receivedNow"> · 已确认实物收货</template>
              <template v-else-if="receipt.pendingReceive"> · 实物待收
                <button v-if="hasPerm('wh:receive')" class="link" @click="openReceiveQueue(receipt.id)">去确认</button>
              </template>
              <small v-if="receipt.leftover.length">
                剩余待摊 {{ receipt.leftover.map(l => '第' + l.line_no + '行 ' + fmtQty(l.unallocated)).join('，') }}
                <router-link v-if="hasPerm('recon:view')" class="link" to="/recon">查看对账差异</router-link>
              </small>
            </div>
            <button class="icon" aria-label="关闭核销回执" @click="receipt = null"><el-icon><Close /></el-icon></button>
          </div>
          <div v-if="hiddenCount" class="info caution" role="status">
            <span>有 {{ hiddenCount }} 条已选记录在筛选范围外，仍参与本次试算和复制。</span>
            <button class="link" @click="selectRows(selectedVisible)">移除这些记录</button>
          </div>
          <div v-if="doc" class="suggest" :class="{ caution: !doc.erp_approved }">
            <span class="symbol"><el-icon :size="21"><Document /></el-icon></span>
            <div class="grow">
              <div class="line">
                <b>{{ pinnedId ? '指定退库单' : '推荐退库单' }}</b>
                <router-link v-if="hasPerm('erp:view')" :to="{ path: '/erp', query: { q: doc.no, exact: '1' } }">
                  <b class="bill">{{ doc.no }}</b>
                </router-link>
                <b v-else class="bill">{{ doc.no }}</b>
                <span v-if="doc.erp_approved" class="verified"><el-icon :size="14"><CircleCheck /></el-icon>已审核</span>
                <span v-else class="warn">{{ approvalStatus(doc) }}</span>
                <span v-if="doc.history_source_only || doc.src_scope === 'MIXED'" class="tag warn">{{ srcScopeMeta(doc).label }}</span>
              </div>
              <small>
                源出库单 {{ doc.sourceNos }}　·　{{ doc.lines.length }} 行物料　·　
                <button v-if="canReceive" class="link" @click="openReceiveQueue(doc.id)">实物待收</button>
                <template v-else>{{ doc.received ? '实物已收' : '实物待收' }}</template>
              </small>
            </div>
            <button class="link" @click="showDocs"><el-icon :size="15"><Switch /></el-icon>更换单据</button>
          </div>
          <div v-if="doc" class="line picks">
            <button v-if="pinnedId" class="link" @click="pinnedId = null">恢复自动推荐</button>
            <div class="spacer"></div>
            <button class="link" :disabled="!sameSource.length" @click="selectMatches(sameSource)">选同源记录 ({{ sameSource.length }})</button>
            <button class="link" :disabled="!compatible.length" @click="selectMatches(compatible)">选同物料 ({{ compatible.length }})</button>
          </div>
          <div v-else-if="!loading" class="info missing">
            暂无在管待分摊退库单。
            <button class="link" @click="emit('open-fetch')">按单号查找</button>
            <router-link v-if="hasPerm('erp:view')" class="link" to="/erp?doc_type=TL">查看金蝶单据</router-link>
          </div>

          <div v-if="doc || selected.length" class="line sub">
            <h3>{{ doc ? '分摊试算' : '已选退库明细' }}</h3><div class="spacer"></div>
            <span v-if="doc" class="muted">同源优先，同级按登记时间分摊</span>
          </div>
          <table v-if="selected.length" class="trial">
            <thead>
              <tr>
                <th>退库物料 / 源单</th><th>类型</th><th class="num">待核销</th>
                <template v-if="doc"><th class="num">本次核销</th><th class="num">余量</th><th class="result">匹配结果</th></template>
                <th aria-label="移出选择"></th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="e in selected" :key="e.event_id">
                <td>
                  <b :title="[e.material_code, e.spec].filter(Boolean).join(' · ')">{{ e.material }}</b>
                  <small>{{ e.source_doc || '无源单' }}<template v-if="e.source_line_no"> #{{ e.source_line_no }}</template> · {{ e.holder || '—' }}</small>
                  <small>
                    <router-link :to="'/line/' + e.line_id" :title="e.created_at">{{ e.code }}</router-link>
                    <template v-if="e.scrap_reason"> · {{ dictName('SCRAP_REASON', e.scrap_reason) }}</template>
                  </small>
                </td>
                <td>{{ e.return_kind === 'SCRAP' ? '报废' : '良品' }}</td>
                <td class="num">{{ fmtQty(e.rest) }} {{ e.unit }}</td>
                <template v-if="doc">
                  <td class="num blue"><b>{{ preview(e).willAlloc }} {{ e.unit }}</b></td>
                  <td class="num" :class="{ warn: preview(e).after }">{{ preview(e).after }} {{ e.unit }}</td>
                  <td class="result">
                    <span class="status" :class="preview(e).tier < 2 ? 'ok' : 'warn'">
                      <el-icon :size="15"><CircleCheck v-if="preview(e).tier < 2" /><Warning v-else /></el-icon>
                      {{ tierNames[preview(e).tier] }}
                    </span>
                  </td>
                </template>
                <td class="remove">
                  <button class="icon" title="移出已选" :aria-label="'移出 ' + e.material" @click="checked.delete(e.event_id)">
                    <el-icon><Close /></el-icon>
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
          <div v-else-if="doc" class="empty">{{ rows.length ? '请勾选退库记录，或选择同源记录试算。' : '暂无待核销记录' }}</div>
          <div v-if="sim.crossDoc || sim.unmatchedSelected.length" class="info caution">
            {{ sim.crossDoc ? '包含不同源出库单，请核对跨单分摊。' : '' }}
            {{ sim.unmatchedSelected.length ? sim.unmatchedSelected.length + ' 条物料不匹配，本次不会核销。' : '' }}
          </div>
          <details v-if="doc" class="bill-details" :key="doc.id" :open="!!sim.leftoverLines.length">
            <summary>
              退库单明细 · {{ doc.lines.length }} 行
              <span :class="sim.leftoverLines.length ? 'warn' : 'ok'">
                {{ sim.leftoverLines.length ? '试算后 ' + sim.leftoverLines.length + ' 行仍有余量' : '本次可全部分摊' }}
              </span>
            </summary>
            <div class="line" v-for="l in doc.lines" :key="l.id">
              <span class="muted">#{{ l.line_no }}</span>
              <div class="grow">
                {{ l.material }} · {{ l.material_code }}
                <small v-if="l.src_bill_no">
                  <router-link v-if="hasPerm('erp:view')" :to="{ path: '/erp', query: { q: l.src_bill_no, exact: '1' } }">{{ l.src_bill_no }}</router-link>
                  <template v-else>{{ l.src_bill_no }}</template>
                  <template v-if="l.src_line_no"> #{{ l.src_line_no }}</template>
                </small>
              </div>
              <span>待摊 {{ sim.linePreviews[l.id].before }} {{ l.unit }}</span>
              <span>剩余 {{ sim.linePreviews[l.id].after }} {{ l.unit }}</span>
            </div>
          </details>
        </div>
        <footer class="action">
          <span v-if="blocked" class="warn">{{ blocked }}</span>
          <span v-else>本次核销 <strong class="blue">{{ sim.allocCount }}</strong> 笔</span>
          <div class="spacer"></div>
          <template v-if="canAllocate">
            <label class="check" v-if="canReceive"><input type="checkbox" v-model="alsoReceive" />同时确认整单实物已收</label>
            <button class="primary" :disabled="!!blocked || allocating || loading" @click="allocate">
              <el-icon :size="17"><Check /></el-icon>{{ alsoReceive && canReceive ? '核销并确认收货' : '仅确认核销' }}
            </button>
          </template>
        </footer>
      </section>
    </div>

    <ReceiveQueue v-show="mode === 'receive' && !failed" ref="receiveQueue" :docs="waiting"
      :active="mode === 'receive' && !failed" :loading="loading || allocating" @received="refreshAfterWrite" />

    <el-dialog v-model="picking" append-to-body title="选择待分摊退库单" width="min(610px, 94vw)" top="8vh">
      <div class="pick-search">
        <el-input v-model="docQuery" clearable placeholder="搜索单号、源单号、物料或备注" aria-label="搜索待分摊退库单" />
        <el-checkbox v-model="includeHistory">包含历史源单</el-checkbox>
      </div>
      <div class="options" v-loading="loading">
        <button v-for="{ doc: d, sourceMatched, total } in options" :key="d.id" :class="{ current: doc?.id === d.id }"
          :disabled="loading || allocating" @click="choose(d)">
          <span>
            <b>{{ d.no }}</b> <small v-if="d.history_source_only">历史源单</small>
            <small>源单 {{ d.sourceNos }} · {{ d.lines.length }} 行 · {{ d.doc_date }}</small>
          </span>
          <span :class="{ matched: sourceMatched, partial: !sourceMatched && total }">
            {{ sourceMatched ? '同源 ' + sourceMatched + ' 条' : total ? '同物料 ' + total + ' 条' : '未匹配' }}
          </span>
          <span>{{ approvalStatus(d) }}</span>
          <el-icon><ArrowRight /></el-icon>
        </button>
        <el-empty v-if="!options.length && !loading" description="未找到可分摊的退库单" :image-size="64" />
      </div>
      <template #footer>
        <el-button @click="picking = false">取消</el-button>
        <el-button type="primary" plain @click="picking = false; emit('open-fetch', docQuery)">按单号查找</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.returns { flex: 1; display: flex; flex-direction: column; min-width: 0; min-height: 0; }
.all { display: flex; justify-content: space-between; align-items: center; padding: 10px 18px 10px 21px; border-bottom: 1px solid var(--line); background: #fafbfd; }
.event { display: flex; align-items: center; gap: 12px; }
.event strong, .event .line + .line .code { flex: 0 1 auto; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.event .kind { font-size: 12px; padding: 1px 5px; border-radius: 4px; flex: none; }
.kind.ok { background: #e6f6ef; }
.kind.warn { background: #fff4df; }
.event .num { margin-left: auto; }
.event .line + .line { justify-content: flex-start; gap: 12px; font-size: 12px; white-space: nowrap; }
.event .muted { overflow: hidden; text-overflow: ellipsis; }
.detail { min-width: 0; }
.receipt, .missing, .picks { flex-wrap: wrap; }
.suggest small, .receipt, .trial td:first-child, .bill-details .grow { overflow-wrap: anywhere; }
.picks { margin: 13px 0 21px; gap: 20px; }
.sub { margin: 18px 0 12px; }
.sub .muted { font-size: 12px; }
.trial .result { padding-left: 12px; width: auto; }
.trial td + td { white-space: nowrap; }
.trial .remove { padding-inline: 0; width: 24px; }
.remove button { width: 24px; height: 24px; }
.bill-details { border: 1px solid var(--line); margin-top: 18px; border-radius: 8px; font-size: 13px; }
summary { cursor: pointer; padding: 14px; background: #f8fafd; border-radius: 8px; }
summary span { float: right; }
.bill-details .line { padding: 11px 15px; border-top: 1px solid var(--line); flex-wrap: wrap; }
.pick-search { display: flex; align-items: center; gap: 12px; margin-bottom: 12px; }
.options { display: grid; gap: 9px; min-height: 70px; max-height: 54vh; overflow: auto; }
.options button {
  display: flex; align-items: center; cursor: pointer; background: white; color: var(--ink2);
  padding: 12px 14px; border: 1px solid var(--line); border-radius: 8px; text-align: left;
  gap: 12px; font-size: 13px; white-space: nowrap;
}
.options button.current, .options button:hover { border-color: #97baf1; background: var(--brand-soft); }
.options button span:first-child { flex: 1; overflow-wrap: anywhere; white-space: normal; }
.options b { color: var(--ink); font-size: 14px; }
.options small { font-size: 12px; }
.options small:last-child { display: block; margin-top: 5px; }
.options .matched { color: var(--ok); }
.options .partial { color: var(--warn); }
@container warehouse (max-width: 660px) {
  .bill-details summary { padding: 9px; font-size: 12px; }
  .bill-details .line { padding-inline: 9px; }
  .bill-details .grow { min-width: 90px; }
}
@media (max-width: 480px) {
  .options button { gap: 6px; padding: 10px 8px; flex-wrap: wrap; font-size: 12px; }
  .options button span:first-child { flex-basis: 100%; }
}
</style>
