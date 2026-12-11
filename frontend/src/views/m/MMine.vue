<template>
  <div>
    <el-radio-group v-model="status" size="small" style="margin-bottom: 10px" @change="load">
      <el-radio-button value="active">在制</el-radio-button>
      <el-radio-button value="S0">待签收</el-radio-button>
      <el-radio-button value="S5">超期</el-radio-button>
      <el-radio-button value="">全部</el-radio-button>
    </el-radio-group>

    <div v-for="l in rows" :key="l.id" class="m-card" @click="$router.push(`/m/line/${l.id}`)">
      <div class="m-card-head">
        <div class="cell-stack">
          <span class="cell-main">{{ l.material }}</span>
          <span class="cell-sub mono">{{ l.code }}</span>
        </div>
        <el-tag :type="STATUS_TYPE[l.status]" size="small">{{ l.status_name }}</el-tag>
      </div>
      <div class="m-kv-grid">
        <div class="m-kv"><span class="k">项目</span><span class="v">{{ l.project || '—' }}</span></div>
        <div class="m-kv"><span class="k">归还日期</span><span class="v" :style="{ color: l.overdue ? '#c0392b' : '' }">{{ l.due_date || '—' }}</span></div>
        <div class="m-kv"><span class="k">领用数量</span><span class="v num">{{ l.qty }} {{ l.unit }}</span></div>
        <div class="m-kv"><span class="k">当前结存</span><span class="v num" style="color: var(--brand)">{{ l.balance }} {{ l.unit }}</span></div>
      </div>
      <div v-if="l.flags.length" class="tag-group" style="margin-top: 8px">
        <el-tag v-for="fl in l.flags" :key="fl" size="small" type="warning">{{ fl }}</el-tag>
      </div>
    </div>
    <el-empty v-if="!rows.length" description="暂无记录" :image-size="60" />
  </div>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import { api } from '../../api'
import { STATUS_TYPE } from '../../utils'

const rows = ref([])
const status = ref('active')
async function load() { rows.value = await api.get(`/api/lines?scope=mine&status=${status.value}`) }
onMounted(load)
</script>
