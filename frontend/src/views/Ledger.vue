<template>
  <div>
    <div class="page-head">
      <div class="head-title">
        <h2>领用台账</h2>
        <span class="sub">一行 = 一份物料的全生命周期记录，点击任意行查看结存明细、事件流水与可执行操作</span>
      </div>
      <div class="head-actions">
        <el-button type="primary" plain @click="$router.push('/scan')">
          <el-icon><Camera /></el-icon>扫码登记
        </el-button>
      </div>
    </div>

    <div class="filter-bar">
      <el-radio-group v-model="status" size="small" @change="load">
        <el-radio-button value="">全部</el-radio-button>
        <el-radio-button value="active">在制</el-radio-button>
        <el-radio-button value="S0">待签收</el-radio-button>
        <el-radio-button value="S5">超期</el-radio-button>
        <el-radio-button value="S3">暂存</el-radio-button>
        <el-radio-button value="S6">待单据</el-radio-button>
        <el-radio-button value="S7">已结案</el-radio-button>
      </el-radio-group>
      <el-select v-model="scope" size="small" style="width: 118px" @change="load">
        <el-option value="visible" label="可见范围" />
        <el-option value="mine" label="我持有的" />
      </el-select>
      <el-input
        v-model="q"
        size="small"
        placeholder="搜物料码 / 物料名称"
        clearable
        style="width: 200px"
        @change="load"
        @clear="load"
      >
        <template #prefix><el-icon><Search /></el-icon></template>
      </el-input>
      <el-button size="small" :loading="loading" @click="load">
        <el-icon v-if="!loading"><Refresh /></el-icon>刷新
      </el-button>
      <span class="grow" />
      <span class="count-hint">共 <b>{{ rows.length }}</b> 条领用行</span>
    </div>

    <div class="table-card" v-loading="loading">
      <el-table :data="rows" empty-text="暂无符合条件的领用台账" style="cursor: pointer" @row-click="r => $router.push(`/line/${r.id}`)">
        <el-table-column label="物料码" width="150">
          <template #default="{ row }">
            <div class="cell-stack">
              <span class="mono cell-main">{{ row.code }}</span>
              <div v-if="row.level === 2 || (!row.signed && row.code.startsWith('LN'))" class="tag-group" style="margin-top: 2px">
                <el-tag v-if="row.level === 2" size="small" type="info" effect="plain">子行</el-tag>
                <el-tag v-else size="small" type="warning" effect="plain">待扫码签收</el-tag>
              </div>
            </div>
          </template>
        </el-table-column>

        <el-table-column label="物料编码" width="135">
          <template #default="{ row }"><span class="mono">{{ row.material_code }}</span></template>
        </el-table-column>

        <el-table-column label="物料名称 / 规格" min-width="180" show-overflow-tooltip>
          <template #default="{ row }">
            <div class="cell-stack">
              <span class="cell-main">{{ row.material }}</span>
              <span class="cell-sub">{{ row.spec || '—' }}</span>
            </div>
          </template>
        </el-table-column>

        <el-table-column label="项目" width="120" show-overflow-tooltip>
          <template #default="{ row }"><span class="mono">{{ row.project }}</span></template>
        </el-table-column>

        <el-table-column label="客户代码" width="95" show-overflow-tooltip>
          <template #default="{ row }"><span class="mono">{{ row.customer_code || '—' }}</span></template>
        </el-table-column>

        <el-table-column label="领用" width="90" align="right">
          <template #default="{ row }"><span class="num">{{ row.qty }} {{ row.unit }}</span></template>
        </el-table-column>

        <el-table-column label="当前结存" width="95" align="right">
          <template #default="{ row }">
            <b class="num" :style="{ color: +row.balance > 0 ? 'var(--brand)' : 'var(--ink2)' }">{{ row.balance }}</b>
            <span class="muted"> {{ row.unit }}</span>
          </template>
        </el-table-column>

        <el-table-column label="去向分布" width="145">
          <template #default="{ row }">
            <el-tooltip placement="top" :show-after="150">
              <template #content>
                <div style="line-height: 1.6; font-size: 12px">
                  <div>耗用：{{ row.consumed }} {{ row.unit }}</div>
                  <div>损耗：{{ row.loss }} {{ row.unit }}</div>
                  <div v-if="+(row.split_out || 0)">拆出：{{ row.split_out }} {{ row.unit }}</div>
                  <div>退库：{{ row.returned }} {{ row.unit }}</div>
                  <div>报废：{{ row.scrapped }} {{ row.unit }}</div>
                  <div>结存：{{ row.balance }} {{ row.unit }}</div>
                </div>
              </template>
              <div style="padding: 4px 0">
                <BalanceBar :line="row" />
                <div class="dist-hint num">
                  <span>耗{{ row.consumed }}</span>
                  <span v-if="+row.loss">损{{ row.loss }}</span>
                  <span v-if="+row.returned">退{{ row.returned }}</span>
                  <span v-if="+row.scrapped">废{{ row.scrapped }}</span>
                </div>
              </div>
            </el-tooltip>
          </template>
        </el-table-column>

        <el-table-column label="结存金额" width="102" align="right">
          <template #default="{ row }"><span class="num">{{ fmtMoney(row.balance_amount) }}</span></template>
        </el-table-column>

        <el-table-column prop="holder" label="持有人" width="84" />

        <el-table-column label="预计归还日" width="108">
          <template #default="{ row }">
            <span class="num" :style="{ color: row.overdue ? '#c0392b' : '', fontWeight: row.overdue ? 600 : 400 }">
              {{ row.due_date }}
            </span>
          </template>
        </el-table-column>

        <el-table-column label="状态与标记" min-width="180">
          <template #default="{ row }">
            <div class="tag-group">
              <el-tag :type="STATUS_TYPE[row.status]" size="small">{{ row.status_name }}</el-tag>
              <el-tag v-for="fl in row.flags" :key="fl" size="small" type="info" effect="plain">{{ fl }}</el-tag>
            </div>
          </template>
        </el-table-column>
      </el-table>
    </div>
  </div>
</template>

<script setup>
import { ref } from 'vue'
import { useRoute } from 'vue-router'
import { api } from '../api'
import { STATUS_TYPE, fmtMoney } from '../utils'
import BalanceBar from '../components/BalanceBar.vue'
import { useRefresh } from '../useRefresh'

const route = useRoute()
const loading = ref(false)
const rows = ref([])
const q = ref('')
const scope = ref(route.query.scope === 'mine' ? 'mine' : 'visible')
const status = ref(typeof route.query.status === 'string' ? route.query.status : 'active')

async function load() {
  loading.value = true
  try {
    rows.value = await api.get(`/api/lines?scope=${scope.value}&status=${status.value}&q=${encodeURIComponent(q.value)}`)
  } finally { loading.value = false }
}
useRefresh(load)
</script>

<style scoped>
.dist-hint {
  display: flex; gap: 6px; flex-wrap: wrap;
  margin-top: 4px; font-size: 11px; color: var(--ink2);
}
</style>
