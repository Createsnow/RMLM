<template>
  <div>
    <div class="page-head">
      <h2 v-if="!mobile">{{ scope === 'all' ? '全员待办' : '我的待办' }}</h2>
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
    </div>
    <!-- 按类型筛选：一眼看出各类事项有几件 -->
    <div v-if="kinds.length > 1 || kind" class="kinds">
      <button type="button" class="kchip" :class="{ on: !kind }" @click="kind = ''">全部 <b>{{ all.length }}</b></button>
      <button v-for="k in kinds" :key="k.kind" type="button" class="kchip" :class="{ on: kind === k.kind }" @click="kind = k.kind">
        {{ TODO_KINDS[k.kind] || k.kind }} <b>{{ k.n }}</b>
      </button>
    </div>
    <div v-if="transferId" class="card">
      <h3>确认接收转交</h3>
      <div class="muted" style="margin-bottom: 10px">确认后您成为持有人，超期责任随之转移。</div>
      <el-button type="primary" @click="decideTransfer(true)">确认接收</el-button>
      <el-button @click="decideTransfer(false)">拒绝</el-button>
    </div>
    <div class="card" style="padding: 0">
      <div v-for="t in rows" :key="t.id" class="todo" @click="go(t)">
        <el-tag size="small" :type="t.is_notice ? 'info' : t.level > 1 ? 'danger' : 'primary'">{{ t.level > 1 ? `${t.level} 级` : '' }}{{ TODO_KINDS[t.kind] || t.kind }}</el-tag>
        <el-tag v-if="scope === 'all' && t.user_name" size="small" type="info" effect="plain">{{ t.user_name }}</el-tag>
        <div class="tt">
          <div>{{ t.title }}</div>
          <div class="muted">{{ t.created_at }}<span v-if="t.due_at" :style="{ color: t.overdue ? '#c0392b' : '' }"> · 期限 {{ t.due_at }}</span></div>
        </div>
        <el-button v-if="t.is_notice && t.state === 'OPEN'" size="small" text @click.stop="read(t)">已读</el-button>
        <template v-else-if="!t.is_notice">
          <el-tag
            v-if="t.wecom_todo_id"
            size="small"
            type="success"
            effect="plain"
            :style="inWx ? 'cursor: pointer' : ''"
            @click.stop="inWx && openWeComTodo(t)"
          >企微待办</el-tag>
          <el-button
            v-else-if="t.state === 'OPEN' && wxTodoReady"
            size="small"
            type="primary"
            plain
            :loading="pushingId === t.id"
            @click.stop="pushToWeCom(t)"
          >推到企微待办</el-button>
          <el-button
            v-if="t.state === 'OPEN' && isAdmin()"
            size="small"
            text
            type="danger"
            @click.stop="forceClose(t)"
          >关闭</el-button>
        </template>
      </div>
      <el-empty v-if="!rows.length" description="暂无" />
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api } from '../api'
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
const all = ref([])
const kind = ref(typeof route.query.kind === 'string' ? route.query.kind : '')
const inWx = inWeCom()
const wxTodoReady = ref(false)
const pushingId = ref(null)
const kinds = computed(() => {
  const m = new Map()
  for (const t of all.value) m.set(t.kind, (m.get(t.kind) || 0) + 1)
  return [...m].map(([k, n]) => ({ kind: k, n }))
})
const rows = computed(() => kind.value ? all.value.filter(t => t.kind === kind.value) : all.value)
const transferId = computed(() => route.query.transfer)

function onScopeChange() {
  if (scope.value !== 'all') filterUserId.value = null
  load()
}
async function load() {
  const params = new URLSearchParams({ state: state.value, scope: scope.value })
  if (scope.value === 'all' && filterUserId.value) params.set('user_id', String(filterUserId.value))
  all.value = await api.get(`/api/todos?${params.toString()}`)
  store.counts = await api.get('/api/todos/count')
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
async function pushToWeCom(t) {
  pushingId.value = t.id
  try {
    const res = await api.get(`/api/wecom/todos/drafts?ids=${t.id}`, { skipWeComTodo: true })
    const draft = res?.drafts?.[0]
    if (!draft) {
      ElMessage.warning('当前账号未绑定企业微信，无法推送到企微待办')
      return
    }
    const r = await createWeComTodoDraft(api, draft)
    if (r.status === 'created') {
      ElMessage.success('已同步到企业微信「待办」')
      load()
    }
  } finally {
    pushingId.value = null
  }
}
function openWeComTodo(t) {
  viewWeComTodo(api, t.wecom_todo_id)
}
function go(t) {
  const link = todoLink(t, mobile.value)
  if (t.is_notice && t.state === 'OPEN' && (!t.user_id || t.user_id === store.user?.id)) api.post(`/api/todos/${t.id}/read`)
  if (link) router.push(link)
}
async function decideTransfer(accept) {
  const line = await api.post(`/api/transfers/${transferId.value}/decide?accept=${accept}`)
  ElMessage.success(accept ? '已接收' : '已拒绝')
  router.replace(`${mobile.value ? '/m' : ''}/line/${line.id}`)
}
onMounted(async () => {
  if (inWx) wxTodoReady.value = await isWeComEnabled(api)
})
useRefresh(load)
</script>

<style scoped>
.todo { display: flex; align-items: center; gap: 10px; padding: 12px 14px; border-bottom: 1px solid var(--line); cursor: pointer; }
.todo:hover { background: #f7f9fc; }
.tt { flex: 1; font-size: 13.5px; }
.kinds { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 12px; }
.kchip { border: 1px solid var(--line); background: #fff; border-radius: 16px; padding: 4px 12px; font: inherit; font-size: 13px; color: var(--ink); cursor: pointer; }
.kchip b { margin-left: 2px; color: var(--brand); font-variant-numeric: tabular-nums; }
.kchip:hover { border-color: #a9c8ec; }
.kchip.on { background: var(--brand); border-color: var(--brand); color: #fff; }
.kchip.on b { color: #fff; }
</style>
