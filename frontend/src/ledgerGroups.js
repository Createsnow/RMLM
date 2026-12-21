// 输入是已按可见范围筛选、排好序的领用行。组顺序由各组首条命中行决定。
export function groupLedgerRows(rows) {
  const groups = new Map()
  rows.forEach((row, index) => {
    const no = row.requisition_no?.trim()
    let key
    if (row.requisition_id) key = `req:${row.requisition_id}`
    else if (no) key = `no:${no}`
    else key = row.id != null ? `line:${row.id}` : `index:${index}`
    if (!groups.has(key)) groups.set(key, { key, rows: [] })
    groups.get(key).rows.push(row)
  })
  return [...groups.values()]
}

// 按申请分页，同一组的领用行始终保留在同一页。
export function ledgerGroupPage(groups, page, pageSize) {
  const start = (page - 1) * pageSize
  return groups.slice(start, start + pageSize)
}

export function isLedgerDueSoon(row) {
  return !['S5', 'S6', 'S7', 'VOID'].includes(row.status) &&
    typeof row.days_to_due === 'number' && row.days_to_due >= 0 && row.days_to_due <= 7
}

export function ledgerCodeLabel(row) {
  switch (row?.code_kind) {
    case 'WMS': return '仓储条码'
    case 'RM': return '系统临时码'
    case 'LINE': return '签收前行号'
    default: return '行码'
  }
}

const searchFields = [
  'code', 'material_code', 'material', 'spec', 'project', 'project_name',
  'customer_code', 'holder', 'requisition_no', 'erp_doc_no', 'location'
]

export function matchesLedgerSearch(row, kw) {
  const term = String(kw ?? '').trim().toLowerCase()
  return !term || searchFields.some(field => String(row[field] ?? '').toLowerCase().includes(term))
}
