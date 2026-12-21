import { test } from 'node:test'
import assert from 'node:assert/strict'
import { buildActionGroups, describeLineFlow } from '../src/ledgerFlow.js'

const drawer = { ledgerDrawer: true }
const line = {
  status: 'S2', signed: true, balance: 5, holder_id: 3,
  actions: { consume: true, return: true, scrap: true, transfer: true }
}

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
