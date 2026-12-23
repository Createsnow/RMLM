import { test } from 'node:test'
import assert from 'node:assert/strict'
import { dashboardFlow } from '../src/dashboardFlow.js'

function flow(menus = [], perms = []) {
  return dashboardFlow(path => menus.includes(path), (...keys) => keys.some(key => perms.includes(key)))
}

test('普通申请人的七个入口按顺序进入本人业务、进度查询或汇总指标', () => {
  const steps = flow()
  assert.deepEqual(steps.map(s => [s.no, s.mine, s.path]), [
    [1, true, '/apply'],
    [2, false, '/reqs?scope=mine&status=PENDING'],
    [3, false, '/reqs?scope=mine&status=APPROVED'],
    [4, true, '/scan'],
    [5, true, '/ledger?scope=mine&status=active&from=dashboard'],
    [6, true, '/ledger?scope=mine&status=S6&from=dashboard'],
    [7, false, '/reports?tab=metrics']
  ])
  assert.ok(steps.every(s => s.name && s.dest && s.hint))
})

test('直属上级或代理人只要可见审核菜单，就能从第二步进入领用审核', () => {
  const steps = flow(['/approve'])
  assert.equal(steps[1].path, '/approve?tab=reqs')
  assert.equal(steps[1].mine, true)
  assert.equal(steps[2].mine, false)
})

test('配单和退库核销各自按对应菜单进入待处理列表', () => {
  const issue = flow(['/issue'])
  assert.equal(issue[2].path, '/issue?view=pending')
  assert.equal(issue[2].mine, true)
  assert.equal(issue[5].path, '/ledger?scope=mine&status=S6&from=dashboard')
  const returns = flow(['/returns'])
  assert.equal(returns[2].path, '/reqs?scope=mine&status=APPROVED')
  assert.equal(returns[5].path, '/returns?view=pending&from=dashboard')
  assert.equal(returns[5].mine, true)
})

test('第七步区分经手单据、全部单据和仅冲销，查看权限与办理职责分开判断', () => {
  for (const [perms, path, dest, mine] of [
    [['recon:view', 'recon:confirm'], '/recon?tab=docs', '我的经手单据', true],
    [['recon:view', 'recon:view_all', 'recon:close'], '/recon?tab=docs', '全部对账单据', true],
    [['recon:view'], '/recon?tab=docs', '我的经手单据', false],
    [['reversal:view'], '/recon?tab=reversals', '冲销复核', false]
  ]) {
    const step = flow(['/recon'], perms)[6]
    assert.deepEqual([step.path, step.dest, step.mine], [path, dest, mine])
  }
})
