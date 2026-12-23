import { test } from 'node:test'
import assert from 'node:assert/strict'
import { materialSteps, timelineGroups, canReverseEvent } from '../src/components/ledger/lineTimeline.js'

test('完整详情只保留四个实物流转节点，已结案的实验待回填不会阻碍结案', () => {
  const base = { signed: true, status: 'S2', status_name: '使用中', balance: '32', unit: '件', lab_pending: [42] }
  const active = materialSteps(base)
  assert.deepEqual(active.map(step => step.title), ['开单绑定', '本人签收', '在制流转', '结案'])
  assert.equal(active[2].desc, '1 次实验待回填')
  const zero = { ...base, balance: '0' }
  assert.equal(materialSteps({ ...zero, status: 'S6' })[3].status, 'warning')
  assert.equal(materialSteps({ ...zero, status: 'S7' })[3].status, 'done')
  assert.equal(materialSteps({ ...base, status: 'VOID' })[3].status, 'error')
  assert.equal(materialSteps({ ...base, status: 'S0', signed: false, erp_approved: false })[1].status, 'error')
})

test('流水按新到旧保留所有记录，无截断，筛选不改变服务端数组顺序', () => {
  const events = Array.from({ length: 205 }, (_, i) => ({
    id: i + 1, etype: i ? 'CONSUME' : 'SIGN', photos: i % 100 ? [] : [i]
  }))
  const { groups } = timelineGroups({ events, lab_pending: [2, 205] })
  assert.deepEqual(groups.all.map(e => e.id), Array.from({ length: 205 }, (_, i) => 205 - i))
  assert.deepEqual(groups.labs.map(e => e.id), [205, 2])
  assert.deepEqual(groups.photos.map(e => e.id), [201, 101, 1])
  assert.deepEqual(groups.sign, [events[0]])
  assert.equal(groups.flow.length, 204)
  assert.equal(events[0].id, 1)
  assert.deepEqual(timelineGroups({ events: [] }).groups.all, [])
})

test('冲销相关展示两端，待复核和已冲销的原记录不可重复发起，驳回后仍可申请', () => {
  const original = { etype: 'RETURN', status: 'EFFECTIVE', id: 3 }
  for (const status of ['PENDING', 'EFFECTIVE', 'REJECTED']) {
    const event = { ...original, reversed: status === 'EFFECTIVE' }
    const reversal = { id: 4, etype: 'REVERSAL', status, reverses_id: 3 }
    const { groups, pendingReversals } = timelineGroups({ events: [event, reversal] })
    assert.deepEqual(groups.reversals, [reversal, event])
    assert.equal(canReverseEvent(event, pendingReversals), status === 'REJECTED')
    assert.equal(canReverseEvent(reversal, pendingReversals), false)
  }
})
