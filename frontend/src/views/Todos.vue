<template>
  <div>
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

    <div class="filter-bar">
      <el-radio-group v-if="isAdmin()" v-model="scope" size="small" @change="onScopeChange">
        <el-radio-button value="mine">我的待办</el-radio-button>
        <el-radio-button value="all">全员待办</el-radio-button>
      </el-radio-group>
      <el-radio-group v-model="state" size="small" @change="load">
        <el-radio-button value="OPEN">未完成</el-radio-button>
        <el-radio-button value="DONE">已完成</el-radio-button>
      </el-radio-group>
      <RemoteSelect
        v-if="isAdmin() && scope === 'all'"
        v-model="filterUserId"
        kind="user"
        placeholder="按人员筛选（全部）"
        style="width: 190px"
        @update:model-value="load"
      />
      <span class="grow" />
      <span class="count-hint">显示 <b>{{ rows.length }}</b> 条</span>
    </div>

    <!-- 按类型快速筛选 -->
    <div v-if="kinds.length > 1 || kind" class="kinds">
      <button type="button" class="kchip" :class="{ on: !kind }" @click="kind = ''">全部 <b>{{ all.length }}</b></button>
      <button v-for="k in kinds" :key="k.kind" type="button" class="kchip" :class="{ on: kind === k.kind }" @click="kind = k.kind">
        {{ TODO_KINDS[k.kind] || k.kind }} <b>{{ k.n }}</b>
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
        <div class="muted" style="margin-bottom: 10px">确认接收后您成为当前持有人，后续结存与超期责任随之转移。</div>
        <div style="display: flex; gap: 8px; flex-wrap: wrap">
          <el-button v-if="transferInfo.can_decide" type="primary" :loading="transferBusy" @click="decideTransfer(true)">确认接收</el-button>
          <el-button v-if="transferInfo.can_decide" :loading="transferBusy" @click="decideTransfer(false)">拒绝转交</el-button>
          <el-button link type="primary" @click="router.push(`${mobile ? '/m' : ''}/line/${transferInfo.line_id}`)">查看物料详情 ›</el-button>
        </div>
      </template>
      <template v-else-if="!transferLoading">
        <div class="muted" style="margin-bottom: 10px">确认后您成为持有人，超期责任随之转移。</div>
        <el-button type="primary" :loading="transferBusy" @click="decideTransfer(true)">确认接收</el-button>
        <el-button :loading="transferBusy" @click="decideTransfer(false)">拒绝</el-button>
      </template>
    </div>

    <!-- PC 表格视图 -->
    <div v-if="!mobile" class="table-card" v-loading="loading">
      <el-table
        ref="tableRef"
        :data="rows"
        row-key="id"
        empty-text="当前没有待办事项"
        style="cursor: pointer"
        @row-click="onRowClick"
        @selection-change="onSelectionChange"
      >
        <el-table-column v-if="isAdmin()" type="selection" width="42" />
        <el-table-column label="事项类型" width="140">
          <template #default="{ row }">
            <div class="tag-group">
              <el-tag size="small" :type="row.is_notice ? 'info' : row.level > 1 ? 'danger' : 'primary'">
                {{ TODO_KINDS[row.kind] || row.kind }}
              </el-tag>
              <el-tag v-if="row.level > 1" size="small" type="danger" effect="dark">{{ row.level }}级</el-tag>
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
        <el-table-column label="截止期限" width="150">
          <template #default="{ row }">
            <span v-if="row.due_at" class="num" :style="{ color: row.overdue ? '#c0392b' : 'var(--ink2)', fontWeight: row.overdue ? 600 : 400 }">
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
              <el-button v-if="todoLink(row, false)" size="small" link type="primary" @click="go(row)">处理 ›</el-button>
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
              {{ t.level > 1 ? `${t.level}级 · ` : '' }}{{ TODO_KINDS[t.kind] || t.kind }}
            </el-tag>
            <el-tag v-if="scope === 'all' && t.user_name" size="small" type="info" effect="plain">{{ t.user_name }}</el-tag>
          </div>
          <span v-if="t.overdue" class="muted" style="color: #c0392b; font-weight: 600">已超期</span>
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
      <el-empty v-if="!rows.length" description="暂无待办" :image-size="60" />
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, ref, watch } from 'vue'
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
const all = ref([])
const kind = ref(typeof route.query.kind === 'string' ? route.query.kind : '')
const inWx = inWeCom()
const wxTodoReady = ref(false)
const pushingId = ref(null)
const tableRef = ref(null)
const selectedTodos = ref([])
const batchDeleting = ref(false)

const kinds = computed(() => {
  const m = new Map()
  for (const t of all.value) m.set(t.kind, (m.get(t.kind) || 0) + 1)
  return [...m].map(([k, n]) => ({ kind: k, n }))
})
const rows = computed(() => kind.value ? all.value.filter(t => t.kind === kind.value) : all.value)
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
  clearSelection()
  load()
}
async function load() {
  loading.value = true
  try {
    const params = new URLSearchParams({ state: state.value, scope: scope.value })
    if (scope.value === 'all' && filterUserId.value) params.set('user_id', String(filterUserId.value))
    const [list, counts] = await Promise.all([
      api.get(`/api/todos?${params.toString()}`),
      api.get('/api/todos/count')
    ])
    all.value = list
    store.counts = counts
    clearSelection()
  } finally { loading.value = false }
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
function go(t) {
  const link = todoLink(t, mobile.value)
  if (t.is_notice && t.state === 'OPEN' && (!t.user_id || t.user_id === store.user?.id)) api.post(`/api/todos/${t.id}/read`)
  if (link) router.push(link)
}
async function decideTransfer(accept) {
  transferBusy.value = true
  try {
    const line = await api.post(`/api/transfers/${transferId.value}/decide?accept=${accept}`)
    ElMessage.success(accept ? '已接收' : '已拒绝')
    router.replace(`${mobile.value ? '/m' : ''}/line/${line.id}`)
  } finally { transferBusy.value = false }
}
onMounted(async () => { if (inWx) wxTodoReady.value = await isWeComEnabled(api) })
useRefresh(load)
</script>

<style scoped>
.kinds { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 12px; }
.kchip {
  border: 1px solid var(--line); background: #fff; border-radius: 16px;
  padding: 4px 12px; font: inherit; font-size: 12.5px; color: var(--ink); cursor: pointer;
}
.kchip b { margin-left: 3px; color: var(--brand); font-variant-numeric: tabular-nums; }
.kchip:hover { border-color: #a9c8ec; }
.kchip.on { background: var(--brand); border-color: var(--brand); color: #fff; }
.kchip.on b { color: #fff; }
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
