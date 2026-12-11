<template>
  <el-dialog
    :model-value="modelValue"
    title="按 ERP 订单批量绑定（支持一次绑定多张 ERP 单）"
    width="960px"
    top="5vh"
    destroy-on-close
    @update:model-value="v => emit('update:modelValue', v)"
  >
    <template v-if="req">
      <!-- 申请上下文与实时凑单进度条 -->
      <div class="req-box">
        <div class="req-top">
          <span class="mono req-no">{{ req.no }}</span>
          <span class="req-sep">|</span>
          <span class="req-meta">{{ req.user }}</span>
          <span class="req-sep">·</span>
          <span class="req-meta">
            <span class="mono">{{ req.project }}</span>
            <template v-if="req.project_name">
              <span class="req-proj-name">{{ req.project_name }}</span>
            </template>
          </span>
          <span class="grow" />
          <el-tag size="small" type="primary" effect="plain">
            待开物料 {{ unfinishedItems.length }} / {{ req.items.length }} 项
          </el-tag>
        </div>
        <div class="chips">
          <div
            v-for="it in unfinishedItems"
            :key="it.id"
            class="item-chip"
            :class="chipClass(it)"
          >
            <div class="chip-top">
              <span class="mono">{{ it.material_code }}</span>
              <span class="chip-name">{{ it.material }}</span>
            </div>
            <div class="chip-num num">
              <span>已开 {{ it.issued_qty ?? 0 }}</span>
              <span v-if="plannedByItem[it.id]?.qtyMilli" class="delta">
                +{{ fmtMilli(plannedByItem[it.id].qtyMilli) }}
              </span>
              <span>/ {{ it.qty }} {{ it.unit }}</span>
              <el-tag
                v-if="plannedByItem[it.id]?.error"
                size="small"
                type="danger"
                effect="dark"
              >超上限</el-tag>
              <el-tag
                v-else-if="plannedByItem[it.id]?.willDone"
                size="small"
                type="success"
                effect="plain"
              >将开齐</el-tag>
            </div>
          </div>
        </div>
      </div>

      <!-- 筛选与快捷勾选 -->
      <div class="filter-bar">
        <el-input
          v-model="q"
          placeholder="搜索 ERP 单据号 / 备注 / 物料编码 / 名称"
          clearable
          size="small"
          style="width: 260px"
        >
          <template #prefix><el-icon><Search /></el-icon></template>
        </el-input>
        <el-radio-group v-model="mode" size="small">
          <el-radio-button value="matched">匹配待开物料 ({{ matchedDocsCount }})</el-radio-button>
          <el-radio-button value="all">全部未绑完单据 ({{ allEligibleDocsCount }})</el-radio-button>
        </el-radio-group>
        <el-checkbox v-model="hideCancelled" size="small">隐藏已作废</el-checkbox>
        <span class="grow" />
        <el-button
          v-if="remarkMatchedDocCount > 0"
          size="small"
          type="primary"
          plain
          @click="autoSelectRemarkMatched"
        >一键勾选备注命中单 ({{ remarkMatchedDocCount }}张)</el-button>
        <el-button v-if="selectedPairs.length" size="small" @click="clearAll">清空勾选</el-button>
      </div>

      <!-- 按 ERP 单据分组列表 -->
      <div class="doc-list">
        <div
          v-for="doc in visibleDocs"
          :key="doc.id"
          class="doc-card"
          :class="{ 'remark-hit': doc.remarkMatch, 'has-sel': docSelectedCount(doc) > 0 }"
        >
          <div class="doc-head">
            <div class="doc-title">
              <span class="mono doc-no">{{ doc.no }}</span>
              <el-tag size="small" effect="plain" type="info">{{ doc.doc_type === 'AB' ? 'A转B单' : '领料出库单' }}</el-tag>
              <span class="muted">{{ doc.doc_date }}</span>
              <el-tag v-if="doc.erp_cancel_status === 'B'" size="small" type="danger">已作废</el-tag>
              <el-tag
                v-else-if="doc.erp_doc_status_name"
                size="small"
                :type="doc.erp_doc_status === 'C' ? 'success' : 'warning'"
                effect="plain"
              >{{ doc.erp_doc_status_name }}</el-tag>
              <el-tag v-else size="small" :type="doc.erp_approved ? 'success' : 'info'" effect="plain">
                {{ doc.erp_approved ? '已审核' : '未审核' }}
              </el-tag>
              <el-tag v-if="doc.remarkMatch" size="small" type="primary">备注命中本申请</el-tag>
              <span v-if="doc.matchLines.length" class="match-cnt">命中 {{ doc.matchLines.length }} 行</span>
            </div>
            <div class="doc-ops">
              <el-button
                v-if="doc.matchLines.length && docSelectedCount(doc) < doc.matchLines.length"
                size="small"
                type="primary"
                link
                @click="selectDoc(doc)"
              >勾选本单可配行</el-button>
              <el-button
                v-if="docSelectedCount(doc) > 0"
                size="small"
                type="warning"
                link
                @click="unselectDoc(doc)"
              >取消本单 ({{ docSelectedCount(doc) }})</el-button>
            </div>
          </div>
          <div v-if="doc.remark" class="doc-remark muted">备注：{{ doc.remark }}</div>

          <el-table v-if="doc.matchLines.length" :data="doc.matchLines" size="small" border class="doc-table">
            <el-table-column width="42" align="center">
              <template #default="{ row }">
                <el-checkbox
                  :model-value="!!selectedLines[row.id]"
                  @update:model-value="v => toggleLine(row, v)"
                />
              </template>
            </el-table-column>
            <el-table-column label="行" width="48" align="center">
              <template #default="{ row }">#{{ row.line_no }}</template>
            </el-table-column>
            <el-table-column label="物料" min-width="230">
              <template #default="{ row }">
                <div class="dlg-mat-cell">
                  <div class="dlg-mat-head">
                    <span class="mono dlg-mat-code">{{ row.material_code }}</span>
                    <span class="dlg-mat-name">{{ row.material }}</span>
                  </div>
                  <el-tooltip v-if="row.spec" :content="row.spec" placement="top" :show-after="350">
                    <div class="dlg-mat-spec">{{ row.spec }}</div>
                  </el-tooltip>
                </div>
              </template>
            </el-table-column>
            <el-table-column label="ERP 数量" width="105" align="right">
              <template #default="{ row }"><b class="num">{{ row.qty }}</b> {{ row.unit }}</template>
            </el-table-column>
            <el-table-column label="绑定到申请明细" min-width="200">
              <template #default="{ row }">
                <template v-if="row.targetItems.length === 1">
                  <div class="target-nums num">
                    <span class="muted">申请 {{ row.targetItems[0].qty }} {{ row.unit }}</span>
                    <span class="target-sep">·</span>
                    <span>剩余 <b>{{ row.targetItems[0].remaining_qty }}</b> {{ row.unit }}</span>
                  </div>
                </template>
                <el-select
                  v-else
                  v-model="targetMap[row.id]"
                  size="small"
                  style="width: 100%"
                >
                  <el-option
                    v-for="(ti, idx) in row.targetItems"
                    :key="ti.id"
                    :value="ti.id"
                    :label="`明细#${idx + 1}：申请 ${ti.qty} ${ti.unit} · 剩余 ${ti.remaining_qty} ${ti.unit}`"
                  />
                </el-select>
              </template>
            </el-table-column>
            <el-table-column label="项目号" width="95" show-overflow-tooltip>
              <template #default="{ row }"><span class="mono">{{ row.project_code || '—' }}</span></template>
            </el-table-column>
          </el-table>

          <div v-else class="no-match muted">
            该单未绑定行与本申请待开物料无匹配（另有 {{ doc.otherUnboundCount }} 条其他物料未绑行）
          </div>
          <div v-if="doc.matchLines.length && doc.otherLineCount > 0" class="doc-foot muted">
            该单另有 {{ doc.otherLineCount }} 行（已绑定或非本申请待开物料）
          </div>
        </div>

        <el-empty
          v-if="!visibleDocs.length"
          :description="unfinishedItems.length ? '没有匹配当前筛选条件的未绑定 ERP 领料单' : '本申请所有物料已全部开齐'"
          :image-size="64"
        />
      </div>
    </template>

    <template #footer>
      <div class="dlg-foot">
        <div class="foot-summary">
          <div v-if="firstError" class="err-txt">{{ firstError }}</div>
          <template v-else-if="selectedPairs.length">
            <div>
              已选 <b>{{ selectedPairs.length }}</b> 行，涉及 <b>{{ selectedDocNos.length }}</b> 张 ERP 单：
              <span class="mono doc-tags">{{ selectedDocNos.join('、') }}</span>
            </div>
          </template>
          <span v-else class="muted">可跨多张 ERP 领料单同时勾选对应物料行，一次性完成多单绑定</span>
        </div>
        <div class="foot-btns">
          <el-button @click="emit('update:modelValue', false)">取消</el-button>
          <el-button
            type="primary"
            :loading="submitting"
            :disabled="!selectedPairs.length || !!firstError"
            @click="submit"
          >
            确认批量绑定{{ selectedPairs.length ? `（${selectedPairs.length} 行）` : '' }}
          </el-button>
        </div>
      </div>
    </template>
  </el-dialog>
</template>

<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { bindErpBatch } from '../../apis/requisitions'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  req: { type: Object, default: null },
  docs: { type: Array, default: () => [] }
})
const emit = defineEmits(['update:modelValue', 'bound'])

const toMilli = v => Math.round((Number(v) || 0) * 1000)
const fmtMilli = m => String(+(m / 1000).toFixed(3))

const q = ref('')
const mode = ref('matched')
const hideCancelled = ref(true)
const selectedLines = reactive({}) // erp_line_id -> true
const targetMap = reactive({}) // erp_line_id -> req_item_id
const submitting = ref(false)

const unfinishedItems = computed(() =>
  (props.req?.items || []).filter(it => !it.issue_done && toMilli(it.remaining_qty ?? it.qty) > 0)
)

const itemsByMat = computed(() => {
  const m = new Map()
  for (const it of unfinishedItems.value) {
    if (!m.has(it.material_code)) m.set(it.material_code, [])
    m.get(it.material_code).push(it)
  }
  return m
})

const itemById = computed(() => {
  const m = new Map()
  for (const it of unfinishedItems.value) m.set(it.id, it)
  return m
})

function resetState() {
  q.value = ''
  mode.value = 'matched'
  for (const k of Object.keys(selectedLines)) delete selectedLines[k]
  for (const k of Object.keys(targetMap)) delete targetMap[k]
}

watch(
  () => [props.modelValue, props.req?.id],
  ([open]) => {
    resetState()
    if (open) initDefaultTargets()
  }
)

const preparedDocs = computed(() => {
  if (!props.req) return []
  const reqNo = props.req.no || ''
  const matMap = itemsByMat.value
  const list = []
  for (const d of props.docs || []) {
    const unboundLines = (d.lines || []).filter(l => !l.bound_line && toMilli(l.qty) > 0)
    if (!unboundLines.length) continue
    const remarkMatch = !!(reqNo && d.remark && String(d.remark).includes(reqNo))
    const matchLines = []
    let otherUnboundCount = 0
    for (const l of unboundLines) {
      const targets = matMap.get(l.material_code) || []
      if (targets.length) {
        matchLines.push({
          ...l,
          qtyMilli: toMilli(l.qty),
          doc_id: d.id,
          doc_no: d.no,
          targetItems: targets
        })
      } else {
        otherUnboundCount += 1
      }
    }
    list.push({
      ...d,
      remarkMatch,
      matchLines,
      otherUnboundCount,
      otherLineCount: (d.lines || []).length - matchLines.length
    })
  }
  list.sort((a, b) => {
    if (a.remarkMatch !== b.remarkMatch) return a.remarkMatch ? -1 : 1
    if (b.matchLines.length !== a.matchLines.length) return b.matchLines.length - a.matchLines.length
    const ac = a.erp_cancel_status === 'B' ? 1 : 0
    const bc = b.erp_cancel_status === 'B' ? 1 : 0
    if (ac !== bc) return ac - bc
    return (b.id || 0) - (a.id || 0)
  })
  return list
})

function initDefaultTargets() {
  for (const d of preparedDocs.value) {
    for (const l of d.matchLines) {
      if (!targetMap[l.id] || !itemById.value.has(targetMap[l.id])) {
        targetMap[l.id] = l.targetItems[0]?.id
      }
    }
  }
}

watch(preparedDocs, initDefaultTargets, { immediate: true })

const baseDocs = computed(() =>
  preparedDocs.value.filter(d => !(hideCancelled.value && d.erp_cancel_status === 'B'))
)

const matchedDocsCount = computed(() => baseDocs.value.filter(d => d.matchLines.length > 0).length)
const allEligibleDocsCount = computed(() => baseDocs.value.length)
const remarkMatchedDocCount = computed(() =>
  baseDocs.value.filter(d => d.remarkMatch && d.matchLines.length > 0).length
)

const visibleDocs = computed(() => {
  const kw = q.value.trim().toLowerCase()
  return baseDocs.value.filter(d => {
    if (mode.value === 'matched' && !d.matchLines.length) return false
    if (!kw) return true
    if ([d.no, d.remark].some(v => String(v || '').toLowerCase().includes(kw))) return true
    return d.matchLines.some(l =>
      [l.material_code, l.material, l.spec, l.project_code].some(v => String(v || '').toLowerCase().includes(kw))
    )
  })
})

const selectedPairs = computed(() => {
  const pairs = []
  for (const d of preparedDocs.value) {
    for (const l of d.matchLines) {
      if (!selectedLines[l.id]) continue
      const reqItemId = targetMap[l.id] || l.targetItems[0]?.id
      if (reqItemId) {
        pairs.push({
          req_item_id: reqItemId,
          erp_line_id: l.id,
          doc_no: d.no,
          line_no: l.line_no,
          qtyMilli: l.qtyMilli
        })
      }
    }
  }
  return pairs
})

const selectedDocNos = computed(() => [...new Set(selectedPairs.value.map(p => p.doc_no))])

const plannedByItem = computed(() => {
  const grouped = new Map()
  for (const p of selectedPairs.value) {
    if (!grouped.has(p.req_item_id)) grouped.set(p.req_item_id, [])
    grouped.get(p.req_item_id).push(p)
  }
  const out = {}
  for (const it of unfinishedItems.value) {
    const arr = grouped.get(it.id) || []
    const reqQty = toMilli(it.qty)
    const issued = toMilli(it.issued_qty)
    const maxRem = toMilli(it.max_remaining_qty ?? it.remaining_qty ?? it.qty)
    const limit = issued + maxRem
    let running = issued
    let totalAdd = 0
    let error = ''
    for (let i = 0; i < arr.length; i += 1) {
      const p = arr[i]
      totalAdd += p.qtyMilli
      if (!error) {
        if (running >= reqQty) {
          error = `${it.material_code} ${it.material} 在叠加 ${p.doc_no} #${p.line_no} 前已开够申请数量 ${it.qty}`
        } else if (running + p.qtyMilli > limit) {
          error = `${it.material_code} ${it.material} 本次勾选合计 ${fmtMilli(totalAdd)} 超过剩余可开上限 ${fmtMilli(maxRem)}`
        }
      }
      running += p.qtyMilli
    }
    out[it.id] = {
      qtyMilli: totalAdd,
      willDone: !error && running >= reqQty && totalAdd > 0,
      error
    }
  }
  return out
})

const firstError = computed(() => {
  for (const it of unfinishedItems.value) {
    if (plannedByItem.value[it.id]?.error) return plannedByItem.value[it.id].error
  }
  return ''
})

function chipClass(it) {
  const st = plannedByItem.value[it.id]
  if (st?.error) return 'err'
  if (st?.willDone) return 'done'
  if (st?.qtyMilli > 0) return 'partial'
  return ''
}

function docSelectedCount(doc) {
  return doc.matchLines.filter(l => selectedLines[l.id]).length
}

function toggleLine(line, checked) {
  if (checked) {
    if (!targetMap[line.id] || !itemById.value.has(targetMap[line.id])) {
      targetMap[line.id] = line.targetItems[0]?.id
    }
    selectedLines[line.id] = true
  } else {
    delete selectedLines[line.id]
  }
}

function selectDoc(doc) {
  // 按当前已勾累计余量，自动勾选本单能匹配且不超上限的行
  const runningByItem = new Map()
  for (const it of unfinishedItems.value) {
    const curAdd = plannedByItem.value[it.id]?.qtyMilli || 0
    runningByItem.set(it.id, toMilli(it.issued_qty) + curAdd)
  }
  let added = 0
  for (const l of doc.matchLines) {
    if (selectedLines[l.id]) continue
    const chosenId = targetMap[l.id] || l.targetItems[0]?.id
    const candidates = [
      ...(chosenId ? [itemById.value.get(chosenId)].filter(Boolean) : []),
      ...l.targetItems.filter(x => x.id !== chosenId)
    ]
    for (const it of candidates) {
      const reqQty = toMilli(it.qty)
      const limit = toMilli(it.issued_qty) + toMilli(it.max_remaining_qty ?? it.remaining_qty ?? it.qty)
      const run = runningByItem.get(it.id) || 0
      if (run < reqQty && run + l.qtyMilli <= limit) {
        targetMap[l.id] = it.id
        selectedLines[l.id] = true
        runningByItem.set(it.id, run + l.qtyMilli)
        added += 1
        break
      }
    }
  }
  if (!added) ElMessage.info('该单剩余未选行均已超出申请剩余可开数量')
}

function unselectDoc(doc) {
  for (const l of doc.matchLines) delete selectedLines[l.id]
}

function clearAll() {
  for (const k of Object.keys(selectedLines)) delete selectedLines[k]
}

function autoSelectRemarkMatched() {
  clearAll()
  const runningByItem = new Map()
  for (const it of unfinishedItems.value) {
    runningByItem.set(it.id, toMilli(it.issued_qty))
  }
  let added = 0
  for (const d of baseDocs.value) {
    if (!d.remarkMatch) continue
    for (const l of d.matchLines) {
      for (const it of l.targetItems) {
        const reqQty = toMilli(it.qty)
        const limit = toMilli(it.issued_qty) + toMilli(it.max_remaining_qty ?? it.remaining_qty ?? it.qty)
        const run = runningByItem.get(it.id) || 0
        if (run < reqQty && run + l.qtyMilli <= limit) {
          targetMap[l.id] = it.id
          selectedLines[l.id] = true
          runningByItem.set(it.id, run + l.qtyMilli)
          added += 1
          break
        }
      }
    }
  }
  if (added) ElMessage.success(`已自动勾选 ${added} 条备注匹配的 ERP 单据行`)
  else ElMessage.info('备注命中的单据中没有符合剩余可开上限的未绑行')
}

async function submit() {
  if (!selectedPairs.value.length || firstError.value || submitting.value) return
  submitting.value = true
  try {
    const payload = selectedPairs.value.map(({ req_item_id, erp_line_id }) => ({ req_item_id, erp_line_id }))
    const res = await bindErpBatch(payload)
    ElMessage.success(`已批量绑定 ${res.count} 行（来自 ${selectedDocNos.value.length} 张 ERP 单）`)
    emit('update:modelValue', false)
    emit('bound')
  } finally {
    submitting.value = false
  }
}
</script>

<style scoped>
.req-box {
  background: #f6f9fe;
  border: 1px solid #d9e6fa;
  border-radius: 8px;
  padding: 10px 12px;
  margin-bottom: 12px;
}
.req-top { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-bottom: 8px; }
.req-top .grow { flex: 1; }
.req-no { font-weight: 700; color: var(--brand); font-size: 14px; }
.req-sep { color: #cbd5e1; }
.req-meta { font-size: 12.5px; color: var(--ink2); display: inline-flex; align-items: center; gap: 6px; }
.req-proj-name { color: var(--ink); }
.dlg-mat-cell { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.dlg-mat-head { display: flex; align-items: baseline; gap: 6px; flex-wrap: wrap; }
.dlg-mat-code { font-size: 12px; color: var(--brand); font-weight: 600; }
.dlg-mat-name { font-weight: 600; color: var(--ink); }
.dlg-mat-spec {
  font-size: 11.5px;
  color: var(--ink2);
  line-height: 1.4;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
.target-nums { display: inline-flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.target-sep { color: #cbd5e1; }
.chips { display: flex; flex-wrap: wrap; gap: 8px; max-height: 112px; overflow-y: auto; }
.item-chip {
  background: #fff;
  border: 1px solid var(--line);
  border-radius: 6px;
  padding: 5px 9px;
  font-size: 12px;
  line-height: 1.4;
}
.item-chip.partial { border-color: #9ec5fe; background: #f0f6ff; }
.item-chip.done { border-color: #a7e0bc; background: #effbf3; }
.item-chip.err { border-color: #f3b2ae; background: #fff2f1; }
.chip-top { display: flex; align-items: center; gap: 6px; }
.chip-name { font-weight: 600; color: var(--ink); }
.chip-num { display: flex; align-items: center; gap: 4px; margin-top: 2px; color: var(--ink2); }
.chip-num .delta { color: var(--brand); font-weight: 700; }

.filter-bar { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; margin-bottom: 10px; }
.filter-bar .grow { flex: 1; }

.doc-list { max-height: 430px; overflow-y: auto; display: flex; flex-direction: column; gap: 10px; padding-right: 2px; }
.doc-card {
  border: 1px solid var(--line);
  border-radius: 8px;
  padding: 10px 12px;
  background: #fff;
}
.doc-card.remark-hit { border-color: #9ec5fe; background: #fbfdff; }
.doc-card.has-sel { border-color: var(--brand); box-shadow: 0 0 0 1px rgba(27, 101, 212, 0.12); }
.doc-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; }
.doc-title { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.doc-no { font-weight: 700; font-size: 13.5px; color: var(--ink); }
.match-cnt { font-size: 12px; color: var(--brand); font-weight: 600; }
.doc-ops { display: flex; gap: 8px; flex: none; }
.doc-remark { margin-top: 4px; }
.doc-table { margin-top: 8px; }
.no-match { margin-top: 6px; padding: 6px 8px; background: #f8fafc; border-radius: 6px; }
.doc-foot { margin-top: 6px; }

.dlg-foot { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
.foot-summary { font-size: 13px; text-align: left; max-width: 680px; }
.doc-tags { color: var(--brand); }
.err-txt { color: #c0392b; font-weight: 600; }
.foot-btns { display: flex; gap: 8px; flex: none; }
</style>
