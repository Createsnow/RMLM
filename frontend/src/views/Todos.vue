<template>
  <div class="todos" :class="{ 'todos-mobile': mobile }">
    <div class="page-head">
      <div v-if="!mobile" class="head-title">
        <h2>{{ scope === 'all' ? '全员待办' : '我的待办' }}</h2>
        <span class="sub">
          {{ isAdmin()
            ? '业务待办完成对应操作后自动关闭；系统管理员可查看全员待办，并强制关闭或直接删除任意待办与通知'
            : '业务待办完成对应操作后自动关闭；纯通知类事项点击或标为已读即可' }}
        </span>
      </div>
      <div class="head-actions">
        <el-button size="small" :loading="loading" @click="load">
          <el-icon v-if="!loading"><Refresh /></el-icon>刷新
        </el-button>
      </div>
    </div>

    <el-alert v-if="route.query.supervision === '1'" title="这是督办通知，请跟进原责任人的处理进度。办理权限没有转移。" type="info" show-icon />
    <div class="filter-bar todo-filters">
      <div class="todo-toolbar">
        <div v-if="isAdmin()" class="todo-scope">
          <el-radio-group v-model="scope" size="small" aria-label="查看范围" @change="onScopeChange">
            <el-radio-button value="mine">我的待办</el-radio-button>
            <el-radio-button value="all">全员待办</el-radio-button>
          </el-radio-group>
          <RemoteSelect
            v-if="scope === 'all'"
            v-model="filterUserId"
            kind="user"
            purpose="staff"
            placeholder="按人员筛选（全部）"
            class="todo-owner"
            @update:model-value="applyFilters"
          />
        </div>
        <el-radio-group v-model="state" size="small" aria-label="完成状态" @change="onStateChange">
          <el-radio-button value="OPEN">未完成</el-radio-button>
          <el-radio-button value="DONE">已完成</el-radio-button>
        </el-radio-group>
        <el-input
          v-model="filters.q"
          class="todo-search"
          placeholder="搜事项说明、申请号或物料码"
          aria-label="搜索事项说明"
          maxlength="255"
          clearable
          @input="search"
          @keyup.enter="applyFilters"
        >
          <template #prefix><el-icon><Search /></el-icon></template>
        </el-input>
        <el-button
          class="todo-toggle"
          :class="{ active: expanded || applied.length }"
          :aria-expanded="expanded"
          @click="expanded = !expanded"
        >
          <el-icon><Filter /></el-icon>筛选<template v-if="applied.length"> ({{ applied.length }})</template>
          <el-icon :class="{ up: expanded }"><ArrowDown /></el-icon>
        </el-button>
        <el-button link type="primary" :disabled="!hasFilters" @click="resetFilters">重置</el-button>
        <span class="count-hint" role="status">
          <template v-if="!loadError">{{ hasFilters ? '匹配' : '共' }} <b>{{ total }}</b> 条</template>
        </span>
      </div>
      <div v-show="expanded" class="todo-extra">
        <div class="todo-field">
          <span>事项性质</span>
          <el-select v-model="filters.category" aria-label="事项性质" :empty-values="[null, undefined]" @change="applyFilters">
            <el-option v-for="(label, key) in categories" :key="key" :label="label" :value="key" />
          </el-select>
        </div>
        <div v-if="state === 'OPEN'" class="todo-field">
          <span>截止期限</span>
          <el-select v-model="filters.due" aria-label="截止期限" :empty-values="[null, undefined]" @change="applyFilters">
            <el-option v-for="(label, key) in deadlines" :key="key" :label="label" :value="key" />
          </el-select>
        </div>
        <div class="todo-field todo-period">
          <span>产生日期</span>
          <div class="date-range">
            <input type="date" aria-label="起始日期" :value="filters.created_from" :max="filters.created_to || '9999-12-31'" @change="setDate('created_from', $event)">
            <span>至</span>
            <input type="date" aria-label="结束日期" :value="filters.created_to" :min="filters.created_from" max="9999-12-31" @change="setDate('created_to', $event)">
          </div>
        </div>
      </div>
      <div v-if="!expanded && applied.length" class="todo-applied">
        <el-tag v-for="tag in applied" :key="tag.key" closable @close="removeFilter(tag.key)">{{ tag.label }}</el-tag>
      </div>
    </div>

    <!-- 按类型快速筛选 -->
    <div v-if="kinds.length" class="kinds" role="group" aria-label="事项类型">
      <button type="button" class="kchip" :aria-pressed="!filters.kind" @click="selectKind('')">全部 <b>{{ kindTotal }}</b></button>
      <button v-for="[kind, n] in kinds" :key="kind" type="button" class="kchip" :aria-pressed="filters.kind === kind" @click="selectKind(kind)">
        {{ TODO_KINDS[kind] || kind }} <b>{{ n }}</b>
      </button>
    </div>

    <div v-if="!mobile && isAdmin() && selectedTodos.length" class="batch-bar">
      <span>已选择 <b>{{ selectedTodos.length }}</b> 条待办/通知</span>
      <span class="grow" />
      <el-button size="small" @click="clearSelection">取消选择</el-button>
      <el-button type="danger" size="small" :loading="batchDeleting" @click="batchRemoveTodos">批量删除所选待办</el-button>
    </div>

    <div v-if="transferId" class="card transfer-card" v-loading="transferLoading">
      <div class="section-head">
        <h3>确认接收转交</h3>
        <el-tag v-if="transferInfo" size="small" :type="transferInfo.status === 'PENDING' ? 'warning' : 'info'">
          {{ transferInfo.status === 'PENDING' ? '待您确认' : transferInfo.status === 'EFFECTIVE' ? '已接收' : '已结束' }}
        </el-tag>
      </div>
      <template v-if="transferInfo">
        <div class="tf-grid">
          <div class="tf-kv"><span class="k">物料</span><span class="v"><b>{{ transferInfo.material }}</b> <span class="mono muted">{{ transferInfo.material_code }}</span></span></div>
          <div class="tf-kv"><span class="k">物料码</span><span class="v"><router-link :to="`${mobile ? '/m' : ''}/line/${transferInfo.line_id}`" class="mono">{{ transferInfo.code }}</router-link></span></div>
          <div class="tf-kv"><span class="k">当前结存</span><span class="v"><b class="num" style="color: var(--brand)">{{ transferInfo.balance }} {{ transferInfo.unit }}</b></span></div>
          <div class="tf-kv"><span class="k">归属项目</span><span class="v mono">{{ transferInfo.project || '—' }}</span></div>
          <div class="tf-kv"><span class="k">转出人</span><span class="v">{{ transferInfo.from_user || '—' }}</span></div>
          <div class="tf-kv"><span class="k">发起时间</span><span class="v muted num">{{ transferInfo.created_at }}</span></div>
          <div v-if="transferInfo.reason" class="tf-kv full"><span class="k">转交原因</span><span class="v">{{ transferInfo.reason }}</span></div>
        </div>
        <div class="muted" style="margin-bottom: 10px">{{ store.user?.clearance_only ? '离职清零期间仅可拒绝转入，请联系原持有人另行转交。' : '确认接收后您成为当前持有人，后续结存与超期责任随之转移。' }}</div>
        <div style="display: flex; gap: 8px; flex-wrap: wrap">
          <el-button v-if="transferInfo.can_accept" type="primary" :loading="transferBusy" @click="decideTransfer(true)">确认接收</el-button>
          <el-button v-if="transferInfo.can_decide" :loading="transferBusy" @click="decideTransfer(false)">拒绝转交</el-button>
          <el-button v-if="!store.user?.clearance_only" link type="primary" @click="router.push(`${mobile ? '/m' : ''}/line/${transferInfo.line_id}`)">查看物料详情 ›</el-button>
        </div>
      </template>
      <template v-else-if="!transferLoading">
        <div v-if="!store.user?.clearance_only" class="muted" style="margin-bottom: 10px">确认后您成为持有人，超期责任随之转移。</div>
        <el-button v-if="!store.user?.clearance_only" type="primary" :loading="transferBusy" @click="decideTransfer(true)">确认接收</el-button>
        <el-button :loading="transferBusy" @click="decideTransfer(false)">拒绝</el-button>
      </template>
    </div>

    <!-- PC 表格视图 -->
    <div v-if="!mobile" class="table-card" v-loading="loading">
      <el-table
        ref="tableRef"
        :data="rows"
        row-key="id"
        style="cursor: pointer"
        @row-click="onRowClick"
        @selection-change="onSelectionChange"
      >
        <template #empty>
          <div v-if="!loading">
            {{ emptyText }}
            <el-button v-if="loadError" link type="primary" @click="load">重试</el-button>
            <el-button v-else-if="hasFilters" link type="primary" @click="resetFilters">清空筛选条件</el-button>
          </div>
        </template>
        <el-table-column v-if="isAdmin()" type="selection" width="42" />
        <el-table-column label="事项类型" width="140">
          <template #default="{ row }">
            <div class="tag-group">
              <el-tag size="small" :type="row.is_notice ? 'info' : row.level > 1 ? 'danger' : 'primary'">
                {{ TODO_KINDS[row.kind] || row.kind }}
              </el-tag>
              <el-tag v-if="row.level > 1" size="small" type="danger" effect="dark">{{ isSupervision(row) ? '督办' : row.level + '级' }}</el-tag>
            </div>
          </template>
        </el-table-column>
        <el-table-column v-if="scope === 'all'" label="归属人" width="95">
          <template #default="{ row }">{{ row.user_name || '—' }}</template>
        </el-table-column>
        <el-table-column prop="title" label="事项说明" min-width="260" show-overflow-tooltip />
        <el-table-column label="产生时间" width="150">
          <template #default="{ row }"><span class="muted num">{{ row.created_at }}</span></template>
        </el-table-column>
        <el-table-column label="截止期限" width="160">
          <template #default="{ row }">
            <span v-if="row.due_at" class="num deadline" :class="{ late: row.state === 'OPEN' && row.overdue }">
              {{ row.due_at }}
            </span>
            <span v-else class="muted">—</span>
          </template>
        </el-table-column>
        <el-table-column label="操作" :width="isAdmin() ? 240 : 190" fixed="right" align="right">
          <template #default="{ row }">
            <div class="tag-group" @click.stop>
              <el-button v-if="row.is_notice && row.state === 'OPEN'" size="small" link type="primary" @click="read(row)">标为已读</el-button>
              <template v-else-if="!row.is_notice">
                <el-tag
                  v-if="row.wecom_todo_id"
                  size="small"
                  type="success"
                  effect="plain"
                  :style="inWx ? 'cursor: pointer' : ''"
                  @click="inWx && openWeComTodo(row)"
                >企微待办</el-tag>
                <el-button
                  v-else-if="row.state === 'OPEN' && wxTodoReady"
                  size="small"
                  type="primary"
                  plain
                  :loading="pushingId === row.id"
                  @click="pushToWeCom(row)"
                >推企微</el-button>
                <el-button v-if="row.state === 'OPEN' && isAdmin()" size="small" link type="warning" @click="forceClose(row)">关闭</el-button>
              </template>
              <el-button v-if="!isSupervision(row) && todoLink(row, false)" size="small" link type="primary" @click="go(row)">{{ row.is_notice ? '查看' : '处理' }} ›</el-button>
              <el-button v-if="isAdmin()" size="small" link type="danger" @click="removeTodo(row)">删除</el-button>
            </div>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <!-- 移动端结构化卡片 -->
    <div v-else v-loading="loading">
      <div v-for="t in rows" :key="t.id" class="m-card" @click="go(t)">
        <div class="m-card-head">
          <div class="tag-group">
            <el-tag size="small" :type="t.is_notice ? 'info' : t.level > 1 ? 'danger' : 'primary'">
              {{ isSupervision(t) ? '督办 · ' : t.level > 1 ? `${t.level}级 · ` : '' }}{{ TODO_KINDS[t.kind] || t.kind }}
            </el-tag>
            <el-tag v-if="scope === 'all' && t.user_name" size="small" type="info" effect="plain">{{ t.user_name }}</el-tag>
          </div>
          <span v-if="t.state === 'OPEN' && t.overdue" class="muted late">已超期</span>
        </div>
        <div style="font-size: 13.5px; font-weight: 500; margin-bottom: 6px">{{ t.title }}</div>
        <div class="m-card-foot">
          <span class="muted num">{{ t.created_at }}<template v-if="t.due_at"> · 限 {{ t.due_at.slice(5, 16) }}</template></span>
          <div class="tag-group" @click.stop>
            <el-button v-if="t.is_notice && t.state === 'OPEN'" size="small" link type="primary" @click="read(t)">已读</el-button>
            <el-button v-else-if="!t.is_notice && !t.wecom_todo_id && t.state === 'OPEN' && wxTodoReady" size="small" type="primary" plain :loading="pushingId === t.id" @click="pushToWeCom(t)">推企微</el-button>
            <el-button v-if="!t.is_notice && t.state === 'OPEN' && isAdmin()" size="small" link type="warning" @click="forceClose(t)">关闭</el-button>
            <el-button v-if="isAdmin()" size="small" link type="danger" @click="removeTodo(t)">删除</el-button>
          </div>
        </div>
      </div>
      <el-empty v-if="!rows.length && !loading" :description="emptyText" :image-size="60">
        <el-button v-if="loadError" @click="load">重试</el-button>
        <el-button v-else-if="hasFilters" @click="resetFilters">清空筛选条件</el-button>
      </el-empty>
    </div>
    <div v-if="rows.length" class="todo-pager">
      <span>第 {{ (page - 1) * pageSize + 1 }}–{{ (page - 1) * pageSize + rows.length }} 条，共 {{ total }} 条</span>
      <el-pagination
        v-if="total > pageSize" background size="small" layout="prev, pager, next"
        :current-page="page" :page-size="pageSize" :total="total" :pager-count="mobile ? 5 : 7"
        :disabled="loading" @update:current-page="changePage"
      />
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api } from '../api'
import { batchDeleteTodos, deleteTodo } from '../apis/requisitions'
import RemoteSelect from '../components/RemoteSelect.vue'
import { isAdmin, store } from '../store'
import { TODO_KINDS, todoLink } from '../utils'
import { useRefresh } from '../useRefresh'
import { createWeComTodoDraft, inWeCom, isWeComEnabled, viewWeComTodo } from '../wecom'

const route = useRoute()
const router = useRouter()
const mobile = computed(() => route.path.startsWith('/m'))
const scope = ref(isAdmin() && route.query.scope === 'all' ? 'all' : 'mine')
const filterUserId = ref(null)
const state = ref('OPEN')
const loading = ref(false)
const loadError = ref('')
const rows = ref([])
const page = ref(1)
const pageSize = 20
const total = ref(0)
const byKind = ref({})
const expanded = ref(!mobile.value)
const categories = { '': '全部事项', task: '业务待办', notice: '仅通知' }
const deadlines = { '': '全部期限', late: '已超期', today: '今日将到期', future: '明日及以后', none: '无截止期限' }
const emptyFilters = { q: '', kind: '', category: '', due: '', created_from: '', created_to: '' }
const routeKind = () => typeof route.query.kind === 'string' ? route.query.kind : ''
const filters = reactive({ ...emptyFilters, kind: routeKind() })
const inWx = inWeCom()
const wxTodoReady = ref(false)
const pushingId = ref(null)
const tableRef = ref(null)
const selectedTodos = ref([])
const batchDeleting = ref(false)

const kinds = computed(() => {
  const entries = Object.entries(byKind.value)
  // 其它条件使所选类型变为 0 条时，仍保留该标签，便于用户看出原因和切回全部。
  if (filters.kind && !Object.hasOwn(byKind.value, filters.kind)) entries.push([filters.kind, 0])
  return entries
})
const kindTotal = computed(() => kinds.value.reduce((sum, [, n]) => sum + n, 0))
const applied = computed(() => {
  const tags = []
  if (filters.category) tags.push({ key: 'category', label: categories[filters.category] })
  if (filters.due) tags.push({ key: 'due', label: deadlines[filters.due] })
  if (filters.created_from || filters.created_to) {
    tags.push({ key: 'date', label: `产生日期 ${filters.created_from || '不限'} 至 ${filters.created_to || '不限'}` })
  }
  return tags
})
const hasFilters = computed(() => Boolean(filters.q || filters.kind || filterUserId.value || applied.value.length))
const emptyText = computed(() => {
  if (loadError.value) return loadError.value
  if (hasFilters.value) return '没有符合条件的事项'
  return state.value === 'OPEN' ? '当前没有待办事项' : '暂无已完成事项'
})
const transferId = computed(() => route.query.transfer)
const transferInfo = ref(null)
const transferLoading = ref(false)
const transferBusy = ref(false)

async function loadTransfer() {
  if (!transferId.value) { transferInfo.value = null; return }
  transferLoading.value = true
  try {
    transferInfo.value = await api.get(`/api/transfers/${transferId.value}`, { silent: true })
  } catch {
    transferInfo.value = null
  } finally {
    transferLoading.value = false
  }
}
watch(transferId, loadTransfer, { immediate: true })

function clearSelection() {
  tableRef.value?.clearSelection()
  selectedTodos.value = []
}
function onSelectionChange(list) { selectedTodos.value = list || [] }
function onRowClick(row, column) {
  if (column?.type === 'selection') return
  go(row)
}
function onScopeChange() {
  if (scope.value !== 'all') filterUserId.value = null
  applyFilters()
}
function onStateChange() {
  filters.due = ''
  applyFilters()
}
function selectKind(kind) {
  if (kind === filters.kind) return
  filters.kind = kind
  applyFilters()
}
function setDate(key, event) {
  const input = event.target
  if (!input.validity.valid) {
    input.value = filters[key]
    ElMessage.warning('请检查产生日期，起始日期不能晚于结束日期')
    return
  }
  filters[key] = input.value
  applyFilters()
}
function removeFilter(key) {
  if (key === 'date') filters.created_from = filters.created_to = ''
  else filters[key] = ''
  applyFilters()
}
function resetFilters() {
  Object.assign(filters, emptyFilters)
  filterUserId.value = null
  applyFilters()
}
function changePage(next) {
  if (next === page.value) return
  page.value = next
  loadPage()
}
function applyFilters() {
  page.value = 1
  loadPage()
}

let searchTimer
let loadSeq = 0
onUnmounted(() => { clearTimeout(searchTimer); loadSeq++ })
function search(value) {
  // 输入等待期间也要作废旧请求和勾选，防止旧结果覆盖新条件。
  clearTimeout(searchTimer)
  if (!value.trim()) return applyFilters()
  loadSeq++
  clearSelection()
  loading.value = true
  searchTimer = setTimeout(applyFilters, 300)
}
async function loadPage() {
  clearTimeout(searchTimer)
  const seq = ++loadSeq
  clearSelection()
  loading.value = true
  loadError.value = ''
  try {
    const params = new URLSearchParams({ state: state.value, scope: scope.value, page: page.value, page_size: pageSize })
    if (scope.value === 'all' && filterUserId.value) params.set('user_id', String(filterUserId.value))
    for (const [key, value] of Object.entries(filters)) {
      if (value.trim()) params.set(key, value.trim())
    }
    const data = await api.get(`/api/todos?${params}`, { silent: true })
    if (seq !== loadSeq) return
    if (Array.isArray(data)) throw new Error('当前服务尚未支持分页筛选，请更新后端后重试')
    const lastPage = Math.max(1, Math.ceil(data.total / pageSize))
    // 末页的最后一条已读、办结或删除后，回到仍然有数据的最后一页。
    if (page.value > lastPage) {
      page.value = lastPage
      if (data.total) return loadPage()
    }
    rows.value = data.items
    total.value = data.total
    byKind.value = data.by_kind
  } catch (error) {
    if (seq !== loadSeq) return
    loadError.value = error.message || '待办加载失败'
    rows.value = []
    total.value = 0
    byKind.value = {}
  } finally {
    if (seq === loadSeq) loading.value = false
  }
}
// 角标只在进入、刷新或业务操作后更新，不能使用当前筛选结果。
function load() {
  api.get('/api/todos/count', { silent: true })
    .then(counts => { store.counts = counts })
    .catch(() => { /* 统计暂不可用时保留原角标。 */ })
  return loadPage()
}
async function read(t) { await api.post(`/api/todos/${t.id}/read`); load() }
async function forceClose(t) {
  const who = t.user_name ? `（归属：${t.user_name}）` : ''
  try {
    await ElMessageBox.confirm(
      `确认作为系统管理员直接关闭待办「${t.title}」${who}？如已绑定企微待办也将同步销项。`,
      '关闭待办',
      { type: 'warning', confirmButtonText: '确认关闭' }
    )
  } catch { return }
  await api.post(`/api/todos/${t.id}/close`)
  ElMessage.success('已关闭')
  load()
}
async function removeTodo(t) {
  const who = t.user_name ? `（归属：${t.user_name}）` : ''
  const wxHint = t.wecom_todo_id ? '如已绑定企微原生待办也将尝试同步销项。' : ''
  try {
    await ElMessageBox.confirm(
      `确认作为系统管理员永久删除待办「${t.title}」${who}？${wxHint}删除后无法恢复。`,
      '删除待办任务',
      { type: 'warning', confirmButtonText: '确认删除' }
    )
  } catch { return }
  await deleteTodo(t.id)
  ElMessage.success('已删除')
  load()
}
async function batchRemoveTodos() {
  if (!selectedTodos.value.length) return
  try {
    await ElMessageBox.confirm(
      `确认作为系统管理员永久删除已勾选的 ${selectedTodos.value.length} 条待办/通知？删除后无法恢复。`,
      '批量删除待办',
      { type: 'warning', confirmButtonText: '确认删除' }
    )
  } catch { return }
  batchDeleting.value = true
  try {
    const r = await batchDeleteTodos(selectedTodos.value.map(x => x.id))
    ElMessage.success(`已删除 ${r.deleted} 条待办`)
    clearSelection()
    load()
  } finally { batchDeleting.value = false }
}
async function pushToWeCom(t) {
  pushingId.value = t.id
  try {
    const res = await api.get(`/api/wecom/todos/drafts?ids=${t.id}`, { skipWeComTodo: true })
    const draft = res?.drafts?.[0]
    if (!draft) { ElMessage.warning('当前账号未绑定企业微信，无法推送到企微待办'); return }
    const r = await createWeComTodoDraft(api, draft)
    if (r.status === 'created') { ElMessage.success('已同步到企业微信「待办」'); load() }
  } finally { pushingId.value = null }
}
function openWeComTodo(t) { viewWeComTodo(api, t.wecom_todo_id) }
function isSupervision(t) {
  return t.is_notice && (t.level === 2 || t.title?.startsWith('【三级挂账】'))
}
function go(t) {
  if (isSupervision(t)) {
    if (t.state === 'OPEN' && t.user_id === store.user?.id) read(t)
    return
  }
  const link = todoLink(t, mobile.value)
  if (t.is_notice && t.state === 'OPEN' && (!t.user_id || t.user_id === store.user?.id)) api.post(`/api/todos/${t.id}/read`)
  if (link) router.push(link)
}
async function decideTransfer(accept) {
  transferBusy.value = true
  try {
    const line = await api.post(`/api/transfers/${transferId.value}/decide?accept=${accept}`)
    ElMessage.success(accept ? '已接收' : '已拒绝')
    router.replace(accept ? `${mobile.value ? '/m' : ''}/line/${line.id}` : `${mobile.value ? '/m' : ''}/todos`)
  } finally { transferBusy.value = false }
}
onMounted(async () => { if (inWx) wxTodoReady.value = await isWeComEnabled(api) })
useRefresh(() => {
  // 从首页重新打开同一地址时，缓存页签可能仍停在全员、已办或某一类型。
  if (route.query.from === 'dashboard' && route.query.scope === 'mine') {
    scope.value = 'mine'
    filterUserId.value = null
    const supervision = route.query.supervision === '1'
    state.value = supervision ? 'DONE' : 'OPEN'
    page.value = 1
    Object.assign(filters, emptyFilters, { kind: routeKind(), category: supervision ? 'notice' : '' })
  }
  return load()
})
</script>

<style scoped>
.todo-filters { display: block; padding: 12px 14px; }
.todo-toolbar, .todo-scope, .todo-extra, .todo-applied, .todo-pager {
  display: flex; align-items: center; flex-wrap: wrap; gap: 10px;
}
.todo-scope .todo-owner { max-width: 190px; }
.todo-toolbar :deep(.el-radio-button__inner) { padding: 9px 13px; }
.todo-toolbar :deep(.el-radio-button.is-active .el-radio-button__inner) { background: var(--brand); border-color: var(--brand); }
.todo-search { flex: 1 1 230px; min-width: 0; max-width: 340px; }
.todo-toggle { padding: 8px 10px; font-size: 13px; }
.todo-toggle.active { color: var(--brand); border-color: #c8dcf8; background: var(--brand-soft); }
.todo-toggle .el-icon:first-child { margin-right: 5px; }
.todo-toggle .el-icon:last-child { margin-left: 5px; }
.todo-toggle .up { transform: rotate(180deg); }
.todo-toggle + .el-button { margin: 0; }
.count-hint { margin-left: auto; font-variant-numeric: tabular-nums; }
.count-hint b { color: var(--ink); }
.todo-extra {
  margin-top: 11px; padding-top: 10px; border-top: 1px solid var(--line);
  gap: 10px 14px; color: var(--ink2); font-size: 12px;
}
.todo-field { flex: 1 1 125px; min-width: 0; display: grid; gap: 5px; }
.todo-period { flex: 2.3 1 300px; }
.date-range { display: grid; grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr); align-items: center; gap: 7px; }
.date-range input {
  min-width: 0; width: 100%; height: 32px; border: 1px solid var(--el-border-color);
  border-radius: 4px; padding: 0 9px; background: white; color: var(--ink); font: inherit; font-size: 13px;
}
.date-range input:focus { outline: 1px solid var(--brand); outline-offset: -1px; }
.todo-applied { margin-top: 9px; gap: 6px; }
.todo-pager {
  justify-content: space-between; margin: 0 0 14px; font-size: 12.5px; color: var(--ink2);
  font-variant-numeric: tabular-nums;
}
.deadline { color: var(--ink2); font-size: 12px; white-space: nowrap; }
.late { color: var(--bad); font-weight: 600; }
.kinds { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 12px; }
.kchip {
  border: 1px solid var(--line); background: #fff; border-radius: 16px;
  padding: 4px 12px; font: inherit; font-size: 12.5px; color: var(--ink); cursor: pointer;
}
.kchip b { margin-left: 3px; color: var(--brand); font-variant-numeric: tabular-nums; }
.kchip:hover { border-color: #a9c8ec; }
.kchip[aria-pressed="true"] { background: var(--brand); border-color: var(--brand); color: #fff; }
.kchip[aria-pressed="true"] b { color: #fff; }
.todos-mobile .page-head { justify-content: flex-end; margin-bottom: 8px; }
.todos-mobile .todo-filters { padding: 10px; }
.todos-mobile .todo-toolbar, .todos-mobile .todo-scope, .todos-mobile .todo-extra { gap: 8px; }
.todos-mobile .todo-scope, .todos-mobile .todo-period { flex-basis: 100%; }
.todos-mobile .todo-owner { flex: 1 1 125px; max-width: none; }
.todos-mobile .todo-search { flex-basis: 100%; max-width: none; order: 1; }
.todos-mobile .todo-toolbar :deep(.el-radio-button__inner) { padding-inline: 9px; }
.todos-mobile .todo-toggle { margin-left: auto; padding-inline: 7px; }
.todos-mobile .date-range { gap: 4px; }
.todos-mobile .date-range input { padding-inline: 3px; font-size: 12px; }
.todos-mobile .kinds { gap: 6px; }
.todos-mobile .kchip { padding: 6px 9px; }
.todos-mobile .todo-pager { justify-content: center; }
@media (max-width: 385px) {
  .todos-mobile .count-hint { order: 2; margin-left: 0; }
}
.transfer-card { border-color: #b7d2fa; background: #f8fbff; }
.tf-grid {
  display: grid; grid-template-columns: repeat(auto-fit, minmax(175px, 1fr)); gap: 8px 14px;
  padding: 10px 12px; border-radius: 8px; background: #fff; border: 1px solid var(--line); margin-bottom: 10px;
}
.tf-kv { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.tf-kv.full { grid-column: 1 / -1; }
.tf-kv .k { font-size: 11.5px; color: var(--ink2); }
.tf-kv .v { font-size: 13px; color: var(--ink); word-break: break-word; }
</style>
