<script setup>
import { computed, ref, watch } from 'vue'
import { listErpDocs } from '../../apis/requisitions'
import { fmtQty, fromMilli, toMilli } from '../../disposalFlow'
import { availableLines, outstanding, references } from './matching'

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
  props.req.items.map((item, index) => ({ ...item, position: index + 1 })).filter(outstanding)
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
    const lines = availableLines(doc).filter(line => !props.focusLine || line.id === props.focusLine)
    const matching = lines.filter(line => byCode.value.has(line.material_code))
    const others = lines.filter(line => !byCode.value.has(line.material_code))
    const hitCount = new Set(matching.map(line => line.material_code)).size
    return {
      ...doc,
      matching,
      others,
      hitCount,
      hitPct: Math.min(100, Math.round(hitCount * 100 / totalOpen)),
      matched: references(doc, props.req)
    }
  })
  return list
    .filter(doc => doc.matching.length || doc.others.length)
    .sort((a, b) => Number(b.matched) - Number(a.matched) || b.hitCount - a.hitCount)
})

function fitBadge(doc, line) {
  const targets = byCode.value.get(line.material_code) || []
  if (!targets.length) return { text: '编码不符', tone: 'muted' }
  if (targets.length > 1) return { text: `匹配 ${targets.length} 个序号`, tone: 'warn' }
  const target = targets[0]
  const added = props.addedDocIds.has(doc.id)
  if (added && props.selectedLineIds.has(line.id)) {
    return { text: `已绑 → 序号${target.position}`, tone: 'ok' }
  }
  const planned = props.review?.totals?.get(target.id) || 0
  const gap = toMilli(target.remaining_qty) - planned
  const qty = toMilli(line.qty)
  if (qty === gap) return { text: `恰好补齐 序号${target.position}`, tone: 'ok' }
  if (qty < gap) return { text: `可补 序号${target.position}（差${fromMilli(gap)}）`, tone: 'blue' }
  return { text: `将超 序号${target.position}（余${fromMilli(Math.max(0, gap))}）`, tone: 'warn' }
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
        <small>左侧申请物料实时可见 · 点「加入配单」即刻连线</small>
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
        <p>未找到与本申请待开物料一致的可绑定出库单</p>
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
          <span v-if="doc.hitCount" class="muted hit-txt">命中 {{ doc.hitCount }} 料</span>
          <span v-if="doc.hitCount" class="match-meter" title="覆盖本申请待开物料比例">
            <i :style="{ width: doc.hitPct + '%' }"></i>
          </span>
          <button v-if="doc.matching.length" type="button" class="pick-doc-btn"
            :class="{ added: addedDocIds.has(doc.id) }" :disabled="syncing" @click="toggleDoc(doc)">
            {{ addedDocIds.has(doc.id) ? '已加入 · 移出' : '＋ 加入配单' }}
          </button>
        </header>
        <div v-if="doc.remark || doc.doc_date" class="lib-sub">
          <span class="truncate" :title="doc.remark || '未填写备注'">{{ doc.remark || '未填写备注' }}</span>
          <span v-if="doc.doc_date" class="mono">{{ doc.doc_date }}</span>
        </div>

        <div class="lib-lines">
          <div v-for="line in doc.matching" :key="line.id" class="lib-row">
            <div class="lib-info">
              <div class="lib-r1">
                <span class="seq-sub mono">行{{ line.line_no ?? '—' }}</span>
                <b class="mono code-txt">{{ line.material_code }}</b>
              </div>
              <div class="lib-r2 truncate" :title="[line.material, line.spec].filter(Boolean).join(' · ')">
                {{ line.material }}<template v-if="line.spec"> · {{ line.spec }}</template>
              </div>
            </div>
            <span class="pill" :class="fitBadge(doc, line).tone">{{ fitBadge(doc, line).text }}</span>
            <b class="mono qty-txt">{{ fmtQty(line.qty) }} {{ line.unit }}</b>
          </div>

          <details v-if="doc.others.length" class="lib-others" :open="!doc.matching.length">
            <summary>另含 {{ doc.others.length }} 行非本申请待开物料（已自动忽略）</summary>
            <div v-for="line in doc.others" :key="line.id" class="lib-row irrelevant">
              <div class="lib-info">
                <div class="lib-r1">
                  <span class="seq-sub mono">行{{ line.line_no ?? '—' }}</span>
                  <span class="mono">{{ line.material_code }}</span>
                </div>
                <div class="lib-r2 truncate">
                  {{ line.material }}<template v-if="line.spec"> · {{ line.spec }}</template>
                </div>
              </div>
              <span class="pill muted">
                {{ req.items.some(i => i.material_code === line.material_code) ? '已开齐' : '编码不符' }}
              </span>
              <span class="mono muted">{{ fmtQty(line.qty) }} {{ line.unit }}</span>
            </div>
          </details>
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
  width: min(460px, 51%);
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
  width: 42px;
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
.lib-row {
  padding: 8px 11px;
  border-top: 1px solid #eef2f8;
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12px;
}
.lib-row:first-child {
  border-top: 0;
}
.lib-row.irrelevant {
  opacity: .56;
}
.lib-info {
  flex: 1;
  min-width: 0;
}
.lib-r1 {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}
.seq-sub {
  font-size: 11px;
  color: #7e8fa5;
  flex: none;
}
.code-txt {
  font-size: 12.5px;
  color: var(--ink);
}
.lib-r2 {
  font-size: 11.5px;
  color: var(--muted);
  margin-top: 2px;
}
.qty-txt {
  font-size: 12.5px;
  color: var(--ink);
  flex: none;
}
.lib-others summary {
  cursor: pointer;
  padding: 6px 11px;
  font-size: 11.5px;
  color: #7c8da3;
  background: #fafcfe;
  border-top: 1px solid #eef2f8;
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
.pill.blue { background: #edf4ff; color: var(--blue); }
.pill.ok { background: #e6f6ef; color: #0c7a52; }
.pill.warn { background: #fff5e3; color: #ad5a00; }
.pill.muted { background: #f1f4f9; color: var(--muted); }

@container warehouse (max-width: 940px) {
  .erp-drawer {
    width: min(440px, 86%);
  }
}
@container warehouse (max-width: 660px) {
  .erp-drawer {
    width: 100%;
  }
}
</style>
