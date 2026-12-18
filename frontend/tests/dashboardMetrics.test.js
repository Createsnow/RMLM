import { test } from 'node:test'
import assert from 'node:assert/strict'
import { dashboardMetrics, dashboardTodoPath, hasActiveBalance } from '../src/dashboardMetrics.js'

const counts = { lines: 11, active: 4, to_sign: 2, doc_pending: 3, overdue: 1, scrap_pending: 1, recon_open: 8 }
const data = {
  counts, todoCount: 7, ops: true, canReturn: true, reconScope: 'mine',
  disposal: { return_pending_events: 5, return_pending_receive: 2 },
  recon: { unclosed_issue_docs: 3, issue_docs: 6 }
}
function cards(overrides = {}) {
  return Object.fromEntries(dashboardMetrics({ ...data, ...overrides }).map(c => [c.key, c]))
}

test('待核销按良品与整件报废记录、待收货按单、结存归零按行分别下钻', () => {
  const result = cards()
  assert.equal(dashboardTodoPath('RETURN_DOC'), '/todos?scope=mine&from=dashboard&kind=RETURN_DOC')
  for (const [key, value, unit, path] of [
    ['returns', 5, '条', '/returns?view=pending&from=dashboard'],
    ['receive', 2, '单', '/returns?view=receive&from=dashboard'],
    ['doc_pending', 3, '行', '/ledger?status=S6&scope=visible&from=dashboard'],
    ['to_sign', 2, '行', '/ledger?status=S0&scope=visible&from=dashboard'],
    ['active', 4, '行', '/ledger?status=active&scope=visible&from=dashboard'],
    ['todos', 7, '项', '/todos?scope=mine&from=dashboard']
  ]) {
    assert.deepEqual([result[key].value, result[key].unit, result[key].path], [value, unit, path])
  }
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

test('经手人、财务按相同未关异常条件下钻，保留无作业权限岗位的原只读行数', () => {
  const keeper = cards()
  assert.equal(keeper.recon.value, 3)
  assert.equal(keeper.recon.path, '/recon?tab=docs&scope=mine&issues=1&unclosed=1')
  const finance = cards({ canReturn: false, reconScope: 'all', recon: { unclosed_issue_docs: 6 } })
  assert.equal(finance.recon.path, '/recon?tab=docs&scope=all&issues=1&unclosed=1')
  assert.equal(finance.recon.value, 6)
  assert.equal(finance.receive, undefined)
  assert.equal(finance.scrap.value, counts.scrap_pending)
  assert.equal(finance.scrap.path, undefined)
  const approver = cards({ canReturn: false, reconScope: '' })
  assert.equal(approver.recon.path, undefined)
  assert.equal(approver.recon.value, counts.recon_open)
  const user = cards({ ops: false, canReturn: false, reconScope: '' })
  assert.equal(Object.keys(user)[0], 'todos')
  assert.equal(user.recon, undefined)
  assert.equal(user.scrap, undefined)
})

test('作业汇总不可用时不误报零值，也不以旧报废行数或全量异常替代', () => {
  const result = cards({ disposal: null, recon: null })
  for (const key of ['returns', 'receive', 'recon']) assert.equal(result[key].value, undefined)
  assert.equal(cards({ disposal: { return_pending_events: 0 } }).returns.value, 0)
})
