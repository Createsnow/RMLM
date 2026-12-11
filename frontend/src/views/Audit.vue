<template>
  <div>
    <div class="page-head">
      <div class="head-title">
        <h2>审计日志</h2>
        <span class="sub">所有写操作留痕：操作人、时间、IP 及脱敏后的请求内容</span>
      </div>
    </div>

    <div class="filter-bar">
      <el-input v-model="q" placeholder="搜索操作人 / 路径 / 内容 / IP" clearable style="width: 260px" />
      <el-select v-model="methodFilter" clearable placeholder="请求方法" style="width: 120px">
        <el-option value="POST" label="POST" />
        <el-option value="PUT" label="PUT" />
        <el-option value="PATCH" label="PATCH" />
        <el-option value="DELETE" label="DELETE" />
      </el-select>
      <el-select v-model="statusFilter" clearable placeholder="响应状态" style="width: 130px">
        <el-option value="ok" label="成功 (2xx)" />
        <el-option value="err" label="异常 (4xx/5xx)" />
      </el-select>
      <span class="grow" />
      <span class="muted">显示 <b>{{ filteredRows.length }}</b> / {{ rows.length }} 条</span>
    </div>

    <div class="table-card">
      <el-table :data="filteredRows" size="small" row-key="id">
        <el-table-column type="expand">
          <template #default="{ row }">
            <div class="expand-wrap">
              <div class="muted" style="margin-bottom: 6px">请求内容（已脱敏）：</div>
              <pre class="audit-pre">{{ formatBody(row.body) }}</pre>
            </div>
          </template>
        </el-table-column>
        <el-table-column prop="at" label="时间" width="164">
          <template #default="{ row }"><span class="mono muted">{{ row.at }}</span></template>
        </el-table-column>
        <el-table-column prop="user" label="操作人" width="100">
          <template #default="{ row }"><b>{{ row.user || '—' }}</b></template>
        </el-table-column>
        <el-table-column prop="method" label="方法" width="84" align="center">
          <template #default="{ row }">
            <el-tag size="small" effect="plain" :type="methodType(row.method)">{{ row.method }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="path" label="请求路径" min-width="240" show-overflow-tooltip>
          <template #default="{ row }"><span class="mono">{{ row.path }}</span></template>
        </el-table-column>
        <el-table-column prop="status" label="状态" width="80" align="center">
          <template #default="{ row }">
            <el-tag size="small" :type="row.status >= 400 ? 'danger' : 'success'" effect="plain">{{ row.status }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="body" label="请求摘要" min-width="220" show-overflow-tooltip>
          <template #default="{ row }"><span class="mono muted">{{ row.body || '—' }}</span></template>
        </el-table-column>
        <el-table-column prop="ip" label="IP" width="130">
          <template #default="{ row }"><span class="mono muted">{{ row.ip || '—' }}</span></template>
        </el-table-column>
      </el-table>
    </div>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import { api } from '../api'
import { useRefresh } from '../useRefresh'

const rows = ref([])
const q = ref('')
const methodFilter = ref('')
const statusFilter = ref('')

const filteredRows = computed(() => {
  const kw = q.value.trim().toLowerCase()
  return rows.value.filter(r => {
    if (methodFilter.value && r.method !== methodFilter.value) return false
    if (statusFilter.value === 'ok' && r.status >= 400) return false
    if (statusFilter.value === 'err' && r.status < 400) return false
    if (kw) {
      const hay = `${r.user || ''} ${r.path || ''} ${r.body || ''} ${r.ip || ''}`.toLowerCase()
      if (!hay.includes(kw)) return false
    }
    return true
  })
})

function methodType(m) {
  if (m === 'DELETE') return 'danger'
  if (m === 'PUT' || m === 'PATCH') return 'warning'
  return 'primary'
}

function formatBody(raw) {
  if (!raw) return '（无请求体）'
  try {
    return JSON.stringify(JSON.parse(raw), null, 2)
  } catch {
    return raw
  }
}

useRefresh(async () => { rows.value = await api.get('/api/audit?limit=500') })
</script>

<style scoped>
.audit-pre {
  margin: 0;
  padding: 10px 12px;
  background: #fff;
  border: 1px solid var(--line);
  border-radius: 6px;
  font-size: 12px;
  line-height: 1.55;
  overflow-x: auto;
  max-height: 260px;
  white-space: pre-wrap;
  word-break: break-all;
}
</style>
