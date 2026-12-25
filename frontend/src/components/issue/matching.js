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
    erp_doc_date: doc.doc_date,
    erp_doc_status_name: doc.erp_doc_status_name,
    erp_project_code: line.project_code,
    erp_remark: doc.remark,
    erp_cancel_status: doc.erp_cancel_status,
    erp_approved: doc.erp_approved,
    material_code: line.material_code,
    material: line.material,
    spec: line.spec,
    unit: line.unit,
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

// 区分「同一出库行命中多份不同申请」与「仅命中同一申请内的同料号多项次」。
export function multiReqLines(suggestions) {
  const reqsByLine = new Map()
  for (const row of suggestions) {
    if (!reqsByLine.has(row.erp_line_id)) reqsByLine.set(row.erp_line_id, new Set())
    reqsByLine.get(row.erp_line_id).add(row.req_id)
  }
  const shared = new Set()
  for (const [lineId, reqIds] of reqsByLine) {
    if (reqIds.size > 1) shared.add(lineId)
  }
  return shared
}

// 将后端候选建议去重整理为右栏出库单池。同一出库行若对应申请内多条同料号项次，只保留一行并默认指向首个未开齐项次。
export function buildCandidateOptions(req, rows, sharedAcrossReqs = new Set()) {
  if (!req || !rows?.length) return []
  const byCode = new Map()
  for (const item of req.items.filter(outstanding)) {
    if (!byCode.has(item.material_code)) byCode.set(item.material_code, [])
    byCode.get(item.material_code).push(item)
  }
  const seen = new Set()
  const out = []
  for (const row of rows) {
    if (seen.has(row.erp_line_id) || row.erp_cancel_status === 'B' || !validQty(row.qty)) continue
    const targets = byCode.get(row.material_code)
    if (!targets?.length) continue
    const target = targets.find(item => item.id === row.req_item_id) || targets[0]
    seen.add(row.erp_line_id)
    out.push({
      ...row,
      req_item_id: target.id,
      is_shared: sharedAcrossReqs.has(row.erp_line_id)
    })
  }
  return out
}

// 统计每份申请在左栏展示的「匹配单数」以及是否存在需人工裁决的冲突/超量候选。
export function reqMatchStats(req, rows, ambiguous = new Set()) {
  const candidates = buildCandidateOptions(req, rows)
  const docs = new Set(candidates.map(row => row.erp_doc_id))
  const safe = safeMatches(req, rows || [], ambiguous)
  return {
    docCount: docs.size,
    lineCount: candidates.length,
    safeCount: safe.length,
    needsReview: candidates.length > 0 && safe.length < candidates.length
  }
}

// 将右栏候选出库行按金蝶单据聚合为单据卡片，组内按行号升序排列。
export function groupOptionsByDoc(options) {
  const map = new Map()
  for (const pair of options || []) {
    let group = map.get(pair.erp_doc_id)
    if (!group) {
      group = {
        erp_doc_id: pair.erp_doc_id,
        erp_doc_no: pair.erp_doc_no,
        erp_doc_date: pair.erp_doc_date || '',
        erp_approved: Boolean(pair.erp_approved),
        erp_doc_status_name: pair.erp_doc_status_name || (pair.erp_approved ? '已审核' : '未审核'),
        erp_cancel_status: pair.erp_cancel_status,
        erp_remark: pair.erp_remark || '',
        is_manual: Boolean(pair.is_manual),
        lines: []
      }
      map.set(pair.erp_doc_id, group)
    }
    group.lines.push(pair)
  }
  for (const group of map.values()) {
    group.lines.sort((a, b) => (a.erp_line_no ?? 0) - (b.erp_line_no ?? 0) || a.erp_line_id - b.erp_line_id)
  }
  return [...map.values()]
}

// 存在备注匹配单据但因业务安全规则未自动预选时，给出明确原因提示。
export function conflictNotice(req, rows, ambiguous = new Set(), sharedAcrossReqs = new Set()) {
  if (!req || !rows?.length) return ''
  const candidates = buildCandidateOptions(req, rows, sharedAcrossReqs)
  if (!candidates.length) return ''
  const safe = safeMatches(req, rows, ambiguous)
  if (safe.length === candidates.length) return ''
  const byCode = new Map()
  for (const item of req.items.filter(outstanding)) {
    if (!byCode.has(item.material_code)) byCode.set(item.material_code, [])
    byCode.get(item.material_code).push(item)
  }
  const hasDupCode = candidates.some(row => (byCode.get(row.material_code)?.length || 0) > 1)
  if (hasDupCode) return '本申请存在同料号多项次，系统未自动预选，请为对应出库行指定归属项次并勾选。'
  if (candidates.some(row => sharedAcrossReqs.has(row.erp_line_id))) {
    return '部分候选出库行同时关联多份申请，系统未自动预选，请核对单据备注后手工勾选。'
  }
  return '备注匹配的多张出库单候选合计超出待开数量，系统未自动预选，请手工勾选需绑定的单据行。'
}

// 方案 1-A 右表「绑后状态」实时预判：展示当前已勾选结果，或在勾选前预判勾选后的凑齐/欠数/超量状态。
export function lineImpact(req, review, selectedLineIds, pair) {
  const item = req?.items?.find(row => row.id === pair?.req_item_id)
  if (!item || !outstanding(item)) return { text: '—', tone: 'muted', diff: 0 }
  const checked = selectedLineIds?.has(pair.erp_line_id)
  const rem = toMilli(item.remaining_qty)
  const current = review?.totals?.get(item.id) || 0
  const qty = toMilli(pair.qty)
  const after = checked ? current : current + qty
  const diff = rem - after
  if (checked) {
    if (diff === 0) return { text: '已凑齐', tone: 'ok', diff: 0 }
    if (diff > 0) return { text: '仍差 ' + fromMilli(diff), tone: 'warn', diff }
    return { text: '超 ' + fromMilli(-diff), tone: 'bad', diff }
  }
  if (diff === 0) return { text: '勾后凑齐', tone: 'ok', diff: 0 }
  if (diff > 0) return { text: '勾后差 ' + fromMilli(diff), tone: 'blue', diff }
  return { text: '勾后超 ' + fromMilli(-diff), tone: 'bad', diff }
}

// 从侧滑选单抽屉点击「加入配单」：将单据内匹配本申请未开齐物料的有效行合入右表，并自动勾选安全不超量的行。
export function mergeDocIntoOptions(req, doc, existingOptions = [], existingSelected = [], {
  suggestedLineIds = new Set(),
  sharedAcrossReqs = new Set(),
  ambiguous = new Set(),
  focusLine = null
} = {}) {
  if (!req || !doc) return { options: existingOptions, selected: existingSelected, addedCount: 0 }
  const byCode = new Map()
  for (const item of req.items.filter(outstanding)) {
    if (!byCode.has(item.material_code)) byCode.set(item.material_code, [])
    byCode.get(item.material_code).push(item)
  }
  const existingLineIds = new Set(existingOptions.map(row => row.erp_line_id))
  const newPairs = []
  for (const line of availableLines(doc)) {
    if (focusLine && line.id !== focusLine) continue
    if (existingLineIds.has(line.id)) continue
    const targets = byCode.get(line.material_code)
    if (!targets?.length) continue
    newPairs.push({
      ...pairFor(doc, line, targets[0].id),
      is_manual: !suggestedLineIds.has(line.id),
      is_shared: sharedAcrossReqs.has(line.id)
    })
  }
  if (!newPairs.length) return { options: existingOptions, selected: existingSelected, addedCount: 0 }
  const autoChecked = safeMatches(req, newPairs, ambiguous, existingSelected)
  return {
    options: [...existingOptions, ...newPairs],
    selected: [...existingSelected, ...autoChecked],
    addedCount: newPairs.length
  }
}
