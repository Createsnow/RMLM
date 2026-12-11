<template>
  <div>
    <div class="page-head">
      <div class="head-title">
        <h2>退库与报废</h2>
        <span class="sub">退料多对多分摊核销、整件报废按箱批次核销，以及退料 / 报废单据实物收货确认（残料直接按损耗清零）</span>
      </div>
    </div>
    <el-tabs v-model="tab" class="page-tabs">
      <el-tab-pane label="退库分摊" name="returns">
        <Returns embedded @changed="loadCounts" />
      </el-tab-pane>
      <el-tab-pane label="报废批次核销" name="scrap">
        <Scrap embedded @changed="loadCounts" />
      </el-tab-pane>
      <el-tab-pane name="receive">
        <template #label>
          <span class="tab-lbl">
            实物收货确认
            <span v-if="pendingReceive" class="tab-badge">{{ pendingReceive }}</span>
          </span>
        </template>
        <DisposeReceivePane @changed="loadCounts" />
      </el-tab-pane>
    </el-tabs>
  </div>
</template>

<script setup>
import { ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { api } from '../api'
import { useRefresh } from '../useRefresh'
import Returns from './Returns.vue'
import Scrap from './Scrap.vue'
import DisposeReceivePane from '../components/disposal/DisposeReceivePane.vue'

const route = useRoute()
const VALID = ['returns', 'scrap', 'receive']
const tab = ref(VALID.includes(route.query.tab) ? route.query.tab : 'returns')
watch(() => route.query.tab, v => { if (VALID.includes(v)) tab.value = v })

const pendingReceive = ref(0)
async function loadCounts() {
  try {
    const s = await api.get('/api/erp/docs/summary')
    pendingReceive.value = s.pending_receive || 0
  } catch { /* ignore */ }
}
useRefresh(loadCounts)
</script>

<style scoped>
.tab-lbl { display: inline-flex; align-items: center; gap: 6px; }
.tab-badge {
  display: inline-flex; align-items: center; justify-content: center;
  min-width: 18px; height: 18px; padding: 0 5px; border-radius: 9px;
  background: #fef3c7; color: #b46a00; font-size: 11px; font-weight: 700;
}
</style>
