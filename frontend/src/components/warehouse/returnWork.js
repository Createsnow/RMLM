import {
  countMatchedEventsIndexed, docQtyStats, fmtQty, fromMilli, indexEventsByMaterial, toMilli
} from '../../disposalFlow.js'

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

export function awaitingReceipt(doc) {
  return !!doc?.erp_approved && doc.erp_cancel_status !== 'B' && !doc.received
}

// 只收紧默认待收队列。未关联申请的退库单仍可手动核销或在完整列表中收货。
export function inDefaultReceiveQueue(doc) {
  return awaitingReceipt(doc) && !doc.history_source_only && doc.linked_to_requisition === true
}

/* ==================== 申请号左栏队列 + 出库单↔退库单手动连线纯逻辑 ==================== */

export function reqGroupKey(event) {
  if (event?.requisition_id) return `req:${event.requisition_id}`
  if (event?.requisition_no?.trim()) return `reqno:${event.requisition_no.trim()}`
  // 没有申请号时按源单、领用行、独立事件依次归组。
  const source = event.source_doc?.trim()
  if (source) return `misc:doc:${source}`
  return event.line_id ? `misc:line:${event.line_id}` : `misc:event:${event.event_id}`
}

/** 按申请单主键列表在待核队列中精准匹配分组，保留命中组与未命中主键清单。 */
export function matchReqGroups(groups, reqIds) {
  const byId = new Map()
  for (const g of groups || []) {
    if (g?.requisitionId != null) byId.set(Number(g.requisitionId), g)
  }
  const matched = []
  const missedIds = []
  const seen = new Set()
  for (const rawId of reqIds || []) {
    const id = Number(rawId)
    if (!Number.isSafeInteger(id) || id <= 0 || seen.has(id)) continue
    seen.add(id)
    const hit = byId.get(id)
    if (hit) matched.push(hit)
    else missedIds.push(id)
  }
  return { matched, missedIds }
}

export function rankReturnDocs(docs, events) {
  if (!docs?.length || !events?.length) return []
  const index = indexEventsByMaterial(events)
  return docs
    .filter(d => d && d.allocState !== 'DONE' && d.erp_cancel_status !== 'B')
    .map(doc => ({ doc, ...countMatchedEventsIndexed(doc, index) }))
    .filter(item => item.total > 0)
    .sort((a, b) =>
      b.sourceMatched - a.sourceMatched ||
      b.total - a.total ||
      Number(b.doc.erp_approved) - Number(a.doc.erp_approved) ||
      b.doc.id - a.doc.id
    )
}

// 界面计数和默认选单列表共用申请组的匹配结果，联核时一张退库单只计一次。
export function selectedReturnDocs(groups) {
  const docs = new Map()
  for (const group of groups) {
    for (const { doc } of group.candidates) docs.set(doc.id, doc)
  }
  return [...docs.values()]
}

/**
 * 将待核销退库事件按「申请号」归组（左栏单行队列数据源，严禁包含人名字段），
 * 每组内部再按「源出库单」分卡片（右栏左子表数据源）。
 */
export function groupEventsByRequisition(events, managedDocs = []) {
  const map = new Map()
  for (const ev of events || []) {
    const key = reqGroupKey(ev)
    let group = map.get(key)
    if (!group) {
      group = {
        key,
        requisitionId: ev.requisition_id ?? null,
        requisitionNo: ev.requisition_no?.trim() || '无申请单',
        projectCode: ev.project_code || '',
        projectName: ev.project_name || '',
        events: [],
        outboundMap: new Map(),
        overdue: false,
        hasScrap: false
      }
      map.set(key, group)
    }
    group.events.push(ev)
    if (ev.overdue_diff) group.overdue = true
    if (ev.return_kind === 'SCRAP') group.hasScrap = true

    const srcDoc = ev.source_doc?.trim() || ''
    const outKey = srcDoc ? `doc:${srcDoc}` : `none:${key}`
    let outGroup = group.outboundMap.get(outKey)
    if (!outGroup) {
      outGroup = {
        key: `${key}|${outKey}`,
        reqKey: key,
        reqNo: group.requisitionNo,
        docNo: srcDoc,
        label: srcDoc || '无源出库单',
        events: []
      }
      group.outboundMap.set(outKey, outGroup)
    }
    outGroup.events.push(ev)
  }

  const result = []
  for (const group of map.values()) {
    const outboundDocs = [...group.outboundMap.values()]
    const candidates = rankReturnDocs(managedDocs, group.events)
    const tlCount = candidates.length
    const sameSourceApproved = candidates.some(c => c.sourceMatched > 0 && c.doc.erp_approved)
    const hasUnapprovedOnly = tlCount > 0 && candidates.every(c => !c.doc.erp_approved)
    const multi = outboundDocs.length > 1 || tlCount > 1

    let stage = '待单'
    let tone = 'muted'
    if (hasUnapprovedOnly) {
      stage = '待审'
      tone = 'block'
    } else if (group.overdue) {
      stage = '超期'
      tone = 'warn'
    } else if (sameSourceApproved) {
      stage = '同源'
      tone = 'ok'
    } else if (tlCount > 0) {
      stage = '可连'
      tone = 'blue'
    }

    const searchParts = [
      group.requisitionNo,
      group.projectCode,
      group.projectName,
      ...outboundDocs.map(od => od.docNo),
      ...group.events.flatMap(e => [e.material_code, e.material, e.spec, e.code]),
      ...candidates.map(c => c.doc.no)
    ]

    result.push({
      key: group.key,
      requisitionId: group.requisitionId,
      requisitionNo: group.requisitionNo,
      projectCode: group.projectCode,
      projectName: group.projectName,
      events: group.events,
      outboundDocs,
      outDocCount: outboundDocs.length,
      eventCount: group.events.length,
      candidates,
      tlCount,
      sameSourceApproved,
      hasUnapprovedOnly,
      overdue: group.overdue,
      hasScrap: group.hasScrap,
      multi,
      stage,
      tone,
      searchText: searchParts.filter(Boolean).join(' ').toLowerCase()
    })
  }
  return result
}

export function isWireCrossDoc(ev, tlLine) {
  if (!tlLine?.src_bill_no || !ev?.source_doc) return false
  return tlLine.src_bill_no !== ev.source_doc
}

export function autoWireMatchTier(ev, tlLine) {
  if (!ev || !tlLine || ev.material_code !== tlLine.material_code) return 9
  if (tlLine.src_entry_id && ev.source_erp_entry_id && Number(tlLine.src_entry_id) === Number(ev.source_erp_entry_id)) {
    return 0
  }
  if (tlLine.src_bill_no && ev.source_doc && tlLine.src_bill_no === ev.source_doc) {
    return 1
  }
  if (!tlLine.src_bill_no) {
    return 2
  }
  return 3
}

/**
 * 为已接入画布的退库单池生成自动预连线：
 * 优先级 精确源分录(0) > 同源出库单(1) > 无源单同料(2)，同层按事件时间 FIFO；
 * 明确标注了不同源出库单的退库行(3)不自动跨单连接，留由用户手动连线确认。
 */
export function buildAutoReturnWires(events, tlDocs) {
  const orderedEvents = [...(events || [])]
    .filter(e => !e.reversed && toMilli(e.rest) > 0)
    .sort((a, b) => String(a.created_at || '').localeCompare(String(b.created_at || '')) || (a.event_id - b.event_id))

  const evRem = new Map(orderedEvents.map(e => [e.event_id, Math.max(0, toMilli(e.rest))]))
  const tlPool = []
  for (const doc of tlDocs || []) {
    if (!doc || doc.erp_cancel_status === 'B') continue
    const sortedLines = [...(doc.lines || [])].sort((a, b) => (a.line_no - b.line_no) || (a.id - b.id))
    for (const line of sortedLines) {
      const rem = Math.max(0, toMilli(line.unallocated_qty ?? line.qty))
      if (rem > 0) tlPool.push({ doc, line, rem })
    }
  }

  const wires = []
  const usedPairs = new Set()
  for (const tier of [0, 1, 2]) {
    for (const slot of tlPool) {
      if (slot.rem <= 0) continue
      for (const ev of orderedEvents) {
        if (slot.rem <= 0) break
        if (ev.material_code !== slot.line.material_code) continue
        const pairKey = `${ev.event_id}:${slot.line.id}`
        if (usedPairs.has(pairKey)) continue
        const er = evRem.get(ev.event_id) || 0
        if (er <= 0) continue
        if (autoWireMatchTier(ev, slot.line) !== tier) continue
        const qtyMilli = Math.min(er, slot.rem)
        if (qtyMilli <= 0) continue
        wires.push({
          key: pairKey,
          eventId: ev.event_id,
          erpDocId: slot.doc.id,
          erpLineId: slot.line.id,
          qtyMilli,
          manual: false
        })
        usedPairs.add(pairKey)
        evRem.set(ev.event_id, er - qtyMilli)
        slot.rem -= qtyMilli
      }
    }
  }
  return wires
}

/** 刷新或增删单据后清洗已有连线，自动剔除失效/异料项并按剩余容量截断。 */
export function sanitizeReturnWires(wires, events, tlDocs) {
  const evById = new Map((events || []).map(e => [e.event_id, e]))
  const lineById = new Map()
  for (const d of tlDocs || []) {
    if (!d || d.erp_cancel_status === 'B') continue
    for (const ln of d.lines || []) {
      lineById.set(ln.id, { doc: d, line: ln })
    }
  }

  const evCap = new Map()
  for (const [id, ev] of evById) evCap.set(id, Math.max(0, toMilli(ev.rest)))
  const lnCap = new Map()
  for (const [id, item] of lineById) lnCap.set(id, Math.max(0, toMilli(item.line.unallocated_qty ?? item.line.qty)))

  const seen = new Set()
  const clean = []
  for (const w of wires || []) {
    const ev = evById.get(w.eventId)
    const target = lineById.get(w.erpLineId)
    if (!ev || !target || ev.material_code !== target.line.material_code) continue
    const key = `${w.eventId}:${w.erpLineId}`
    if (seen.has(key)) continue
    const maxQ = Math.min(evCap.get(w.eventId) || 0, lnCap.get(w.erpLineId) || 0)
    const qtyMilli = Math.min(Math.max(0, Math.round(Number(w.qtyMilli) || 0)), maxQ)
    if (qtyMilli <= 0) continue
    seen.add(key)
    evCap.set(w.eventId, (evCap.get(w.eventId) || 0) - qtyMilli)
    lnCap.set(w.erpLineId, (lnCap.get(w.erpLineId) || 0) - qtyMilli)
    clean.push({
      key,
      eventId: w.eventId,
      erpDocId: target.doc.id,
      erpLineId: w.erpLineId,
      qtyMilli,
      manual: Boolean(w.manual)
    })
  }
  return clean
}

/** 汇总复核当前全部连线，计算左右两端实时待核/未核、跨单告警与提交阻断原因。 */
export function reviewReturnWires(wires, events, tlDocs, { canAllocate = true } = {}) {
  const evById = new Map((events || []).map(e => [e.event_id, e]))
  const docById = new Map((tlDocs || []).map(d => [d.id, d]))
  const lineById = new Map()
  for (const d of tlDocs || []) {
    for (const ln of d.lines || []) lineById.set(ln.id, { doc: d, line: ln })
  }

  const plannedByEvent = new Map()
  const plannedByLine = new Map()
  const usedDocIds = []
  const usedDocSet = new Set()
  const enriched = []
  const crossWires = []
  let totalQtyMilli = 0
  let manualCount = 0
  let overflowError = ''

  for (const w of wires || []) {
    const ev = evById.get(w.eventId)
    const target = lineById.get(w.erpLineId)
    if (!ev || !target || w.qtyMilli <= 0) continue
    const { doc, line } = target
    const cross = isWireCrossDoc(ev, line)
    const nextEv = (plannedByEvent.get(ev.event_id) || 0) + w.qtyMilli
    const nextLn = (plannedByLine.get(line.id) || 0) + w.qtyMilli
    plannedByEvent.set(ev.event_id, nextEv)
    plannedByLine.set(line.id, nextLn)
    totalQtyMilli += w.qtyMilli
    if (w.manual) manualCount++
    if (!usedDocSet.has(doc.id)) {
      usedDocSet.add(doc.id)
      usedDocIds.push(doc.id)
    }
    const row = { ...w, ev, doc, line, cross, qty: fromMilli(w.qtyMilli) }
    enriched.push(row)
    if (cross) crossWires.push(row)
    if (!overflowError && nextEv > toMilli(ev.rest)) {
      overflowError = `${ev.material_code} 核销合计超出待核余量`
    }
    if (!overflowError && nextLn > toMilli(line.unallocated_qty ?? line.qty)) {
      overflowError = `${doc.no} ${line.material_code} 分摊合计超出待摊余量`
    }
  }

  const usedDocs = usedDocIds.map(id => docById.get(id)).filter(Boolean)
  const cancelledDocs = usedDocs.filter(d => d.erp_cancel_status === 'B')
  const unapprovedDocs = usedDocs.filter(d => d.erp_cancel_status !== 'B' && !d.erp_approved)
  const receivableDocs = usedDocs.filter(awaitingReceipt)

  let error = ''
  if (!canAllocate) error = '当前仅可查看与排线'
  else if (!enriched.length) error = '请至少建立 1 条连线'
  else if (overflowError) error = overflowError
  else if (cancelledDocs.length) error = `退库单 ${cancelledDocs.map(d => d.no).join('、')} 已作废，请移除后重试`
  else if (unapprovedDocs.length) error = `退库单 ${unapprovedDocs.map(d => d.no).join('、')} 在金蝶尚未审核，无法提交核销`

  return {
    wires: enriched,
    plannedByEvent,
    plannedByLine,
    usedDocIds,
    usedDocs,
    unapprovedDocs,
    cancelledDocs,
    receivableDocs,
    crossWires,
    manualCount,
    totalQtyMilli,
    totalQtyText: fmtQty(fromMilli(totalQtyMilli)),
    error,
    canSubmit: !error
  }
}

export function multiAllocationReceipt(docsById, result, receivedIds = [], failedReceiveIds = [], events = []) {
  const byEventId = new Map((events || []).map(e => [e.event_id, e]))
  const receivedSet = new Set(receivedIds)
  const failedSet = new Set(failedReceiveIds)
  const docResults = (result.doc_results || []).map(item => {
    const doc = docsById.get(item.erp_doc_id)
    const receivedNow = receivedSet.has(item.erp_doc_id)
    const receiveFailed = failedSet.has(item.erp_doc_id)
    return {
      id: item.erp_doc_id,
      no: item.erp_doc_no || doc?.no || '',
      allocations: item.allocations,
      crossDoc: Boolean(item.cross_doc),
      leftover: item.leftover || [],
      receivedNow,
      receiveFailed,
      pendingReceive: doc ? awaitingReceipt(doc) && !receivedNow : false
    }
  })
  const details = (result.event_results || []).map(row => {
    const ev = byEventId.get(row.event_id)
    return {
      ...row,
      material_code: ev?.material_code || '',
      material: ev?.material || '',
      unit: ev?.unit || ''
    }
  })
  return {
    count: result.allocations || 0,
    sourceMatched: result.source_matched || 0,
    crossDoc: Boolean(result.cross_doc),
    docResults,
    details,
    pendingReceiveDocs: docResults.filter(d => d.pendingReceive),
    hasReceiveFailed: docResults.some(d => d.receiveFailed),
    hasLeftover: docResults.some(d => d.leftover.length > 0)
  }
}
