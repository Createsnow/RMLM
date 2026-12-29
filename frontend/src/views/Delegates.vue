<template>
  <div>
    <div class="page-head">
      <div class="head-title">
        <h2>代理审核</h2>
        <span class="sub">{{ isAdmin() ? '出差 / 请假时可为本人或任意人员设置代理审核人，并可管理全员代理记录' : '出差 / 请假时设置一名代理人（限同级或上级）；代理期间待审单同时推送给您和代理人，先处理者为准' }}</span>
      </div>
    </div>

    <div class="filter-bar">
      <RemoteSelect v-if="isAdmin()" v-model="f.principal_id" kind="user" placeholder="被代理人（留空为本人）" style="width: 200px" />
      <RemoteSelect v-model="f.agent_id" kind="user" purpose="delegate" placeholder="选择代理人" style="width: 190px" />
      <el-date-picker
        v-model="range"
        type="datetimerange"
        value-format="YYYY-MM-DDTHH:mm:ss"
        start-placeholder="代理开始时间"
        end-placeholder="代理结束时间"
      />
      <el-button type="primary" @click="add">新增代理设置</el-button>
    </div>

    <div class="table-card">
      <el-table :data="rows" empty-text="暂无代理审核记录">
        <el-table-column prop="principal" label="被代理人" width="130">
          <template #default="{ row }"><b>{{ row.principal }}</b></template>
        </el-table-column>
        <el-table-column prop="agent" label="代理人" width="130">
          <template #default="{ row }"><b>{{ row.agent }}</b></template>
        </el-table-column>
        <el-table-column prop="start_at" label="开始时间" min-width="170">
          <template #default="{ row }"><span class="mono">{{ row.start_at }}</span></template>
        </el-table-column>
        <el-table-column prop="end_at" label="结束时间" min-width="170">
          <template #default="{ row }"><span class="mono">{{ row.end_at }}</span></template>
        </el-table-column>
        <el-table-column label="状态" width="100">
          <template #default="{ row }">
            <el-tag v-if="row.active" type="success" size="small">生效中</el-tag>
            <el-tag v-else-if="row.scheduled" type="info" size="small">待生效</el-tag>
            <el-tooltip v-else-if="!row.ended" content="请检查双方在岗状态和汇报关系。跨组代理须由管理员明确授权。">
              <el-tag type="warning" size="small">已暂停</el-tag>
            </el-tooltip>
            <el-tag v-else type="info" effect="plain" size="small">已结束</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="110" fixed="right">
          <template #default="{ row }">
            <el-button
              v-if="!row.ended && (row.principal_id === store.user?.id || isAdmin())"
              size="small"
              link
              type="danger"
              @click="end(row)"
            >提前结束</el-button>
            <span v-else class="muted">—</span>
          </template>
        </el-table-column>
      </el-table>
    </div>
  </div>
</template>

<script setup>
import { reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { api } from '../api'
import { isAdmin, store } from '../store'
import RemoteSelect from '../components/RemoteSelect.vue'
import { useRefresh } from '../useRefresh'

const rows = ref([])
const f = reactive({ principal_id: null, agent_id: null })
const range = ref([])

async function load() { rows.value = await api.get('/api/delegates') }

async function add() {
  const payload = { agent_id: f.agent_id, start_at: range.value?.[0], end_at: range.value?.[1] }
  if (isAdmin() && f.principal_id) payload.principal_id = f.principal_id
  await api.post('/api/delegates', payload)
  ElMessage.success('已设置')
  f.principal_id = null
  f.agent_id = null
  range.value = []
  load()
}

async function end(row) {
  await api.del(`/api/delegates/${row.id}`)
  ElMessage.success('已提前结束')
  load()
}

useRefresh(load)
</script>
