<template>
  <div>
    <div class="filter-bar">
      <el-radio-group v-model="recvFilter" size="small" @change="load">
        <el-radio-button value="0">待确认实物</el-radio-button>
        <el-radio-button value="">全部单据</el-radio-button>
        <el-radio-button value="1">已确认收货</el-radio-button>
      </el-radio-group>
      <el-select v-model="docType" clearable placeholder="全部类型" size="small" style="width: 130px" @change="load">
        <el-option value="TL" label="退料入库单" />
        <el-option value="BF" label="报废出库单" />
      </el-select>
      <el-input
        v-model="q"
        clearable
        size="small"
        placeholder="单据号 / 备注"
        style="width: 190px"
        @change="load"
        @clear="load"
      >
        <template #prefix><el-icon><Search /></el-icon></template>
      </el-input>
      <el-button size="small" :loading="loading" @click="load">
        <el-icon v-if="!loading"><Refresh /></el-icon>刷新
      </el-button>
      <span class="grow" />
      <span class="count-hint">共 <b>{{ rows.length }}</b> 张单据</span>
    </div>

    <div class="table-card" v-loading="loading">
      <el-table :data="rows" row-key="id" empty-text="暂无待处理或匹配的退料 / 报废单据">
        <el-table-column type="expand">
          <template #default="{ row }">
            <div class="expand-wrap">
              <div class="expand-title"><span>单据明细（{{ row.lines.length }} 行）</span></div>
              <el-table :data="row.lines" size="small" border>
                <el-table-column prop="line_no" label="行号" width="62" align="center" />
                <el-table-column label="物料编码" width="150">
                  <template #default="{ row: l }"><span class="mono">{{ l.material_code }}</span></template>
                </el-table-column>
                <el-table-column prop="material" label="物料名称" min-width="150" show-overflow-tooltip />
                <el-table-column label="规格型号" min-width="160" show-overflow-tooltip>
                  <template #default="{ row: l }"><span class="muted">{{ l.spec || '—' }}</span></template>
                </el-table-column>
                <el-table-column label="数量" width="105" align="right">
                  <template #default="{ row: l }"><b class="num">{{ l.qty }}</b> {{ l.unit }}</template>
                </el-table-column>
                <el-table-column label="项目号" width="120" show-overflow-tooltip>
                  <template #default="{ row: l }"><span class="mono">{{ l.project_code || '—' }}</span></template>
                </el-table-column>
              </el-table>
            </div>
          </template>
        </el-table-column>

        <el-table-column label="单据号" width="185">
          <template #default="{ row }"><span class="mono">{{ row.no }}</span></template>
        </el-table-column>
        <el-table-column label="单据类型" width="110">
          <template #default="{ row }">
            <el-tag size="small" effect="plain" :type="row.doc_type === 'TL' ? 'success' : 'danger'">
              {{ DOC_TYPES[row.doc_type] || row.doc_type }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="doc_date" label="单据日期" width="110" />
        <el-table-column label="金蝶状态" width="110">
          <template #default="{ row }">
            <el-tag v-if="row.erp_cancel_status === 'B'" type="danger" size="small">已作废</el-tag>
            <el-tag v-else-if="row.erp_doc_status" :type="row.erp_doc_status === 'C' ? 'success' : 'warning'" size="small">
              {{ row.erp_doc_status_name || row.erp_doc_status }}
            </el-tag>
            <span v-else class="muted">—</span>
          </template>
        </el-table-column>
        <el-table-column label="实物收货状态" width="120">
          <template #default="{ row }">
            <el-tag v-if="row.received" type="success" size="small">实物已收货</el-tag>
            <el-tag v-else type="warning" size="small" effect="plain">待实物确认</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="确认人" width="95">
          <template #default="{ row }">{{ row.received_by || '—' }}</template>
        </el-table-column>
        <el-table-column label="确认时间" width="155">
          <template #default="{ row }"><span class="muted num">{{ row.received_at || '—' }}</span></template>
        </el-table-column>
        <el-table-column prop="remark" label="备注" min-width="140" show-overflow-tooltip>
          <template #default="{ row }">{{ row.remark || '—' }}</template>
        </el-table-column>
        <el-table-column v-if="hasPerm('wh:receive')" label="操作" width="120" fixed="right" align="center">
          <template #default="{ row }">
            <el-tooltip
              v-if="!row.received"
              :disabled="!!row.erp_approved"
              content="单据在金蝶审核生效后才可确认实物"
              placement="top"
            >
              <el-button
                size="small"
                type="primary"
                :loading="busyId === row.id"
                :disabled="!row.erp_approved"
                @click="confirmReceive(row)"
              >确认实物</el-button>
            </el-tooltip>
            <span v-else class="muted">已完成</span>
          </template>
        </el-table-column>
      </el-table>
    </div>
  </div>
</template>

<script setup>
import { ref } from 'vue'
import { ElMessage } from 'element-plus'
import { api } from '../../api'
import { hasPerm } from '../../store'
import { DOC_TYPES } from '../../utils'
import { useRefresh } from '../../useRefresh'

const emit = defineEmits(['changed'])
const rows = ref([])
const loading = ref(false)
const busyId = ref(null)
const recvFilter = ref('0')
const docType = ref('')
const q = ref('')

async function load() {
  loading.value = true
  try {
    const params = new URLSearchParams()
    if (docType.value) params.set('doc_type', docType.value)
    else params.set('doc_types', 'TL,BF')
    if (recvFilter.value !== '') params.set('received', recvFilter.value)
    if (q.value.trim()) params.set('q', q.value.trim())
    rows.value = await api.get(`/api/erp/docs?${params.toString()}`)
  } finally {
    loading.value = false
  }
}

async function confirmReceive(row) {
  busyId.value = row.id
  try {
    await api.post(`/api/erp/docs/${row.id}/receive`)
    ElMessage.success(`已确认 ${row.no} 实物收货`)
    await load()
    emit('changed')
  } finally {
    busyId.value = null
  }
}

useRefresh(load)
</script>
