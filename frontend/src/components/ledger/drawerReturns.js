import { qtyDiff, qtySum } from '../../utils/reconCompare.js'

// 本行按有效退仓事件统计。金蝶退库单可能跨行分摊，不能用单据余量反推本行核销量。
export function pendingReturnQty(line) {
  return qtySum([line.return_pending, line.scrap_pending])
}

export function lineReturnRows(line) {
  return [
    { label: '良品退库', registered: line.returned, pending: line.return_pending },
    { label: '报废退仓', registered: line.scrapped, pending: line.scrap_pending }
  ].map(row => ({ ...row, allocated: qtyDiff(row.registered, row.pending) }))
}

export function returnDocStatus(doc) {
  if (doc.erp_cancel_status === 'B') return { label: '已作废', tone: 'bad' }
  if (!doc.erp_approved) return { label: doc.erp_doc_status_name || '未审核', tone: 'warn' }
  return { label: '已审核', tone: 'ok', unallocated: doc.unallocated_qty }
}
