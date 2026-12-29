<template>
  <div>
    <div class="page-head">
      <div class="head-title">
        <h2>团队管控</h2>
        <span class="sub">逐级下属清单；超期被冻结人员须先处理超期物料，再由直属上级确认解冻</span>
      </div>
    </div>

    <TodoFocus v-if="userId && loaded" label="团队成员" :found="!!visibleRows.length" :target="{ path: '/team' }" />
    <div class="table-card">
      <el-table :data="visibleRows" empty-text="当前暂无直属或逐级下属">
        <el-table-column prop="name" label="姓名" min-width="144" show-overflow-tooltip>
          <template #default="{ row }"><b>{{ names.get(row.id) || row.name }}</b></template>
        </el-table-column>
        <el-table-column prop="title" label="岗位" min-width="180" show-overflow-tooltip>
          <template #default="{ row }">{{ row.title || '—' }}</template>
        </el-table-column>
        <el-table-column label="直属上级" width="110">
          <template #default="{ row }">{{ nameOf(row.manager_id) || row.manager_name || '—' }}</template>
        </el-table-column>
        <el-table-column label="在制 / 待签" width="115" align="right">
          <template #default="{ row }">
            <span class="num">
              <b :style="{ color: row.active_lines ? 'var(--brand)' : '' }">{{ row.active_lines ?? 0 }}</b>
              <span v-if="row.unsigned_lines" class="muted"> · 签{{ row.unsigned_lines }}</span>
            </span>
          </template>
        </el-table-column>
        <el-table-column label="超期未结" width="95" align="right">
          <template #default="{ row }">
            <el-button
              v-if="row.overdue_lines"
              size="small"
              link
              type="danger"
              @click="router.push({ path: '/ledger', query: { scope: 'visible', status: 'S5', holder_id: row.id } })"
            ><b>{{ row.overdue_lines }}</b> 行</el-button>
            <span v-else class="muted num">0</span>
          </template>
        </el-table-column>
        <el-table-column label="领用状态" width="150" show-overflow-tooltip>
          <template #default="{ row }">
            <div class="cell-stack">
              <el-tag v-if="row.frozen" type="danger" size="small" style="width: fit-content">已冻结</el-tag>
              <el-tag v-else type="success" effect="plain" size="small" style="width: fit-content">正常</el-tag>
              <span v-if="row.frozen && row.freeze_reason" class="cell-sub">{{ row.freeze_reason }}</span>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="265" fixed="right">
          <template #default="{ row }">
            <div class="tag-group">
              <el-button
                v-if="row.frozen && (row.manager_id === store.user.id || (hasPerm('team:unfreeze') && (row.id !== store.user.id || adminBypassesSod())))"
                size="small"
                type="primary"
                @click="unfreeze(row)"
              >解冻</el-button>
              <el-button
                size="small"
                link
                type="primary"
                @click="router.push({ path: '/ledger', query: { scope: 'visible', status: 'active', holder_id: row.id } })"
              >查看台账</el-button>
              <el-button size="small" @click="openClearance(row)">清零检查</el-button>
            </div>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <el-dialog v-model="clearDlg" :title="`${clearData?.label || ''} — 名下结存与清零检查`" width="640px">
      <template v-if="clearData">
        <el-result v-if="clearData.clear" icon="success" title="名下已清零" sub-title="无未清零领用行、无待确认转交、无未完结申请" />
        <template v-else>
          <el-alert type="warning" :closable="false" :title="clearData.text" style="margin-bottom: 14px" />

          <div v-if="clearData.lines?.length" class="clr-sec">
            <div class="clr-title">未清零领用行（{{ clearData.lines.length }}）</div>
            <el-table :data="clearData.lines" size="small" border>
              <el-table-column prop="code" label="物料码">
                <template #default="{ row }">
                  <el-button link type="primary" class="mono" @click="goLine(row.id)">{{ row.code }}</el-button>
                </template>
              </el-table-column>
              <el-table-column prop="balance" label="当前结存" width="130" align="right">
                <template #default="{ row }"><b class="num">{{ row.balance }}</b></template>
              </el-table-column>
            </el-table>
          </div>

          <div v-if="clearData.transfers?.length" class="clr-sec">
            <div class="clr-title">待确认转交（{{ clearData.transfers.length }}）</div>
            <el-table :data="clearData.transfers" size="small" border>
              <el-table-column prop="code" label="物料码">
                <template #default="{ row }"><span class="mono">{{ row.code }}</span></template>
              </el-table-column>
              <el-table-column prop="from" label="转出人" width="130" />
            </el-table>
          </div>

          <div v-if="clearData.reqs?.length" class="clr-sec">
            <div class="clr-title">未完结申请（{{ clearData.reqs.length }}）</div>
            <el-table :data="clearData.reqs" size="small" border>
              <el-table-column prop="no" label="申请号">
                <template #default="{ row }">
                  <el-button link type="primary" class="mono" @click="goReq(row.id)">{{ row.no }}</el-button>
                </template>
              </el-table-column>
              <el-table-column prop="status" label="状态" width="130">
                <template #default="{ row }">
                  <el-tag size="small" :type="REQ_STATUS[row.status]?.[1]">{{ REQ_STATUS[row.status]?.[0] || row.status }}</el-tag>
                </template>
              </el-table-column>
            </el-table>
          </div>
        </template>
      </template>
      <template #footer>
        <el-button @click="clearDlg = false">关闭</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, inject, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import TodoFocus from '../components/TodoFocus.vue'
import { businessId } from '../todoLink'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api } from '../api'
import { adminBypassesSod, hasPerm, store } from '../store'
import { REQ_STATUS } from '../utils'
import { useRefresh } from '../useRefresh'
import { personLabels } from '../utils/personLabels'

const router = useRouter()
const refreshCounts = inject('refreshTodoCounts', () => {})
const rows = ref([])
const names = computed(() => personLabels(rows.value))
const userId = businessId(useRoute().query.user)
const loaded = ref(false)
const visibleRows = computed(() => userId ? rows.value.filter(row => row.id === userId) : rows.value)
const clearDlg = ref(false)
const clearData = ref(null)

const nameOf = id => names.value.get(id) || (id === store.user.id ? store.user.name : '')

async function load() {
  rows.value = (await api.get('/api/org/team')).subordinates
  loaded.value = true
}

async function unfreeze(u) {
  await ElMessageBox.confirm(`确认 ${names.value.get(u.id) || u.name} 的超期物料已处理或已约定处理方案，解冻其新领用权限？`)
  await api.post(`/api/users/${u.id}/unfreeze`)
  ElMessage.success('已解冻')
  refreshCounts()
  load()
}

async function openClearance(u) {
  const data = await api.get(`/api/users/${u.id}/clearance`)
  clearData.value = { ...data, label: nameOf(u.id) || data.user }
  clearDlg.value = true
}

function goLine(id) {
  clearDlg.value = false
  router.push(`/line/${id}`)
}

function goReq(id) {
  clearDlg.value = false
  router.push(`/req/${id}`)
}

useRefresh(load)
</script>

<style scoped>
.clr-sec { margin-bottom: 14px; }
.clr-title { font-weight: 600; font-size: 13px; margin-bottom: 6px; color: var(--ink); }
</style>
