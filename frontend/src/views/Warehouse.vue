<template>
  <div class="wh-page">
    <!-- 统一极简顶栏 -->
    <header class="page-head">
      <div class="head-title">
        <div class="head-row">
          <h2>出入库作业</h2>
          <el-popover placement="bottom-start" :width="600" trigger="click" popper-class="wh-guide-pop">
            <template #reference>
              <button type="button" class="guide-trigger">
                <el-icon :size="14"><QuestionFilled /></el-icon>
                <span>作业流程速查</span>
              </button>
            </template>
            <div class="wg-wrap">
              <div class="wg-head">
                <b>出入库作业统一指引（左看中台待办 → 右配金蝶单据）</b>
                <span class="muted">全量金蝶同步单据与定时设置请前往「基础数据 → 金蝶单据」</span>
              </div>
              <div class="wg-list">
                <div v-for="g in GUIDE_ITEMS" :key="g.title" class="wg-item">
                  <div class="wg-top">
                    <span class="wg-badge" :class="`tone-${g.tone}`">{{ g.title }}</span>
                    <span class="wg-steps">{{ g.steps }}</span>
                  </div>
                  <div class="wg-rule">{{ g.rule }}</div>
                </div>
              </div>
            </div>
          </el-popover>
        </div>
        <span class="sub">领料专员统一作业台：左看中台待办任务、右配金蝶同步单据，一站完成出库配单、退废核销与实物收货确认</span>
      </div>

      <div class="head-actions">
        <el-tooltip
          v-if="hasPerm('erp:manage') && syncStatus.configured"
          :content="`最近同步：${syncStatus.last_run_at || '尚未同步'}（全量同步与定时设置请前往「金蝶单据」）`"
          placement="bottom"
        >
          <el-button size="small" :loading="syncing" @click="doSyncK3">
            <el-icon v-if="!syncing"><Download /></el-icon>同步最新
          </el-button>
        </el-tooltip>
        <el-button v-if="hasPerm('erp:view')" size="small" @click="router.push('/erp')">
          <el-icon><Files /></el-icon>金蝶单据
        </el-button>
        <el-tooltip content="刷新当前作业台" placement="bottom">
          <el-button size="small" :loading="loading" @click="refreshAll">
            <el-icon v-if="!loading"><Refresh /></el-icon>
          </el-button>
        </el-tooltip>
      </div>
    </header>

    <!-- 轻量单行全局态势条 -->
    <div class="stat-bar">
      <button
        v-if="canIssue"
        type="button"
        class="stat-item"
        :class="{ active: activeTab === 'issue' }"
        @click="jumpTab('issue')"
      >
        <span class="st-label">待开单申请</span>
        <span class="st-val num" :class="issueStats.pendingReqs ? 'b' : 'muted-v'">
          {{ issueStats.pendingReqs }}
        </span>
        <span class="st-note">
          待接 {{ issueStats.unclaimed }} · 未绑金蝶单 {{ issueStats.unboundDocs }}
          <template v-if="issueStats.sugCount"> · 建议 {{ issueStats.sugCount }}</template>
        </span>
      </button>

      <div v-if="canIssue && canDispose" class="stat-divider" />

      <button
        v-if="canDispose"
        type="button"
        class="stat-item"
        :class="{ active: activeTab === 'return' }"
        @click="jumpTab('return')"
      >
        <span class="st-label">待核销退库</span>
        <span class="st-val num" :class="dispSummary.return_pending_events ? 'b' : 'muted-v'">
          {{ dispSummary.return_pending_events }}
        </span>
        <span class="st-note">
          待摊退料单 {{ dispSummary.return_unalloc_docs }} 张
          <template v-if="dispSummary.return_overdue_events"> · 超期 {{ dispSummary.return_overdue_events }}</template>
        </span>
      </button>

      <div v-if="canDispose" class="stat-divider" />

      <button
        v-if="canDispose"
        type="button"
        class="stat-item"
        :class="{ active: activeTab === 'scrap' }"
        @click="jumpTab('scrap')"
      >
        <span class="st-label">待核销报废</span>
        <span class="st-val num" :class="scrapActionTotal ? 'a' : 'muted-v'">
          {{ dispSummary.scrap_open_batches }}
        </span>
        <span class="st-note">
          待入批 {{ dispSummary.scrap_unbatched_events }} 项
          <template v-if="dispSummary.scrap_unbatched_boxes"> ({{ dispSummary.scrap_unbatched_boxes }}箱)</template>
          · 报废单 {{ dispSummary.scrap_unalloc_docs }} 张
        </span>
      </button>

      <div v-if="canDispose" class="stat-divider" />

      <button
        v-if="canDispose"
        type="button"
        class="stat-item"
        :class="{ highlight: dispSummary.pending_receive_managed > 0, danger: dispSummary.overdue_total > 0 && !dispSummary.pending_receive_managed }"
        @click="jumpReceiveQueue"
      >
        <span class="st-label">待确认实物</span>
        <span class="st-val num" :class="dispSummary.pending_receive_managed ? 'g' : 'muted-v'">
          {{ dispSummary.pending_receive_managed }}
        </span>
        <span class="st-note">
          退料 {{ dispSummary.return_pending_receive }} · 报废 {{ dispSummary.scrap_pending_receive }}
          <template v-if="dispSummary.overdue_total"> · 超期预警 {{ dispSummary.overdue_total }}</template>
        </span>
      </button>
    </div>

    <!-- 三平级页签：出库配单 | 退库核销 | 报废核销 -->
    <el-tabs v-model="activeTab" class="page-tabs">
      <el-tab-pane v-if="canIssue" name="issue">
        <template #label>
          <span class="tab-lbl">
            出库配单
            <span v-if="issueStats.pendingReqs" class="tab-badge primary">{{ issueStats.pendingReqs }}</span>
            <span v-else-if="issueStats.unboundDocs" class="tab-badge warn">单 {{ issueStats.unboundDocs }}</span>
          </span>
        </template>
        <Issue
          ref="issueRef"
          embedded
          @stats="onIssueStats"
          @changed="loadHeaderMeta"
        />
      </el-tab-pane>

      <el-tab-pane v-if="canDispose" name="return">
        <template #label>
          <span class="tab-lbl">
            退库核销
            <span v-if="dispSummary.return_pending_events" class="tab-badge primary">{{ dispSummary.return_pending_events }}</span>
            <span v-else-if="dispSummary.return_pending_receive" class="tab-badge ok">收 {{ dispSummary.return_pending_receive }}</span>
          </span>
        </template>
        <Returns
          ref="returnsRef"
          embedded
          @changed="loadHeaderMeta"
          @open-fetch="openFetchDlg('TL')"
        />
      </el-tab-pane>

      <el-tab-pane v-if="canDispose" name="scrap">
        <template #label>
          <span class="tab-lbl">
            报废核销
            <span v-if="scrapActionTotal" class="tab-badge warn">{{ scrapActionTotal }}</span>
            <span v-else-if="dispSummary.scrap_pending_receive" class="tab-badge ok">收 {{ dispSummary.scrap_pending_receive }}</span>
          </span>
        </template>
        <Scrap
          ref="scrapRef"
          embedded
          @changed="loadHeaderMeta"
          @open-fetch="openFetchDlg('BF')"
        />
      </el-tab-pane>
    </el-tabs>

    <!-- 共享轻量弹窗：核销缺单时按单号从金蝶即时取单 -->
    <el-dialog v-model="fetchDlg" title="按单号从金蝶取单" width="460px" destroy-on-close>
      <el-form label-width="88px">
        <el-form-item label="单据类型" required>
          <el-radio-group v-model="fetchForm.doc_type">
            <el-radio-button value="TL">TL 退料入库单</el-radio-button>
            <el-radio-button value="BF">BF 报废出库单</el-radio-button>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="金蝶单号" required>
          <el-input
            v-model="fetchForm.no"
            placeholder="如 QTRK…（其他入库单）或 QTCK…"
            @keyup.enter="doFetchOne"
          />
        </el-form-item>
      </el-form>
      <div class="muted" style="line-height: 1.55">
        按输入单号从金蝶拉取并更新本地单据镜像；取回后将自动切至对应页签并定位该单据。
      </div>
      <template #footer>
        <el-button @click="fetchDlg = false">取消</el-button>
        <el-button type="primary" :loading="fetching" :disabled="!fetchForm.no.trim()" @click="doFetchOne">
          取回并定位
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, nextTick, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { api } from '../api'
import { hasPerm } from '../store'
import { useRefresh } from '../useRefresh'
import Issue from './Issue.vue'
import Returns from './Returns.vue'
import Scrap from './Scrap.vue'

const route = useRoute()
const router = useRouter()

const GUIDE_ITEMS = [
  {
    title: '出库配单',
    tone: 'primary',
    steps: '左选待开单申请 → 接单锁定 → 右侧绑定金蝶领料单（LL / AB）生成领用行 → 通知使用人签收',
    rule: '支持备注自动匹配一键绑、多单分批补齐、未签收错绑撤绑及退单打回；切至「未绑金蝶单」可直接处理有单无明细补登。'
  },
  {
    title: '退库核销',
    tone: 'ok',
    steps: '左看待核销退库记录 → 右选同源金蝶退料单（TL）试算分摊 → 勾选「同时确认实物已收货」一步闭环',
    rule: '优先按源领料单精确匹配，其次按时间先进先出；已核销但未确认收货或历史源单可在「待收实物单」批量勾选确认。'
  },
  {
    title: '报废核销',
    tone: 'warn',
    steps: '整件报废按箱一键生成批次 → 选批次匹配同源金蝶报废单（BF）核销 → 同步确认实物交仓',
    rule: '仅整件报废走本流程（残料已在台账按损耗清零）；报废单量不足时可分次挂单直至摊满。'
  }
]

const canIssue = computed(() => hasPerm('issue:view'))
const canDispose = computed(() => hasPerm('disposal:view'))

function resolveTab(raw) {
  const v = String(raw || '').toLowerCase()
  if ((v === 'return' || v === 'returns' || v === 'receive') && canDispose.value) return 'return'
  if (v === 'scrap' && canDispose.value) return 'scrap'
  if (v === 'issue' && canIssue.value) return 'issue'
  if (canIssue.value) return 'issue'
  if (canDispose.value) return 'return'
  return 'issue'
}

const activeTab = ref(resolveTab(route.query.tab))
const issueRef = ref(null)
const returnsRef = ref(null)
const scrapRef = ref(null)

const loading = ref(false)
const syncing = ref(false)
const syncStatus = ref({ configured: false })

const issueStats = reactive({
  pendingReqs: 0,
  unclaimed: 0,
  partial: 0,
  pendingItems: 0,
  unboundDocs: 0,
  unsignedLines: 0,
  sugCount: 0
})

const dispSummary = reactive({
  return_pending_events: 0,
  return_overdue_events: 0,
  return_unalloc_docs: 0,
  return_pending_receive: 0,
  return_pending_receive_history: 0,
  scrap_unbatched_events: 0,
  scrap_unbatched_boxes: 0,
  scrap_open_batches: 0,
  scrap_overdue_events: 0,
  scrap_unalloc_docs: 0,
  scrap_pending_receive: 0,
  scrap_pending_receive_history: 0,
  pending_receive_managed: 0,
  pending_receive_history: 0,
  overdue_total: 0
})

const scrapActionTotal = computed(() => dispSummary.scrap_open_batches + dispSummary.scrap_unbatched_events)

const fetchDlg = ref(false)
const fetching = ref(false)
const fetchForm = reactive({ doc_type: 'TL', no: '' })

function onIssueStats(st) {
  Object.assign(issueStats, st || {})
}

async function applyRouteIntent() {
  const nextTab = resolveTab(route.query.tab)
  if (route.query.tab && nextTab !== activeTab.value) {
    activeTab.value = nextTab
  }
  await nextTick()
  const qView = String(route.query.view || '').toLowerCase()
  const qDoc = Number(route.query.doc || 0)
  const qReq = Number(route.query.req || 0)
  const qKw = typeof route.query.q === 'string' ? route.query.q : ''

  if (activeTab.value === 'issue') {
    if (qView === 'unbound') {
      issueRef.value?.openUnboundDocs?.(qKw)
    } else if (qReq) {
      issueRef.value?.focusReq?.(qReq)
    }
  } else if (activeTab.value === 'return') {
    if (qView === 'receive' || String(route.query.tab || '').toLowerCase() === 'receive') {
      await returnsRef.value?.openReceiveQueue?.(qDoc || null)
    } else if (qDoc) {
      await returnsRef.value?.focusDoc?.(qDoc)
    }
  } else if (activeTab.value === 'scrap') {
    if (qView === 'receive') {
      await scrapRef.value?.openReceiveQueue?.(qDoc || null)
    } else if (qDoc) {
      await scrapRef.value?.focusDoc?.(qDoc)
    }
  }
}

watch(
  () => [route.query.tab, route.query.view, route.query.doc, route.query.req, route.query.q],
  () => { applyRouteIntent() }
)

async function loadHeaderMeta() {
  loading.value = true
  try {
    const tasks = []
    if (canDispose.value) {
      tasks.push(api.get('/api/disposal/summary').then(s => Object.assign(dispSummary, s)).catch(() => {}))
    }
    if (hasPerm('erp:manage') || hasPerm('erp:view')) {
      tasks.push(api.get('/api/erp/docs/sync/status').then(st => { syncStatus.value = st }).catch(() => {}))
    }
    await Promise.all(tasks)
  } finally {
    loading.value = false
  }
}

async function refreshAll() {
  await Promise.all([
    loadHeaderMeta(),
    issueRef.value?.load?.(),
    returnsRef.value?.load?.(),
    scrapRef.value?.load?.()
  ])
}

async function jumpTab(tabName) {
  activeTab.value = tabName
  await nextTick()
  if (tabName === 'return') returnsRef.value?.openPendingQueue?.()
  else if (tabName === 'scrap') scrapRef.value?.openPendingQueue?.()
}

async function jumpReceiveQueue() {
  if (!canDispose.value) return
  const preferScrap = dispSummary.return_pending_receive === 0 && dispSummary.scrap_pending_receive > 0
  activeTab.value = preferScrap ? 'scrap' : 'return'
  await nextTick()
  if (activeTab.value === 'scrap') await scrapRef.value?.openReceiveQueue?.()
  else await returnsRef.value?.openReceiveQueue?.()
}

async function doSyncK3() {
  syncing.value = true
  try {
    const r = await api.post('/api/erp/docs/sync')
    ElMessage[r.errors?.length ? 'warning' : 'success'](
      `金蝶同步完成：取回 ${r.fetched}（领料 ${r.out_fetched ?? r.fetched}，退废 ${r.in_fetched ?? 0}），新增 ${r.created}，更新 ${r.updated}${r.auto_bound ? `，自动绑 ${r.auto_bound}` : ''}`
    )
    await refreshAll()
  } finally {
    syncing.value = false
  }
}

function openFetchDlg(presetType) {
  fetchForm.doc_type = presetType === 'BF' || presetType === 'TL'
    ? presetType
    : (activeTab.value === 'scrap' ? 'BF' : 'TL')
  fetchForm.no = ''
  fetchDlg.value = true
}

async function doFetchOne() {
  fetching.value = true
  try {
    const d = await api.post('/api/erp/docs/fetch', {
      no: fetchForm.no.trim(),
      doc_type: fetchForm.doc_type
    })
    if (!d.erp_approved) {
      ElMessage.warning(`已取回 ${d.no}，但该单在金蝶尚未审核或已作废，审核生效后才能核销与确认实物`)
    } else {
      ElMessage.success(`已取回 ${d.no}`)
    }
    fetchDlg.value = false
    const targetTab = d.doc_type === 'BF' ? 'scrap' : 'return'
    activeTab.value = targetTab
    await loadHeaderMeta()
    await nextTick()
    if (targetTab === 'scrap') await scrapRef.value?.focusDoc?.(d.id)
    else await returnsRef.value?.focusDoc?.(d.id)
  } finally {
    fetching.value = false
  }
}

useRefresh(async () => {
  await loadHeaderMeta()
  await applyRouteIntent()
})
</script>

<style scoped>
.wh-page {
  min-width: 0;
}
.guide-trigger {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 3px 10px;
  border-radius: 999px;
  border: 1px solid #d5e4fa;
  background: var(--brand-soft);
  color: var(--brand);
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
  transition: background 0.15s, border-color 0.15s;
}
.guide-trigger:hover {
  background: #e1eeff;
  border-color: #b4d0fa;
}

.wg-wrap { display: flex; flex-direction: column; gap: 10px; }
.wg-head { display: flex; flex-direction: column; gap: 3px; padding-bottom: 8px; border-bottom: 1px solid var(--line-soft); }
.wg-head b { font-size: 14px; color: var(--ink); }
.wg-list { display: flex; flex-direction: column; gap: 9px; }
.wg-item { padding: 8px 10px; border-radius: 8px; background: var(--surface-sub); border: 1px solid var(--line-soft); }
.wg-top { display: flex; align-items: baseline; gap: 8px; line-height: 1.5; }
.wg-badge { flex-shrink: 0; font-size: 11.5px; font-weight: 700; padding: 1px 7px; border-radius: 5px; }
.wg-badge.tone-primary { background: #e8f1ff; color: var(--brand); }
.wg-badge.tone-warn { background: #fef3c7; color: var(--warn); }
.wg-badge.tone-ok { background: #e7f6ee; color: var(--ok); }
.wg-steps { font-size: 12.5px; color: var(--ink); font-weight: 500; }
.wg-rule { font-size: 12px; color: var(--ink2); margin-top: 4px; line-height: 1.45; }

.stat-bar {
  display: flex;
  align-items: stretch;
  background: var(--surface);
  border: 1px solid var(--line);
  border-radius: var(--radius);
  margin-bottom: 12px;
  overflow: hidden;
}
.stat-item {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 2px;
  padding: 10px 16px;
  background: transparent;
  border: none;
  cursor: pointer;
  text-align: left;
  transition: background 0.14s;
}
.stat-item:hover { background: var(--surface-sub); }
.stat-item.active { background: #f4f8ff; box-shadow: inset 0 -2px 0 var(--brand); }
.stat-item.highlight { background: #f7fbf9; }
.stat-item.danger { background: #fff9f8; }
.stat-divider { width: 1px; background: var(--line-soft); margin: 10px 0; }
.st-label { font-size: 12px; color: var(--ink2); font-weight: 500; }
.st-val { font-size: 21px; font-weight: 700; line-height: 1.25; }
.st-val.b { color: var(--brand); }
.st-val.a { color: var(--warn); }
.st-val.g { color: var(--ok); }
.st-val.muted-v { color: var(--ink3); }
.st-note {
  font-size: 11.5px;
  color: var(--ink2);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  max-width: 100%;
}

.tab-lbl { display: inline-flex; align-items: center; gap: 6px; }
.tab-badge {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 18px;
  height: 18px;
  padding: 0 6px;
  border-radius: 9px;
  font-size: 11px;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}
.tab-badge.primary { background: #e8f1ff; color: var(--brand); }
.tab-badge.warn { background: #fef3c7; color: var(--warn); }
.tab-badge.ok { background: #e7f6ee; color: var(--ok); }

@media (max-width: 960px) {
  .stat-bar { flex-wrap: wrap; }
  .stat-item { flex: 1 1 48%; border-bottom: 1px solid var(--line-soft); }
  .stat-divider { display: none; }
}
</style>
