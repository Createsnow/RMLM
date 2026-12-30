import { test } from 'node:test'
import assert from 'node:assert/strict'
import {
  positiveRouteId, positiveRouteIdList, returnEventId, returnReqIds, returnView
} from '../src/components/warehouse/navigation.js'
import {
  awaitingReceipt, buildAutoReturnWires, groupEventsByRequisition, inDefaultReceiveQueue, isWireCrossDoc,
  matchReqGroups, multiAllocationReceipt, normalizeReturnDoc, pendingEvents, reviewReturnWires,
  sanitizeReturnWires, selectedReturnDocs
} from '../src/components/warehouse/returnWork.js'
import { countMatchedEventsIndexed, indexEventsByMaterial } from '../src/disposalFlow.js'

const event = (id, extra = {}) => ({ event_id: id, material_code: 'M1', source_doc: 'LL1', rest: '0.300', ...extra })
const records = [event(71), event(72), event(73, { reversed: true }), event(74, { rest: '0' }), event(75)]
const pending = pendingEvents(records)
const doc = {
  id: 12, no: 'TL12', erp_approved: true, received: false,
  lines: [
    { id: 1, line_no: 1, material_code: 'M1', src_bill_no: 'LL1', qty: '1.000', unallocated_qty: '0.450', unit: '米' },
    { id: 2, line_no: 2, material_code: 'M2', qty: '2', unit: '箱' }
  ]
}

test('退库事件和出库分录参数只接受正整数，不接受科学计数、重复参数和溢出主键', () => {
  assert.equal(positiveRouteId('72'), 72)
  for (const value of ['', null, '0', '-1', '7.2', ' 72', '7e2', ['72', '73'], '9007199254740992']) {
    assert.equal(positiveRouteId(value), null)
    assert.equal(returnEventId({ event: value }), 0)
  }
})

test('退库待办按事件展示待核销，收货定位优先于事件参数', () => {
  const query = { event: '72' }
  assert.equal(returnView(query, { pendingEvents: 0, pendingReceive: 2 }), 'pending')
  assert.equal(returnEventId(query), 72)
  assert.equal(returnEventId({}), null)
  assert.equal(returnEventId({ view: 'receive', doc: '12', event: '72' }), null)
  assert.equal(returnView({ view: 'receive', doc: '12', event: '72' }, { pendingEvents: 1 }), 'receive')
})

test('刷新只保留待核事件的人工连线，按分录剩余容量截断，重复刷新结果不变', () => {
  const cached = [71, 73, 74, 75].map(eventId => ({ eventId, erpLineId: 1, qtyMilli: 300, manual: true }))
  assert.deepEqual(pending.map(e => e.event_id), [71, 72, 75])
  const clean = sanitizeReturnWires(cached, pending, [doc])
  assert.deepEqual(clean.map(w => [w.eventId, w.qtyMilli, w.manual]), [[71, 300, true], [75, 150, true]])
  assert.deepEqual(sanitizeReturnWires(clean, pending, [doc]), clean)
})

test('源单按首次出现排序，保留同一领用行的多次退库及同单不同物料、单位和类型', () => {
  const first = event(71, { line_id: 5, code: 'RM5', unit: '米', return_kind: 'GOOD', overdue_diff: true })
  const second = { ...first, event_id: 72, overdue_diff: false }
  const otherDoc = event(77, { source_doc: 'LL2', line_id: 6, code: 'RM6' })
  const scrap = event(73, { line_id: 7, code: 'RM7', material_code: 'M2', unit: '箱', return_kind: 'SCRAP' })
  const rows = [first, otherDoc, second, scrap].map(row => ({ ...row, requisition_id: 10 }))
  const [group] = groupEventsByRequisition(rows)
  assert.deepEqual(group.outboundDocs.map(out => out.docNo), ['LL1', 'LL2'])
  assert.deepEqual(group.outboundDocs[0].events, [rows[0], rows[2], rows[3]])
  assert.deepEqual(group.outboundDocs[1].events, [rows[1]])
  assert.equal(group.overdue, true)
  assert.equal(group.hasScrap, true)
})

test('无源单按领用行归组，无领用行时每条独立，源单号与行号或事件号相同也不会误合并', () => {
  const rows = [
    event(1, { source_doc: '5' }),
    event(2, { source_doc: null, line_id: 5, code: 'RM5' }),
    event(3, { source_doc: ' ', line_id: 5, code: 'RM5' }),
    event(4, { source_doc: '', line_id: 6 }),
    event(5, { source_doc: null }),
    event(6, { source_doc: null })
  ]
  const groups = groupEventsByRequisition(rows)
  assert.deepEqual(groups.map(g => g.events.map(e => e.event_id)), [[1], [2, 3], [4], [5], [6]])
  assert.equal(groups[1].outboundDocs[0].docNo, '')
  assert.equal(groups[1].events[0].code, 'RM5')
})

test('同源单的不同申请独立匹配，过滤后不会选中隐藏申请或重复加入事件', () => {
  const groups = groupEventsByRequisition([
    event(71, { requisition_id: 1 }), event(72, { requisition_id: 2 }), event(75, { requisition_id: 3 })
  ])
  const visible = groups.filter(g => g.requisitionId !== 2)
  const { matched, missedIds } = matchReqGroups(visible, [3, 2, 3, 1])
  assert.deepEqual(matched.flatMap(g => g.events.map(e => e.event_id)), [75, 71])
  assert.deepEqual(missedIds, [2])
})

test('手动跨单分摊与自动连线共用退库行余量，超量或无核销权限阻断提交', () => {
  const events = [event(72), event(2, { source_doc: 'LL2' })]
  const wires = buildAutoReturnWires(events, [doc])
  assert.deepEqual(wires.map(w => w.eventId), [72])
  const manual = { key: '2:1', eventId: 2, erpDocId: doc.id, erpLineId: 1, qtyMilli: 150, manual: true }
  const plan = reviewReturnWires([...wires, manual], events, [doc])
  assert.equal(plan.canSubmit, true)
  assert.equal(plan.crossWires.length, 1)
  assert.equal(plan.plannedByEvent.get(2), 150)
  assert.equal(plan.plannedByLine.get(1), 450)
  assert.equal(plan.plannedByLine.has(2), false)
  assert.deepEqual(plan.receivableDocs, [doc])
  assert.deepEqual(doc.lines.map(line => line.qty), ['1.000', '2'])
  const excess = reviewReturnWires([...wires, { ...manual, qtyMilli: 151 }], events, [doc])
  assert.match(excess.error, /超出待摊余量/)
  assert.equal(reviewReturnWires(wires, events, [doc], { canAllocate: false }).canSubmit, false)
})

test('默认待收只计已关联申请的有效退库单，同一张单有多行也只计一次', () => {
  const linked = normalizeReturnDoc({ ...doc, linked_to_requisition: true })
  const unrelated = normalizeReturnDoc({ ...doc, id: 13, src_scope: 'MANAGED', linked_to_requisition: false })
  const history = normalizeReturnDoc({ ...doc, id: 14, history_source_only: true, linked_to_requisition: true })
  const candidates = [doc, unrelated, history]
  assert.equal(candidates.filter(inDefaultReceiveQueue).length, 0)
  assert.deepEqual(candidates.filter(awaitingReceipt), candidates)
  assert.deepEqual([...candidates, linked].filter(inDefaultReceiveQueue), [linked])
  for (const change of [{ erp_approved: false }, { erp_cancel_status: 'B' }, { received: true }]) {
    assert.equal(inDefaultReceiveQueue({ ...linked, ...change }), false)
  }
})

test('未关联退库单保留手动核销和同时收货，刷新时按最新申请关联状态进入或退出默认队列', () => {
  const tl = normalizeReturnDoc({ ...doc, linked_to_requisition: false })
  const ev = event(72, { source_doc: 'LL2' })
  const wire = { key: '72:1', eventId: 72, erpDocId: tl.id, erpLineId: 1, qtyMilli: 300, manual: true }
  const review = reviewReturnWires([wire], [ev], [tl], { canAllocate: true })
  assert.equal(review.canSubmit, true)
  assert.deepEqual(review.receivableDocs, [tl])
  assert.equal(inDefaultReceiveQueue(tl), false)
  const allocated = { ...tl, linked_to_requisition: true, unallocated_qty: '0' }
  assert.equal(inDefaultReceiveQueue(allocated), true)
  assert.equal(inDefaultReceiveQueue({ ...allocated, linked_to_requisition: false }), false)
  assert.equal(inDefaultReceiveQueue({ ...allocated, received: true }), false)
})

test('未审核、已作废和已收货单据不再收货，联办失败只保留补收货提示', () => {
  for (const change of [{ erp_approved: false }, { erp_cancel_status: 'B' }, { received: true }]) {
    assert.equal(awaitingReceipt({ ...doc, ...change }), false)
  }
  const docs = new Map([[12, doc], [13, { ...doc, id: 13, no: 'TL13' }]])
  const result = { allocations: 2, source_matched: 2, doc_results: [
    { erp_doc_id: 12, allocations: 1 }, { erp_doc_id: 13, allocations: 1 }
  ] }
  const receipt = multiAllocationReceipt(docs, result, [13], [12])
  assert.equal(receipt.count, 2)
  assert.equal(receipt.hasReceiveFailed, true)
  assert.deepEqual(receipt.pendingReceiveDocs.map(d => d.id), [12])
  assert.equal(receipt.docResults[1].receivedNow, true)
  assert.equal(multiAllocationReceipt(docs, result).hasReceiveFailed, false)
  assert.deepEqual(multiAllocationReceipt(docs, { allocations: 0 }).pendingReceiveDocs, [])
})

test('部分核销回执按业务事件对应服务端实际数量，不用单据剩余容量替代', () => {
  const result = { allocations: 1, source_matched: 1, doc_results: [{ erp_doc_id: 12, allocations: 1 }],
    event_results: [{ event_id: 72, allocated: '3.000', remaining: '2.000' }] }
  const events = [event(71), event(72, { rest: '5', material: '光缆', unit: '米' })]
  const receipt = multiAllocationReceipt(new Map([[doc.id, doc]]), result, [], [], events)
  assert.deepEqual(receipt.details, [{
    event_id: 72, allocated: '3.000', remaining: '2.000', material_code: 'M1', material: '光缆', unit: '米'
  }])
  assert.equal(receipt.hasLeftover, false)
})

test('物料预索引按精确源行、同源单、跨单依次计数，跳过已摊满行与无关物料', () => {
  const events = [
    event(1, { material_code: 'M1', source_doc: 'LL1', source_erp_entry_id: 101 }),
    event(2, { material_code: 'M1', source_doc: 'LL1', source_erp_entry_id: 999 }),
    event(3, { material_code: 'M1', source_doc: 'LL2', source_erp_entry_id: 202 }),
    event(4, { material_code: 'M2', source_doc: 'LL3' }),
    event(5, { material_code: 'M3', source_doc: 'LL1' })
  ]
  const docs = [
    {
      id: 1,
      lines: [
        { id: 11, material_code: 'M1', src_bill_no: 'LL1', src_entry_id: 101, qty: '2', unallocated_qty: '1' },
        { id: 12, material_code: 'M1', src_bill_no: 'LL9', qty: '1', unallocated_qty: '0' },
        { id: 13, material_code: 'M2', src_bill_no: 'LL9', qty: '3', unallocated_qty: '1.5' }
      ]
    },
    {
      id: 2,
      lines: [
        { id: 21, material_code: 'M1', src_bill_no: 'LL1', src_entry_id: 101, qty: '1', unallocated_qty: '0' },
        { id: 22, material_code: 'M1', src_bill_no: 'LL2', qty: '1', unallocated_qty: '0.5' }
      ]
    }
  ]
  const index = indexEventsByMaterial(events)
  assert.deepEqual(countMatchedEventsIndexed(docs[0], index), {
    exact: 1, sameDoc: 1, sourceMatched: 2, crossDoc: 2, total: 4
  })
  assert.deepEqual(countMatchedEventsIndexed(docs[1], index), {
    exact: 0, sameDoc: 1, sourceMatched: 1, crossDoc: 2, total: 3
  })
  assert.equal(countMatchedEventsIndexed(docs[0], indexEventsByMaterial([])).total, 0)
  const normalized = normalizeReturnDoc({ ...doc, src_bill_nos: ['LL1'], remark: '测试备注' })
  assert.equal(normalized.allocState, 'PARTIAL')
  assert.equal(normalized.sourceNos, 'LL1')
  assert.ok(normalized.searchText.includes('tl12') && normalized.searchText.includes('ll1'))
})

test('按申请号归组左栏队列：不包含持有人姓名，内部分组保留出库单边界并汇总状态', () => {
  const rows = [
    event(1, { requisition_id: 10, requisition_no: 'REQ-0010', source_doc: 'LL-1', holder: '测试人名甲', rest: '5' }),
    event(2, { requisition_id: 10, requisition_no: 'REQ-0010', source_doc: 'LL-2', holder: '测试人名乙', rest: '3', overdue_diff: true }),
    event(3, { requisition_id: 20, requisition_no: 'REQ-0020', source_doc: null, rest: '2' })
  ]
  const tl = normalizeReturnDoc({
    id: 99, no: 'TL-99', erp_approved: true, received: false, src_bill_nos: ['LL-1'],
    lines: [{ id: 901, line_no: 1, material_code: 'M1', src_bill_no: 'LL-1', qty: '5', unallocated_qty: '5', unit: '个' }]
  })
  const groups = groupEventsByRequisition(rows, [tl])
  assert.equal(groups.length, 2)
  assert.equal(groups[0].requisitionNo, 'REQ-0010')
  assert.equal(groups[0].outDocCount, 2)
  assert.equal(groups[0].eventCount, 2)
  assert.equal(groups[0].tlCount, 1)
  assert.equal(groups[0].stage, '超期')
  assert.equal(groups[0].multi, true)
  assert.equal(groups[0].searchText.includes('测试人名'), false)
  assert.equal(groups[1].outboundDocs[0].label, '无源出库单')
})

test('待分摊退库单只匹配选中的待核销记录，冲销、已核平或未选申请时均为零', () => {
  const docs = [normalizeReturnDoc(doc)]
  const rows = pendingEvents([
    event(1, { requisition_id: 1, reversed: true }),
    event(2, { requisition_id: 2, rest: '0' })
  ])
  assert.deepEqual(selectedReturnDocs(groupEventsByRequisition(rows, docs)), [])
  const groups = groupEventsByRequisition([event(3, { requisition_id: 3 })], docs)
  assert.deepEqual(selectedReturnDocs(matchReqGroups(groups, [99]).matched), [])
  assert.deepEqual(selectedReturnDocs(groups), docs)
})

test('切换及联核按单去重，仅匹配有余量的同物料行，保留跨单、无源及待审候选', () => {
  const shared = normalizeReturnDoc(doc)
  const cross = normalizeReturnDoc({
    id: 13, erp_approved: true, received: true, linked_to_requisition: false,
    lines: [{ material_code: 'M1', src_bill_no: 'LL9', qty: '1' }]
  })
  const draft = normalizeReturnDoc({
    id: 14, erp_approved: false,
    lines: [{ material_code: 'M1', qty: '1', unallocated_qty: '0' }, { material_code: 'M2', qty: '1' }]
  })
  const docs = [shared, cross, draft, { ...shared, id: 15, erp_cancel_status: 'B' }]
  const [a, b, c] = groupEventsByRequisition([
    event(1, { requisition_id: 1 }),
    event(2, { requisition_id: 1 }),
    event(3, { requisition_id: 2, material_code: 'M2', return_kind: 'SCRAP' }),
    event(4, { requisition_id: 3, material_code: 'M3' })
  ], docs)
  assert.deepEqual(selectedReturnDocs([a]), [shared, cross])
  assert.deepEqual(selectedReturnDocs([b]), [shared, draft])
  assert.deepEqual(selectedReturnDocs([a, b]), [shared, cross, draft])
  assert.deepEqual(selectedReturnDocs([c]), [])
})

test('自动预连线遵循精确源行 > 同源单号 > 无源单同料，不自动跨越显式不同源单', () => {
  const evA = event(1, { source_doc: 'LL-1', source_erp_entry_id: 11, rest: '5', created_at: '2026-12-01' })
  const evB = event(2, { source_doc: 'LL-2', source_erp_entry_id: 22, rest: '5', created_at: '2026-12-02' })
  const tl1 = {
    id: 1, no: 'TL-1', erp_approved: true,
    lines: [{ id: 101, line_no: 1, material_code: 'M1', src_bill_no: 'LL-1', src_entry_id: 11, qty: '4', unallocated_qty: '4' }]
  }
  const tl2 = {
    id: 2, no: 'TL-2', erp_approved: true,
    lines: [{ id: 201, line_no: 1, material_code: 'M1', src_bill_no: 'LL-9', qty: '6', unallocated_qty: '6' }]
  }
  const wires = buildAutoReturnWires([evA, evB], [tl1, tl2])
  // tl1 精确命中 evA 4；tl2 显式标注 LL-9 与 LL-1/LL-2 冲突，不自动跨单连接
  assert.deepEqual(wires.map(w => [w.eventId, w.erpLineId, w.qtyMilli]), [[1, 101, 4000]])

  // 手动添加跨源单连线后，review 准确标记跨单并汇总拆量
  const manualWires = [
    ...wires,
    { key: '1:201', eventId: 1, erpDocId: 2, erpLineId: 201, qtyMilli: 1000, manual: true },
    { key: '2:201', eventId: 2, erpDocId: 2, erpLineId: 201, qtyMilli: 5000, manual: true }
  ]
  assert.equal(isWireCrossDoc(evA, tl2.lines[0]), true)
  const rev = reviewReturnWires(manualWires, [evA, evB], [tl1, tl2], { canAllocate: true })
  assert.equal(rev.canSubmit, true)
  assert.equal(rev.crossWires.length, 2)
  assert.equal(rev.manualCount, 2)
  assert.equal(rev.totalQtyText, '10')
  assert.equal(rev.plannedByEvent.get(1), 5000)
  assert.equal(rev.plannedByLine.get(201), 6000)
})

test('未审退库单阻断提交，刷新后 sanitize 按新余量自动截断并剔除异料/作废单连线', () => {
  const ev = event(1, { source_doc: 'LL-1', rest: '2.500' })
  const draftDoc = {
    id: 3, no: 'TL-DRAFT', erp_approved: false,
    lines: [{ id: 301, line_no: 1, material_code: 'M1', qty: '3', unallocated_qty: '3' }]
  }
  const wires = [{ key: '1:301', eventId: 1, erpDocId: 3, erpLineId: 301, qtyMilli: 3000, manual: true }]
  const clean = sanitizeReturnWires(wires, [ev], [draftDoc])
  assert.equal(clean[0].qtyMilli, 2500)
  const rev = reviewReturnWires(clean, [ev], [draftDoc], { canAllocate: true })
  assert.equal(rev.canSubmit, false)
  assert.match(rev.error, /尚未审核/)

  const cancelled = sanitizeReturnWires(clean, [ev], [{ ...draftDoc, erp_cancel_status: 'B' }])
  assert.deepEqual(cancelled, [])

  const receipt = multiAllocationReceipt(
    new Map([[1, { id: 1, no: 'TL-1', erp_approved: true, received: false }]]),
    { allocations: 2, source_matched: 1, cross_doc: true, doc_results: [{ erp_doc_id: 1, erp_doc_no: 'TL-1', allocations: 2, leftover: [], cross_doc: true }], event_results: [] },
    [], [], [ev]
  )
  assert.equal(receipt.pendingReceiveDocs.length, 1)
  assert.equal(receipt.crossDoc, true)
})

test('对账跳转退库核销：严格校验单/多申请参数、优先打开待核销页签并准确区分命中与未命中', () => {
  assert.equal(returnReqIds({}), null)
  assert.equal(returnReqIds({ view: 'receive', req: '18' }), null)
  assert.deepEqual(returnReqIds({ req: '18' }), [18])
  assert.deepEqual(returnReqIds({ req: '25,29,25' }), [25, 29])
  for (const bad of ['', '0', '-1', '25,0', '25,abc', '25,,29', ['25', '29'], null]) {
    assert.deepEqual(positiveRouteIdList(bad), [])
    assert.deepEqual(returnReqIds({ req: bad }), [])
  }
  // 即使只有待收货单据，带 req 参数仍优先停留在待核销页签以展示定位结果或防误选提示
  assert.equal(returnView({ req: '18' }, { pendingEvents: 0, pendingReceive: 2 }), 'pending')

  const groups = groupEventsByRequisition([
    event(1, { requisition_id: 18, requisition_no: 'REQ-18', source_doc: 'LL-1', rest: '5' }),
    event(2, { requisition_id: 25, requisition_no: 'REQ-25', source_doc: 'LL-2', rest: '3' })
  ])
  const hitOne = matchReqGroups(groups, [18])
  assert.deepEqual(hitOne.matched.map(g => g.requisitionId), [18])
  assert.deepEqual(hitOne.missedIds, [])

  const partial = matchReqGroups(groups, [25, 99, 18])
  assert.deepEqual(partial.matched.map(g => g.requisitionId), [25, 18])
  assert.deepEqual(partial.missedIds, [99])

  const missAll = matchReqGroups(groups, [99, 100])
  assert.deepEqual(missAll.matched, [])
  assert.deepEqual(missAll.missedIds, [99, 100])
})
