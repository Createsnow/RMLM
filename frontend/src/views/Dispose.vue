<template>
  <div class="dispose-page">
    <!-- 极简顶栏 + 流程速查浮层 + 两页签共享金蝶操作 -->
    <header class="page-head">
      <div class="head-title">
        <div class="head-row">
          <h2>退废核销</h2>
          <el-popover placement="bottom-start" :width="600" trigger="click" popper-class="dispose-guide-pop">
            <template #reference>
              <button type="button" class="guide-trigger">
                <el-icon :size="14"><QuestionFilled /></el-icon>
                <span>流程与规则速查</span>
              </button>
            </template>
            <div class="dg-wrap">
              <div class="dg-head">
                <b>退废核销双通道作业指引</b>
                <span class="muted">实物收货确认已直接内嵌在单据卡片中，无需切换单独页签</span>
              </div>
              <div class="dg-list">
                <div v-for="item in DISPOSAL_CHEATSHEET" :key="item.channel" class="dg-item">
                  <div class="dg-top">
                    <span class="dg-badge" :class="`tone-${item.tone}`">{{ item.channel }}</span>
                    <span class="dg-steps">{{ item.steps }}</span>
                  </div>
                  <div class="dg-rule">{{ item.rule }}</div>
                </div>
              </div>
            </div>
          </el-popover>
        </div>
        <span class="sub">以金蝶退料 / 报废单为主线完成分摊核销与实物收货闭环（残料已在台账按损耗清零，不走此流程）</span>
      </div>

      <div class="head-actions">
        <el-tooltip
          v-if="hasPerm('erp:manage') && syncStatus.configured"
          :content="`最近同步：${syncStatus.last_run_at || '尚未同步'}`"
          placement="bottom"
        >
          <el-button size="small" :loading="syncing" @click="doSyncK3">
            <el-icon v-if="!syncing"><Download /></el-icon>同步金蝶
          </el-button>
        </el-tooltip>
        <el-button
          v-if="hasPerm('erp:manage') && syncStatus.configured"
          size="small"
          @click="openFetchDlg"
        >
          <el-icon><Search /></el-icon>按单号取单
        </el-button>
        <el-button v-if="hasPerm('erp:view')" size="small" @click="router.push('/erp?tab=dispose')">
          <el-icon><Document /></el-icon>金蝶单据
        </el-button>
        <el-tooltip content="刷新全部数据" placement="bottom">
          <el-button size="small" :loading="loading" @click="refreshAll">
            <el-icon v-if="!loading"><Refresh /></el-icon>
          </el-button>
        </el-tooltip>
      </div>
    </header>

    <!-- 轻量单行全局态势条（与出库配单视觉一致，点击直达对应待办队列） -->
    <div class="stat-bar">
      <button
        type="button"
        class="stat-item"
        :class="{ active: tab === 'returns' }"
        @click="jumpReturnsPending"
      >
        <span class="st-label">退库待核销</span>
        <span class="st-val num" :class="summary.return_pending_events ? 'b' : 'muted-v'">
          {{ summary.return_pending_events }}
        </span>
        <span class="st-note">待摊退料单 {{ summary.return_unalloc_docs }} 张</span>
      </button>

      <div class="stat-divider" />

      <button
        type="button"
        class="stat-item"
        :class="{ active: tab === 'scrap' }"
        @click="jumpScrapPending"
      >
        <span class="st-label">报废待核销</span>
        <span class="st-val num" :class="scrapActionTotal ? 'a' : 'muted-v'">
          {{ summary.scrap_open_batches }}
        </span>
        <span class="st-note">
          待入批 {{ summary.scrap_unbatched_events }} 项<template v-if="summary.scrap_unbatched_boxes"> ({{ summary.scrap_unbatched_boxes }}箱)</template>
          · 报废单 {{ summary.scrap_unalloc_docs }} 张
        </span>
      </button>

      <div class="stat-divider" />

      <button
        type="button"
        class="stat-item"
        :class="{ highlight: summary.pending_receive_managed > 0 }"
        @click="jumpReceiveQueue"
      >
        <span class="st-label">待确认实物</span>
        <span class="st-val num" :class="summary.pending_receive_managed ? 'g' : 'muted-v'">
          {{ summary.pending_receive_managed }}
        </span>
        <span class="st-note">
          退料 {{ summary.return_pending_receive }} · 报废 {{ summary.scrap_pending_receive }}
          <template v-if="summary.pending_receive_history"> · 历史 {{ summary.pending_receive_history }}</template>
        </span>
      </button>

      <div class="stat-divider" />

      <button
        type="button"
        class="stat-item"
        :class="{ danger: summary.overdue_total > 0 }"
        @click="jumpOverdue"
      >
        <span class="st-label">超期差异预警</span>
        <span class="st-val num" :class="summary.overdue_total ? 'bad' : 'muted-v'">
          {{ summary.overdue_total }}
        </span>
        <span class="st-note">
          {{ summary.overdue_total ? '超 7 天/跨月已进对账差异' : '当前无超期未核销' }}
        </span>
      </button>
    </div>

    <!-- 两页签：退库核销 / 报废核销（实物收货确认直接内嵌单据卡片，并支持按页签批量确认） -->
    <el-tabs v-model="tab" class="page-tabs">
      <el-tab-pane name="returns">
        <template #label>
          <span class="tab-lbl">
            退库核销
            <span v-if="summary.return_pending_events" class="tab-badge primary">{{ summary.return_pending_events }}</span>
            <span v-else-if="summary.return_pending_receive" class="tab-badge warn">收 {{ summary.return_pending_receive }}</span>
          </span>
        </template>
        <Returns
          ref="returnsRef"
          embedded
          @changed="onChildChanged"
          @open-fetch="openFetchDlg('TL')"
        />
      </el-tab-pane>

      <el-tab-pane name="scrap">
        <template #label>
          <span class="tab-lbl">
            报废核销
            <span v-if="scrapBadgeCount" class="tab-badge warn">{{ scrapBadgeCount }}</span>
            <span v-else-if="summary.scrap_pending_receive" class="tab-badge ok">收 {{ summary.scrap_pending_receive }}</span>
          </span>
        </template>
        <Scrap
          ref="scrapRef"
          embedded
          @changed="onChildChanged"
          @open-fetch="openFetchDlg('BF')"
        />
      </el-tab-pane>
    </el-tabs>

    <!-- 共享弹窗：按单号从金蝶即时取回退料 / 报废单 -->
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
import { DISPOSAL_CHEATSHEET } from '../disposalFlow'
import { hasPerm } from '../store'
import { useRefresh } from '../useRefresh'
import Returns from './Returns.vue'
import Scrap from './Scrap.vue'

const route = useRoute()
const router = useRouter()

const returnsRef = ref(null)
const scrapRef = ref(null)

function resolveTab(raw) {
  if (raw === 'scrap') return 'scrap'
  return 'returns'
}

const tab = ref(resolveTab(route.query.tab))
const pendingLegacyReceive = ref(route.query.tab === 'receive' || route.query.view === 'receive')

watch(() => route.query.tab, v => {
  if (v === 'scrap') {
    tab.value = 'scrap'
  } else if (v === 'returns') {
    tab.value = 'returns'
  } else if (v === 'receive') {
    jumpReceiveQueue()
  }
})

const loading = ref(false)
const syncing = ref(false)
const syncStatus = ref({ configured: false })
const summary = reactive({
  return_pending_events: 0,
  return_overdue_events: 0,
  return_unalloc_docs: 0,
  return_unalloc_approved_docs: 0,
  return_pending_receive: 0,
  return_pending_receive_history: 0,
  scrap_unbatched_events: 0,
  scrap_unbatched_boxes: 0,
  scrap_open_batches: 0,
  scrap_overdue_events: 0,
  scrap_unalloc_docs: 0,
  scrap_unalloc_approved_docs: 0,
  scrap_pending_receive: 0,
  scrap_pending_receive_history: 0,
  pending_receive_managed: 0,
  pending_receive_history: 0,
  overdue_total: 0
})

const scrapActionTotal = computed(() => summary.scrap_open_batches + summary.scrap_unbatched_events)
const scrapBadgeCount = computed(() => summary.scrap_open_batches + summary.scrap_unbatched_events)

const fetchDlg = ref(false)
const fetching = ref(false)
const fetchForm = reactive({ doc_type: 'TL', no: '' })

async function loadMeta() {
  loading.value = true
  try {
    const tasks = [api.get('/api/disposal/summary').then(s => Object.assign(summary, s))]
    if (hasPerm('erp:manage') || hasPerm('erp:view')) {
      tasks.push(api.get('/api/erp/docs/sync/status').then(st => { syncStatus.value = st }).catch(() => {}))
    }
    await Promise.all(tasks)
    if (pendingLegacyReceive.value) {
      pendingLegacyReceive.value = false
      await jumpReceiveQueue()
    }
  } finally {
    loading.value = false
  }
}

async function onChildChanged() {
  await loadMeta()
}

async function refreshAll() {
  await Promise.all([
    loadMeta(),
    returnsRef.value?.load?.(),
    scrapRef.value?.load?.()
  ])
}

async function jumpReturnsPending() {
  tab.value = 'returns'
  await nextTick()
  returnsRef.value?.openPendingQueue?.()
}

async function jumpScrapPending() {
  tab.value = 'scrap'
  await nextTick()
  scrapRef.value?.openPendingQueue?.()
}

async function jumpReceiveQueue() {
  const preferScrap = summary.return_pending_receive === 0 && summary.scrap_pending_receive > 0
  tab.value = preferScrap ? 'scrap' : 'returns'
  await nextTick()
  if (tab.value === 'scrap') scrapRef.value?.openReceiveQueue?.()
  else returnsRef.value?.openReceiveQueue?.()
}

async function jumpOverdue() {
  if (summary.overdue_total > 0 && hasPerm('recon:view')) {
    router.push('/recon?tab=diffs')
    return
  }
  if (summary.return_overdue_events > 0) {
    await jumpReturnsPending()
  } else if (summary.scrap_overdue_events > 0) {
    await jumpScrapPending()
  }
}

async function doSyncK3() {
  syncing.value = true
  try {
    const r = await api.post('/api/erp/docs/sync')
    ElMessage[r.errors?.length ? 'warning' : 'success'](
      `金蝶同步完成：取回 ${r.fetched}（退废 ${r.in_fetched ?? 0}），新增 ${r.created}，更新 ${r.updated}`
    )
    await refreshAll()
  } finally {
    syncing.value = false
  }
}

function openFetchDlg(presetType) {
  fetchForm.doc_type = presetType === 'BF' || presetType === 'TL'
    ? presetType
    : (tab.value === 'scrap' ? 'BF' : 'TL')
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
    const targetTab = d.doc_type === 'BF' ? 'scrap' : 'returns'
    tab.value = targetTab
    await loadMeta()
    await nextTick()
    if (targetTab === 'scrap') {
      await scrapRef.value?.focusDoc?.(d.id)
    } else {
      await returnsRef.value?.focusDoc?.(d.id)
    }
  } finally {
    fetching.value = false
  }
}

useRefresh(loadMeta)
</script>

<style scoped>
.dispose-page {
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

.dg-wrap {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.dg-head {
  display: flex;
  flex-direction: column;
  gap: 3px;
  padding-bottom: 8px;
  border-bottom: 1px solid var(--line-soft);
}
.dg-head b { font-size: 14px; color: var(--ink); }
.dg-list {
  display: flex;
  flex-direction: column;
  gap: 9px;
}
.dg-item {
  padding: 8px 10px;
  border-radius: 8px;
  background: var(--surface-sub);
  border: 1px solid var(--line-soft);
}
.dg-top {
  display: flex;
  align-items: baseline;
  gap: 8px;
  line-height: 1.5;
}
.dg-badge {
  flex-shrink: 0;
  font-size: 11.5px;
  font-weight: 700;
  padding: 1px 7px;
  border-radius: 5px;
}
.dg-badge.tone-primary { background: #e8f1ff; color: var(--brand); }
.dg-badge.tone-warn { background: #fef3c7; color: var(--warn); }
.dg-badge.tone-ok { background: #e7f6ee; color: var(--ok); }
.dg-badge.tone-bad { background: #fee2e2; color: var(--bad); }
.dg-steps { font-size: 12.5px; color: var(--ink); font-weight: 500; }
.dg-rule { font-size: 12px; color: var(--ink2); margin-top: 4px; line-height: 1.45; }

/* 轻量单行全局态势条（与出库配单保持统一视觉语言） */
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
.stat-divider {
  width: 1px;
  background: var(--line-soft);
  margin: 10px 0;
}
.st-label { font-size: 12px; color: var(--ink2); font-weight: 500; }
.st-val { font-size: 21px; font-weight: 700; line-height: 1.25; }
.st-val.b { color: var(--brand); }
.st-val.a { color: var(--warn); }
.st-val.g { color: var(--ok); }
.st-val.bad { color: var(--bad); }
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
