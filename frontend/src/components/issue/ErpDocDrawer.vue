<script setup>
import { computed, ref, watch } from 'vue'
import { listErpDocs } from '../../apis/requisitions'
import { fmtQty, fromMilli, toMilli } from '../../disposalFlow'
import { availableLines, outstanding, references } from './matching'

const COLORS = ['#1b65d4', '#0d8a6a', '#7c4dff', '#d97706', '#0284c7', '#be185d', '#0f766e', '#6d28d9']
const LETTERS = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ'

function letterOf(index) {
  return index < LETTERS.length ? LETTERS[index] : LETTERS[index % LETTERS.length] + Math.floor(index / LETTERS.length)
}

const props = defineProps({
  open: Boolean,
  req: { type: Object, required: true },
  addedDocIds: { type: Object, default: () => new Set() },
  selectedLineIds: { type: Object, default: () => new Set() },
  review: { type: Object, required: true },
  keyword: { type: String, default: '' },
  focusLine: { type: Number, default: null },
  canSync: Boolean,
  syncing: Boolean
})

const emit = defineEmits(['close', 'add-doc', 'remove-doc', 'sync'])

const search = ref(props.keyword || '')
const page = ref(1)
const size = 40
const total = ref(0)
const loading = ref(false)
const failed = ref(false)
const retry = ref(0)
const docs = ref([])

const openItems = computed(() =>
  props.req.items
    .map((item, index) => ({
      ...item,
      letter: letterOf(index),
      color: COLORS[index % COLORS.length]
    }))
    .filter(outstanding)
)

const byCode = computed(() => {
  const map = new Map()
  for (const item of openItems.value) {
    if (!map.has(item.material_code)) map.set(item.material_code, [])
    map.get(item.material_code).push(item)
  }
  return map
})

watch(() => props.keyword, value => {
  if (props.open) {
    search.value = value || ''
    page.value = 1
  }
})

watch(() => props.req?.id, () => {
  search.value = props.keyword || ''
  page.value = 1
  docs.value = []
})

watch(() => props.open, isOpen => {
  if (isOpen) {
    search.value = props.keyword || ''
    page.value = 1
    retry.value++
  }
})

watch(search, () => {
  page.value = 1
})

watch([() => props.open, () => props.req?.id, search, page, retry], ([isOpen, reqId, keyword, num], previous, onCleanup) => {
  if (!isOpen || !reqId) return
  let stale = false
  loading.value = true
  failed.value = false
  const codes = [...byCode.value.keys()]
  if (!codes.length) {
    docs.value = []
    total.value = 0
    loading.value = false
    return
  }
  const keywordChanged = Boolean(previous?.length && previous[0] && previous[2] !== keyword)
  const timer = setTimeout(async () => {
    try {
      const result = await listErpDocs({
        doc_types: 'LL,AB',
        unbound_only: true,
        exclude_cancelled: true,
        exclude_closed: true,
        material_codes: codes,
        q: keyword,
        page: num,
        page_size: size,
        line_id: props.focusLine
      })
      if (stale) return
      docs.value = result.items || []
      total.value = result.total || 0
    } catch {
      if (!stale) {
        failed.value = true
        docs.value = []
        total.value = 0
      }
    } finally {
      if (!stale) loading.value = false
    }
  }, keywordChanged ? 240 : 0)
  onCleanup(() => {
    stale = true
    clearTimeout(timer)
  })
}, { immediate: true })

const documents = computed(() => {
  const totalOpen = openItems.value.length || 1
  const list = docs.value.map(doc => {
    const avail = availableLines(doc).filter(line => !props.focusLine || line.id === props.focusLine)
    const matchingIds = new Set(avail.filter(line => byCode.value.has(line.material_code)).map(line => line.id))
    const sortedLines = (doc.lines || [])
      .filter(line => !props.focusLine || line.id === props.focusLine)
      .slice()
      .sort((a, b) => (a.line_no ?? 0) - (b.line_no ?? 0) || a.id - b.id)
    const allLines = sortedLines.map(line => ({
      ...line,
      status: computeLineStatus(doc, line, matchingIds)
    }))
    const hitCount = new Set(avail.filter(line => matchingIds.has(line.id)).map(line => line.material_code)).size
    return {
      ...doc,
      allLines,
      matchingCount: matchingIds.size,
      hitCount,
      hitPct: Math.min(100, Math.round(hitCount * 100 / totalOpen)),
      matched: references(doc, props.req)
    }
  })
  return list
    .filter(doc => doc.allLines.length > 0)
    .sort((a, b) => Number(b.matched) - Number(a.matched) || b.hitCount - a.hitCount)
})

function computeLineStatus(doc, line, matchingIds) {
  if (line.bound_line) {
    return { isMatch: false, letter: '', color: '', text: '已绑定', tone: 'muted' }
  }
  if (!matchingIds.has(line.id)) {
    const inReq = props.req.items.some(i => i.material_code === line.material_code)
    return { isMatch: false, letter: '', color: '', text: inReq ? '已开齐' : '非本申请料', tone: 'muted' }
  }
  const targets = byCode.value.get(line.material_code) || []
  if (targets.length > 1) {
    return { isMatch: true, letter: '', color: '', text: `匹配 ${targets.map(t => t.letter).join('/')}`, tone: 'warn' }
  }
  const target = targets[0]
  if (props.addedDocIds.has(doc.id) && props.selectedLineIds.has(line.id)) {
    return { isMatch: true, letter: target.letter, color: target.color, text: '已选', tone: 'ok' }
  }
  const planned = props.review?.totals?.get(target.id) || 0
  const gap = toMilli(target.remaining_qty) - planned
  const qty = toMilli(line.qty)
  if (qty === gap) return { isMatch: true, letter: target.letter, color: target.color, text: '恰好补齐', tone: 'ok' }
  if (qty < gap) return { isMatch: true, letter: target.letter, color: target.color, text: '可补', tone: 'blue' }
  return { isMatch: true, letter: target.letter, color: target.color, text: '超余量', tone: 'warn' }
}

function toggleDoc(doc) {
  if (props.addedDocIds.has(doc.id)) emit('remove-doc', doc.id)
  else emit('add-doc', doc)
}
</script>

<template>
  <aside class="erp-drawer" :class="{ closed: !open }" aria-label="添加金蝶出库单">
    <header class="drawer-hd">
      <div>
        <strong>添加金蝶出库单</strong>
        <small>左侧申请物料实时可见 · 完整显示每单全部物料行</small>
      </div>
      <button type="button" class="close-btn" :disabled="syncing" @click="emit('close')">
        完成 <el-icon :size="13"><Close /></el-icon>
      </button>
    </header>

    <div v-if="focusLine" class="drawer-focus-tip">
      仅显示待办定位对应的出库分录，核对后点「加入配单」。
    </div>
    <div v-else class="drawer-tools">
      <label class="drawer-search">
        <el-icon :size="14"><Search /></el-icon>
        <input v-model="search" type="search" :disabled="syncing"
          placeholder="搜单号、备注或料号（新单号可点同步）" aria-label="搜索金蝶出库单" />
        <button v-if="search" type="button" class="clear-x" title="清空" @click="search = ''">
          <el-icon :size="12"><Close /></el-icon>
        </button>
      </label>
      <button v-if="canSync" type="button" class="btn sync-btn"
        :disabled="syncing || !search.trim()" @click="emit('sync', search.trim())">
        {{ syncing ? '同步中…' : '按单号同步' }}
      </button>
    </div>

    <div class="drawer-body" v-loading="loading || syncing">
      <div v-if="failed" class="drawer-empty">
        出库单加载失败
        <button type="button" class="link" @click="retry++">重新加载</button>
      </div>
      <div v-else-if="!loading && !documents.length" class="drawer-empty">
        <p>未找到与本申请物料编码一致的可绑定出库单</p>
        <small v-if="canSync && !focusLine">若单据尚未同步，请输入完整金蝶出库单号后点「按单号同步」。</small>
      </div>

      <article v-for="doc in documents" :key="doc.id" class="lib-card"
        :class="{ added: addedDocIds.has(doc.id), unapp: !doc.erp_approved }">
        <header class="lib-hd">
          <b class="mono doc-no">{{ doc.no }}</b>
          <span class="audit-dot" :class="{ warn: !doc.erp_approved }">
            <i></i>{{ doc.erp_approved ? '已审核' : (doc.erp_doc_status_name || '未审核') }}
          </span>
          <span v-if="doc.matched" class="pill blue">备注匹配</span>
          <span class="spacer"></span>
          <span class="muted hit-txt">命中 {{ doc.matchingCount }}/{{ doc.allLines.length }} 行</span>
          <span v-if="doc.hitCount" class="match-meter" title="覆盖本申请未开齐物料比例">
            <i :style="{ width: doc.hitPct + '%' }"></i>
          </span>
          <button v-if="doc.matchingCount" type="button" class="pick-doc-btn"
            :class="{ added: addedDocIds.has(doc.id) }" :disabled="syncing" @click="toggleDoc(doc)">
            {{ addedDocIds.has(doc.id) ? '已加入 · 移出' : '＋ 加入配单' }}
          </button>
        </header>

        <div v-if="doc.remark || doc.doc_date" class="lib-sub">
          <span class="truncate" :title="doc.remark || '未填写备注'">{{ doc.remark || '未填写备注' }}</span>
          <span v-if="doc.doc_date" class="mono">{{ doc.doc_date }}</span>
        </div>

        <div class="lib-thead lib-grid">
          <span>物料编码（名称 / 规格）</span>
          <span class="unit-h">单位</span>
          <span class="num-h">数量</span>
        </div>

        <div class="lib-lines">
          <div v-for="line in doc.allLines" :key="line.id" class="lib-row lib-grid"
            :class="{ irrelevant: !line.status.isMatch }">
            <div class="lib-info">
              <div class="lib-r1">
                <b class="mono code-txt truncate" :title="line.material_code">{{ line.material_code }}</b>
                <span v-if="line.status.letter" class="mini-letter"
                  :style="{ background: line.status.color }">
                  {{ line.status.letter }}
                </span>
                <span class="pill sm-pill" :class="line.status.tone">
                  {{ line.status.text }}
                </span>
              </div>
              <div class="lib-r2 truncate" :title="[line.material, line.spec].filter(Boolean).join(' / ')">
                {{ line.material }}<template v-if="line.spec"> / {{ line.spec }}</template>
              </div>
            </div>
            <span class="unit-cell">{{ line.unit }}</span>
            <b class="mono qty-txt">{{ fmtQty(line.qty) }}</b>
          </div>
        </div>
      </article>
    </div>

    <footer v-if="total > size" class="drawer-foot">
      <el-pagination small layout="prev, pager, next" v-model:current-page="page"
        :total="total" :page-size="size" :pager-count="5" :disabled="syncing" />
    </footer>
  </aside>
</template>

<style scoped>
.erp-drawer {
  position: absolute;
  top: 0;
  right: 0;
  bottom: 0;
  width: min(440px, 44%);
  z-index: 25;
  background: #fff;
  border-left: 1px solid #d5e0ee;
  box-shadow: -10px 0 32px rgba(15, 28, 46, .12);
  display: flex;
  flex-direction: column;
  transform: translateX(0);
  transition: transform .18s ease;
}
.erp-drawer.closed {
  transform: translateX(103%);
  pointer-events: none;
}
.drawer-hd {
  padding: 12px 15px;
  border-bottom: 1px solid var(--line);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.drawer-hd strong {
  display: block;
  font-size: 14px;
  color: var(--ink);
}
.drawer-hd small {
  display: block;
  font-size: 11.5px;
  color: var(--muted);
  margin-top: 1px;
}
.close-btn {
  height: 28px;
  padding: 0 9px;
  border-radius: 7px;
  font-size: 12px;
  color: var(--muted);
}
.close-btn:hover {
  background: #eef3fa;
  color: var(--ink);
}
.drawer-focus-tip {
  padding: 9px 15px;
  background: #eff5ff;
  border-bottom: 1px solid #d4e4fd;
  font-size: 12px;
  color: #1f4f9c;
}
.drawer-tools {
  padding: 10px 15px;
  background: #f7f9fd;
  border-bottom: 1px solid var(--line);
  display: flex;
  align-items: center;
  gap: 7px;
}
.drawer-search {
  flex: 1;
  height: 32px;
  border-radius: 8px;
  border: 1px solid #d5e0ee;
  background: #fff;
  padding: 0 9px;
  display: flex;
  align-items: center;
  gap: 6px;
  color: #8293a8;
  min-width: 0;
}
.drawer-search:focus-within {
  border-color: #6f9ff4;
  box-shadow: 0 0 0 3px #1b65d412;
}
.drawer-search input {
  font-size: 12.5px;
  color: var(--ink);
}
.clear-x {
  width: 18px;
  height: 18px;
  border-radius: 50%;
  color: #8a9bb2;
}
.clear-x:hover {
  background: #edf2f8;
  color: var(--ink);
}
.sync-btn {
  height: 32px;
  padding: 0 11px;
  font-size: 12px;
  border-radius: 8px;
}
.drawer-body {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 12px 15px;
  display: flex;
  flex-direction: column;
  gap: 10px;
  scrollbar-width: thin;
  scrollbar-color: #cfd9e7 transparent;
}
.drawer-empty {
  text-align: center;
  padding: 36px 14px;
  color: var(--muted);
  font-size: 12.5px;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 6px;
}
.drawer-empty small {
  font-size: 12px;
  color: #7c8da3;
}
.lib-card {
  border: 1px solid #dfe7f2;
  border-radius: 10px;
  background: #fff;
  overflow: hidden;
}
.lib-card.added {
  border-color: #93bbf9;
  background: #fafcff;
}
.lib-card.unapp {
  border-color: #f0c97a;
}
.lib-hd {
  padding: 8px 11px;
  background: #f7f9fd;
  border-bottom: 1px solid #edf2f8;
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}
.lib-card.unapp .lib-hd {
  background: #fffbf1;
}
.doc-no {
  font-size: 13px;
  color: var(--ink);
}
.audit-dot {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 11.5px;
  color: var(--ok);
}
.audit-dot i {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: currentColor;
}
.audit-dot.warn {
  color: var(--warn);
}
.hit-txt {
  font-size: 11.5px;
}
.match-meter {
  width: 40px;
  height: 4px;
  border-radius: 99px;
  background: #e5ecf5;
  overflow: hidden;
  flex: none;
}
.match-meter i {
  display: block;
  height: 100%;
  background: var(--ok);
}
.pick-doc-btn {
  height: 26px;
  padding: 0 9px;
  border-radius: 6px;
  font-size: 12px;
  font-weight: 600;
  border: 1px solid #bfd8fd;
  background: #edf4ff;
  color: var(--blue);
}
.pick-doc-btn:hover:not(:disabled) {
  background: #e0edff;
  border-color: #8cb7fa;
}
.pick-doc-btn.added {
  border-color: #d6e0ee;
  background: #fff;
  color: var(--muted);
  font-weight: 500;
}
.pick-doc-btn.added:hover:not(:disabled) {
  border-color: #e8b4b0;
  background: #fef2f1;
  color: #c43f33;
}
.lib-sub {
  padding: 5px 11px;
  font-size: 11.5px;
  color: #71839a;
  background: #fbfcfe;
  border-bottom: 1px solid #edf2f8;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.lib-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 40px 56px;
  align-items: center;
  gap: 8px;
}
.lib-thead {
  padding: 6px 11px;
  font-size: 11.5px;
  font-weight: 600;
  color: var(--muted);
  background: #f8fafd;
  border-bottom: 1px solid #edf2f8;
}
.unit-h { text-align: center; white-space: nowrap; }
.num-h { text-align: right; white-space: nowrap; }
.unit-cell { text-align: center; font-size: 12px; color: var(--muted); white-space: nowrap; }
.lib-row {
  padding: 8px 11px;
  border-top: 1px solid #eef2f8;
  font-size: 12px;
}
.lib-row:first-child { border-top: 0; }
.lib-row.irrelevant { opacity: .56; }
.lib-info { min-width: 0; }
.lib-r1 {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 5px;
  min-width: 0;
}
.code-txt {
  font-size: 12.5px;
  color: var(--ink);
}
.mini-letter {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 17px;
  height: 17px;
  padding: 0 4px;
  border-radius: 4px;
  font-size: 11px;
  font-weight: 700;
  color: #fff;
  flex: none;
}
.lib-r2 {
  font-size: 11.5px;
  color: var(--muted);
  margin-top: 2px;
}
.qty-txt {
  text-align: right;
  font-size: 13px;
  color: var(--ink);
  white-space: nowrap;
}
.drawer-foot {
  padding: 8px 14px;
  border-top: 1px solid var(--line);
  background: #fff;
  display: flex;
  justify-content: flex-end;
}
.pill {
  display: inline-flex;
  align-items: center;
  font-size: 11.5px;
  font-weight: 500;
  line-height: 19px;
  padding: 0 6px;
  border-radius: 5px;
  white-space: nowrap;
  flex: none;
}
.pill.sm-pill {
  font-size: 11px;
  line-height: 17px;
  padding: 0 5px;
}
.pill.blue { background: #edf4ff; color: var(--blue); }
.pill.ok { background: #e6f6ef; color: #0c7a52; }
.pill.warn { background: #fff5e3; color: #ad5a00; }
.pill.muted { background: #f1f4f9; color: var(--muted); }

@container warehouse (max-width: 1020px) {
  .erp-drawer {
    width: min(440px, 84%);
  }
}
@container warehouse (max-width: 660px) {
  .erp-drawer {
    width: 100%;
  }
}
</style>
