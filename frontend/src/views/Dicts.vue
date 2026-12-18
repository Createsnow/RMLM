<template>
  <div>
    <div class="page-head">
      <div class="head-title">
        <h2>业务字典</h2>
        <span class="sub">业务端只能选、不能自由录入；字典变更由系统管理员提出、审核人批准，只能新增 / 停用 / 改名，不可删除</span>
      </div>
      <div class="head-actions">
        <el-button v-if="hasPerm('dict:propose')" type="primary" @click="dlg = true">
          <el-icon><Plus /></el-icon>提出变更
        </el-button>
      </div>
    </div>

    <el-tabs v-model="tab" class="page-tabs">
      <!-- 1. 字典目录（左右分栏，清爽易查） -->
      <el-tab-pane label="字典目录" name="catalog">
        <div class="dict-split">
          <aside class="dict-nav card">
            <button
              v-for="cat in categories"
              :key="cat.key"
              type="button"
              class="dnav-item"
              :class="{ active: activeDict === cat.key }"
              @click="activeDict = cat.key"
            >
              <span class="dn-name">{{ cat.label }}</span>
              <span class="dn-cnt">{{ cat.count }}</span>
            </button>
          </aside>

          <section class="table-card dict-main">
            <div class="pane-head">
              <span class="pane-title">
                {{ NAMES[activeDict] || activeDict }}
                <span class="count-pill">{{ activeItems.length }}</span>
              </span>
              <span class="mono muted">{{ activeDict }}</span>
            </div>
            <el-table :data="activeItems" size="small" empty-text="暂无字典项">
              <el-table-column label="编码" width="100">
                <template #default="{ row }"><span class="mono"><b>{{ row.code }}</b></span></template>
              </el-table-column>
              <el-table-column prop="name" label="名称" width="170" />
              <el-table-column prop="meaning" label="说明与适用口径" min-width="220">
                <template #default="{ row }"><span class="muted">{{ row.meaning || '—' }}</span></template>
              </el-table-column>
              <el-table-column label="状态" width="90" align="center">
                <template #default="{ row }">
                  <el-tag :type="row.active ? 'success' : 'info'" size="small" effect="plain">
                    {{ row.active ? '启用' : '已停用' }}
                  </el-tag>
                </template>
              </el-table-column>
            </el-table>
          </section>
        </div>
      </el-tab-pane>

      <!-- 2. 变更审批记录 -->
      <el-tab-pane name="changes">
        <template #label>
          <span class="tab-lbl">
            变更审批记录
            <span v-if="pendingChanges" class="tab-badge">{{ pendingChanges }}</span>
          </span>
        </template>
        <TodoFocus v-if="changeId && loaded" label="字典变更" :found="!!visibleChanges.length"
          :target="{ path: '/dicts', query: { tab: 'changes' } }" />
        <div class="table-card">
          <el-table :data="visibleChanges" size="small" empty-text="暂无字典变更记录">
            <el-table-column label="所属字典" width="150">
              <template #default="{ row }">{{ NAMES[row.dict_type] || row.dict_type }}</template>
            </el-table-column>
            <el-table-column label="变更动作" width="95">
              <template #default="{ row }">
                <el-tag size="small" effect="plain" :type="row.action === 'DISABLE' ? 'danger' : row.action === 'ADD' ? 'success' : 'warning'">
                  {{ { ADD: '新增', DISABLE: '停用', RENAME: '改名' }[row.action] || row.action }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column label="编码" width="90">
              <template #default="{ row }"><span class="mono">{{ row.code }}</span></template>
            </el-table-column>
            <el-table-column label="名称" width="140">
              <template #default="{ row }">{{ row.name || '—' }}</template>
            </el-table-column>
            <el-table-column prop="reason" label="变更原因" min-width="180" show-overflow-tooltip />
            <el-table-column prop="requested_by" label="提出人" width="95" />
            <el-table-column label="审批状态" width="100">
              <template #default="{ row }">
                <el-tag size="small" :type="{ PENDING: 'warning', APPROVED: 'success', REJECTED: 'danger' }[row.status]">
                  {{ { PENDING: '待批准', APPROVED: '已批准', REJECTED: '已驳回' }[row.status] || row.status }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column v-if="hasPerm('dict:approve')" label="操作" width="150" fixed="right" align="center">
              <template #default="{ row }">
                <template v-if="row.status === 'PENDING'">
                  <el-button size="small" type="primary" @click="decide(row, true)">批准</el-button>
                  <el-button size="small" plain @click="decide(row, false)">驳回</el-button>
                </template>
                <span v-else class="muted">—</span>
              </template>
            </el-table-column>
          </el-table>
        </div>
      </el-tab-pane>

      <!-- 3. 历史台账转换规则 -->
      <el-tab-pane label="旧台账转换规则" name="rules">
        <div class="hint-foot" style="margin: 0 2px 10px">历史台账 Excel 导入时采用同一套关键词归类规则，将自由文本去向自动归一到标准字典。</div>
        <div class="table-card">
          <el-table :data="rules" size="small">
            <el-table-column prop="name" label="规则名称" width="160" />
            <el-table-column label="匹配关键词" min-width="220">
              <template #default="{ row }">
                <div v-if="row.keywords?.length" class="tag-group">
                  <el-tag v-for="kw in row.keywords" :key="kw" size="small" type="info" effect="plain">{{ kw }}</el-tag>
                </div>
                <span v-else class="muted">—</span>
              </template>
            </el-table-column>
            <el-table-column label="归一为标准去向" width="145">
              <template #default="{ row }">
                <el-tag v-if="row.dest" size="small" effect="plain">{{ dictName('DEST', row.dest) }}</el-tag>
                <span v-else class="muted">—</span>
              </template>
            </el-table-column>
            <el-table-column prop="handling" label="处理方式说明" min-width="200" />
          </el-table>
        </div>
      </el-tab-pane>
    </el-tabs>

    <el-dialog v-model="dlg" title="提出字典变更" width="460px">
      <el-form label-width="76px">
        <el-form-item label="字典">
          <el-select v-model="f.dict_type" style="width: 100%">
            <el-option v-for="(n, k) in NAMES" :key="k" :value="k" :label="n" />
          </el-select>
        </el-form-item>
        <el-form-item label="动作">
          <el-radio-group v-model="f.action">
            <el-radio-button value="ADD">新增</el-radio-button>
            <el-radio-button value="DISABLE">停用</el-radio-button>
            <el-radio-button value="RENAME">改名</el-radio-button>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="编码"><el-input v-model="f.code" /></el-form-item>
        <el-form-item v-if="f.action !== 'DISABLE'" label="名称"><el-input v-model="f.name" /></el-form-item>
        <el-form-item v-if="f.action === 'ADD'" label="说明"><el-input v-model="f.meaning" /></el-form-item>
        <el-form-item label="原因"><el-input v-model="f.reason" type="textarea" :rows="2" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dlg = false">取消</el-button>
        <el-button type="primary" @click="submit">提交管理员批准</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, inject, reactive, ref } from 'vue'
import { useRoute } from 'vue-router'
import TodoFocus from '../components/TodoFocus.vue'
import { businessId } from '../todoLink'
import { ElMessage } from 'element-plus'
import { api } from '../api'
import { hasPerm, store } from '../store'
import { dictName, loadDicts } from '../utils'
import { useRefresh } from '../useRefresh'

const NAMES = {
  DEST: '去向 DICT_DEST',
  LINE_STATUS: '行状态 DICT_STATUS',
  CODE_STATUS: '物料码状态',
  REASON: '领料原因',
  LOSS_REASON: '损耗原因',
  SCRAP_REASON: '报废原因',
  RECON_REASON: '差异原因码',
  DOC_TYPE: 'ERP 单据类型'
}

const route = useRoute()
const changeId = businessId(route.query.change)
const tab = ref(changeId || route.query.tab === 'changes' ? 'changes' : 'catalog')
const refreshCounts = inject('refreshTodoCounts', () => {})
const loaded = ref(false)
const activeDict = ref('DEST')
const changes = ref([])
const visibleChanges = computed(() => changeId ? changes.value.filter(c => c.id === changeId) : changes.value)
const rules = ref([])
const dlg = ref(false)
const f = reactive({ dict_type: 'LOSS_REASON', action: 'ADD', code: '', name: '', meaning: '', reason: '' })

const categories = computed(() =>
  Object.keys(store.dicts || {}).map(k => ({
    key: k,
    label: NAMES[k] || k,
    count: (store.dicts[k] || []).length
  }))
)
const activeItems = computed(() => store.dicts?.[activeDict.value] || [])
const pendingChanges = computed(() => changes.value.filter(c => c.status === 'PENDING').length)

async function load() {
  const [, chgList, rulesRes] = await Promise.all([
    loadDicts(true),
    api.get('/api/dict-changes'),
    api.get('/api/history/rules')
  ])
  if (categories.value.length && !store.dicts?.[activeDict.value]) {
    activeDict.value = categories.value[0].key
  }
  changes.value = chgList
  loaded.value = true
  rules.value = rulesRes.rules
}
async function submit() { await api.post('/api/dict-changes', f); ElMessage.success('已提交'); dlg.value = false; load() }
async function decide(row, approve) {
  await api.post(`/api/dict-changes/${row.id}/decide?approve=${approve}`)
  ElMessage.success('已处理')
  refreshCounts()
  await load()
}
useRefresh(() => {
  if (changeId) tab.value = 'changes'
  return load()
})
</script>

<style scoped>
.dict-split { display: grid; grid-template-columns: 230px minmax(0, 1fr); gap: 14px; align-items: start; }
.dict-nav { padding: 8px; margin-bottom: 0; display: flex; flex-direction: column; gap: 4px; }
.dnav-item {
  display: flex; align-items: center; justify-content: space-between; gap: 8px;
  padding: 9px 12px; border: 0; border-radius: 7px; background: transparent;
  color: var(--ink); font: inherit; font-size: 13px; text-align: left; cursor: pointer;
  transition: background .14s, color .14s;
}
.dnav-item:hover { background: #f3f7fd; }
.dnav-item.active { background: #eaf2ff; color: var(--brand); font-weight: 600; }
.dn-cnt {
  font-size: 11.5px; color: var(--ink2); background: #f1f5f9;
  padding: 1px 7px; border-radius: 9px; font-variant-numeric: tabular-nums;
}
.dnav-item.active .dn-cnt { background: #dbeafe; color: var(--brand); }
.dict-main { margin-bottom: 0; }
.pane-head {
  display: flex; align-items: center; justify-content: space-between;
  padding: 12px 16px; border-bottom: 1px solid var(--line-soft);
}
.pane-title { display: inline-flex; align-items: center; gap: 8px; font-weight: 700; font-size: 14.5px; }
.tab-lbl { display: inline-flex; align-items: center; gap: 6px; }
.tab-badge {
  display: inline-flex; align-items: center; justify-content: center;
  min-width: 18px; height: 18px; padding: 0 5px; border-radius: 9px;
  background: #fef3c7; color: #b46a00; font-size: 11px; font-weight: 700;
}
@media (max-width: 860px) {
  .dict-split { grid-template-columns: 1fr; }
  .dict-nav { flex-direction: row; flex-wrap: wrap; }
}
</style>
