<template>
  <div>
    <div v-if="!embedded" class="page-head">
      <div class="head-title">
        <h2>冲销</h2>
        <span class="sub">对账专员在物料详情的事件流水上发起，系统管理员（IT）复核后生效；发起人与复核人不能是同一人</span>
      </div>
    </div>

    <div class="filter-bar">
      <el-radio-group v-model="status" size="small" @change="load">
        <el-radio-button value="PENDING">待复核</el-radio-button>
        <el-radio-button value="EFFECTIVE">已生效</el-radio-button>
        <el-radio-button value="REJECTED">已驳回</el-radio-button>
      </el-radio-group>
      <span class="grow" />
      <span class="count-hint">共 <b>{{ rows.length }}</b> 条冲销记录</span>
    </div>

    <div class="table-card" v-loading="loading">
      <el-table :data="rows" size="small" empty-text="当前状态下暂无冲销记录">
        <el-table-column label="冲销单号" width="92" align="center">
          <template #default="{ row }"><span class="mono">#{{ row.id }}</span></template>
        </el-table-column>
        <el-table-column label="物料码" width="140">
          <template #default="{ row }">
            <router-link :to="`/line/${row.line_id}`" class="mono">{{ row.code }}</router-link>
          </template>
        </el-table-column>
        <el-table-column label="原事件号" width="88" align="center">
          <template #default="{ row }"><span class="mono muted">#{{ row.target?.id }}</span></template>
        </el-table-column>
        <el-table-column label="原事件类型" width="110">
          <template #default="{ row }">
            <el-tag size="small" effect="plain" type="info">{{ ETYPE_NAMES[row.target?.etype] || row.target?.etype }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="冲销数量" width="95" align="right">
          <template #default="{ row }"><b class="num">{{ row.target?.qty }}</b></template>
        </el-table-column>
        <el-table-column label="原发生时间" width="150">
          <template #default="{ row }"><span class="muted num">{{ row.target?.at || '—' }}</span></template>
        </el-table-column>
        <el-table-column prop="reason" label="冲销原因" min-width="160" show-overflow-tooltip />
        <el-table-column prop="operator" label="发起人" width="88" />
        <el-table-column label="发起时间" width="150">
          <template #default="{ row }"><span class="muted num">{{ row.created_at }}</span></template>
        </el-table-column>
        <el-table-column v-if="status === 'PENDING' && hasPerm('reversal:review')" label="复核操作" width="145" fixed="right" align="center">
          <template #default="{ row }">
            <el-button size="small" type="primary" @click="decide(row, true)">通过</el-button>
            <el-button size="small" plain @click="decide(row, false)">驳回</el-button>
          </template>
        </el-table-column>
      </el-table>
    </div>
  </div>
</template>

<script setup>
import { ref } from 'vue'
import { ElMessage } from 'element-plus'
import { api } from '../api'
import { hasPerm } from '../store'
import { useRefresh } from '../useRefresh'

defineProps({ embedded: Boolean })

const ETYPE_NAMES = {
  CONSUME: '耗用 / 损耗',
  RETURN: '退库',
  SCRAP: '整件报废',
  SPLIT_OUT: '拆分换码'
}

const loading = ref(false)
const rows = ref([])
const status = ref('PENDING')

async function load() {
  loading.value = true
  try {
    rows.value = await api.get(`/api/reversals?status=${status.value}`)
  } finally { loading.value = false }
}

async function decide(row, approve) {
  await api.post(`/api/reversals/${row.id}/decide`, { approve })
  ElMessage.success(approve ? '冲销已复核生效' : '已驳回冲销')
  load()
}

useRefresh(load)
</script>
