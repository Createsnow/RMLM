import { fromMilli, toMilli } from '../../disposalFlow.js'

export const outstanding = item => !item.issue_done && toMilli(item.remaining_qty) > 0
export const availableLines = doc => doc.erp_cancel_status === 'B' ? []
  : doc.lines.filter(line => !line.bound_line && toMilli(line.qty) > 0)
export const references = (doc, req) => Boolean(doc.remark?.includes(req.no))

// 手工选择和后端建议共用同一份配单数据，最后只提交两个 ID。
export function pairFor(doc, line, itemId) {
  return {
    req_item_id: itemId,
    erp_line_id: line.id,
    erp_line_no: line.line_no,
    erp_doc_no: doc.no,
    erp_doc_id: doc.id,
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
    if (row && row.req_item_id === old.req_item_id && row.material_code === old.material_code &&
        row.erp_cancel_status !== 'B' && row.erp_approved === old.erp_approved &&
        toMilli(row.qty) === toMilli(old.qty)) return row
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
export function safeMatches(req, pairs, ambiguous) {
  const byCode = new Map()
  for (const item of req.items.filter(outstanding)) {
    byCode.set(item.material_code, byCode.has(item.material_code) ? null : item)
  }
  const totals = new Map()
  const eligible = pairs.filter(row => {
    const item = byCode.get(row.material_code)
    const qty = toMilli(row.qty)
    if (!item || item.id !== row.req_item_id || qty <= 0 || row.erp_cancel_status === 'B'
      || ambiguous.has(row.erp_line_id)) return false
    totals.set(item.id, (totals.get(item.id) || 0) + qty)
    return true
  })
  return eligible.filter(row => {
    const item = byCode.get(row.material_code)
    return totals.get(item.id) <= Math.min(toMilli(item.remaining_qty), toMilli(item.max_remaining_qty ?? item.remaining_qty))
  })
}

// 按 bind-batch 的提交顺序逐行检查。允许人工选择配置范围内的超开行，
// 一项开齐后即使仍有超开额度，也不能再追加一行。
export function reviewPlan(req, pairs) {
  const items = new Map(req.items.map(item => [item.id, item]))
  const used = new Set()
  const totals = new Map()
  let error = ''
  let extra = false
  for (const row of pairs) {
    const item = items.get(row.req_item_id)
    const qty = toMilli(row.qty)
    if (!item || !outstanding(item) || row.material_code !== item.material_code || qty <= 0
      || row.erp_cancel_status === 'B' || used.has(row.erp_line_id)) {
      error = '所选行已失效或重复，请重新选单'
      break
    }
    used.add(row.erp_line_id)
    const planned = totals.get(item.id) || 0
    const rest = toMilli(item.remaining_qty)
    const limit = toMilli(item.max_remaining_qty ?? item.remaining_qty)
    if (planned >= rest) error = item.material + ' 已开齐，不能继续追加'
    else if (planned + qty > limit) error = item.material + ' 超过可开上限 ' + fromMilli(limit) + ' ' + item.unit
    totals.set(item.id, planned + qty)
    if (planned + qty > rest) extra = true
  }
  const finished = req.items.filter(item => outstanding(item) && totals.get(item.id) >= toMilli(item.remaining_qty)).length
  return { totals, error, extra, finished }
}
