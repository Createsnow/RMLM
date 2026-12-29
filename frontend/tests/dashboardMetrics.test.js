import { test } from 'node:test'
import assert from 'node:assert/strict'
import { dashboardMetrics, dashboardTodoPath, hasActiveBalance } from '../src/dashboardMetrics.js'

const counts = {
  lines: 11,
  active: 4,
  to_sign: 2,
  doc_pending: 3,
  overdue: 1,
  scrap_pending: 1,
  recon_open: 8,
  recon_pending_close: 9,
  balance_amount: '148920.50'
}
const data = {
  counts,
  todoCount: 7,
  ops: true,
  canReturn: true,
  reconScope: 'mine',
  disposal: { return_pending_events: 5, return_pending_receive: 2 },
  recon: { unclosed_issue_docs: 3, issue_docs: 6 }
}
function list(overrides = {}) {
  return dashboardMetrics({ ...data, ...overrides })
}
function cards(overrides = {}) {
  return Object.fromEntries(list(overrides).map(c => [c.key, c]))
}

test('各岗位严格收敛为 5 格核心态势，移除累计领用行与旧报废待核销并保留精准下钻', () => {
  const keeperList = list()
  assert.equal(keeperList.length, 5)
  assert.deepEqual(keeperList.map(c => c.key), ['todos', 'returns', 'recon', 'active', 'overdue'])

  const keeper = cards()
  assert.equal(dashboardTodoPath('RETURN_DOC'), '/todos?scope=mine&from=dashboard&kind=RETURN_DOC')
  assert.deepEqual(
    [keeper.todos.value, keeper.todos.unit, keeper.todos.path],
    [7, '项', '/todos?scope=mine&from=dashboard']
  )
  assert.deepEqual(
    [keeper.returns.value, keeper.returns.unit, keeper.returns.path],
    [5, '条', '/returns?view=pending&from=dashboard']
  )
  assert.deepEqual(
    [keeper.returns.subLink.value, keeper.returns.subLink.path],
    [2, '/returns?view=receive&from=dashboard']
  )
  assert.deepEqual(
    [keeper.active.value, keeper.active.unit, keeper.active.path],
    [4, '行', '/ledger?status=active&scope=visible&from=dashboard']
  )
  assert.match(keeper.active.hint, /148,920\.50/)
  assert.deepEqual(
    [keeper.active.subLink.value, keeper.active.subLink.path],
    [2, '/ledger?status=S0&scope=visible&from=dashboard']
  )
  assert.equal(keeper.lines, undefined)
  assert.equal(keeper.scrap, undefined)
})

test('在制结存包含已签收、结存为正的超期行，排除未签收、归零和作废行', () => {
  const rows = [
    { status: 'S0', signed: false, balance: '10' },
    { status: 'S1', signed: true, balance: '3' },
    { status: 'S5', signed: true, balance: '0.001' },
    { status: 'S6', signed: true, balance: '0' },
    { status: 'S7', signed: true, balance: '0' },
    { status: 'VOID', signed: true, balance: '1' }
  ]
  assert.deepEqual(rows.filter(hasActiveBalance).map(r => r.status), ['S1', 'S5'])
})

test('经手人、财务、审核人与申请人均输出 5 格并按各自权限下钻', () => {
  const keeper = cards()
  assert.equal(keeper.recon.value, 3)
  assert.equal(keeper.recon.path, '/recon?tab=docs&scope=mine&issues=1&unclosed=1')

  const financeList = list({ canReturn: false, reconScope: 'all', recon: { unclosed_issue_docs: 6 } })
  assert.equal(financeList.length, 5)
  assert.deepEqual(financeList.map(c => c.key), ['todos', 'recon', 'active', 'overdue', 'doc_pending'])
  const finance = Object.fromEntries(financeList.map(c => [c.key, c]))
  assert.equal(finance.recon.path, '/recon?tab=docs&scope=all&issues=1&unclosed=1')
  assert.equal(finance.recon.value, 6)
  assert.match(finance.recon.hint, /待关账 9 单/)
  assert.equal(finance.returns, undefined)
  assert.equal(finance.scrap, undefined)

  const approverList = list({ canReturn: false, reconScope: '' })
  assert.equal(approverList.length, 5)
  assert.deepEqual(approverList.map(c => c.key), ['todos', 'to_sign', 'active', 'overdue', 'recon'])
  const approver = Object.fromEntries(approverList.map(c => [c.key, c]))
  assert.equal(approver.recon.path, undefined)
  assert.equal(approver.recon.value, counts.recon_open)

  const userList = list({ ops: false, canReturn: false, reconScope: '' })
  assert.equal(userList.length, 5)
  assert.deepEqual(userList.map(c => c.key), ['todos', 'to_sign', 'active', 'overdue', 'doc_pending'])
  const user = Object.fromEntries(userList.map(c => [c.key, c]))
  assert.equal(user.recon, undefined)
  assert.equal(user.returns, undefined)
})

test('作业汇总不可用时不误报零值，也不显示无效副入口', () => {
  const result = cards({ disposal: null, recon: null })
  assert.equal(result.returns.value, undefined)
  assert.equal(result.returns.subLink, null)
  assert.equal(result.recon.value, undefined)

  const zeroRes = cards({ disposal: { return_pending_events: 0, return_pending_receive: 0 } })
  assert.equal(zeroRes.returns.value, 0)
  assert.equal(zeroRes.returns.subLink.value, 0)
})
