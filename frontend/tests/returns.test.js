import { test } from 'node:test'
import assert from 'node:assert/strict'
import { legacyWarehouseLocation, positiveRouteId, returnEventId, returnView } from '../src/components/warehouse/navigation.js'
import { allocationReceipt, awaitingReceipt, pendingEvents, returnSelection } from '../src/components/warehouse/returnWork.js'
import { simulateAllocation } from '../src/disposalFlow.js'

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

test('退库待办链接优先展示待核销，兼容旧链接和原收货单定位', () => {
  const query = { event: '72' }
  assert.equal(returnView(query, { pendingEvents: 0, pendingReceive: 2 }), 'pending')
  assert.equal(returnEventId(query), 72)
  assert.equal(returnEventId({}), null)
  assert.equal(returnEventId({ view: 'receive', doc: '12', event: '72' }), null)
  assert.deepEqual(legacyWarehouseLocation({ path: '/warehouse', query, hash: '' }), { path: '/returns', query, hash: '' })
})

test('直接进入不勾选，刷新仅保留有效人工勾选，重复定位不会混入同源和缓存记录', () => {
  const cached = new Set([71, 73, 74, 75])
  assert.deepEqual(returnSelection(pending, new Set(), null), [])
  assert.deepEqual(returnSelection(pending, cached, null), [records[0], records[4]])
  for (const id of [72, 75, 72]) {
    assert.deepEqual(returnSelection(pending, cached, id).map(e => e.event_id), [id])
  }
  for (const id of [0, 73, 74, 76]) assert.deepEqual(returnSelection(pending, cached, id), [])
})

test('试算区分本次核销和整单应收，保留多选、跨单和部分分摊', () => {
  const plan = simulateAllocation(doc, [event(72), event(2, { source_doc: 'LL2' })])
  assert.equal(plan.crossDoc, true)
  assert.equal(plan.eventPreviews[72].willAlloc, 0.3)
  assert.equal(plan.eventPreviews[2].after, 0.15)
  assert.equal(plan.linePreviews[1].willAlloc, 0.45)
  assert.equal(plan.linePreviews[2].willAlloc, 0)
  assert.deepEqual(doc.lines.map(line => line.qty), ['1.000', '2'])
})

test('未审核、已作废和已收货单据不再收货，联办失败只保留补收货提示', () => {
  for (const change of [{ erp_approved: false }, { erp_cancel_status: 'B' }, { received: true }]) {
    assert.equal(awaitingReceipt({ ...doc, ...change }), false)
  }
  const result = { allocations: 1, source_matched: 1 }
  const failed = allocationReceipt(doc, result, true, false)
  assert.equal(failed.count, 1)
  assert.equal(failed.pendingReceive, true)
  assert.equal(failed.receiveFailed, true)
  assert.equal(allocationReceipt(doc, result, false, false).receiveFailed, false)
  assert.equal(allocationReceipt(doc, result, true, true).pendingReceive, false)
  assert.equal(allocationReceipt(doc, { allocations: 0 }, true, false).receiveFailed, false)
})

test('部分核销回执按业务事件对应服务端实际数量，不用单据剩余容量替代', () => {
  const result = { allocations: 1, source_matched: 1, leftover: [],
    event_results: [{ event_id: 72, allocated: '3.000', remaining: '2.000' }] }
  const receipt = allocationReceipt(doc, result, false, false, [event(71), event(72, { code: 'RM2', unit: '米' })])
  assert.deepEqual(receipt.details, [{ event_id: 72, allocated: '3.000', remaining: '2.000', code: 'RM2', unit: '米' }])
  assert.deepEqual(receipt.leftover, [])
})
