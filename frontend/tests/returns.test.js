import { test } from 'node:test'
import assert from 'node:assert/strict'
import { legacyWarehouseLocation, positiveRouteId, returnEventId, returnView } from '../src/components/warehouse/navigation.js'
import {
  allocationReceipt, awaitingReceipt, groupReturnEvents, normalizeReturnDoc, pendingEvents, returnDate,
  returnGroupKey, returnSelection, setReturnSelection
} from '../src/components/warehouse/returnWork.js'
import { countMatchedEvents, countMatchedEventsIndexed, indexEventsByMaterial, simulateAllocation } from '../src/disposalFlow.js'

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

test('登记日期按原始年月日显示，不随浏览器时区跨日', () => {
  assert.equal(returnDate('2026-12-09T23:59:59-08:00'), '12/09')
  assert.equal(returnDate('2026-01-02 08:30:00'), '01/02')
  assert.equal(returnDate('2026-09-01'), '09/01')
  for (const missing of [null, undefined, '']) assert.equal(returnDate(missing), '—')
})

test('源单按首次出现排序，保留同一领用行的多次退库及同单不同物料、单位和类型', () => {
  const first = event(71, { line_id: 5, code: 'RM5', unit: '米', return_kind: 'GOOD', overdue_diff: true })
  const second = { ...first, event_id: 72, overdue_diff: false }
  const otherDoc = event(77, { source_doc: 'LL2', line_id: 6, code: 'RM6' })
  const scrap = event(73, { line_id: 7, code: 'RM7', material_code: 'M2', unit: '箱', return_kind: 'SCRAP' })
  const rows = Object.freeze([first, otherDoc, second, scrap])
  const groups = groupReturnEvents(rows, new Set([72]))
  assert.deepEqual(groups.map(g => g.source), ['LL1', 'LL2'])
  assert.deepEqual(groups[0], {
    key: returnGroupKey(first), source: 'LL1', code: 'RM5',
    items: [first, second, scrap], selectedCount: 1, overdueCount: 1
  })
  assert.equal(groups[0].items[1], second)
  assert.equal(groups[1].items[0], otherDoc)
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
  const groups = groupReturnEvents(rows, new Set())
  assert.deepEqual(groups.map(g => g.items.map(e => e.event_id)), [[1], [2, 3], [4], [5], [6]])
  assert.equal(groups[1].source, '')
  assert.equal(groups[1].code, 'RM5')
})

test('父级勾选和取消只作用于筛选命中的记录，保留同源隐藏项和其他源单的选择', () => {
  const checked = new Set([71, 72, 76])
  const visible = [event(72), event(75), event(76, { source_doc: 'LL2' })]
  const [group] = groupReturnEvents(visible, checked)
  assert.equal(group.selectedCount, 1)
  const all = setReturnSelection(checked, group.items, true)
  assert.deepEqual(all, new Set([71, 72, 75, 76]))
  assert.equal(groupReturnEvents(visible, all)[0].selectedCount, 2)
  const cleared = setReturnSelection(all, group.items, false)
  assert.deepEqual(cleared, new Set([71, 76]))
  assert.equal(groupReturnEvents(visible, cleared)[0].selectedCount, 0)
  assert.deepEqual(checked, new Set([71, 72, 76]))
  assert.deepEqual(setReturnSelection(all, visible, false), new Set([71]))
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

test('物料预索引单据匹配统计与全量遍历结果完全一致，并跳过已摊满行', () => {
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
  for (const d of docs) {
    assert.deepEqual(countMatchedEventsIndexed(d, index), countMatchedEvents(d, events))
  }
  const normalized = normalizeReturnDoc({ ...doc, src_bill_nos: ['LL1'], remark: '测试备注' })
  assert.equal(normalized.allocState, 'PARTIAL')
  assert.equal(normalized.sourceNos, 'LL1')
  assert.ok(normalized.searchText.includes('tl12') && normalized.searchText.includes('ll1'))
})
