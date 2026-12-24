import { fromMilli, toMilli } from '../../disposalFlow.js'

function validQty(value) {
  if (typeof value !== 'number' && typeof value !== 'string') return false
  const qty = toMilli(value)
  return Number.isSafeInteger(qty) && qty > 0 && fromMilli(qty) === Number(value)
}

export const outstanding = item => !item.issue_done && validQty(item.remaining_qty)
export const availableLines = doc => doc.erp_cancel_status === 'B' ? []
  : doc.lines.filter(line => !line.bound_line && validQty(line.qty))
export const references = (doc, req) => Boolean(doc.remark?.includes(req.no))

// 项目和备注供核对，绑定时使用申请项、出库行和操作人看到的出库数量。
export function pairFor(doc, line, itemId) {
  return {
    req_item_id: itemId,
    erp_line_id: line.id,
    erp_line_no: line.line_no,
    erp_doc_no: doc.no,
    erp_doc_id: doc.id,
    erp_project_code: line.project_code,
    erp_remark: doc.remark,
    erp_cancel_status: doc.erp_cancel_status,
    erp_approved: doc.erp_approved,
    material_code: line.material_code,
    qty: line.qty
  }
}

// 切回作业时只恢复仍指向同一明细、同一有效单据行且数量和审核状态未变的勾选。
export function restoreChecked(previous, current) {
  const byLine = new Map(current.map(row => [row.erp_line_id, row]))
  return previous.map(old => {
    const row = byLine.get(old.erp_line_id)
    if (row && row.erp_doc_id === old.erp_doc_id && row.req_item_id === old.req_item_id && row.material_code === old.material_code &&
        row.erp_cancel_status !== 'B' && row.erp_approved === old.erp_approved &&
        validQty(row.qty) && toMilli(row.qty) === toMilli(old.qty)) return row
  }).filter(Boolean)
}

// 主表和弹窗可能把同一出库行指向不同申请项。复用复查到的单据，分别恢复各自的选择。
export function restoreManualRows(previous, docs, items) {
  const targets = new Map(items.filter(outstanding).map(item => [item.id, item.material_code]))
  const lines = new Map(docs.flatMap(doc => availableLines(doc).map(line => [line.id, { doc, line }])))
  const current = []
  for (const row of previous) {
    const found = lines.get(row.erp_line_id)
    if (found && targets.get(row.req_item_id) === found.line.material_code) {
      current.push(pairFor(found.doc, found.line, row.req_item_id))
    }
  }
  return restoreChecked(previous, current)
}

export function ambiguousLines(suggestions) {
  const seen = new Set()
  const duplicates = new Set()
  for (const row of suggestions) {
    if (seen.has(row.erp_line_id)) duplicates.add(row.erp_line_id)
    seen.add(row.erp_line_id)
  }
  return duplicates
}

// 同一 ERP 行可能命中多份申请，或同一申请下的多条同物料明细。
// 同一明细所有候选的合计超出待开量时，也交给经办人选，不按接口顺序擅自取舍。
export function safeMatches(req, pairs, ambiguous, selected = []) {
  const byCode = new Map()
  for (const item of req.items.filter(outstanding)) {
    byCode.set(item.material_code, byCode.has(item.material_code) ? null : item)
  }
  const totals = new Map()
  for (const row of selected) {
    totals.set(row.req_item_id, (totals.get(row.req_item_id) || 0) + toMilli(row.qty))
  }
  const eligible = pairs.filter(row => {
    const item = byCode.get(row.material_code)
    if (!item || !row.material_code || item.id !== row.req_item_id || !validQty(row.qty) || row.erp_cancel_status === 'B') return false
    totals.set(item.id, (totals.get(item.id) || 0) + toMilli(row.qty))
    return true
  })
  // 歧义行参与本项的总量判断，但不能自动选中。
  return eligible.filter(row => !ambiguous.has(row.erp_line_id)
    && totals.get(row.req_item_id) <= toMilli(byCode.get(row.material_code).remaining_qty))
}

// 分批、跨单都按申请项分别合计。先算完全部勾选行，超量时显示本项实际多选的数量。
export function reviewPlan(req, pairs) {
  const items = new Map(req.items.map(item => [item.id, item]))
  const used = new Set()
  const totals = new Map()
  let error = ''
  for (const row of pairs) {
    const item = items.get(row.req_item_id)
    if (!item || !outstanding(item) || row.erp_cancel_status === 'B' || used.has(row.erp_line_id)) {
      error = '所选行已失效或重复，请重新选单'
      break
    }
    if (!row.material_code || row.material_code !== item.material_code) {
      error = '物料编码不符，无法绑定'
      break
    }
    if (!validQty(row.qty)) {
      error = '出库数量无效，请重新选单'
      break
    }
    used.add(row.erp_line_id)
    totals.set(item.id, (totals.get(item.id) || 0) + toMilli(row.qty))
  }
  let finished = 0
  for (const [id, total] of totals) {
    const item = items.get(id)
    const excess = total - toMilli(item.remaining_qty)
    if (excess === 0) finished++
    if (excess > 0 && !error) error = item.material_code + ' 超过待开数量 ' + fromMilli(excess) + ' ' + item.unit + '，请调整勾选'
  }
  return { totals, error, finished }
}
