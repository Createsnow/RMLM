<template>
  <div class="ml-wrap">
    <el-input
      v-if="searchable"
      v-model="q"
      placeholder="搜物料码 / 编码 / 名称 / 项目 / 持有人"
      clearable
      size="small"
      style="margin-bottom: 8px"
    >
      <template #prefix><el-icon><Search /></el-icon></template>
    </el-input>

    <!-- 横向可滑生命周期阶段条（带实时计数） -->
    <div class="m-stage-bar" role="tablist">
      <button
        v-for="t in stageTabs"
        :key="t.key"
        type="button"
        class="ms-pill"
        :class="[t.tone, { on: stage === t.key, has: counts[t.key] > 0 }]"
        @click="stage = t.key"
      >
        <span>{{ t.label }}</span>
        <b class="num">{{ counts[t.key] }}</b>
      </button>
    </div>

    <!-- 阶段简明指引 -->
    <div class="m-guide" :class="`mg-${activeGuide.tone}`">
      <b>{{ activeGuide.guideTitle }}：</b>{{ activeGuide.guide }}
    </div>

    <div v-loading="loading">
      <div
        v-for="l in filteredRows"
        :key="l.id"
        class="m-card"
        :class="{ 'm-crit': l.locked || l.status === 'S5', 'm-mine': l._flow.needsMyAction }"
        @click="$router.push(`/m/line/${l.id}`)"
      >
        <div class="m-card-head">
          <div class="cell-stack">
            <span class="cell-main">{{ l.material }}</span>
            <span class="cell-sub mono">{{ l.code }} · {{ l.material_code }}</span>
          </div>
          <div class="tag-group" style="justify-content: flex-end">
            <el-tag :type="STATUS_TYPE[l.status]" size="small">{{ l.status_name }}</el-tag>
          </div>
        </div>

        <div class="m-kv-grid">
          <div class="m-kv"><span class="k">项目</span><span class="v mono">{{ l.project || '—' }}</span></div>
          <div class="m-kv">
            <span class="k">归还期限</span>
            <span class="v num" :class="`mv-${l._due.tone}`">
              {{ l.due_date || '—' }}<template v-if="l._due.text !== l.due_date && l._due.text !== '—'">（{{ l._due.text }}）</template>
            </span>
          </div>
          <div v-if="scope === 'visible'" class="m-kv"><span class="k">持有人</span><span class="v">{{ l.holder || '—' }}</span></div>
          <div v-else class="m-kv"><span class="k">领用数量</span><span class="v num">{{ l.qty }} {{ l.unit }}</span></div>
          <div class="m-kv">
            <span class="k">当前结存</span>
            <span class="v num" :style="{ color: +l.balance > 0 ? 'var(--brand)' : 'var(--ink2)' }">
              <b>{{ l.balance }}</b> {{ l.unit }}
            </span>
          </div>
        </div>

        <BalanceBar :line="l" />

        <div class="m-next-foot">
          <div class="mn-left">
            <span class="m-owner" :class="{ mine: l._flow.ownerIsMe, crit: l._flow.urgency === 'critical' && l._flow.ownerIsMe }">
              {{ l._flow.ownerLabel }}
            </span>
            <span class="mn-txt" :class="`nl-${l._flow.urgency}`">{{ l._flow.shortNext }}</span>
          </div>
          <div class="mn-act" @click.stop>
            <el-button
              v-if="l.actions?.delete"
              size="small"
              link
              type="danger"
              @click="deleteLine(l)"
            >删除</el-button>
            <el-button
              v-if="l._flow.primaryAction && canQuickOp(l._flow.primaryAction.key)"
              size="small"
              :type="l._flow.primaryAction.type || 'primary'"
              :plain="!!l._flow.primaryAction.plain"
              @click="onQuickAction(l, l._flow.primaryAction)"
            >{{ l._flow.primaryAction.label }}</el-button>
            <el-button v-else size="small" link type="primary" @click="$router.push(`/m/line/${l.id}`)">详情 ›</el-button>
          </div>
        </div>
      </div>

      <el-empty v-if="!loading && !filteredRows.length" description="当前阶段暂无领用记录" :image-size="60" />
    </div>

    <LineOps v-if="opTarget" ref="inlineOps" :line="opTarget" mobile @done="load" />
  </div>
</template>

<script setup>
import { computed, nextTick, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { hasPerm, store } from '../../store'
import { api } from '../../api'
import { deleteLedgerLine, formatCascadeHint } from '../../apis/requisitions'
import { STATUS_TYPE } from '../../utils'
import { STAGE_GUIDE_MAP, compareLedgerRows, describeLineFlow, fmtDueCountdown, stageKeyOf } from '../../ledgerFlow'
import BalanceBar from '../BalanceBar.vue'
import LineOps from '../LineOps.vue'

const props = defineProps({
  scope: { type: String, default: 'visible' },
  searchable: Boolean
})

const router = useRouter()
const loading = ref(false)
const rawRows = ref([])
const q = ref('')
const stage = ref('active')
const opTarget = ref(null)
const inlineOps = ref(null)

const stageTabs = [
  { key: 'todo', label: '需我处理', tone: 'brand' },
  { key: 'active', label: '在制全览', tone: 'neutral' },
  { key: 'S0', label: '① 待签收', tone: 'warn' },
  { key: 'in_use', label: '② 在制流转', tone: 'brand' },
  { key: 'S5', label: '超期', tone: 'danger' },
  { key: 'S6', label: '③ 待单据', tone: 'warn' },
  { key: 'S7', label: '④ 已结案', tone: 'ok' },
  { key: 'all', label: '全部', tone: 'neutral' }
]

const enrichedRows = computed(() => {
  const user = store.user
  return rawRows.value.map(r => ({
    ...r,
    _flow: describeLineFlow(r, user, hasPerm),
    _due: fmtDueCountdown(r),
    _stage: stageKeyOf(r)
  }))
})

const counts = computed(() => {
  const c = { todo: 0, active: 0, S0: 0, in_use: 0, S5: 0, S6: 0, S7: 0, all: enrichedRows.value.length }
  for (const r of enrichedRows.value) {
    if (r._flow.needsMyAction) c.todo += 1
    if (r._stage === 'S0') { c.S0 += 1; c.active += 1 }
    else if (r._stage === 'in_use') { c.in_use += 1; c.active += 1 }
    else if (r._stage === 'S5') { c.S5 += 1; c.active += 1 }
    else if (r._stage === 'S6') c.S6 += 1
    else if (r._stage === 'S7') c.S7 += 1
  }
  return c
})

const activeGuide = computed(() => STAGE_GUIDE_MAP[stage.value] || STAGE_GUIDE_MAP.active)

const filteredRows = computed(() => {
  let list = enrichedRows.value
  if (stage.value === 'todo') list = list.filter(r => r._flow.needsMyAction)
  else if (stage.value === 'active') list = list.filter(r => !['S6', 'S7', 'VOID'].includes(r.status))
  else if (stage.value !== 'all') list = list.filter(r => r._stage === stage.value)
  const kw = q.value.trim().toLowerCase()
  if (kw) {
    list = list.filter(r =>
      [r.code, r.material_code, r.material, r.spec, r.project, r.holder, r.customer_code]
        .some(v => String(v || '').toLowerCase().includes(kw))
    )
  }
  return [...list].sort(compareLedgerRows)
})

function canQuickOp(key) {
  return ['sign', 'consume', 'return', 'scrap', 'accept_transfer', 'conclusion', 'detail'].includes(key)
}

async function onQuickAction(row, act) {
  if (['accept_transfer', 'conclusion', 'detail', 'unlock'].includes(act.key)) {
    return router.push(`/m/line/${row.id}`)
  }
  opTarget.value = row
  await nextTick()
  inlineOps.value?.open(act.key)
}

async function deleteLine(row) {
  const docHint = row.erp_doc_no ? `（关联金蝶单据：${row.erp_doc_no}）` : ''
  try {
    await ElMessageBox.confirm(
      `确认作为系统管理员强制删除领用行「${row.code}」${docHint}？将级联清理拆分子行、流转事件、退库分摊与待办，保留金蝶镜像并刷新对账（含已关账风险）。删除后无法恢复！`,
      '强制删除领用行',
      { type: 'warning', confirmButtonText: '确认删除' }
    )
  } catch { return }
  const res = await deleteLedgerLine(row.id)
  ElMessage.success(`已删除领用行 ${row.code}${formatCascadeHint(res)}`)
  await load()
}

async function load() {
  loading.value = true
  try {
    rawRows.value = await api.get(`/api/lines?scope=${props.scope}`)
  } finally {
    loading.value = false
  }
}

onMounted(load)
</script>

<style scoped>
.m-stage-bar {
  display: flex;
  gap: 6px;
  overflow-x: auto;
  padding-bottom: 6px;
  margin-bottom: 6px;
  scrollbar-width: none;
}
.m-stage-bar::-webkit-scrollbar { display: none; }

.ms-pill {
  flex: none;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 30px;
  padding: 0 11px;
  border-radius: 15px;
  border: 1px solid var(--line);
  background: #fff;
  color: #475569;
  font: inherit;
  font-size: 12.5px;
  cursor: pointer;
}
.ms-pill b { font-size: 12px; color: var(--ink3); }
.ms-pill.has.danger { border-color: #fca5a5; color: #b91c1c; background: #fff7f7; }
.ms-pill.has.danger b { color: #dc2626; }
.ms-pill.has.brand b { color: var(--brand); }
.ms-pill.has.warn b { color: #b45309; }
.ms-pill.on { background: var(--brand); border-color: var(--brand); color: #fff; font-weight: 600; }
.ms-pill.on b { color: #fff; }
.ms-pill.danger.on { background: #dc2626; border-color: #dc2626; }

.m-guide {
  padding: 8px 11px;
  border-radius: 8px;
  font-size: 12px;
  line-height: 1.5;
  color: #475569;
  background: #f2f7ff;
  border: 1px solid #dbeafe;
  margin-bottom: 10px;
}
.mg-warning { background: #fffbeb; border-color: #fde68a; color: #92400e; }
.mg-danger { background: #fef2f2; border-color: #fecaca; color: #991b1b; }
.mg-success { background: #f0fdf4; border-color: #bbf7d0; color: #166534; }
.mg-neutral { background: #f8fafd; border-color: var(--line); }

.m-card.m-mine { border-left: 3px solid var(--brand); }
.m-card.m-crit { border-left: 3px solid #dc2626; background: #fffbfb; }

.mv-danger { color: #b91c1c !important; font-weight: 600 !important; }
.mv-warning { color: #b45309 !important; font-weight: 600 !important; }

.m-next-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-top: 9px;
  padding-top: 8px;
  border-top: 1px solid var(--line-soft);
}
.mn-left {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 3px;
}
.m-owner {
  display: inline-flex;
  align-items: center;
  width: fit-content;
  height: 18px;
  padding: 0 6px;
  border-radius: 9px;
  font-size: 10.5px;
  font-weight: 600;
  background: #eef2f7;
  color: #475569;
}
.m-owner.mine { background: #dbeafe; color: #1d4ed8; }
.m-owner.crit { background: #fee2e2; color: #b91c1c; }
.mn-txt {
  font-size: 12px;
  color: #475569;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.nl-critical { color: #b91c1c; font-weight: 600; }
.nl-action { color: #1e40af; }
.nl-waiting { color: #92400e; }
.nl-done { color: var(--ink3); }
.mn-act { flex: none; display: inline-flex; align-items: center; gap: 6px; }
</style>
