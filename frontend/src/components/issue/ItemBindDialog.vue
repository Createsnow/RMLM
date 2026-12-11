<template>
  <el-dialog
    :model-value="modelValue"
    title="绑定金蝶领料单行（支持跨多单勾选）"
    width="940px"
    destroy-on-close
    @update:model-value="v => emit('update:modelValue', v)"
  >
    <template v-if="req && item">
      <div class="mat-banner">
        <div class="mat-main">
          <span class="mono mat-code">{{ item.material_code }}</span>
          <b class="mat-name">{{ item.material }}</b>
        </div>
        <div v-if="item.spec" class="mat-spec muted">{{ item.spec }}</div>
        <div class="mat-nums">
          <span class="pill">申请 <b class="num">{{ item.qty }}</b> {{ item.unit }}</span>
          <span class="pill ok">已开 <b class="num">{{ item.issued_qty ?? 0 }}</b> {{ item.unit }}</span>
          <span class="pill warn">剩余待开 <b class="num">{{ item.remaining_qty ?? item.qty }}</b> {{ item.unit }}</span>
          <span v-if="maxRemMilli > remMilli" class="pill muted">含容差上限 {{ item.max_remaining_qty }} {{ item.unit }}</span>
        </div>
        <div v-if="item.lines?.length" class="bound-strip">
          <span class="muted">已绑定：</span>
          <el-tag
            v-for="l in item.lines"
            :key="l.id"
            size="small"
            effect="plain"
            :type="l.signed ? 'success' : 'info'"
          >
            {{ l.erp_doc_no || l.code }}<template v-if="l.erp_line_no"> #{{ l.erp_line_no }}</template> · {{ l.qty }} {{ item.unit }}
          </el-tag>
        </div>
      </div>

      <div class="dlg-bar">
        <el-input
          v-model="q"
          placeholder="搜索单据号 / 备注 / 项目号"
          clearable
          size="small"
          style="width: 240px"
        >
          <template #prefix><el-icon><Search /></el-icon></template>
        </el-input>
        <el-checkbox v-model="hideCancelled" size="small">隐藏金蝶已作废</el-checkbox>
        <el-checkbox v-model="onlyFit" size="small">仅看单行未超上限</el-checkbox>
        <span class="grow" />
        <span class="muted">候选 {{ filteredCandidates.length }} 行</span>
      </div>

      <el-table
        ref="tableRef"
        :data="filteredCandidates"
        row-key="id"
        size="small"
        border
        max-height="360"
        empty-text="暂无可绑定的同物料 ERP 领料单行"
        @selection-change="onSelChange"
        @row-click="toggleRow"
      >
        <el-table-column type="selection" width="42" :selectable="row => !row.exceedsSingle" />
        <el-table-column label="ERP 单据号" width="185">
          <template #default="{ row }">
            <div class="doc-cell">
              <span class="mono doc-no">{{ row.doc_no }}</span>
              <el-tag v-if="row.remarkMatch" size="small" type="primary" effect="light">备注匹配</el-tag>
              <el-tag v-if="row.doc_type === 'AB'" size="small" type="info" effect="plain">A转B</el-tag>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="行" width="50" align="center">
          <template #default="{ row }">#{{ row.line_no }}</template>
        </el-table-column>
        <el-table-column prop="doc_date" label="单据日期" width="102" />
        <el-table-column label="ERP 数量" width="106" align="right">
          <template #default="{ row }">
            <b class="num">{{ row.qty }}</b> {{ item.unit }}
            <div v-if="row.exceedsSingle" class="over-tip">超可开上限</div>
          </template>
        </el-table-column>
        <el-table-column label="金蝶状态" width="90" align="center">
          <template #default="{ row }">
            <el-tag
              v-if="row.erp_cancel_status === 'B'"
              size="small"
              type="danger"
            >已作废</el-tag>
            <el-tag
              v-else-if="row.erp_doc_status_name"
              size="small"
              :type="row.erp_doc_status === 'C' ? 'success' : 'warning'"
              effect="plain"
            >{{ row.erp_doc_status_name }}</el-tag>
            <el-tag v-else size="small" :type="row.erp_approved ? 'success' : 'info'" effect="plain">
              {{ row.erp_approved ? '已审核' : '未审核' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="project_code" label="项目号" width="95" show-overflow-tooltip>
          <template #default="{ row }"><span class="mono">{{ row.project_code || '—' }}</span></template>
        </el-table-column>
        <el-table-column prop="remark" label="备注" min-width="195" show-overflow-tooltip>
          <template #default="{ row }">{{ row.remark || '—' }}</template>
        </el-table-column>
      </el-table>

      <div class="muted hint-line">
        同一物料在 ERP 分多张单出库时，可一次性勾选多张单的对应行合并绑定；任何金蝶状态均可绑定，金蝶审核生效后使用人方可签收。
      </div>
    </template>

    <template #footer>
      <div class="dlg-foot">
        <div class="foot-summary">
          <template v-if="selected.length">
            <span v-if="validationError" class="err-txt">{{ validationError }}</span>
            <span v-else>
              已选 <b>{{ selected.length }}</b> 行（来自 <b>{{ selectedDocCount }}</b> 张单），合计
              <b>{{ fmtMilli(selectedMilli) }}</b> {{ item?.unit }}，绑定后已开
              <b>{{ fmtMilli(issuedMilli + selectedMilli) }} / {{ item?.qty }}</b> {{ item?.unit }}
            </span>
          </template>
          <span v-else class="muted">请勾选至少一条 ERP 单据行</span>
        </div>
        <div class="foot-btns">
          <el-button @click="emit('update:modelValue', false)">取消</el-button>
          <el-button
            type="primary"
            :loading="submitting"
            :disabled="!selected.length || !!validationError"
            @click="submit"
          >
            确认绑定{{ selected.length ? `（${selected.length} 行）` : '' }}
          </el-button>
        </div>
      </div>
    </template>
  </el-dialog>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { bindErpBatch, bindErpLine } from '../../apis/requisitions'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  req: { type: Object, default: null },
  item: { type: Object, default: null },
  docs: { type: Array, default: () => [] }
})
const emit = defineEmits(['update:modelValue', 'bound'])

const toMilli = v => Math.round((Number(v) || 0) * 1000)
const fmtMilli = m => String(+(m / 1000).toFixed(3))

const tableRef = ref(null)
const q = ref('')
const hideCancelled = ref(true)
const onlyFit = ref(false)
const selected = ref([])
const submitting = ref(false)

watch(
  () => [props.modelValue, props.item?.id],
  () => {
    q.value = ''
    selected.value = []
    tableRef.value?.clearSelection?.()
  }
)

const reqQtyMilli = computed(() => toMilli(props.item?.qty))
const issuedMilli = computed(() => toMilli(props.item?.issued_qty))
const remMilli = computed(() => toMilli(props.item?.remaining_qty ?? props.item?.qty))
const maxRemMilli = computed(() => toMilli(props.item?.max_remaining_qty ?? props.item?.remaining_qty ?? props.item?.qty))
const limitMilli = computed(() => issuedMilli.value + maxRemMilli.value)

const allCandidates = computed(() => {
  if (!props.item || !props.req) return []
  const reqNo = props.req.no || ''
  const matCode = props.item.material_code
  const out = []
  for (const d of props.docs || []) {
    const remarkMatch = !!(reqNo && d.remark && String(d.remark).includes(reqNo))
    for (const l of d.lines || []) {
      if (l.bound_line || toMilli(l.qty) <= 0 || l.material_code !== matCode) continue
      const qtyMilli = toMilli(l.qty)
      out.push({
        ...l,
        qtyMilli,
        doc_id: d.id,
        doc_no: d.no,
        doc_type: d.doc_type,
        doc_date: d.doc_date,
        remark: d.remark,
        erp_approved: d.erp_approved,
        erp_doc_status: d.erp_doc_status,
        erp_doc_status_name: d.erp_doc_status_name,
        erp_cancel_status: d.erp_cancel_status,
        remarkMatch,
        exceedsSingle: qtyMilli > maxRemMilli.value
      })
    }
  }
  out.sort((a, b) => {
    if (a.remarkMatch !== b.remarkMatch) return a.remarkMatch ? -1 : 1
    const ac = a.erp_cancel_status === 'B' ? 1 : 0
    const bc = b.erp_cancel_status === 'B' ? 1 : 0
    if (ac !== bc) return ac - bc
    if (a.exceedsSingle !== b.exceedsSingle) return a.exceedsSingle ? 1 : -1
    if (!!a.erp_approved !== !!b.erp_approved) return a.erp_approved ? -1 : 1
    return (b.doc_id || 0) - (a.doc_id || 0) || (a.line_no || 0) - (b.line_no || 0)
  })
  return out
})

const filteredCandidates = computed(() => {
  const kw = q.value.trim().toLowerCase()
  return allCandidates.value.filter(r => {
    if (hideCancelled.value && r.erp_cancel_status === 'B') return false
    if (onlyFit.value && r.exceedsSingle) return false
    if (!kw) return true
    return [r.doc_no, r.remark, r.project_code].some(v => String(v || '').toLowerCase().includes(kw))
  })
})

const selectedMilli = computed(() => selected.value.reduce((s, r) => s + r.qtyMilli, 0))
const selectedDocCount = computed(() => new Set(selected.value.map(r => r.doc_no)).size)

const validationError = computed(() => {
  if (!selected.value.length || !props.item) return ''
  let running = issuedMilli.value
  for (let i = 0; i < selected.value.length; i += 1) {
    const row = selected.value[i]
    if (running >= reqQtyMilli.value) {
      return `前 ${i} 行已开够申请数量 ${props.item.qty}，不能再叠加 ${row.doc_no} #${row.line_no}`
    }
    if (running + row.qtyMilli > limitMilli.value) {
      return `已选合计 ${fmtMilli(selectedMilli.value)} 超过剩余可开上限 ${fmtMilli(maxRemMilli.value)}`
    }
    running += row.qtyMilli
  }
  return ''
})

function onSelChange(rows) {
  selected.value = rows || []
}

function toggleRow(row) {
  if (row.exceedsSingle) return
  tableRef.value?.toggleRowSelection?.(row)
}

async function submit() {
  if (!selected.value.length || validationError.value || submitting.value) return
  submitting.value = true
  try {
    if (selected.value.length === 1) {
      const l = await bindErpLine(props.item.id, selected.value[0].id)
      ElMessage.success(`已绑定 ${selected.value[0].doc_no} #${selected.value[0].line_no}，生成领用行 ${l.code}`)
    } else {
      const pairs = selected.value.map(r => ({ req_item_id: props.item.id, erp_line_id: r.id }))
      const res = await bindErpBatch(pairs)
      ElMessage.success(`已批量绑定 ${res.count} 条单据行（来自 ${selectedDocCount.value} 张 ERP 单）`)
    }
    emit('update:modelValue', false)
    emit('bound')
  } finally {
    submitting.value = false
  }
}
</script>

<style scoped>
.mat-banner {
  background: #f6f9fe;
  border: 1px solid #d9e6fa;
  border-radius: 8px;
  padding: 10px 12px;
  margin-bottom: 12px;
}
.mat-main { display: flex; align-items: baseline; gap: 8px; flex-wrap: wrap; }
.mat-code { font-weight: 700; color: var(--brand); }
.mat-name { font-size: 14px; color: var(--ink); }
.mat-spec { margin-top: 4px; line-height: 1.45; }
.mat-nums { display: flex; gap: 8px; flex-wrap: wrap; margin-top: 8px; font-size: 12.5px; }
.pill { background: #fff; border: 1px solid var(--line); border-radius: 999px; padding: 2px 10px; }
.pill.ok { border-color: #c5e7d2; color: #1c7f47; background: #f2fbf5; }
.pill.warn { border-color: #f4d29c; color: #b46a00; background: #fff9ef; }
.bound-strip { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; margin-top: 8px; padding-top: 8px; border-top: 1px dashed #d9e6fa; }
.dlg-bar { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; margin-bottom: 10px; }
.dlg-bar .grow { flex: 1; }
.doc-cell { display: inline-flex; align-items: center; gap: 5px; flex-wrap: wrap; }
.doc-no { font-weight: 600; }
.over-tip { color: #c0392b; font-size: 11px; }
.ok-txt { color: #1c7f47; font-weight: 600; }
.hint-line { margin-top: 8px; }
.dlg-foot { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
.foot-summary { font-size: 13px; text-align: left; }
.err-txt { color: #c0392b; font-weight: 600; }
.foot-btns { display: flex; gap: 8px; flex: none; }
</style>
