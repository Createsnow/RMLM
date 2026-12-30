/** 退库核销的数量换算、单据进度和按物料匹配统计。 */
export const toMilli = v => Math.round((Number(v) || 0) * 1000)
export const fromMilli = m => +(m / 1000).toFixed(3)

export function fmtQty(v) {
  const n = fromMilli(toMilli(v))
  return String(n)
}

/** 计算单张退库单（其他入库单 TL）的汇总核销进度 */
export function docQtyStats(doc) {
  const lines = doc?.lines || []
  let totalM = 0
  let allocM = 0
  let unallocM = 0
  for (const ln of lines) {
    const q = Math.max(0, toMilli(ln.qty))
    const u = ln.unallocated_qty != null ? Math.max(0, toMilli(ln.unallocated_qty)) : q
    const a = ln.allocated_qty != null ? Math.max(0, toMilli(ln.allocated_qty)) : Math.max(0, q - u)
    totalM += q
    allocM += a
    unallocM += u
  }
  const allocState = totalM <= 0 || unallocM <= 0 ? 'DONE' : allocM > 0 ? 'PARTIAL' : 'NONE'
  const pct = totalM > 0 ? Math.min(100, Math.round((allocM / totalM) * 100)) : 100
  return {
    lineCount: lines.length,
    totalQty: fromMilli(totalM),
    allocatedQty: fromMilli(allocM),
    unallocatedQty: fromMilli(unallocM),
    totalM,
    allocM,
    unallocM,
    allocState,
    pct
  }
}

/** 按物料编码预索引待核销事件，供批量退库单排序复用（将 O(D×E×L) 降至 O(E + D×L)） */
export function indexEventsByMaterial(events) {
  const byMat = new Map()
  for (const ev of events || []) {
    if (!ev?.material_code) continue
    let bucket = byMat.get(ev.material_code)
    if (!bucket) {
      bucket = []
      byMat.set(ev.material_code, bucket)
    }
    bucket.push(ev)
  }
  return byMat
}

/** 同一事件只按有余量的分录计一次，精确源行优先于同源单。 */
export function countMatchedEventsIndexed(doc, eventsByMat) {
  if (!doc || !eventsByMat || !eventsByMat.size) {
    return { exact: 0, sameDoc: 0, sourceMatched: 0, crossDoc: 0, total: 0 }
  }
  const byMat = new Map()
  for (const ln of doc.lines || []) {
    if (toMilli(ln.unallocated_qty ?? ln.qty) <= 0 || !ln.material_code) continue
    let info = byMat.get(ln.material_code)
    if (!info) {
      info = { entries: null, bills: null }
      byMat.set(ln.material_code, info)
    }
    if (ln.src_entry_id) {
      if (!info.entries) info.entries = new Set()
      info.entries.add(Number(ln.src_entry_id))
    }
    if (ln.src_bill_no) {
      if (!info.bills) info.bills = new Set()
      info.bills.add(ln.src_bill_no)
    }
  }
  let exact = 0
  let sameDoc = 0
  let crossDoc = 0
  for (const [matCode, info] of byMat) {
    const bucket = eventsByMat.get(matCode)
    if (!bucket) continue
    for (const ev of bucket) {
      if (ev.source_erp_entry_id && info.entries?.has(Number(ev.source_erp_entry_id))) exact++
      else if (ev.source_doc && info.bills?.has(ev.source_doc)) sameDoc++
      else crossDoc++
    }
  }
  return {
    exact,
    sameDoc,
    sourceMatched: exact + sameDoc,
    crossDoc,
    total: exact + sameDoc + crossDoc
  }
}
