import { test } from 'node:test'
import assert from 'node:assert/strict'
import { buildActionGroups, describeLineFlow, LEDGER_SCENARIOS } from '../src/ledgerFlow.js'
import { defaultDrawerTab, drawerTabs } from '../src/components/ledger/drawerTabs.js'

const drawer = { ledgerDrawer: true }
const line = {
  status: 'S2', signed: true, balance: 5, holder_id: 3,
  actions: { consume: true, return: true, scrap: true, transfer: true }
}

test('金蝶改量后，待签收行提示核对，保留经办人的撤绑入口', () => {
  const pending = { status: 'S0', signed: false, holder_id: 3, erp_approved: true,
    sign_mismatch: '数量异常（配单 6，当前 8）', actions: { sign: false } }
  const flow = describeLineFlow(pending, { id: 3 })
  assert.equal(flow.steps[1].status, 'error')
  assert.equal(flow.primaryAction, null)
  assert.equal(flow.detailGuide, pending.sign_mismatch)
  const keeper = describeLineFlow({ ...pending, actions: { unbind: true } }, { id: 4 })
  assert.equal(keeper.primaryAction.key, 'unbind')
})

test('勾选办理指引仅在台账出现，区分单行办理和多行统一去向', () => {
  const selection = LEDGER_SCENARIOS.filter(item => item.ledgerOnly)
  assert.deepEqual(selection.map(item => item.action), ['办理所选物料'])
  assert.match(selection[0].detail, /1 行.*单行/)
  assert.match(selection[0].detail, /多行.*状态须相同.*统一选择去向/)
})

test('普通行保留四个基础入口，部分退仓和实验挂起不打断快捷办理', () => {
  const basic = ['actions', 'quantity', 'timeline', 'archive']
  const keys = row => drawerTabs(row, false).map(t => t.key)
  assert.deepEqual(keys(line), basic)
  const partial = { ...line, returned: '1.25', return_pending: '1', lab_pending: [39], split_out: '2' }
  assert.equal(defaultDrawerTab(partial), 'actions')
  assert.deepEqual(keys(partial), ['actions', 'quantity', 'timeline', 'trace', 'returns', 'labs', 'archive'])
  assert.ok(keys({ ...line, parent_id: 8 }).includes('trace'))
  assert.ok(keys({ ...line, events: [{ etype: 'SPLIT_OUT', reversed: true }] }).includes('trace'))
})

test('S6 优先核销，S7 尚有实验时优先逐笔回填，全部回填后恢复普通入口', () => {
  const pending = { status: 'S6', balance: '0', lab_pending: [4, 9], actions: {} }
  assert.equal(defaultDrawerTab(pending), 'returns')
  assert.equal(drawerTabs(pending, false).find(t => t.key === 'labs').count, 2)
  assert.equal(defaultDrawerTab({ ...pending, status: 'S7' }), 'labs')
  const complete = { ...pending, status: 'S7', lab_pending: [] }
  assert.equal(defaultDrawerTab(complete), 'actions')
  assert.ok(!drawerTabs(complete, false).some(t => t.key === 'labs'))
})

test('金蝶查看权限和退库工作台入口独立，核销跳转携带领用行 ID', () => {
  const active = { ...line, erp_downstream_docs: [{ erp_line_id: 8 }] }
  assert.equal(drawerTabs(active, false).some(t => t.key === 'returns'), false)
  assert.equal(drawerTabs(active, true).some(t => t.key === 'returns'), true)
  const closed = { ...active, status: 'S6', id: 123, balance: 0, returned: 5, return_pending: 2, actions: {} }
  assert.equal(drawerTabs(closed, false).some(t => t.key === 'returns'), true)
  const flow = perm => describeLineFlow(closed, { id: 5 }, p => p === perm, drawer)
  assert.equal(flow('erp:view').primaryAction, null)
  assert.equal(flow('disposal:view').primaryAction.route, '/returns?view=pending&ledgerLine=123')
})

test('台账抽屉按业务分开良品退库、整件报废退仓与残料清零', () => {
  const [group, ...otherGroups] = buildActionGroups(line, drawer)
  assert.equal(group.title, '去向处理')
  assert.equal(new Set(group.items.map(item => item.key)).size, 4)
  assert.deepEqual(group.items.map(({ label, kind, key, scrapMode }) => [label, kind || key, scrapMode]), [
    ['使用 / 损耗', 'consume', undefined],
    ['良品退库', 'return', undefined],
    ['报废退仓', 'scrap', 'WHOLE'],
    ['残料清零', 'scrap', 'RESIDUE']
  ])
  assert.deepEqual(otherGroups, buildActionGroups(line).slice(1))
})

test('两个报废入口共用原报废权限，退库权限不能替代报废权限', () => {
  function choices(actions) {
    const groups = buildActionGroups({ ...line, actions }, drawer)
    return groups.find(group => group.key === 'consume_close')?.items.map(item => item.label) ?? []
  }
  assert.deepEqual(choices({ return: true }), ['良品退库'])
  assert.deepEqual(choices({ scrap: true }), ['报废退仓', '残料清零'])
  assert.deepEqual(choices({}), [])
})

test('电脑和手机完整详情仍使用原报废方式选择器，指引按各自的按钮名称展示', () => {
  const [group] = buildActionGroups(line)
  assert.equal(group.title, '消耗与清零')
  assert.deepEqual(group.items.map(item => item.label), ['使用 / 损耗', '退库', '报废'])
  const scrap = group.items.find(item => item.key === 'scrap')
  assert.equal(scrap.scrapMode, undefined)
  for (const status of ['S1', 'S3']) {
    const row = { ...line, status }
    const user = { id: 3 }
    const detail = describeLineFlow(row, user)
    const quick = describeLineFlow(row, user, undefined, drawer)
    assert.ok(detail.detailGuide.includes('「退库」'))
    assert.ok(quick.detailGuide.includes('「良品退库」'))
    assert.deepEqual(quick.primaryAction, detail.primaryAction)
  }
})
