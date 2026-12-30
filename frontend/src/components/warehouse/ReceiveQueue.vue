<script setup>
import { computed, onBeforeUnmount, onDeactivated, ref, shallowRef, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { api } from '../../api'
import { listErpDocs } from '../../apis/requisitions'
import { fmtQty, fromMilli, toMilli } from '../../disposalFlow'
import { normalizeReturnDoc } from './returnWork'
import { receiptNotice } from './receiveResult'
import { hasPerm } from '../../store'

const PAGE_SIZE = 50
const props = defineProps({
  docs: { type: Array, required: true },
  active: Boolean,
  loading: Boolean,
  refreshToken: { type: Number, default: 0 }
})
const emit = defineEmits(['received'])
const canReceive = computed(() => hasPerm('wh:receive'))
const query = ref('')
const includeHistory = ref(false)
const page = ref(1)
const checked = ref(new Set())
const expanded = ref(null)
const confirming = shallowRef([])
const submitting = ref(false)
const serverDocs = shallowRef([])
const serverTotal = ref(0)
const serverLoading = ref(false)
const serverFailed = ref(false)
const states = {
  DONE: { label: '已核销', color: 'ok' },
  PARTIAL: { label: '部分核销', color: 'warn' },
  NONE: { label: '待核销', color: 'muted' }
}

const managedFiltered = computed(() => {
  const keyword = query.value.trim().toLowerCase()
  return props.docs.filter(d => d.searchText.includes(keyword))
})
const totalCount = computed(() => includeHistory.value ? serverTotal.value : managedFiltered.value.length)
const totalPages = computed(() => Math.max(1, Math.ceil(totalCount.value / PAGE_SIZE)))
const showPager = computed(() => totalCount.value > PAGE_SIZE)
const shown = computed(() => {
  if (includeHistory.value) return serverDocs.value
  const start = (page.value - 1) * PAGE_SIZE
  return managedFiltered.value.slice(start, start + PAGE_SIZE)
})
const rangeStart = computed(() => shown.value.length ? (page.value - 1) * PAGE_SIZE + 1 : 0)
const rangeEnd = computed(() => shown.value.length ? rangeStart.value + shown.value.length - 1 : 0)
const busy = computed(() => props.loading || serverLoading.value)
const selected = computed(() => shown.value.filter(d => checked.value.has(d.id)))
const all = computed(() => shown.value.length > 0 && selected.value.length === shown.value.length)

let serverSeq = 0
let searchTimer = null
let lastFetchedQuery = null
function clearSearchTimer() {
  if (searchTimer) {
    clearTimeout(searchTimer)
    searchTimer = null
  }
}

async function fetchServerPage(targetPage = page.value) {
  clearSearchTimer()
  const seq = ++serverSeq
  const kw = query.value.trim()
  lastFetchedQuery = kw
  serverLoading.value = true
  serverFailed.value = false
  try {
    const data = await listErpDocs({
      doc_type: 'TL',
      biz_state: 'PENDING_RECEIVE',
      compact: true,
      q: kw,
      page: targetPage,
      page_size: PAGE_SIZE
    })
    if (seq !== serverSeq) return
    const items = (Array.isArray(data) ? data : (data?.items || [])).map(normalizeReturnDoc)
    const total = Array.isArray(data) ? items.length : Number(data?.total || 0)
    if (!items.length && total > 0 && targetPage > 1) {
      page.value = Math.max(1, Math.ceil(total / PAGE_SIZE))
      return await fetchServerPage(page.value)
    }
    serverDocs.value = items
    serverTotal.value = total
  } catch {
    if (seq === serverSeq) serverFailed.value = true
  } finally {
    if (seq === serverSeq) serverLoading.value = false
  }
}

function goPage(nextPage) {
  const clamped = Math.min(Math.max(1, nextPage), totalPages.value)
  if (clamped === page.value) return
  checked.value.clear()
  page.value = clamped
  if (includeHistory.value) fetchServerPage(clamped)
}

watch(totalPages, maxPage => {
  if (!includeHistory.value && page.value > maxPage) page.value = maxPage
})

watch(includeHistory, on => {
  clearSearchTimer()
  page.value = 1
  checked.value.clear()
  serverFailed.value = false
  if (on) fetchServerPage(1)
})

watch(query, () => {
  clearSearchTimer()
  page.value = 1
  checked.value.clear()
  if (includeHistory.value && query.value.trim() !== lastFetchedQuery) {
    searchTimer = setTimeout(() => {
      searchTimer = null
      if (includeHistory.value && query.value.trim() !== lastFetchedQuery) fetchServerPage(1)
    }, 250)
  }
})

watch(() => props.refreshToken, () => {
  if (includeHistory.value && props.active) fetchServerPage(page.value)
})

// 收货对整张单据生效。搜索、翻页或切换范围后，不保留已不可见的勾选。
watch(shown, list => {
  const visible = new Set(list.map(d => d.id))
  checked.value = new Set([...checked.value].filter(id => visible.has(id)))
  if (!visible.has(expanded.value)) expanded.value = list[0]?.id
  if (!submitting.value && confirming.value.some(d => !list.includes(d))) {
    confirming.value = []
    ElMessage.warning('待收单据已更新，请重新核对实物')
  }
}, { immediate: true })

watch(() => props.active, active => {
  if (!active) {
    clearSearchTimer()
    checked.value.clear()
    confirming.value = []
  } else if (includeHistory.value) {
    fetchServerPage(page.value)
  }
})
onDeactivated(() => { clearSearchTimer(); confirming.value = [] })
onBeforeUnmount(clearSearchTimer)

function focus(doc) {
  clearSearchTimer()
  checked.value.clear()
  confirming.value = []
  page.value = 1
  query.value = doc.no
  expanded.value = doc.id
  // 按单号直达时，默认队列以外的单据仍可从完整列表定位。
  if (!props.docs.some(d => d.id === doc.id)) {
    serverDocs.value = [doc]
    serverTotal.value = 1
    if (!includeHistory.value) includeHistory.value = true
    else fetchServerPage(1)
  } else {
    includeHistory.value = false
  }
}

function reset() {
  clearSearchTimer()
  checked.value.clear()
  confirming.value = []
  query.value = ''
  page.value = 1
  includeHistory.value = false
  expanded.value = shown.value[0]?.id
}

function allocated(line) {
  return line.allocated_qty != null
    ? fmtQty(line.allocated_qty)
    : fromMilli(Math.max(0, toMilli(line.qty) - toMilli(line.unallocated_qty ?? line.qty)))
}

async function receive() {
  const docs = confirming.value
  if (!canReceive.value || busy.value || submitting.value || !docs.length) return
  if (docs.some(d => !shown.value.includes(d) || !d.erp_approved || d.received)) {
    confirming.value = []
    ElMessage.warning('待收单据已更新，请重新核对实物')
    return
  }
  submitting.value = true
  try {
    const received = docs.length === 1
      ? [await api.post('/api/erp/docs/' + docs[0].id + '/receive')]
      : (await api.post('/api/erp/docs/receive-batch', { doc_ids: docs.map(d => d.id) })).docs
    const notice = receiptNotice(received)
    if (notice) ElMessage.info(notice)
    else ElMessage.success('已确认 ' + (docs.length === 1 ? docs[0].no : docs.length + ' 张退库单') + ' 实物收货')
    confirming.value = []
    docs.forEach(d => checked.value.delete(d.id))
    if (docs.some(d => d.no === query.value.trim())) query.value = ''
    if (includeHistory.value) await fetchServerPage(page.value)
    emit('received', docs.map(d => d.id))
  } catch (error) {
    // 接口已提示业务错误，保留原勾选便于核对后重试。
    if (!error.status) ElMessage.error('收货结果暂时无法确认，请刷新后核对')
  } finally {
    submitting.value = false
  }
}
defineExpose({ focus, reset })
</script>

<template>
  <section class="receive">
    <div class="toolbar">
      <h2>待收退库单</h2>
      <span class="muted">共 {{ totalCount }} 张</span>
      <div class="spacer"></div>
      <label class="check"><input type="checkbox" v-model="includeHistory" />包含历史源单及未关联申请的退库单</label>
      <label class="search">
        <el-icon><Search /></el-icon>
        <input type="search" aria-label="搜索待收退库单" v-model="query" placeholder="搜索退库单号、源出库单或物料" />
      </label>
    </div>
    <div class="scroll" v-loading="serverLoading">
      <div v-if="includeHistory && serverFailed" class="empty">
        待收退库单加载失败，请重试。
        <button class="btn" @click="fetchServerPage(page)">重新加载</button>
      </div>
      <table v-else-if="shown.length">
        <thead>
          <tr>
            <th class="tick">
              <input v-if="canReceive" type="checkbox" :aria-label="showPager ? '全选当前页退库单' : '全选当前退库单'" :checked="all"
                :indeterminate="!!selected.length && !all"
                @change="checked = new Set($event.target.checked ? shown.map(d => d.id) : [])" />
            </th>
            <th>金蝶退库单号</th><th>单据日期</th><th>源出库单</th><th>物料明细</th><th>核销进度</th><th class="end">操作</th>
          </tr>
        </thead>
        <tbody v-for="d in shown" :key="d.id">
          <tr class="doc" :class="{ chosen: checked.has(d.id), open: expanded === d.id }"
            @click="expanded = expanded === d.id ? null : d.id">
            <td class="tick" @click.stop>
              <input v-if="canReceive" type="checkbox" v-model="checked" :value="d.id" :aria-label="'选择 ' + d.no" />
            </td>
            <td>
              <button class="expander" :aria-expanded="expanded === d.id" :title="expanded === d.id ? '收起明细' : '展开明细'">
                <el-icon :size="15"><ArrowDown v-if="expanded === d.id" /><ArrowRight v-else /></el-icon>{{ d.no }}
              </button>
            </td>
            <td>{{ d.doc_date }}</td>
            <td>
              <span class="clip" :title="d.sourceNos">{{ d.sourceNos }}</span>
              <span v-if="d.history_source_only" class="tag muted">历史</span>
            </td>
            <td>
              <span class="clip" :title="d.lines[0]?.material">{{ d.lines[0]?.material || '—' }}</span>
              <template v-if="d.lines.length > 1"> 等 {{ d.lines.length }} 行</template>
            </td>
            <td>
              <span class="status" :class="states[d.allocState].color"><i class="dot"></i>{{ states[d.allocState].label }}</span>
            </td>
            <td class="end" @click.stop>
              <button v-if="canReceive" class="link" :disabled="busy || submitting" @click="confirming = [d]">确认收货</button>
              <router-link v-else-if="hasPerm('erp:view')" class="link" :to="{ path: '/erp', query: { q: d.no, exact: '1' } }">查看单据</router-link>
              <span v-else class="muted">只读</span>
            </td>
          </tr>
          <tr v-if="expanded === d.id">
            <td colspan="7" class="lines">
              <div class="line source">
                <span>源出库单 {{ d.sourceNos }}</span>
                <span v-if="d.history_source_only">历史源单</span>
                <div class="spacer"></div>
                <router-link v-if="hasPerm('erp:view')" class="link" :to="{ path: '/erp', query: { q: d.no, exact: '1' } }">查看金蝶单据</router-link>
              </div>
              <div class="item" v-for="l in d.lines" :key="l.id">
                <b>{{ l.material }}</b>
                <span class="muted">{{ l.material_code }}<template v-if="l.spec"> · {{ l.spec }}</template></span>
                <span>应收 <b>{{ fmtQty(l.qty) }} {{ l.unit }}</b></span>
                <span :class="toMilli(l.unallocated_qty ?? l.qty) > 0 ? 'muted' : 'ok'">
                  已核销 {{ allocated(l) }} / {{ fmtQty(l.qty) }} {{ l.unit }}
                </span>
              </div>
              <div v-if="!d.lines.length" class="muted">暂无物料明细</div>
            </td>
          </tr>
        </tbody>
      </table>
      <div v-else-if="!busy" class="empty">
        <el-icon :size="32"><Search v-if="query" /><Box v-else /></el-icon>
        {{ query ? '没有匹配的退库单' : includeHistory ? '暂无待收退库单' : '暂无已关联申请的待收退库单' }}
        <button v-if="query" class="link" @click="query = ''">清空搜索</button>
        <button v-else-if="!includeHistory" class="link" @click="includeHistory = true">查看全部待收退库单</button>
      </div>
    </div>
    <div v-if="showPager" class="pager">
      <span class="muted">显示第 {{ rangeStart }}–{{ rangeEnd }} 张，共 {{ totalCount }} 张（每页 {{ PAGE_SIZE }} 张）</span>
      <div class="spacer"></div>
      <button class="btn" :disabled="page <= 1 || busy" @click="goPage(page - 1)">上一页</button>
      <span class="page-num">{{ page }} / {{ totalPages }}</span>
      <button class="btn" :disabled="page >= totalPages || busy" @click="goPage(page + 1)">下一页</button>
    </div>
    <footer v-if="canReceive" class="action">
      <span>已选 <strong class="blue">{{ selected.length }}</strong> 张</span>
      <button v-if="selected.length" class="link" @click="checked.clear()">清空已选</button>
      <span v-else class="muted summary">仅显示金蝶已审核的退库单，收货不影响核销进度。</span>
      <div class="spacer"></div>
      <button class="primary" :disabled="!selected.length || busy || submitting" @click="confirming = selected.slice()">
        <el-icon :size="17"><Box /></el-icon>批量确认收货{{ selected.length ? ' (' + selected.length + ')' : '' }}
      </button>
    </footer>
    <el-dialog class="return-dialog" append-to-body width="min(580px, 94vw)" top="8vh" :model-value="!!confirming.length"
      :title="confirming.length > 1 ? '批量确认实物收货' : '确认实物收货'" :show-close="!submitting"
      :close-on-click-modal="!submitting" :close-on-press-escape="!submitting" @close="confirming = []">
      请核对以下 {{ confirming.length }} 张退库单，确认已收到整单实物。
      <div class="review">
        <article v-for="d in confirming" :key="d.id">
          <div><b>{{ d.no }}</b><span v-if="d.history_source_only">历史源单</span><span>源单 {{ d.sourceNos }}</span></div>
          <div v-for="l in d.lines" :key="l.id">
            <span>{{ l.material }} <small>{{ l.material_code }} {{ l.spec }}</small></span>
            <b>{{ fmtQty(l.qty) }} {{ l.unit }}</b>
          </div>
          <div v-if="!d.lines.length">暂无物料明细</div>
        </article>
      </div>
      <template #footer>
        <el-button :disabled="submitting" @click="confirming = []">取消</el-button>
        <el-button type="primary" :loading="submitting" :disabled="!canReceive || busy" @click="receive">
          确认已收货{{ confirming.length > 1 ? ' (' + confirming.length + ')' : '' }}
        </el-button>
      </template>
    </el-dialog>
  </section>
</template>

<style scoped>
.receive { flex: 1; min-height: 0; min-width: 0; display: flex; flex-direction: column; --pad: 24px; }
.toolbar { display: flex; align-items: center; gap: 13px; flex-wrap: wrap; padding: 21px var(--pad); }
.toolbar > .muted { padding: 3px 9px; border-radius: 5px; background: #ebf3ff; color: #2158bb; font-size: 12px; }
.toolbar .search { width: clamp(235px, 26vw, 335px); }
.scroll { flex: 1; min-height: 0; overflow: auto; padding: 0 var(--pad) 16px; }
table { min-width: 810px; white-space: nowrap; }
th { position: sticky; top: 0; z-index: 1; padding-block: 13px; background: #f5f8fc; font-size: 12.5px; color: #526680; }
th, .doc .status, .doc .end .link { white-space: normal; word-break: keep-all; }
.end { text-align: right; padding-right: 18px; }
.doc { cursor: pointer; }
.doc td { height: 62px; }
.doc:hover td { background: #f8fafd; }
.doc.chosen td { background: #f0f6ff; }
.doc.open td { background: #eef5ff; border-color: #dce9fa; }
.doc .status { font-size: 12.5px; }
.doc .end button {
  padding: 6px 11px; border: 1px solid #dce8ff; border-radius: 7px;
  background: #f1f6ff; color: #2054c8; text-decoration: none;
}
.doc.open .end button { background: #fff; }
.doc .end button:enabled:hover { background: var(--blue); color: #fff; }
.doc .clip { max-width: clamp(110px, 14vw, 280px); overflow: hidden; text-overflow: ellipsis; display: inline-block; vertical-align: middle; }
.doc .tag { display: inline-flex; margin-left: 6px; }
.expander {
  display: inline-flex; align-items: center; gap: 8px; max-width: clamp(128px, 22cqi, 300px);
  font-size: 15px; font-weight: 600; color: #23416b; white-space: normal; overflow-wrap: anywhere; text-align: left;
}
.expander .el-icon { color: var(--muted); }
.doc.open .expander, .doc.open .expander .el-icon { color: var(--blue); }
.lines { padding: 8px 4% 12px 6%; background: #f8fafd; white-space: normal; overflow-wrap: anywhere; }
.source { font-size: 12px; color: #496585; padding: 6px 0; flex-wrap: wrap; }
.item { display: grid; grid-template-columns: 1.2fr 2.3fr 1fr 1fr; gap: 10px; align-items: center; min-height: 42px; font-size: 13px; }
.item + .item { border-top: 1px dashed var(--line); }
.review { overflow: auto; max-height: 55vh; margin-top: 12px; }
.review article { border: 1px solid var(--line); border-radius: 8px; overflow: hidden; font-size: 13px; }
.review article + article { margin-top: 12px; }
.review article div { display: flex; align-items: center; justify-content: space-between; padding: 10px 14px; gap: 10px; overflow-wrap: anywhere; }
.review article div:first-child { background: var(--surface-sub); }
.review article div + div { border-top: 1px solid var(--line); }
.review article div:not(:first-child) b { white-space: nowrap; }
.review small { display: block; color: var(--ink2); font-size: 12px; }
.pager {
  display: flex; align-items: center; gap: 10px; flex-wrap: wrap;
  padding: 9px var(--pad); border-top: 1px solid var(--line); background: #f8fafd; font-size: 12.5px;
}
.pager .btn { height: 30px; padding-inline: 11px; font-size: 12.5px; }
.pager .page-num { min-width: 48px; text-align: center; font-weight: 500; color: var(--ink); font-variant-numeric: tabular-nums; }
@container warehouse (max-width: 1120px) {
  .receive { --pad: 14px; }
  .toolbar { gap: 10px; padding-block: 14px; }
  .summary { display: none; }
}
@container warehouse (max-width: 660px) {
  .toolbar > .muted { padding-inline: 6px; }
  th { padding-block: 10px; }
  .doc td { height: 55px; }
  .doc .expander { font-size: 13px; }
  .doc .end button { padding: 5px 6px; }
  .lines { padding-inline: 5px; }
  .item { min-height: 38px; }
}
@container warehouse (max-width: 360px) {
  .doc .expander { font-size: 12px; }
  .doc .end button { padding-inline: 3px; }
  .doc .status .dot { display: none; }
}
@media (max-width: 660px) {
  .review article div:first-child { flex-wrap: wrap; }
}
</style>
