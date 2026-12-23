import { test } from 'node:test'
import assert from 'node:assert/strict'
import { lineReturnRows, pendingReturnQty, returnDocStatus } from '../src/components/ledger/drawerReturns.js'

test('结存归零时分开核对良品与报废，关联单余量不能替代本行待核销量', () => {
  const line = {
    status: 'S6', balance: '0', returned: '3', return_pending: '1', scrapped: '1', scrap_pending: '1',
    erp_downstream_unallocated: '1'
  }
  assert.equal(pendingReturnQty(line), '2')
  assert.deepEqual(lineReturnRows(line), [
    { label: '良品退库', registered: '3', allocated: '2', pending: '1' },
    { label: '报废退仓', registered: '1', allocated: '0', pending: '1' }
  ])
})

test('部分退仓按十进制精度计算，损耗与拆出不计入退仓', () => {
  const line = {
    status: 'S2', balance: '2', loss: '0.1', split_out: '1',
    returned: '0.3', return_pending: '0.1', scrapped: '1.001', scrap_pending: '0.2'
  }
  assert.equal(pendingReturnQty(line), '0.3')
  assert.deepEqual(lineReturnRows(line).map(row => row.allocated), ['0.2', '0.801'])
})

test('已结案时已核销等于登记量，缺失数据不显示为零', () => {
  const line = { status: 'S7', returned: '2.5', return_pending: '0', scrapped: '0', scrap_pending: '0' }
  assert.equal(pendingReturnQty(line), '0')
  assert.deepEqual(lineReturnRows(line).map(row => row.allocated), ['2.5', '0'])
  assert.equal(pendingReturnQty({}), null)
  assert.equal(lineReturnRows({ returned: '1' })[0].allocated, null)
})

test('作废优先，未生效的单据不显示未分摊量，已审核保留服务端单行余量', () => {
  const doc = { erp_approved: true, erp_cancel_status: 'A', qty: '2', unallocated_qty: '0.001' }
  assert.equal(returnDocStatus(doc).unallocated, '0.001')
  assert.equal(returnDocStatus({ ...doc, unallocated_qty: '0' }).unallocated, '0')
  const cancelled = returnDocStatus({ ...doc, erp_cancel_status: 'B' })
  assert.equal(cancelled.label, '已作废')
  assert.equal(cancelled.unallocated, undefined)
  const reviewing = returnDocStatus({ ...doc, erp_approved: false, erp_doc_status_name: '审核中' })
  assert.equal(reviewing.label, '审核中')
  assert.equal(reviewing.unallocated, undefined)
  assert.equal(returnDocStatus({ erp_approved: false }).label, '未审核')
})
