<script setup>
import { computed, ref, shallowRef, watch } from 'vue'
import { listErpDocs } from '../../apis/requisitions'
import { fmtQty } from '../../disposalFlow'
import { store } from '../../store'
import { availableLines, outstanding, references } from './matching'
import { issueProgress, issueStage, stageTones } from './queue'

const props = defineProps({
  pending: { type: Array, required: true },
  active: Boolean,
  version: Number,
  focusNo: String,
  focusLine: Number,
  focusKey: Number
})
const emit = defineEmits(['focus', 'select', 'open-fetch'])
const filters = { 全部: '', 已审核: '1', 未审核: '0' }
const size = 40
const search = ref('')
const targetLine = ref(null)
const keyword = computed({
  get: () => search.value,
  set: value => {
    search.value = value
    targetLine.value = null
    exactNo = ''
    load(1, 250)
  }
})
const approved = ref('')
const page = ref(1)
const total = ref(0)
const pages = computed(() => Math.ceil(total.value / size))
const docs = shallowRef([])
const selectedId = ref(null)
const queue = ref(null)
const loading = ref(false)
const failed = ref(false)
const request = shallowRef(null)
const filtered = computed(() => Boolean(search.value.trim() || approved.value || targetLine.value))
const current = computed(() => docs.value.find(doc => doc.id === selectedId.value))
const empty = computed(() => failed.value ? '未绑出库单加载失败'
  : targetLine.value ? '该出库行已绑定或不在当前范围'
    : filtered.value ? '没有符合条件的未绑出库单' : '暂无未绑出库单')

let exactNo = ''
let lastVersion = 0
let lastFocus = 0

function load(num = 1, delay = 0) {
  page.value = num
  if (!props.active || !props.version) return
  loading.value = true
  failed.value = false
  request.value = {
    delay,
    params: {
      doc_types: 'LL,AB', unbound_only: true, exclude_cancelled: true, exclude_closed: true,
      erp_approved: approved.value,
      line_id: targetLine.value,
      ...(exactNo ? { exact_no: exactNo } : { q: search.value.trim() }), page: num, page_size: size
    }
  }
}

watch(request, ({ params, delay }, _, onCleanup) => {
  let stale = false
  const timer = setTimeout(async () => {
    try {
      const result = await listErpDocs(params)
      if (stale) return
      total.value = result.total
      // 刷新时最后一页可能已全部绑定。
      if (params.page > Math.max(pages.value, 1)) return load(Math.max(pages.value, 1))
      docs.value = result.items.map(doc => ({
        ...doc, targetLine: params.line_id,
        lines: availableLines(doc).filter(line => !params.line_id || line.id === params.line_id)
      })).filter(doc => doc.lines.length)
      if (!current.value) {
        selectedId.value = docs.value[0]?.id
        if (queue.value) queue.value.scrollTop = 0
      }
    } catch {
      if (stale) return
      docs.value = []
      failed.value = true
    } finally {
      if (!stale && request.value.params === params) loading.value = false
    }
  }, delay)
  onCleanup(() => {
    stale = true
    clearTimeout(timer)
  })
})

// 同一轮刷新和外部定位只查一次。普通切换页签保留当前列表、筛选和滚动位置。
watch(() => [props.active, props.version, props.focusKey], ([active, version, focusKey]) => {
  if (!active || !version || (version === lastVersion && focusKey === lastFocus)) return
  if (focusKey !== lastFocus) {
    targetLine.value = props.focusLine
    selectedId.value = null
    docs.value = []
    exactNo = props.focusNo?.trim() || ''
    search.value = exactNo
    approved.value = ''
    page.value = 1
    lastFocus = focusKey
  }
  lastVersion = version
  load(page.value)
}, { immediate: true })

function reset() {
  targetLine.value = null
  approved.value = ''
  search.value = exactNo = ''
  load()
}

const candidates = computed(() => {
  const doc = current.value
  if (!doc) return []
  const codes = new Set(doc.lines.map(line => line.material_code))
  return props.pending
    .filter(req => req.items.some(item => outstanding(item) && codes.has(item.material_code)))
    .map(req => ({ req, matched: references(doc, req), stage: issueStage(req, store.user?.id) }))
    .sort((a, b) => Number(b.matched) - Number(a.matched))
})
</script>

<template>
  <div class="split">
    <aside class="queue issue-queue" aria-label="未绑出库单列表">
      <div v-if="targetLine" class="tools">
        <span>仅显示待办对应的出库行</span>
        <button class="link" @click="reset">查看全部未绑出库单</button>
      </div>
      <div v-else class="tools">
        <label class="search">
          <el-icon :size="16"><Search /></el-icon>
          <input type="search" v-model="keyword" placeholder="搜索单号、备注、项目或物料" aria-label="搜索未绑出库单"
            @keydown.enter="!$event.isComposing && load()" />
        </label>
        <div class="filters audit" role="group" aria-label="金蝶审核状态">
          <button v-for="(value, name) in filters" :key="name" :aria-pressed="approved === value"
            @click="approved = value; load()">{{ name }}</button>
        </div>
      </div>
      <div ref="queue" class="scroll" v-loading="loading" :aria-busy="loading">
        <button v-for="doc in docs" :key="doc.id" class="row" :class="{ selected: current === doc }"
          :aria-current="current === doc" :disabled="loading" @click="selectedId = doc.id; emit('select')"
          @keydown.down.prevent="$event.currentTarget.nextElementSibling?.focus()"
          @keydown.up.prevent="$event.currentTarget.previousElementSibling?.focus()">
          <span class="line">
            <strong class="truncate" :title="doc.no">{{ doc.no }}</strong>
            <span class="status" :class="doc.erp_approved ? 'ok' : 'warn'">
              <i class="dot"></i>{{ doc.erp_approved ? '已审核' : '未审核' }}
            </span>
          </span>
          <span class="line row-meta">
            <span>{{ targetLine ? '待办行 ' + doc.lines[0].line_no : '未绑 ' + doc.lines.length + ' 行' }}</span>
            <span class="truncate" :title="doc.remark || doc.lines[0]?.material">{{ doc.remark || doc.lines[0]?.material }}</span>
            <time>{{ doc.doc_date }}</time>
          </span>
        </button>
        <div v-if="!loading && !docs.length" class="empty" role="status">
          {{ empty }}
          <button v-if="failed" class="link" @click="load(page)">重新加载</button>
          <button v-else-if="filtered && !targetLine" class="link" @click="reset">清空搜索和筛选</button>
          <button v-if="!failed" class="link compact-only" @click="emit('open-fetch', search.trim())">按单号查找</button>
        </div>
      </div>
      <div v-if="docs.length" class="line pager">
        <span class="grow">共 {{ total }} 张</span>
        <button class="icon" aria-label="上一页" :disabled="loading || page <= 1" @click="load(page - 1)"><el-icon><ArrowLeft /></el-icon></button>
        <span>{{ page }} / {{ pages }}</span>
        <button class="icon" aria-label="下一页" :disabled="loading || page >= pages" @click="load(page + 1)"><el-icon><ArrowRight /></el-icon></button>
      </div>
    </aside>

    <section class="detail" v-loading="loading" :aria-busy="loading">
      <div v-if="current" class="detail-scroll" :key="current.id">
        <div class="title-row">
          <h2>{{ current.no }}</h2>
          <span class="status" :class="current.erp_approved ? 'ok' : 'warn'">
            <i class="dot"></i>{{ current.erp_approved ? '已审核' : '未审核' }}
          </span>
          <span class="spacer"></span>
          <router-link class="link line" :to="{ path: '/erp', query: { q: current.no, exact: '1' } }">
            查看金蝶单据<el-icon><TopRight /></el-icon>
          </router-link>
        </div>
        <div class="doc-meta">
          <span>单据日期 {{ current.doc_date }}</span>
          <span v-if="current.remark">备注 {{ current.remark }}</span>
        </div>
        <p v-if="!current.erp_approved" class="info caution">此单可手动配单，金蝶审核生效后才能签收。</p>

        <h3>未绑物料 <span class="blue">{{ current.lines.length }} 行</span></h3>
        <div class="lines">
          <table aria-label="未绑物料">
            <thead><tr><th class="num">行号</th><th>物料名称 / 编码</th><th>项目编码</th><th class="num">出库数量</th></tr></thead>
            <tbody>
              <tr v-for="line in current.lines" :key="line.id">
                <td class="num muted">{{ line.line_no }}</td>
                <td>
                  <b>{{ line.material }}</b><small>{{ line.material_code }} {{ line.spec }}</small>
                  <small v-if="line.project_code" class="inline-project">项目 {{ line.project_code }}</small>
                </td>
                <td>{{ line.project_code || '—' }}</td>
                <td class="num">{{ fmtQty(line.qty) }} {{ line.unit }}</td>
              </tr>
            </tbody>
          </table>
        </div>

        <h3>同物料待开申请 <span class="blue">{{ candidates.length }} 份</span></h3>
        <div v-if="!candidates.length" class="info">暂无同物料且仍有待开数量的申请，请核对物料编码和申请进度。</div>
        <div v-else class="choices">
          <button v-for="{ req, matched, stage } in candidates" :key="req.id" class="choice" :disabled="loading"
            @click="emit('focus', req.id, current)">
            <span class="grow">
              <span class="line"><b>{{ req.no }}</b><span v-if="matched" class="tag ok">备注匹配</span></span>
              <span class="line project"><span class="truncate">{{ req.project_name || req.project }}</span>
                <span class="request-user">{{ req.user }}</span>
              </span>
            </span>
            <span class="progress">
              <span :class="stageTones[stage]">{{ stage }}</span>
              <small>{{ issueProgress(req) }}</small>
            </span>
            <span class="link line">{{ req.can_claim_issue || req.can_bind_issue ? '前往配单' : '查看申请' }}<el-icon><ArrowRight /></el-icon></span>
          </button>
        </div>
      </div>
      <div v-else-if="!loading" class="empty grow">
        <el-icon :size="32"><Files /></el-icon>
        <template v-if="failed">
          {{ empty }}
          <button class="btn" @click="load(page)">重新加载</button>
        </template>
        <template v-else>
          <span class="compact-only">{{ empty }}</span>
          <small>已作废或已全部绑定的出库单可在金蝶单据中查询。</small>
          <button class="btn" @click="emit('open-fetch', search.trim())">按单号查找</button>
          <button v-if="filtered" class="link compact-only" @click="reset">查看全部未绑出库单</button>
        </template>
      </div>
    </section>
  </div>
</template>

<style scoped>
.issue-queue .filters.audit { grid-template-columns: repeat(3, 1fr); }
.row .line strong { flex-shrink: 1; }
.row-meta > :not(.truncate) { flex: none; }
.pager { padding: 7px 12px 7px 17px; border-top: 1px solid var(--line); font-size: 13px; color: var(--muted); }
.title-row, .doc-meta { flex-wrap: wrap; overflow-wrap: anywhere; }
.title-row .link, .choice .link { gap: 4px; text-decoration: none; white-space: nowrap; }
.doc-meta { display: flex; gap: 4px 20px; margin-top: 9px; color: var(--muted); font-size: 13px; }
.info { margin-top: 10px; padding: 10px 13px; }
h3 { margin: 20px 0 10px; font-size: 14px; }
h3 span { margin-left: 4px; font-size: 13px; font-weight: 500; }
.lines { max-height: max(200px, 32vh); overflow: auto; scrollbar-width: thin; }
.lines th { position: sticky; top: 0; }
.lines :is(th, td):first-child { width: 52px; min-width: 0; }
.lines .inline-project { display: none; }
.lines td { padding-block: 9px; overflow-wrap: anywhere; }
.lines td:nth-child(2) { width: 48%; min-width: 120px; }
.choices { border: 1px solid var(--line); border-radius: 8px; overflow: hidden; }
.choices .choice { width: 100%; padding: 11px 14px; gap: 20px; text-align: left; }
.choice + .choice { border-top: 1px solid var(--line); }
.choice:hover, .choice:focus-visible { background: #f4f8ff; outline-offset: -2px; }
.choice .line { flex-wrap: wrap; row-gap: 3px; }
.choice .tag { padding: 1px 6px; }
.project { margin-top: 4px; color: var(--muted); font-size: 13px; }
.progress { text-align: right; font-size: 13px; }
.progress small { margin-top: 4px; }
@container warehouse (width > 845px) {
  .compact-only { display: none; }
}
@container warehouse (max-width: 660px) {
  .detail-scroll .lines table { display: table; }
  .choices .choice { padding: 9px; gap: 8px; font-size: 13px; }
  .choice .link { font-size: 12px; }
  .choice .grow { min-width: 140px; }
  .choice .link, .progress { flex: none; }
  .choice { flex-wrap: wrap; }
  .choice .link { margin-left: auto; }
}
@container warehouse (max-width: 445px) {
  .lines :is(th, td):first-child { width: 35px; padding-inline: 4px; }
  .lines :is(th, td):nth-child(3) { display: none; }
  .lines .inline-project { display: block; }
  .lines td:nth-child(2) { width: auto; min-width: 0; }
}
</style>
