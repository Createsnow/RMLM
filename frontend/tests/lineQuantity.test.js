import { test } from 'node:test'
import assert from 'node:assert/strict'
import {
  eventTitle, quantityKey, quantitySourceKey, quantitySources, traceRows
} from '../src/components/ledger/lineQuantity.js'

const effective = (etype, fields) => ({ etype, status: 'EFFECTIVE', ...fields })

test('区分正常耗用、损耗、残料清零、拆出及两种退仓，保留业务去向字典名称', () => {
  for (const [event, key, title] of [
    [effective('CONSUME', { dest: 'D02' }), 'consumed', '可靠性实验'],
    [effective('CONSUME', { is_loss: true }), 'loss', '损耗'],
    [effective('CONSUME', { is_loss: true, scrap_mode: 'RESIDUE' }), 'loss', '残料清零'],
    [effective('SPLIT_OUT'), 'split_out', '拆分换码'],
    [effective('RETURN'), 'returned', '良品退库'],
    [effective('SCRAP', { scrap_mode: 'WHOLE', etype_name: '报废退库' }), 'scrapped', '报废退仓']
  ]) {
    assert.equal(quantityKey(event), key)
    assert.equal(eventTitle(event), title)
  }
  assert.equal(eventTitle(effective('CONSUME', { dest: 'D02' }), () => 'D02 实验验证'), '实验验证')
})

test('签收与子行拆入只解释初始量。仅有实物扣减的有效事件进入结存来源', () => {
  for (const type of ['SIGN', 'SPLIT_IN']) {
    assert.equal(quantityKey(effective(type)), '')
    assert.equal(quantitySourceKey(effective(type)), 'qty')
  }
  for (const type of ['TRANSFER_OK', 'HOLD', 'MOVE', 'CONCLUSION', 'REVERSAL']) {
    assert.equal(quantitySourceKey(effective(type)), '')
  }
  const events = [
    effective('SIGN', { id: 1 }),
    effective('CONSUME', { id: 2, reversed: true }),
    effective('REVERSAL', { id: 3, reverses_id: 2 }),
    effective('CONSUME', { id: 4 }),
    { etype: 'REVERSAL', status: 'PENDING', id: 5, reverses_id: 4 },
    effective('RETURN', { id: 6 }),
    { etype: 'RETURN', status: 'REJECTED', id: 7 }
  ]
  assert.deepEqual(quantitySources(events, 'balance').sources.map(e => e.id), [6, 4])
  assert.deepEqual(quantitySources(events, 'consumed'), { sources: [events[3]], reversed: [events[1]] })
  assert.deepEqual(quantitySources(events, 'qty').sources, [events[0]])
  assert.equal(events[0].id, 1)
})

test('拆出时码与子行当前码分别展示，不按相同数量猜测换码后的子行', () => {
  const split = effective('SPLIT_OUT', {
    id: 21, code: 'old',
    extra: { children: ['child-1', 'child-2'], pieces: ['2', '2'], new_code: 'new' }
  })
  const records = traceRows({
    codes: [
      { code: 'old', layer: 1, qty_init: '10', source: 'WMS', state: 'B4' },
      { code: 'new', layer: 2, qty_init: '6', parent_code: 'old', state: 'B3' }
    ],
    children: [{ id: 13, code: 'child-1', qty: '2' }, { id: 14, code: 'changed', qty: '2' }],
    events: [effective('SIGN', { code: 'old' }), split]
  })
  assert.deepEqual(records.map(row => row.code), ['old', 'child-1', 'child-2', 'new', 'changed'])
  assert.equal(records[0].splits[0], split)
  assert.equal(records[1].child.id, 13)
  assert.equal(records[2].child, undefined)
  assert.equal(records[2].parent_code, 'old')
  assert.equal(records[3].origin, split)
  assert.equal(records[4].child.id, 14)
  assert.equal(records[4].parent_code, undefined)
})

test('保留已冲销的拆出码、已作废子行与无物料码的待签收状态', () => {
  const records = traceRows({
    codes: [{ code: 'original', layer: 1, state: 'B4' }],
    children: [{ code: 'void', id: 3, qty: '1', voided: true }],
    events: [effective('SPLIT_OUT', { code: 'original', reversed: true, extra: { children: ['void'] } })]
  })
  assert.equal(records[1].child.voided, true)
  assert.equal(records[1].origin.reversed, true)
  assert.equal(records[1].qty_init, '1')
  assert.deepEqual(traceRows({ codes: [], events: [], children: [] }), [])
})
