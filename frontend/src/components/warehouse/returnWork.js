import { toMilli } from '../../disposalFlow.js'

export function pendingEvents(records) {
  return records.filter(e => !e.reversed && toMilli(e.rest) > 0)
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
