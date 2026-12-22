<template>
  <el-dialog v-model="open" :title="t('wx.history')" width="min(760px, 94vw)" append-to-body>
    <div class="wx-report">
      <el-alert v-for="(failure, key) in times.failures" :key="key" show-icon type="warning" :closable="false"
        :title="failureText(key, failure)" />
      <div class="wx-times">
        <div v-for="row in timesList" :key="row.label">
          <span>{{ row.label }}</span>
          <b>{{ row.time || '—' }}</b>
        </div>
      </div>
      <template v-if="result">
        <div class="wx-header">
          <strong>{{ t('wx.result') }}</strong>
          <el-tag type="info" size="small" effect="plain">{{ t('wx.mode.' + (result.mode || 'full')) }}</el-tag>
          <span v-if="result.mode === 'partial' && result.synced_depts?.length" class="muted">
            {{ t('wx.deptIds', { ids: result.synced_depts.join(', ') }) }}
          </span>
          <span class="muted">{{ times.checked_at || status.last_run_at }}</span>
        </div>
        <div class="wx-summary">
          <div v-if="result.scope_empty || result.directory_incomplete" class="wx-warning">
            {{ result.scope_empty ? t('wx.empty') : t('wx.staleInfo') }}
          </div>
          <div v-else-if="result.mode === 'bound_only'">{{ t('wx.noDirectory') }}</div>
          <div v-else>{{ t('wx.fetched', { depts: result.depts, members: result.members }) }}</div>
          <b>{{ syncSummary(result, t) }}</b>
          <span v-if="result.recovered">{{ t('wx.restored', { n: result.recovered }) }}</span>
        </div>
        <el-table v-if="details.length" :data="details" size="small" max-height="320" class="wx-results">
          <el-table-column :label="t('wx.person')" width="145">
            <template #default="{ row }">
              <b>{{ row.name }}</b>
              <div v-if="row.username" class="mono muted">{{ row.username }}</div>
            </template>
          </el-table-column>
          <el-table-column :label="t('wx.basis')" min-width="180" prop="reason" />
          <el-table-column :label="t('wx.outcome')" min-width="145">
            <template #default="{ row }">
              <el-tag :type="row.level" size="small" effect="plain">{{ row.label }}</el-tag>
              <div v-if="row.to" class="wx-destination">{{ row.to }}</div>
            </template>
          </el-table-column>
        </el-table>
        <div v-else class="muted">{{ t('wx.noChanges') }}</div>
      </template>
      <div v-else class="muted">{{ t('wx.noChecks') }}</div>
      <div v-if="status.material_sync?.attempt_at" class="wx-material">
        <strong>{{ t('wx.material') }}</strong>
        <span>{{ status.material_sync.attempt_at }}</span>
        <span :class="status.material_sync.error ? 'wx-warning' : 'wx-success'">
          {{ status.material_sync.error || t('wx.success') }}
        </span>
        <span v-if="status.material_sync.error">{{ t('wx.lastSuccess') }}　{{ status.material_sync.success_at || '—' }}</span>
      </div>
    </div>
    <template #footer>
      <el-button type="primary" @click="open = false">{{ t('users.wxBatchClose') }}</el-button>
    </template>
  </el-dialog>
</template>

<script setup>
import { computed } from 'vue'
import { t } from '../../i18n'
import { syncSummary } from './wecomTree'

const open = defineModel({ type: Boolean })
const props = defineProps({ status: { type: Object, required: true } })
const times = computed(() => props.status.sync_times || {})
const result = computed(() => props.status.last_result)
function failureText(key, failure) {
  const task = t('wx.mode.' + (failure.mode || key.split(':')[0]))
  const ids = failure.dept_ids?.length ? ' · ' + t('wx.deptIds', { ids: failure.dept_ids.join(', ') }) : ''
  return task + ids + '　' + t('wx.failed', { time: failure.at, error: failure.error })
}
const timesList = computed(() => [
  { label: t('wx.attempt'), time: times.value.attempt_at },
  { label: t('wx.lastSuccess'), time: times.value.success_at },
  { label: t('wx.treeTime'), time: times.value.tree_at },
  { label: t('wx.directoryTime'), time: times.value.directory_at },
  { label: t('wx.accountTime'), time: times.value.checked_at || props.status.last_run_at }
])
const details = computed(() => {
  const r = result.value || {}
  const rows = []
  for (const entry of r.offboard_details || []) {
    const to = entry.state === 'blocked'
      ? (entry.recipients?.length ? t('wx.recipient', { names: entry.recipients.join('、') }) : t('wx.noRecipient'))
      : ''
    rows.push({ ...entry, label: t('wx.' + entry.state), to,
      level: { deactivated: 'danger', blocked: 'warning', recovered: 'success' }[entry.state] })
  }
  for (const entry of r.changes || []) {
    if (entry.fields) {
      rows.push({ ...entry, label: t('wx.updated'), reason: entry.fields.map(f => t('wx.' + f)).join('、'), level: 'success' })
    } else if (entry.new_manager) {
      rows.push({ ...entry, label: t('wx.manager'), reason: (entry.old_manager || '—') + ' → ' + entry.new_manager, level: 'success' })
    } else {
      rows.push({ ...entry, label: t('wx.unchanged'), reason: t(entry.cycle ? 'wx.managerCycle' : 'wx.verifyLeader', { name: entry.manager_pending }), level: 'warning' })
    }
  }
  for (const name of (r.out_of_scope || [])) {
    rows.push({ name, reason: t('wx.noAccess'), label: t('wx.unchanged'), level: 'warning' })
  }
  for (const name of (r.invalid_members || [])) {
    rows.push({ name, reason: t('wx.invalidMember'), label: t('wx.unchanged'), level: 'warning' })
  }
  return rows
})
</script>

<style scoped>
.wx-report { display: grid; grid-template-columns: minmax(0, 1fr); gap: 14px; color: var(--ink); }
.wx-times { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 8px; }
.wx-times span { display: block; color: var(--ink2); font-size: 12px; margin-bottom: 4px; }
.wx-times b { font-size: 12px; font-variant-numeric: tabular-nums; }
.wx-header, .wx-material { display: flex; flex-wrap: wrap; gap: 8px 12px; align-items: center; }
.wx-summary { display: grid; gap: 5px; padding: 10px 14px; border-radius: 6px; background: var(--brand-soft); line-height: 1.65; }
.wx-warning { color: var(--warn); }
.wx-success { color: var(--ok); }
.wx-results { min-width: 0; }
.wx-destination { margin-top: 4px; }
.wx-material { padding-top: 12px; border-top: 1px solid var(--line); color: var(--ink2); font-size: 13px; }
@media (max-width: 720px) { .wx-times { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
</style>
