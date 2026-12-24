import { docQtyStats, toMilli } from '../../disposalFlow.js'

export function normalizeReturnDoc(d) {
  const lines = d.lines || []
  const sources = d.src_bill_nos || []
  return {
    ...d,
    lines,
    allocState: docQtyStats(d).allocState,
    sourceNos: sources.join('、') || '—',
    searchText: [d.no, d.remark, ...sources, ...lines.flatMap(l => [l.material_code, l.material, l.spec])].join(' ').toLowerCase()
  }
}

export function pendingEvents(records) {
  return records.filter(e => !e.reversed && toMilli(e.rest) > 0)
}

// 保留登记时的本地日期，避免浏览器时区转换使日期跨天。
export function returnDate(value) {
  const date = /^\d{4}-(\d{2})-(\d{2})/.exec(value)
  return date ? `${date[1]}/${date[2]}` : '—'
}

// 无源单时只归并同一领用行的记录，无法定位领用行时单独展示。
export function returnGroupKey(event) {
  const source = event.source_doc?.trim()
  if (source) return `doc:${source}`
  return event.line_id ? `line:${event.line_id}` : `event:${event.event_id}`
}

// 先筛选再分组。每次退库仍独立核销，组头只统计条数，避免跨单位合计。
export function groupReturnEvents(visible, checked) {
  const groups = new Map()
  for (const event of visible) {
    const key = returnGroupKey(event)
    let group = groups.get(key)
    if (!group) {
      group = {
        key, source: event.source_doc?.trim() || '', code: event.code,
        items: [], selectedCount: 0, overdueCount: 0
      }
      groups.set(key, group)
    }
    group.items.push(event)
    if (checked.has(event.event_id)) group.selectedCount++
    if (event.overdue_diff) group.overdueCount++
  }
  return [...groups.values()]
}

export function setReturnSelection(checked, events, on) {
  const next = new Set(checked)
  for (const event of events) {
    if (on) next.add(event.event_id)
    else next.delete(event.event_id)
  }
  return next
}

// 待办只允许选中指定事件。普通刷新只保留仍在队列中的人工勾选。
export function returnSelection(rows, checked, eventId) {
  if (eventId === null) return rows.filter(e => checked.has(e.event_id))
  const event = eventId > 0 && rows.find(e => e.event_id === eventId)
  return event ? [event] : []
}

export function awaitingReceipt(doc) {
  return !!doc?.erp_approved && doc.erp_cancel_status !== 'B' && !doc.received
}

export function allocationReceipt(doc, result, wantReceive, receivedNow, events = []) {
  const byId = new Map(events.map(e => [e.event_id, e]))
  const details = (result.event_results || []).map(row => ({
    ...row, code: byId.get(row.event_id)?.code, unit: byId.get(row.event_id)?.unit
  }))
  return {
    details,
    id: doc.id, no: doc.no, count: result.allocations, sourceMatched: result.source_matched,
    leftover: result.leftover || [], receivedNow, pendingReceive: awaitingReceipt(doc) && !receivedNow,
    receiveFailed: wantReceive && result.allocations > 0 && !receivedNow
  }
}
