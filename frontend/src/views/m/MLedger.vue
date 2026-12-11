<template>
  <div>
    <el-input v-model="q" placeholder="搜索物料码 / 物料名称" clearable size="small" style="margin-bottom: 8px" @change="load" />
    <el-radio-group v-model="status" size="small" style="margin-bottom: 10px" @change="load">
      <el-radio-button value="active">在制</el-radio-button>
      <el-radio-button value="S5">超期</el-radio-button>
      <el-radio-button value="S6">待单据</el-radio-button>
      <el-radio-button value="">全部</el-radio-button>
    </el-radio-group>

    <div v-for="l in rows" :key="l.id" class="m-card" @click="$router.push(`/m/line/${l.id}`)">
      <div class="m-card-head">
        <div class="cell-stack">
          <span class="cell-main">{{ l.material }}</span>
          <span class="cell-sub mono">{{ l.material_code }}</span>
        </div>
        <el-tag :type="STATUS_TYPE[l.status]" size="small">{{ l.status_name }}</el-tag>
      </div>
      <div class="m-kv-grid">
        <div class="m-kv"><span class="k">项目</span><span class="v">{{ l.project || '—' }}</span></div>
        <div class="m-kv"><span class="k">客户代码</span><span class="v">{{ l.customer_code || '—' }}</span></div>
        <div class="m-kv"><span class="k">持有人</span><span class="v">{{ l.holder || '—' }}</span></div>
        <div class="m-kv"><span class="k">归还日期</span><span class="v" :style="{ color: l.overdue ? '#c0392b' : '' }">{{ l.due_date || '—' }}</span></div>
      </div>
      <div style="margin-top: 8px"><BalanceBar :line="l" /></div>
      <div class="m-card-foot">
        <span class="muted">当前结存</span>
        <b class="num" style="color: var(--brand)">{{ l.balance }} {{ l.unit }}</b>
      </div>
    </div>
    <el-empty v-if="!rows.length" description="暂无记录" :image-size="60" />
  </div>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import { api } from '../../api'
import { STATUS_TYPE } from '../../utils'
import BalanceBar from '../../components/BalanceBar.vue'

const rows = ref([])
const q = ref('')
const status = ref('active')
async function load() { rows.value = await api.get(`/api/lines?scope=visible&status=${status.value}&q=${encodeURIComponent(q.value)}`) }
onMounted(load)
</script>
