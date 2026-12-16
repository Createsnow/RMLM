<template>
  <div>
    <div class="page-head">
      <div class="head-title">
        <h2>主档资料</h2>
        <span class="sub">维护研发项目档案、金蝶只读物料主数据，以及仓库库位、产线工位与报废箱编码</span>
      </div>
      <div class="head-actions">
        <template v-if="tab === 'material' && hasPerm('master:edit')">
          <el-dropdown split-button :disabled="!sync.configured || syncing" @click="doSync(false)" @command="() => doSync(true)">
            {{ syncing ? '同步中…' : '从金蝶同步物料' }}
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item command="full">全量同步物料</el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </template>
        <el-upload v-if="tab !== 'location' && hasPerm('master:edit')" :show-file-list="false" :http-request="doImport" accept=".xlsx">
          <el-button><el-icon><Upload /></el-icon>Excel 导入</el-button>
        </el-upload>
        <el-popover v-if="tab !== 'location'" placement="bottom-end" :width="340" trigger="click">
          <template #reference>
            <el-button circle size="small" title="查看 Excel 导入列说明"><el-icon><QuestionFilled /></el-icon></el-button>
          </template>
          <div style="font-size: 12.5px; line-height: 1.6">
            <div style="font-weight: 600; margin-bottom: 4px">{{ tab === 'project' ? '项目导入列顺序' : '物料导入列顺序' }}</div>
            <div class="muted">
              {{ tab === 'project' ? '编码 | 名称 | 已结项(是/否)' : '编码 | 名称 | 规格 | 单位 | 单价 | 类别' }}
            </div>
          </div>
        </el-popover>
        <el-button v-if="canEditTab" type="primary" @click="openNew">
          <el-icon><Plus /></el-icon>新增{{ TAB_LABELS[tab] }}
        </el-button>
      </div>
    </div>

    <el-tabs v-model="tab" class="page-tabs" @tab-change="onTabChange">
      <el-tab-pane label="项目档案" name="project" />
      <el-tab-pane label="物料档案" name="material" />
      <el-tab-pane label="库位 / 工位 / 报废箱" name="location" />
    </el-tabs>

    <div v-if="tab === 'material'" class="sync-bar">
      <span class="sync-label">金蝶物料同步</span>
      <el-tag v-if="sync.configured" type="success" size="small">已对接</el-tag>
      <el-tag v-else type="info" size="small">未配置接口（可用 Excel 导入）</el-tag>
      <span v-if="sync.configured" class="muted">{{ syncText }}</span>
    </div>

    <div class="filter-bar">
      <el-input v-model="q" size="small" :placeholder="`搜索${TAB_LABELS[tab]}编码或名称`" clearable style="width: 240px" @change="load" @clear="load">
        <template #prefix><el-icon><Search /></el-icon></template>
      </el-input>
      <el-checkbox v-if="tab === 'material'" v-model="inactive" size="small" @change="load">包含已停用物料</el-checkbox>
      <el-button size="small" :loading="loading" @click="load"><el-icon v-if="!loading"><Refresh /></el-icon>刷新</el-button>
      <span class="grow" />
      <span class="count-hint">共 <b>{{ rows.length }}</b> 条</span>
    </div>

    <div v-if="tab === 'project' && hasPerm('master:edit') && selectedProjects.length" class="batch-bar">
      <span>已选择 <b>{{ selectedProjects.length }}</b> 个项目</span>
      <span class="grow" />
      <el-button size="small" @click="clearProjectSelection">取消选择</el-button>
      <el-button type="danger" size="small" :loading="batchDeleting" @click="batchRemoveProjects">批量删除所选项目</el-button>
    </div>

    <div class="table-card" v-loading="loading">
      <el-table
        ref="tableRef"
        :key="tab"
        :data="rows"
        row-key="id"
        empty-text="暂无主档资料记录"
        @row-click="onRowClick"
        @selection-change="onSelectionChange"
      >
        <el-table-column v-if="tab === 'project' && hasPerm('master:edit')" type="selection" width="42" />
        <el-table-column label="编码" width="165">
          <template #default="{ row }"><span class="mono">{{ row.code }}</span></template>
        </el-table-column>
        <el-table-column prop="name" label="名称" min-width="180" show-overflow-tooltip />

        <template v-if="tab === 'project'">
          <el-table-column label="项目状态" width="105" align="center">
            <template #default="{ row }">
              <el-tag :type="row.closed ? 'info' : 'success'" size="small" effect="plain">
                {{ row.closed ? '已结项' : '进行中' }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column v-if="hasPerm('master:edit')" label="操作" width="130" fixed="right" align="center">
            <template #default="{ row }">
              <el-button size="small" link type="primary" @click.stop="edit(row)">编辑</el-button>
              <el-button size="small" link type="danger" @click.stop="removeProject(row)">删除</el-button>
            </template>
          </el-table-column>
        </template>

        <template v-if="tab === 'material'">
          <el-table-column prop="spec" label="规格型号" min-width="180" show-overflow-tooltip>
            <template #default="{ row }"><span class="muted">{{ row.spec || '—' }}</span></template>
          </el-table-column>
          <el-table-column prop="unit" label="单位" width="76" align="center" />
          <el-table-column prop="category" label="物料分组" width="130" show-overflow-tooltip>
            <template #default="{ row }">{{ row.category || '—' }}</template>
          </el-table-column>
          <el-table-column label="参考单价" width="105" align="right">
            <template #default="{ row }"><span class="num">{{ row.unit_price ?? '—' }}</span></template>
          </el-table-column>
          <el-table-column label="状态" width="90" align="center">
            <template #default="{ row }">
              <el-tag :type="row.active ? 'success' : 'info'" size="small" effect="plain">
                {{ row.active ? '启用' : '已停用' }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column v-if="hasPerm('master:edit')" label="操作" width="90" fixed="right" align="center">
            <template #default="{ row }">
              <el-button size="small" link type="primary" @click.stop="edit(row)">编辑</el-button>
            </template>
          </el-table-column>
        </template>

        <template v-if="tab === 'location'">
          <el-table-column label="位置类型" width="115">
            <template #default="{ row }">
              <el-tag size="small" effect="plain" :type="row.kind === 'SCRAP_BOX' ? 'danger' : row.kind === 'STATION' ? 'warning' : 'primary'">
                {{ KINDS[row.kind] || row.kind }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="状态" width="90" align="center">
            <template #default="{ row }">
              <el-tag :type="row.active === false ? 'info' : 'success'" size="small" effect="plain">
                {{ row.active === false ? '已停用' : '启用' }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column v-if="hasPerm('wh:location')" label="操作" width="90" fixed="right" align="center">
            <template #default="{ row }">
              <el-button size="small" link type="primary" @click.stop="edit(row)">编辑</el-button>
            </template>
          </el-table-column>
        </template>
      </el-table>
    </div>

    <el-dialog v-model="dlg" :title="dlgTitle" width="460px">
      <el-form label-width="84px">
        <el-form-item label="编码" required><el-input v-model="f.code" :disabled="!!f.id" /></el-form-item>
        <el-form-item label="名称" required><el-input v-model="f.name" /></el-form-item>
        <template v-if="tab === 'project'">
          <el-form-item label="已结项"><el-switch v-model="f.closed" /></el-form-item>
        </template>
        <template v-if="tab === 'material'">
          <el-form-item label="规格型号"><el-input v-model="f.spec" /></el-form-item>
          <el-form-item label="计量单位"><el-input v-model="f.unit" /></el-form-item>
          <el-form-item label="参考单价"><el-input-number v-model="f.unit_price" :precision="4" :min="0" /></el-form-item>
        </template>
        <template v-if="tab === 'location'">
          <el-form-item label="位置类型">
            <el-select v-model="f.kind" style="width: 100%">
              <el-option v-for="(n, k) in KINDS" :key="k" :value="k" :label="n" />
            </el-select>
          </el-form-item>
          <el-form-item label="是否启用"><el-switch v-model="f.active" /></el-form-item>
        </template>
      </el-form>
      <template #footer>
        <el-button v-if="tab === 'project' && f.id && hasPerm('master:edit')" type="danger" plain @click="removeProject(f)">删除</el-button>
        <el-button @click="dlg = false">取消</el-button>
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
const loading = ref(false)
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
  const r = sync.value.last_result
  return sync.value.last_run_at
    ? `最近同步 ${sync.value.last_run_at}${r ? `（新增 ${r.created}、更新 ${r.updated}、停用 ${r.disabled}）` : ''}`
    : '尚未同步'
})

function onSelectionChange(list) { selectedProjects.value = tab.value === 'project' ? (list || []) : [] }
function clearProjectSelection() { selectedProjects.value = []; tableRef.value?.clearSelection() }
function onTabChange() { clearProjectSelection(); load() }
function onRowClick(row, column) {
  if (column?.type === 'selection' || !canEditTab.value) return
  edit(row)
}

async function load() {
  loading.value = true
  clearProjectSelection()
  try {
    if (tab.value === 'project') {
      rows.value = await listProjects({ q: q.value, includeClosed: true })
    } else if (tab.value === 'material') {
      const [matRows, syncRes] = await Promise.all([
        listMaterials({ q: q.value, includeInactive: inactive.value }),
        getMasterSyncStatus()
      ])
      rows.value = matRows
      sync.value = syncRes
    } else {
      const list = await listLocations()
      const kw = q.value.trim().toLowerCase()
      rows.value = kw ? list.filter(x => `${x.code} ${x.name}`.toLowerCase().includes(kw)) : list
    }
  } finally { loading.value = false }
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
  } finally { saving.value = false }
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
    ElMessage({ type: r.skipped?.length ? 'warning' : 'success', message: `已删除 ${r.deleted} 个项目${skipHint}`, duration: r.skipped?.length ? 5000 : 3000 })
    await load()
  } finally { batchDeleting.value = false }
}

async function doImport({ file }) {
  const r = await importMaster(tab.value, file)
  ElMessage.success(`已导入 ${r.count} 条`)
  await load()
}
useRefresh(load)
</script>

<style scoped>
.sync-bar {
  display: flex; align-items: center; gap: 10px; flex-wrap: wrap;
  padding: 10px 14px; margin-bottom: 12px;
  background: #f5f9ff; border: 1px solid #dce8fa; border-radius: var(--radius);
  font-size: 13px;
}
.sync-label { font-weight: 600; color: var(--ink); }
</style>
