import { test } from 'node:test'
import assert from 'node:assert/strict'
import { buildActionGroups, describeLineFlow, LEDGER_SCENARIOS } from '../src/ledgerFlow.js'
import { defaultDrawerTab, drawerTabs } from '../src/components/ledger/drawerTabs.js'
import { buildFlowNodes, drawerTodoCount, labDeadline } from '../src/components/ledger/drawerFlow.js'

const drawer = { ledgerDrawer: true }
const line = {
  status: 'S2', status_name: '使用中', signed: true, qty: '10', balance: '5', unit: '米', holder: '陈工', holder_id: 3,
  actions: { consume: true, return: true, scrap: true, transfer: true }
}

test('金蝶改量后，待签收行提示核对，保留经办人的撤绑入口', () => {
  const pending = {
    status: 'S0', signed: false, holder_id: 3, erp_approved: true,
    sign_mismatch: '数量异常（配单 6，当前 8）', actions: { sign: false }
  }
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

test('抽屉固定保留流向办理与流转记录两个页签，并准确汇总待办与流向步数', () => {
  const partial = {
    ...line, returned: '1.25', return_pending: '1', scrap_pending: '0',
    lab_pending: [39], split_out: '2', events: [{ id: 1 }, { id: 2 }]
  }
  assert.equal(defaultDrawerTab(partial), 'actions')
  const tabs = drawerTabs(partial)
  assert.deepEqual(tabs.map(t => t.key), ['actions', 'timeline'])
  assert.equal(tabs[0].todo, 2) // 1 待回填实验 + 1 退库待核销
  assert.equal(tabs[1].count, 3) // 1 开单源头 + 2 历史事件
  assert.equal(tabs[1].labPending, 1)

  const closed = { ...line, status: 'S7', balance: '0', lab_pending: [], events: [{ id: 1 }] }
  assert.equal(defaultDrawerTab(closed), 'actions')
  assert.equal(drawerTodoCount(closed), 0)
  assert.equal(drawerTabs(closed)[1].labPending, 0)
})

test('核销跳转携带领用行 ID 且权限独立于金蝶查看权限', () => {
  const closed = { ...line, status: 'S6', id: 123, balance: 0, returned: 5, return_pending: 2, actions: {} }
  const flow = perm => describeLineFlow(closed, { id: 5 }, p => p === perm, drawer)
  assert.equal(flow('erp:view').primaryAction, null)
  assert.equal(flow('disposal:view').primaryAction.route, '/returns?view=pending&ledgerLine=123')
})

test('F3 有向流向链记录每一步（含不扣量暂存/转交与冲销恢复），精准推演结存并常驻当前节点', () => {
  const fullLine = {
    ...line,
    qty: '100', balance: '60',
    erp_doc_no: 'QTCK-20261201-008', erp_line_no: 2, erp_approved: true,
    lab_pending: [106],
    events: [
      { id: 101, etype: 'SIGN', status: 'EFFECTIVE', qty: '100', created_at: '2026-12-02 09:00:00', operator: '陈工' },
      { id: 102, etype: 'CONSUME', status: 'EFFECTIVE', qty: '10', is_loss: true, loss_reason: 'L1', reversed: true, created_at: '2026-12-03 10:00:00', operator: '陈工' },
      { id: 103, etype: 'REVERSAL', status: 'EFFECTIVE', reverses_id: 102, qty: '0', created_at: '2026-12-04 11:00:00', operator: '财务' },
      { id: 104, etype: 'HOLD', status: 'EFFECTIVE', qty: '0', location: 'WIP-A03', created_at: '2026-12-05 12:00:00', operator: '陈工' },
      { id: 105, etype: 'TRANSFER_OK', status: 'EFFECTIVE', qty: '0', to_user: '林工', created_at: '2026-12-06 13:00:00', operator: '林工' },
      { id: 106, etype: 'CONSUME', status: 'EFFECTIVE', qty: '40', dest: 'D02', created_at: '2026-12-07 14:00:00', operator: '林工' }
    ]
  }
  const nodes = buildFlowNodes(fullLine)
  assert.deepEqual(
    nodes.map(n => n.key),
    ['bind', 'ev:101', 'ev:102', 'ev:103', 'ev:104', 'ev:105', 'ev:106', 'now', 'future:close']
  )
  // 校验逐笔结存推演：签收100 → 损耗90 → 冲销回加100 → 暂存100 → 转交100 → D02耗用60
  const evNodes = nodes.filter(n => n.kind === 'event')
  assert.deepEqual(evNodes.map(n => n.afterBal), ['100', '90', '100', '100', '100', '60'])
  assert.equal(evNodes[2].delta, '+10')
  assert.equal(evNodes[3].delta, '不扣量')
  assert.equal(evNodes[5].isLabPending, true)
  const nowNode = nodes.find(n => n.isNow)
  assert.equal(nowNode.key, 'now')
  assert.equal(nowNode.balText, '存 60')
  assert.equal(labDeadline('2026-12-07 14:00:00'), '2027-01-06 14:00')
})

test('S0 待签收与 S7 已结案（含待补实验）正确构建当前节点与后续节点', () => {
  const s0Nodes = buildFlowNodes({
    status: 'S0', signed: false, qty: '12', balance: '12', unit: '套', holder: '陈工',
    erp_doc_no: 'QTCK-01', erp_line_no: 1, erp_approved: true, events: []
  })
  assert.deepEqual(s0Nodes.map(n => n.key), ['bind', 'now', 'future:flow', 'future:close'])
  assert.equal(s0Nodes[1].title, '待本人签收')

  const s7Nodes = buildFlowNodes({
    status: 'S7', signed: true, qty: '10', balance: '0', unit: 'pcs', holder: '陈工',
    lab_pending: [502],
    events: [
      { id: 501, etype: 'SIGN', status: 'EFFECTIVE', qty: '10', created_at: '2026-12-02 09:00:00', operator: '陈工' },
      { id: 502, etype: 'CONSUME', status: 'EFFECTIVE', qty: '10', dest: 'D02', created_at: '2026-12-05 10:30:00', operator: '陈工' }
    ]
  })
  assert.equal(s7Nodes.some(n => n.isFuture), false)
  assert.equal(s7Nodes.at(-1).isNow, true)
  assert.match(s7Nodes.at(-1).title, /待补实验结论/)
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
