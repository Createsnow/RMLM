import { test } from 'node:test'
import assert from 'node:assert/strict'
import {
  batchAction, batchOptions, batchProgress, canSelectLine, commonError, destinationError, destinationRequest,
  destinations, fillBlankBalances, quantityValid, selectionChanged, statusBranch
} from '../src/ledgerBatch.js'

const action = key => destinations.find(a => a.key === key)
const first = {
  id: 11, code: 'RM01', material: '光缆', unit: '米', balance: '8.25', holder_id: 2,
  signed: true, status: 'S2', actions: { return: true, consume: true, go_out: true }
}
const second = {
  ...first, id: 8, code: 'RM02', material: '散件', unit: '套', balance: '4', holder_id: 3,
  actions: { return: true, scrap: true, go_out: true }
}
const rows = [first, second]
const details = {
  11: { qty: '1.125', photos: [8] },
  8: { qty: '4', photos: [9] }
}

test('可办理即可勾选，未签收、已锁定和只读行仅可由有删除权限者选择', () => {
  assert.equal(canSelectLine(first), true)
  for (const patch of [
    { signed: false }, { status: 'S0' }, { status: 'S6' }, { status: 'S7' }, { locked: true },
    { voided: true }, { balance: '0' }, { pending_transfer: { id: 7 } }, { actions: {} }
  ]) {
    const row = { ...first, ...patch }
    assert.equal(canSelectLine(row), false)
    const adminRow = { ...row, actions: { ...row.actions, delete: true } }
    assert.equal(canSelectLine(adminRow), true)
    assert.ok(batchOptions([adminRow, second]).error)
  }
})

test('仅提供全部行共同可办去向，不因物料、单位、持有人不同而禁用', () => {
  assert.match(batchOptions([first]).error, /至少/)
  assert.deepEqual(batchOptions(rows).actions.map(a => a.key), ['return', 'out'])
  assert.match(batchOptions([first, { ...second, actions: { scrap: true } }]).error, /共同/)
  assert.match(batchOptions([first, { ...second, status: 'S1' }]).error, /状态不同/)
})

test('抽屉批量操作按权限交集过滤，报废仅对应整件退仓', () => {
  const { actions } = batchOptions(rows)
  assert.equal(batchAction(actions, 'out'), action('out'))
  assert.equal(batchAction(actions, 'consume'), undefined)
  assert.equal(batchAction(destinations, 'scrap_whole'), action('scrap'))
  for (const key of ['scrap_residue', 'split', 'labels', 'sign', 'renew', 'delete']) {
    assert.equal(batchAction(destinations, key), undefined)
  }
})

test('切换查看行时发现快照失效，不能以最新行替换用户核对的整批数据', () => {
  const { actions } = batchOptions(rows)
  const changed = patch => selectionChanged(first, { ...first, ...patch }, actions)
  assert.equal(changed({ balance: '8.250', actions: { return: true, go_out: true } }), false)
  for (const patch of [
    { id: 8 }, { balance: '8.249' }, { status: 'S1' }, { lab_pending_count: 1 }, { holder_id: 3 },
    { pending_transfer: { id: 12 } }, { locked: true }, { actions: { return: true } }
  ]) assert.equal(changed(patch), true)
})

test('整表填满只补空白，按物料行保留已填数值、超额输入和照片', () => {
  const draft = { 11: { qty: '1.225', photos: [8] }, 8: { qty: '   ', photos: [] } }
  fillBlankBalances(rows, draft)
  assert.deepEqual(draft, { 11: { qty: '1.225', photos: [8] }, 8: { qty: '4', photos: [] } })
  draft[11].qty = '9'
  fillBlankBalances(rows, draft)
  assert.equal(draft[11].qty, '9')
  assert.deepEqual(batchProgress(action('consume'), rows, draft), {
    issues: [{ index: 0, type: 'qty' }, { index: 1, type: 'photo' }], cleared: 1, totals: ['4 套']
  })
})

test('核对合计按单位分开，忽略无效数量，返回修改后重新计算待补行', () => {
  const extra = { ...first, id: 21, code: 'RM03' }
  const draft = { ...details, 11: { qty: '.1', photos: [] }, 21: { qty: '0.2', photos: [5], busy: true } }
  const list = [first, second, extra]
  const state = key => batchProgress(action(key), list, draft)
  assert.deepEqual(state('consume').totals, ['0.3 米', '4 套'])
  assert.deepEqual(state('consume').issues, [{ index: 0, type: 'photo' }, { index: 2, type: 'photo' }])
  assert.deepEqual(state('return').issues, [{ index: 2, type: 'photo' }])
  draft[21].busy = false
  assert.deepEqual(state('move'), { issues: [], cleared: 0, totals: [] })
  assert.deepEqual(state('hold').issues, [{ index: 0, type: 'photo' }])
  draft[11].qty = '0'
  assert.deepEqual(state('return').totals, ['4 套', '0.2 米'])
  assert.match(commonError(action('transfer'), { to_user_id: 3, reason: '交接' }, list), /当前持有人/)
})

test('展示分支和实际状态均须一致，超期优先于实验，外出与普通暂存区分', () => {
  const held = { ...first, status: 'S3' }
  const away = { ...held, out_dest: 'D08' }
  const lab = { ...held, lab_pending_count: 1 }
  assert.match(batchOptions([held, away]).error, /状态不同/)
  assert.match(batchOptions([held, lab]).error, /状态不同/)
  assert.match(batchOptions([lab, { ...second, lab_pending_count: 1 }]).error, /状态不同/)
  assert.equal(statusBranch(away), 'out')
  assert.equal(statusBranch(lab), 'lab')
  assert.equal(statusBranch({ ...lab, status: 'S5' }), 'normal')
})

test('按行校验精度和结存，不取整、不截断、不悄悄跳过', () => {
  for (const qty of ['0.001', '8.25', '8.250']) assert.ok(quantityValid(qty, first.balance))
  for (const qty of [null, 0, -1, 8.251, '1.0001', 'NaN', '1e0', '']) assert.ok(!quantityValid(qty, first.balance))
  assert.equal(destinationError(action('return'), {}, rows, details), '')
  assert.match(destinationError(action('return'), {}, rows, { ...details, 8: { qty: '5' } }), /RM02/)
})

test('良品与报废退仓均传每行原始快照，报废必须逐行附照片且不提供清零模式', () => {
  const form = { reason: 'F02', box: 'B-01', note: ' 实物交仓 ', dest: 'D01' }
  const items = [
    { line_id: 11, holder_id: 2, status: 'S2', status_branch: 'normal', balance: '8.25', qty: 1.125, photos: [8] },
    { line_id: 8, holder_id: 3, status: 'S2', status_branch: 'normal', balance: '4', qty: 4, photos: [9] }
  ]
  assert.deepEqual(destinationRequest(action('return'), form, rows, details), { action: 'return', items, note: '实物交仓' })
  assert.deepEqual(destinationRequest(action('scrap'), form, rows, details), {
    action: 'scrap', items, reason: 'F02', box: 'B-01', note: '实物交仓'
  })
  const missing = { ...details, 8: { qty: '4', photos: [] } }
  assert.equal(destinationError(action('return'), form, rows, missing), '')
  assert.match(destinationError(action('scrap'), form, rows, missing), /RM02/)
  assert.match(destinationError(action('scrap'), {}, rows, details), /报废原因/)
})

test('使用、损耗按子去向校验，只提交当前去向相关字段', () => {
  const form = { dest: 'D01', ship_no: '', note: ' ', loss_reason: 'L5' }
  const check = patch => destinationError(action('consume'), { ...form, ...patch }, rows, details)
  assert.match(check({}), /出货单号/)
  assert.match(check({ dest: 'D03' }), /工位/)
  assert.match(check({ dest: 'D10' }), /收样方/)
  assert.match(check({ dest: 'loss' }), /损耗说明/)
  assert.equal(check({ dest: 'D02' }), '')
  const loss = destinationRequest(action('consume'), { ...form, dest: 'loss', note: '其他损耗' }, rows, details)
  assert.equal(loss.is_loss, true)
  assert.equal(loss.loss_reason, 'L5')
  assert.equal(loss.dest, undefined)
  assert.equal(loss.ship_no, undefined)
})

test('转交不混入数量或凭据，固定库位与临时位置分别提交', () => {
  const form = { location_id: 4, location_text: 'A区展厅', note: '', reason: '组装', to_user_id: 2 }
  assert.match(destinationError(action('transfer'), form, rows, details), /当前持有人/)
  const transfer = destinationRequest(action('transfer'), { ...form, to_user_id: 5 }, rows, details)
  assert.equal(transfer.to_user_id, 5)
  for (const item of transfer.items) {
    assert.equal(item.qty, undefined)
    assert.equal(item.photos, undefined)
  }
  const move = destinationRequest(action('move'), { ...form, use_text: true }, rows, details)
  assert.equal(move.location_text, 'A区展厅')
  assert.equal(move.location_id, undefined)
  const hold = destinationRequest(action('hold'), form, rows, details)
  assert.equal(hold.location_id, 4)
  assert.equal(hold.location_text, undefined)
  const out = destinationRequest(action('out'), { ...form, dest: 'D09' }, rows, details)
  assert.equal(out.dest, 'D09')
  assert.equal(out.location_text, 'A区展厅')
  assert.equal(out.location_id, undefined)
})
