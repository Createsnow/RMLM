<template>
  <div>
    <div class="filter-bar">
      <el-radio-group v-model="finFilter" size="small" @change="load">
        <el-radio-button value="0">待复核</el-radio-button>
        <el-radio-button value="">全部调整单</el-radio-button>
        <el-radio-button value="1">已复核</el-radio-button>
      </el-radio-group>
      <el-input
        v-model="q"
        clearable
        size="small"
        placeholder="调整单号 / 备注"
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
      <span class="count-hint">共 <b>{{ rows.length }}</b> 张调整单</span>
      <el-button v-if="hasPerm('erp:manage')" size="small" type="primary" plain @click="openNew">
        <el-icon><Plus /></el-icon>录入调整单
      </el-button>
    </div>

    <div class="hint-foot" style="margin: 0 2px 10px">
      调整单（TZ）用于消除 ERP 侧数量差错；经关账复核员复核后自动叠加至被调整原单行，并重新运行对账。
    </div>

    <div class="table-card" v-loading="loading">
      <el-table :data="rows" row-key="id" empty-text="暂无调整单记录">
        <el-table-column type="expand">
          <template #default="{ row }">
            <div class="expand-wrap">
              <div class="expand-title"><span>调整明细（{{ row.lines.length }} 行）</span></div>
              <el-table :data="row.lines" size="small" border>
                <el-table-column prop="line_no" label="行号" width="62" align="center" />
                <el-table-column label="原单行号" width="82" align="center">
                  <template #default="{ row: l }">{{ l.ref_line_no ?? l.line_no }}</template>
                </el-table-column>
                <el-table-column label="物料编码" width="150">
                  <template #default="{ row: l }"><span class="mono">{{ l.material_code }}</span></template>
                </el-table-column>
                <el-table-column prop="material" label="物料名称" min-width="150" show-overflow-tooltip />
                <el-table-column label="规格型号" min-width="150" show-overflow-tooltip>
                  <template #default="{ row: l }"><span class="muted">{{ l.spec || '—' }}</span></template>
                </el-table-column>
                <el-table-column label="调整数量" width="110" align="right">
                  <template #default="{ row: l }">
                    <b class="num" :style="{ color: Number(l.qty) < 0 ? '#c0392b' : '#1c7f47' }">{{ l.qty }}</b> {{ l.unit }}
                  </template>
                </el-table-column>
                <el-table-column label="项目号" width="120" show-overflow-tooltip>
                  <template #default="{ row: l }"><span class="mono">{{ l.project_code || '—' }}</span></template>
                </el-table-column>
              </el-table>
            </div>
          </template>
        </el-table-column>

        <el-table-column label="调整单号" width="175">
          <template #default="{ row }"><span class="mono">{{ row.no }}</span></template>
        </el-table-column>
        <el-table-column label="被调整原单" width="175">
          <template #default="{ row }">
            <el-button
              v-if="row.ref_doc_no && hasPerm('erp:view')"
              size="small"
              link
              type="primary"
              class="mono"
              @click="router.push({ path: '/erp', query: { q: row.ref_doc_no } })"
            >{{ row.ref_doc_no }}</el-button>
            <span v-else class="mono">{{ row.ref_doc_no || '—' }}</span>
          </template>
        </el-table-column>
        <el-table-column prop="doc_date" label="单据日期" width="110" />
        <el-table-column label="明细" width="76" align="center">
          <template #default="{ row }"><span class="num">{{ row.lines.length }} 行</span></template>
        </el-table-column>
        <el-table-column label="金蝶状态" width="105">
          <template #default="{ row }">
            <el-tag v-if="row.erp_cancel_status === 'B'" type="danger" size="small">已作废</el-tag>
            <el-tag v-else-if="row.erp_doc_status" :type="row.erp_doc_status === 'C' ? 'success' : 'warning'" size="small">
              {{ row.erp_doc_status_name || row.erp_doc_status }}
            </el-tag>
            <span v-else class="muted">—</span>
          </template>
        </el-table-column>
        <el-table-column label="复核状态" width="105">
          <template #default="{ row }">
            <el-tag v-if="row.finance_approved" type="success" size="small">复核已审</el-tag>
            <el-tag v-else type="warning" size="small" effect="plain">待复核</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="复核人" width="95">
          <template #default="{ row }">{{ row.finance_by || '—' }}</template>
        </el-table-column>
        <el-table-column prop="remark" label="备注" min-width="150" show-overflow-tooltip>
          <template #default="{ row }">{{ row.remark || '—' }}</template>
        </el-table-column>
        <el-table-column v-if="hasPerm('erp:finance_approve')" label="操作" width="120" fixed="right" align="center">
          <template #default="{ row }">
            <el-button
              v-if="!row.finance_approved"
              size="small"
              type="primary"
              :loading="busyId === row.id"
              @click="approve(row)"
            >复核通过</el-button>
            <span v-else class="muted">已复核</span>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <el-dialog v-model="dlg" title="录入调整单（TZ）" width="740px" destroy-on-close>
      <el-form label-width="96px">
        <el-row :gutter="12">
          <el-col :span="12">
            <el-form-item label="调整单号" required><el-input v-model="f.no" placeholder="如 TZ-202611-001" /></el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="被调整原单" required><el-input v-model="f.ref_doc_no" placeholder="填写原 ERP 单据号" /></el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="单据日期">
              <el-date-picker v-model="f.doc_date" value-format="YYYY-MM-DD" style="width: 100%" />
            </el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="备注"><el-input v-model="f.remark" placeholder="调整原因说明" /></el-form-item>
          </el-col>
        </el-row>
        <el-table :data="f.lines" size="small" border>
          <el-table-column label="行" width="46" align="center">
            <template #default="{ $index }">{{ $index + 1 }}</template>
          </el-table-column>
          <el-table-column label="物料编码" min-width="150">
            <template #default="{ row }"><el-input v-model="row.material_code" size="small" /></template>
          </el-table-column>
          <el-table-column label="调整数量(可为负)" width="135">
            <template #default="{ row }"><el-input v-model="row.qty" size="small" placeholder="如 -2 或 3" /></template>
          </el-table-column>
          <el-table-column label="原单行号" width="90">
            <template #default="{ row }"><el-input v-model="row.ref_line_no" size="small" placeholder="如 1" /></template>
          </el-table-column>
          <el-table-column label="项目号" width="120">
            <template #default="{ row }"><el-input v-model="row.project_code" size="small" /></template>
          </el-table-column>
          <el-table-column width="50" align="center">
            <template #default="{ $index }">
              <el-button v-if="f.lines.length > 1" size="small" link type="danger" @click="f.lines.splice($index, 1)">删</el-button>
            </template>
          </el-table-column>
        </el-table>
        <el-button size="small" style="margin-top: 8px" @click="f.lines.push({ material_code: '', qty: '', ref_line_no: '' })">
          <el-icon><Plus /></el-icon>加一行
        </el-button>
      </el-form>
      <template #footer>
        <el-button @click="dlg = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="save">保存调整单</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { onMounted, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { api } from '../../api'
import { hasPerm } from '../../store'
import { today } from '../../utils'

const router = useRouter()

const props = defineProps({
  refreshKey: { type: Number, default: 0 }
})
const emit = defineEmits(['changed'])

const rows = ref([])
const loading = ref(false)
const busyId = ref(null)
const finFilter = ref('')
const q = ref('')

const dlg = ref(false)
const saving = ref(false)
const f = reactive({ no: '', ref_doc_no: '', doc_date: today(), remark: '', lines: [] })

watch(() => props.refreshKey, load)

async function load() {
  loading.value = true
  try {
    const params = new URLSearchParams({ doc_type: 'TZ' })
    if (finFilter.value !== '') params.set('finance_approved', finFilter.value)
    if (q.value.trim()) params.set('q', q.value.trim())
    rows.value = await api.get(`/api/erp/docs?${params.toString()}`)
  } finally {
    loading.value = false
  }
}

async function approve(row) {
  busyId.value = row.id
  try {
    await api.post(`/api/erp/docs/${row.id}/finance-approve`)
    ElMessage.success(`调整单 ${row.no} 已复核并重新对账`)
    await load()
    emit('changed')
  } finally {
    busyId.value = null
  }
}

function openNew(refDocNo = '') {
  Object.assign(f, {
    no: '',
    ref_doc_no: typeof refDocNo === 'string' ? refDocNo : '',
    doc_date: today(),
    remark: '',
    lines: [{ material_code: '', qty: '', ref_line_no: '1', project_code: '' }]
  })
  dlg.value = true
}

defineExpose({ openNew })

async function save() {
  saving.value = true
  try {
    await api.post('/api/erp/docs', {
      no: f.no,
      doc_type: 'TZ',
      doc_date: f.doc_date,
      erp_doc_status: 'C',
      erp_cancel_status: 'A',
      remark: f.remark || null,
      ref_doc_no: f.ref_doc_no || null,
      lines: f.lines.filter(l => l.material_code).map((l, i) => ({
        line_no: i + 1,
        material_code: l.material_code,
        qty: +l.qty,
        project_code: l.project_code || null,
        ref_line_no: l.ref_line_no ? +l.ref_line_no : null
      }))
    })
    ElMessage.success('已录入调整单')
    dlg.value = false
    await load()
    emit('changed')
  } finally {
    saving.value = false
  }
}

onMounted(load)
</script>
