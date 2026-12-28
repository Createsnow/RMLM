<script setup>
import { computed, ref, watch } from 'vue'
import { listErpDocs } from '../../apis/requisitions'
import { countMatchedEventsIndexed, fmtQty, indexEventsByMaterial, toMilli } from '../../disposalFlow'
import { normalizeReturnDoc } from './returnWork'

const PAGE_SIZE = 40

const props = defineProps({
  open: Boolean,
  events: { type: Array, default: () => [] },
  managedDocs: { type: Array, default: () => [] },
  joinedDocIds: { type: Object, default: () => new Set() },
  canSync: Boolean
})

const emit = defineEmits(['close', 'add-doc', 'remove-doc', 'open-fetch'])

const search = ref('')
const includeHistory = ref(false)
const historyDocs = ref([])
const historyTotal = ref(0)
const historyPage = ref(0)
const historyLoading = ref(false)
const historyError = ref(false)
const visibleLimit = ref(PAGE_SIZE)

let seq = 0
let timer = null

function clearTimer() {
  if (timer) {
    clearTimeout(timer)
    timer = null
  }
}

async function loadHistory({ page = 1, reset = false } = {}) {
  const cur = ++seq
  historyLoading.value = true
  historyError.value = false
  try {
    const data = await listErpDocs({
      doc_type: 'TL',
      biz_state: 'RETURN_WORK',
      src_scope: 'HISTORY',
      compact: true,
      q: search.value.trim(),
      page,
      page_size: PAGE_SIZE
    })
    if (cur !== seq) return
    const raw = Array.isArray(data) ? data : (data?.items || [])
    const normalized = raw.map(normalizeReturnDoc).filter(d => d.allocState !== 'DONE' && d.erp_cancel_status !== 'B')
    if (reset || page === 1) {
      historyDocs.value = normalized
    } else {
      const merged = new Map(historyDocs.value.map(d => [d.id, d]))
      for (const d of normalized) merged.set(d.id, d)
      historyDocs.value = [...merged.values()]
    }
    historyPage.value = page
    historyTotal.value = Array.isArray(data) ? normalized.length : Number(data?.total || 0)
  } catch {
    if (cur === seq) historyError.value = true
  } finally {
    if (cur === seq) historyLoading.value = false
  }
}

watch([() => props.open, includeHistory], ([isOpen, hist]) => {
  clearTimer()
  visibleLimit.value = PAGE_SIZE
  if (isOpen && hist) loadHistory({ page: 1, reset: true })
})

watch(search, () => {
  visibleLimit.value = PAGE_SIZE
  clearTimer()
  if (props.open && includeHistory.value) {
    timer = setTimeout(() => {
      timer = null
      if (props.open && includeHistory.value) loadHistory({ page: 1, reset: true })
    }, 240)
  }
})

const eventIndex = computed(() => indexEventsByMaterial(props.events))

const poolDocs = computed(() => {
  const map = new Map()
  for (const d of props.managedDocs) {
    if (d.allocState !== 'DONE' && d.erp_cancel_status !== 'B') map.set(d.id, d)
  }
  if (includeHistory.value) {
    for (const d of historyDocs.value) {
      if (!map.has(d.id)) map.set(d.id, d)
    }
  }
  return [...map.values()]
})

const rankedDocs = computed(() => {
  const kw = search.value.trim().toLowerCase()
  const filtered = kw ? poolDocs.value.filter(d => d.searchText.includes(kw)) : poolDocs.value
  return filtered
    .map(doc => ({ doc, ...countMatchedEventsIndexed(doc, eventIndex.value) }))
    .sort((a, b) =>
      Number(props.joinedDocIds.has(b.doc.id)) - Number(props.joinedDocIds.has(a.doc.id)) ||
      b.sourceMatched - a.sourceMatched ||
      b.total - a.total ||
      Number(b.doc.erp_approved) - Number(a.doc.erp_approved) ||
      b.doc.id - a.doc.id
    )
})

const shownDocs = computed(() => rankedDocs.value.slice(0, visibleLimit.value))
const hasMoreLocal = computed(() => rankedDocs.value.length > shownDocs.value.length)
const hasMoreServer = computed(() => includeHistory.value && historyDocs.value.length < historyTotal.value)

async function loadMore() {
  if (hasMoreLocal.value) {
    visibleLimit.value += PAGE_SIZE
    return
  }
  if (hasMoreServer.value && !historyLoading.value) {
    await loadHistory({ page: historyPage.value + 1, reset: false })
    visibleLimit.value += PAGE_SIZE
  }
}

function unallocLines(doc) {
  return (doc.lines || []).filter(ln => toMilli(ln.unallocated_qty ?? ln.qty) > 0)
}

function shortDocTail(no) {
  const s = String(no || '')
  return s.length > 6 ? s.slice(-6) : s
}
</script>

<template>
  <transition name="rdrawer-slide">
    <div v-if="open" class="rdrawer-mask" @click.self="emit('close')">
      <aside class="rdrawer-panel" role="dialog" aria-label="选择金蝶退库单">
        <header class="rdrawer-hd">
          <div>
            <strong>选择金蝶退库单（其他入库单 TL）</strong>
            <small>右侧滑出，不遮挡左侧出库单退库明细</small>
          </div>
          <button type="button" class="icon" aria-label="关闭抽屉" @click="emit('close')">
            <el-icon :size="16"><Close /></el-icon>
          </button>
        </header>

        <div class="rdrawer-tools">
          <label class="search">
            <el-icon :size="15"><Search /></el-icon>
            <input v-model="search" type="search" placeholder="搜索退库单号、源出库单或物料编码" />
          </label>
          <div class="rdrawer-sub">
            <label class="check">
              <input v-model="includeHistory" type="checkbox" />包含历史源单
            </label>
            <span class="spacer"></span>
            <button type="button" class="link" @click="emit('open-fetch', search.trim())">
              按单号查找{{ canSync ? ' / 同步' : '' }}
            </button>
          </div>
        </div>

        <div class="rdrawer-body scroll" v-loading="historyLoading">
          <div v-if="includeHistory && historyError" class="empty">
            历史源单加载失败
            <button type="button" class="btn" @click="loadHistory({ page: 1, reset: true })">重试</button>
          </div>

          <template v-else-if="shownDocs.length">
            <article v-for="item in shownDocs" :key="item.doc.id" class="cand-card"
              :class="{ joined: joinedDocIds.has(item.doc.id) }">
              <div class="cand-hd">
                <strong class="mono cand-no">{{ item.doc.no }}</strong>
                <span class="pill" :class="item.doc.erp_approved ? 'ok' : 'err'">
                  {{ item.doc.erp_approved ? '已审' : (item.doc.erp_doc_status_name || '未审') }}
                </span>
                <span v-if="item.sourceMatched" class="pill blue">同源推荐</span>
                <span v-else-if="item.total" class="pill muted">同物料</span>
                <span v-if="item.doc.history_source_only" class="pill warn">历史源单</span>
                <span class="spacer"></span>
                <button v-if="joinedDocIds.has(item.doc.id)" type="button" class="cand-btn danger"
                  @click="emit('remove-doc', item.doc.id)">移除</button>
                <button v-else type="button" class="cand-btn add"
                  @click="emit('add-doc', item.doc)">+ 加入画布</button>
              </div>
              <div class="cand-meta">
                <span>日期 {{ item.doc.doc_date }}</span>
                <span v-if="item.doc.sourceNos !== '—'" class="truncate">源单 {{ item.doc.sourceNos }}</span>
              </div>
              <div class="cand-lines">
                <div v-for="ln in unallocLines(item.doc)" :key="ln.id" class="cand-line">
                  <span class="mono ln-code">{{ ln.material_code }}</span>
                  <span class="truncate ln-name" :title="ln.material">{{ ln.material }}</span>
                  <span class="ln-qty">未摊 <b class="mono">{{ fmtQty(ln.unallocated_qty ?? ln.qty) }}</b> {{ ln.unit }}</span>
                  <span v-if="ln.src_bill_no" class="ln-src" :title="'源出库单：' + ln.src_bill_no">
                    源:{{ shortDocTail(ln.src_bill_no) }}
                  </span>
                </div>
              </div>
            </article>

            <button v-if="hasMoreLocal || hasMoreServer" type="button" class="btn load-more" @click="loadMore">
              加载更多退库单
            </button>
          </template>

          <div v-else class="empty">
            {{ search ? '没有匹配的退库单' : '暂无可加入的待摊退库单' }}
            <button v-if="search" type="button" class="link" @click="search = ''">清空搜索</button>
          </div>
        </div>
      </aside>
    </div>
  </transition>
</template>

<style scoped>
.rdrawer-mask {
  position: absolute;
  inset: 0;
  z-index: 30;
  pointer-events: none;
  display: flex;
  justify-content: flex-end;
}
.rdrawer-panel {
  pointer-events: all;
  width: min(440px, 92%);
  height: 100%;
  background: #fff;
  border-left: 1px solid #d9e3f0;
  box-shadow: -12px 0 32px #0f25441f;
  display: flex;
  flex-direction: column;
}
.rdrawer-hd {
  padding: 12px 14px;
  border-bottom: 1px solid var(--line);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.rdrawer-hd strong { font-size: 14px; color: var(--ink); display: block; }
.rdrawer-hd small { font-size: 11.5px; color: var(--muted); }
.rdrawer-tools {
  padding: 10px 12px;
  border-bottom: 1px solid var(--line);
  background: #f9fbfe;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.rdrawer-tools .search { height: 34px; }
.rdrawer-sub { display: flex; align-items: center; gap: 8px; font-size: 12px; }
.rdrawer-body {
  flex: 1;
  min-height: 0;
  overflow: auto;
  padding: 10px 12px 16px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.cand-card {
  border: 1px solid #e1e9f3;
  border-radius: 9px;
  padding: 9px 10px;
  background: #fafcff;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.cand-card.joined {
  border-color: #79aef8;
  background: #f1f7ff;
}
.cand-hd {
  display: flex;
  align-items: center;
  gap: 5px;
  flex-wrap: wrap;
}
.cand-no { font-size: 12.5px; color: var(--ink); }
.mono {
  font-family: Consolas, "SFMono-Regular", Menlo, monospace;
  font-variant-numeric: tabular-nums;
}
.pill {
  display: inline-flex;
  align-items: center;
  height: 19px;
  padding: 0 6px;
  border-radius: 5px;
  font-size: 11px;
  font-weight: 600;
}
.pill.ok { background: #e5f6ee; color: #0c7a52; }
.pill.blue { background: #e8f1ff; color: var(--blue); }
.pill.warn { background: #fff2dc; color: #ad5a00; }
.pill.err { background: #fdecea; color: #c43f33; }
.pill.muted { background: #eef2f7; color: #5b6e87; }
.cand-meta {
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: 11.5px;
  color: #6b7d94;
}
.cand-lines { display: flex; flex-direction: column; gap: 4px; }
.cand-line {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 11.5px;
  padding: 4px 7px;
  border-radius: 6px;
  background: #fff;
  border: 1px solid #e8eef6;
}
.ln-code { font-weight: 700; color: var(--ink); flex: none; }
.ln-name { flex: 1; min-width: 0; color: #435670; }
.ln-qty { flex: none; color: #64768d; white-space: nowrap; }
.ln-qty b { color: var(--ink); }
.ln-src {
  flex: none;
  font-size: 10.5px;
  padding: 0 5px;
  border-radius: 4px;
  background: #e6f4fe;
  color: #0369a1;
  font-weight: 600;
}
.cand-btn {
  height: 25px;
  padding: 0 9px !important;
  border-radius: 6px;
  font-size: 12px !important;
  font-weight: 600 !important;
}
.cand-btn.add {
  background: #e8f1ff !important;
  border: 1px solid #b5d1fa !important;
  color: var(--blue) !important;
}
.cand-btn.add:hover { background: #dceaff !important; }
.cand-btn.danger {
  background: #fff !important;
  border: 1px solid #efb8b3 !important;
  color: #c43f33 !important;
}
.cand-btn.danger:hover { background: #fff2f1 !important; }
.load-more { width: 100%; justify-content: center; margin-top: 4px; }

.rdrawer-slide-enter-active, .rdrawer-slide-leave-active { transition: opacity .18s ease; }
.rdrawer-slide-enter-active .rdrawer-panel, .rdrawer-slide-leave-active .rdrawer-panel { transition: transform .2s ease; }
.rdrawer-slide-enter-from, .rdrawer-slide-leave-to { opacity: 0; }
.rdrawer-slide-enter-from .rdrawer-panel, .rdrawer-slide-leave-to .rdrawer-panel { transform: translateX(100%); }
</style>
