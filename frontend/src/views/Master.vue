<template>
  <div>
    <div class="page-head">
      <h2>基础资料</h2>
      <span class="sub">物料从金蝶只读同步（每天自动增量，也可手动）；项目可手工新增或 Excel 导入（未产生业务记录的项目可删除）；库位、工位、报废箱在此维护</span>
    </div>
    <el-tabs v-model="tab" @tab-change="onTabChange">
      <el-tab-pane label="项目" name="project" />
      <el-tab-pane label="物料" name="material" />
      <el-tab-pane label="库位 / 工位 / 报废箱" name="location" />
    </el-tabs>
    <div class="actions-bar">
      <el-input v-model="q" placeholder="搜索" clearable style="width: 200px" @change="load" @clear="load" />
      <el-button v-if="canEditTab" type="primary" @click="openNew"><el-icon><Plus /></el-icon>新增</el-button>
      <el-upload v-if="tab !== 'location' && hasPerm('master:edit')" :show-file-list="false" :http-request="doImport" accept=".xlsx">
        <el-button><el-icon><Upload /></el-icon>Excel 导入</el-button>
      </el-upload>
      <template v-if="tab === 'material' && hasPerm('master:edit')">
        <el-button :loading="syncing" :disabled="!sync.configured" @click="doSync(false)"><el-icon><Refresh /></el-icon>从金蝶同步</el-button>
        <el-button link :disabled="!sync.configured || syncing" @click="doSync(true)">全量</el-button>
      </template>
      <el-checkbox v-if="tab === 'material'" v-model="inactive" @change="load">含已停用</el-checkbox>
      <span class="muted">{{ tab === 'project' ? '列：编码 | 名称 | 已结项(是/否)' : tab === 'material' ? syncText : '' }}</span>
    </div>

    <div v-if="tab === 'project' && hasPerm('master:edit') && selectedProjects.length" class="batch-bar">
      <span>已选择 <b>{{ selectedProjects.length }}</b> 个项目</span>
      <span class="grow" />
      <el-button size="small" @click="clearProjectSelection">取消选择</el-button>
      <el-button type="danger" size="small" :loading="batchDeleting" @click="batchRemoveProjects">批量删除所选项目</el-button>
    </div>

    <div class="card" style="padding: 0">
      <el-table
        ref="tableRef"
        :key="tab"
        :data="rows"
        row-key="id"
        @row-click="onRowClick"
        @selection-change="onSelectionChange"
      >
        <el-table-column v-if="tab === 'project' && hasPerm('master:edit')" type="selection" width="40" />
        <el-table-column prop="code" label="编码" width="160" />
        <el-table-column prop="name" label="名称" />
        <el-table-column v-if="tab === 'project'" label="结项" width="70"><template #default="{ row }">{{ row.closed ? '是' : '' }}</template></el-table-column>
        <el-table-column v-if="tab === 'project' && hasPerm('master:edit')" label="操作" width="130">
          <template #default="{ row }">
            <el-button size="small" link type="primary" @click.stop="edit(row)">编辑</el-button>
            <el-button size="small" link type="danger" @click.stop="removeProject(row)">删除</el-button>
          </template>
        </el-table-column>
        <el-table-column v-if="tab === 'material'" prop="spec" label="规格" />
        <el-table-column v-if="tab === 'material'" prop="unit" label="单位" width="70" />
        <el-table-column v-if="tab === 'material'" prop="category" label="分组" width="120" />
        <el-table-column v-if="tab === 'material'" prop="unit_price" label="单价" width="90" />
        <el-table-column v-if="tab === 'material'" label="状态" width="80"><template #default="{ row }">
          <el-tag v-if="!row.active" type="info" size="small">已停用</el-tag>
        </template></el-table-column>
        <el-table-column v-if="tab === 'location'" label="类型" width="100"><template #default="{ row }">{{ KINDS[row.kind] }}</template></el-table-column>
      </el-table>
    </div>
    <el-dialog v-model="dlg" :title="dlgTitle" width="460px">
      <el-form label-width="80px">
        <el-form-item label="编码" required><el-input v-model="f.code" :disabled="!!f.id" /></el-form-item>
        <el-form-item label="名称" required><el-input v-model="f.name" /></el-form-item>
        <template v-if="tab === 'project'">
          <el-form-item label="已结项"><el-switch v-model="f.closed" /></el-form-item>
        </template>
        <template v-if="tab === 'material'">
          <el-form-item label="规格"><el-input v-model="f.spec" /></el-form-item>
          <el-form-item label="单位"><el-input v-model="f.unit" /></el-form-item>
          <el-form-item label="单价"><el-input-number v-model="f.unit_price" :precision="4" :min="0" /></el-form-item>
        </template>
        <template v-if="tab === 'location'">
          <el-form-item label="类型"><el-select v-model="f.kind"><el-option v-for="(n, k) in KINDS" :key="k" :value="k" :label="n" /></el-select></el-form-item>
          <el-form-item label="启用"><el-switch v-model="f.active" /></el-form-item>
        </template>
      </el-form>
      <template #footer>
        <el-button v-if="tab === 'project' && f.id && hasPerm('master:edit')" type="danger" plain @click="removeProject(f)">删除</el-button>
        <el-button type="primary" :loading="saving" @click="save">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  batchDeleteProjects,
  deleteProject,
  getMasterSyncStatus,
  importMaster,
  listLocations,
  listMaterials,
  listProjects,
  saveLocation,
  saveMaterial,
  saveProject,
  syncMaterials
} from '../apis/master'
import { hasPerm } from '../store'
import { useRefresh } from '../useRefresh'

const KINDS = { STOCK: '库位', STATION: '工位', SCRAP_BOX: '报废箱' }
const TAB_LABELS = { project: '项目', material: '物料', location: '位置' }
const tab = ref('project')
const q = ref('')
const rows = ref([])
const dlg = ref(false)
const f = reactive({})
const saving = ref(false)
const tableRef = ref(null)
const selectedProjects = ref([])
const batchDeleting = ref(false)
const inactive = ref(false)
const sync = ref({ configured: false })
const syncing = ref(false)

const canEditTab = computed(() => (tab.value === 'location' ? hasPerm('wh:location') : hasPerm('master:edit')))
const dlgTitle = computed(() => `${f.id ? '编辑' : '新增'}${TAB_LABELS[tab.value] || ''}`)
const syncText = computed(() => {
  if (!sync.value.configured) return '未配置金蝶接口，可先用 Excel 导入。列：编码 | 名称 | 规格 | 单位 | 单价 | 类别'
  const r = sync.value.last_result
  return sync.value.last_run_at ? `最近同步 ${sync.value.last_run_at}（${r ? `新增 ${r.created}、更新 ${r.updated}、停用 ${r.disabled}` : ''}）` : '尚未同步'
})

function onSelectionChange(list) {
  selectedProjects.value = tab.value === 'project' ? (list || []) : []
}

function clearProjectSelection() {
  selectedProjects.value = []
  tableRef.value?.clearSelection()
}

function onTabChange() {
  clearProjectSelection()
  load()
}

function onRowClick(row, column) {
  if (column?.type === 'selection' || !canEditTab.value) return
  edit(row)
}

async function load() {
  clearProjectSelection()
  if (tab.value === 'project') {
    rows.value = await listProjects({ q: q.value, includeClosed: true })
  } else if (tab.value === 'material') {
    rows.value = await listMaterials({ q: q.value, includeInactive: inactive.value })
    sync.value = await getMasterSyncStatus()
  } else {
    rows.value = await listLocations()
  }
}

async function doSync(full) {
  syncing.value = true
  try {
    const r = await syncMaterials(full)
    ElMessage.success(`同步完成：拉取 ${r.fetched} 条，新增 ${r.created}，更新 ${r.updated}，停用 ${r.disabled}`)
    await load()
  } finally { syncing.value = false }
}

function openNew() {
  Object.keys(f).forEach(k => delete f[k])
  Object.assign(f, { code: '', name: '', kind: 'STOCK', active: true, closed: false, unit: '个' })
  dlg.value = true
}

function edit(row) {
  Object.keys(f).forEach(k => delete f[k])
  Object.assign(f, row, { unit_price: row.unit_price != null ? +row.unit_price : null, active: row.active ?? true })
  dlg.value = true
}

async function save() {
  if (saving.value) return
  saving.value = true
  try {
    if (tab.value === 'project') await saveProject(f)
    else if (tab.value === 'material') await saveMaterial(f)
    else await saveLocation(f)
    ElMessage.success('已保存')
    dlg.value = false
    await load()
  } finally {
    saving.value = false
  }
}

async function removeProject(row) {
  try {
    await ElMessageBox.confirm(
      `确认删除项目「${row.code} ${row.name}」？删除后无法恢复；如该项目已有业务记录，请改用「已结项」。`,
      '删除项目',
      { type: 'warning', confirmButtonText: '确认删除' }
    )
  } catch { return }
  await deleteProject(row.id)
  ElMessage.success('已删除')
  if (dlg.value && f.id === row.id) dlg.value = false
  await load()
}

async function batchRemoveProjects() {
  if (!selectedProjects.value.length) return
  try {
    await ElMessageBox.confirm(
      `确认批量删除已勾选的 ${selectedProjects.value.length} 个项目？删除后无法恢复；已有业务记录的项目会自动跳过。`,
      '批量删除项目',
      { type: 'warning', confirmButtonText: '确认删除' }
    )
  } catch { return }
  batchDeleting.value = true
  try {
    const r = await batchDeleteProjects(selectedProjects.value.map(p => p.id))
    const skipHint = r.skipped?.length
      ? `，跳过 ${r.skipped.length} 个（${r.skipped.slice(0, 3).map(s => `${s.code}：${s.reason}`).join('；')}${r.skipped.length > 3 ? '…' : ''}）`
      : ''
    ElMessage({
      type: r.skipped?.length ? 'warning' : 'success',
      message: `已删除 ${r.deleted} 个项目${skipHint}`,
      duration: r.skipped?.length ? 5000 : 3000
    })
    await load()
  } finally {
    batchDeleting.value = false
  }
}

async function doImport({ file }) {
  const r = await importMaster(tab.value, file)
  ElMessage.success(`已导入 ${r.count} 条`)
  await load()
}

useRefresh(load)
</script>

<style scoped>
.batch-bar {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 14px;
  margin: 0 0 10px;
  background: #f0f6ff;
  border: 1px solid #c9dffb;
  border-radius: 8px;
  font-size: 13px;
}
.batch-bar .grow {
  flex: 1;
}
</style>
