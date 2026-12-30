<template>
  <section class="card flow-preview" v-loading="loading">
    <div class="flow-top">
      <div>
        <h3>谁会收到这张申请的提醒？</h3>
        <div class="hint">模拟按当前组织重新提交，仅读取数据，不发消息</div>
      </div>
      <form class="lookup" @submit.prevent="load">
        <el-input v-model="no" clearable size="small" placeholder="完整申请号，留空取最新" aria-label="领料申请号" />
        <el-button native-type="submit" size="small" type="primary" plain :disabled="loading">试算</el-button>
      </form>
    </div>
    <template v-if="sample?.rows?.length">
      <div class="sample-bar">
        <strong>{{ sample.no }}</strong><span>使用人 {{ sample.applicant }}</span>
        <span class="sample-state">{{ configured ? '浏览器提交 · 应用消息卡' : '未配置企微 · 仅看候选人' }}</span>
      </div>
      <div class="flow-table" role="table" aria-label="各环节收件人及发卡数">
        <div class="flow-row flow-label" role="row">
          <span role="columnheader">触发操作</span><span role="columnheader">收件规则与候选人</span>
          <span role="columnheader">当前生效</span><span v-if="dirty" role="columnheader">保存后</span>
        </div>
        <div v-for="row in sample.rows" :key="row.label" class="flow-row" role="row"
          :class="{ changed: dirty && estimate(row, saved) !== estimate(row, draft) }">
          <b role="cell">{{ row.label }}</b>
          <div role="cell" class="who">
            <span>{{ row.rule }}</span>
            <div class="hint" v-if="row.linked.length">
              {{ row.linked.slice(0, 4).join('、') }}<template v-if="row.linked.length > 4"> 等 {{ row.linked.length }} 人</template>
            </div>
            <details v-if="row.linked.length > 4"><summary>完整名单</summary>{{ row.linked.join('、') }}</details>
            <div v-if="row.unlinked.length" class="skip">无有效绑定，跳过 {{ row.unlinked.join('、') }}</div>
          </div>
          <span role="cell">{{ estimate(row, saved) }}</span>
          <span v-if="dirty" role="cell">{{ estimate(row, draft) }}</span>
        </div>
      </div>
      <div class="info">领料申请按当前分派催办主审和有效代理，满 24 小时仍未审核时升级。具备审核权限的使用人可自审，代提交人须回避。待开单升级按全体领料对账员同时待办试算，同批、同事项、同级升级每人合并一张卡。各环节独立计算。</div>
    </template>
    <el-empty v-else-if="!loading" :description="sample?.reason || '未能读取申请，请重新试算'" :image-size="66" />
    <div class="flow-actions">
      <el-button link type="primary" @click="$emit('jump', 'realtime_todos')">配置业务待办</el-button>
      <el-button link type="primary" @click="$emit('jump', 'instant_notices')">配置结果与提醒</el-button>
      <el-button link type="primary" @click="$emit('jump', 'catalog')">全事件策略总览</el-button>
    </div>
  </section>
</template>

<script setup>
import { ref } from 'vue'
import { api } from '../api'
import { useRefresh } from '../useRefresh'

const props = defineProps({
  saved: { type: Object, required: true },
  draft: { type: Object, required: true },
  configured: Boolean,
  dirty: Boolean
})
defineEmits(['jump'])
const no = ref('')
const sample = ref(null)
const loading = ref(false)
async function load() {
  if (loading.value) return
  loading.value = true
  sample.value = null
  try {
    sample.value = await api.get('/api/wecom/card-policy/flow-preview?no=' + encodeURIComponent(no.value.trim()))
  } catch {
    // 请求层已显示具体错误，清掉旧名单，避免混用不同申请的试算。
  } finally {
    loading.value = false
  }
}
function estimate(row, policy) {
  if (!row.kind || !props.configured) return '不发'
  const rt = policy.realtime_todos
  const notices = policy.instant_notices
  const on = row.kind in rt.kinds
    ? rt.enabled && rt.kinds[row.kind] && (!row.escalation || rt.escalate_enabled)
    : notices.enabled && notices.subtypes[row.kind]
  if (!on) return '已关闭'
  const n = row.linked.length
  return n ? n + ' 人 ' + row.card_count + ' 张' : '0 人 0 张'
}
useRefresh(load)
</script>

<style scoped>
.flow-preview { padding: 18px; container-type: inline-size; }
.flow-top, .flow-actions, .lookup, .sample-bar { display: flex; align-items: center; flex-wrap: wrap; gap: 8px 12px; }
.flow-top { justify-content: space-between; }
h3 { font-size: 16px; margin: 0; }
.hint, details, .skip { font-size: 12px; margin-top: 3px; color: var(--ink2); }
summary { color: var(--brand); cursor: pointer; }
.skip { color: var(--warn); }
.lookup { flex: 0 1 266px; flex-wrap: nowrap; }
.lookup .el-input { flex: 1; min-width: 0; }
.sample-bar { margin: 14px 0 10px; font-size: 13px; color: var(--ink2); }
.sample-bar strong { color: var(--ink); }
.sample-state { color: var(--brand); background: var(--brand-soft); border-radius: 5px; padding: 3px 8px; font-size: 12px; }
.flow-table { font-size: 13px; line-height: 1.45; }
.flow-row { display: grid; grid-template-columns: minmax(124px, 1fr) minmax(0, 2.2fr) 88px; align-items: center; padding: 10px; gap: 10px; border-bottom: 1px solid var(--line-soft); }
.flow-row:has(> :nth-child(4)) { grid-template-columns: minmax(120px, 1fr) minmax(0, 2.2fr) 84px 84px; }
.flow-row > :nth-child(n+3) { text-align: right; font-variant-numeric: tabular-nums; }
.flow-label { color: var(--ink2); background: var(--surface-sub); font-size: 12px; }
.changed { background: var(--brand-soft); }
.changed > :last-child { font-weight: 600; color: var(--brand); }
.who { overflow-wrap: anywhere; }
.info { background: var(--brand-soft); color: var(--brand); border-radius: 8px; margin: 12px 0; font-size: 12.5px; padding: 10px 12px; line-height: 1.6; }
.flow-actions { margin-top: 12px; }
.flow-actions .el-button { margin-left: 0; }
@container (max-width: 560px) {
  .flow-row, .flow-row:has(> :nth-child(4)) { grid-template-columns: 1fr auto auto; padding: 9px 2px; gap: 6px; font-size: 12px; }
  .flow-row .who { grid-row: 2; grid-column: 1 / -1; }
  .flow-label > :nth-child(2) { display: none; }
}
</style>
