import { test } from 'node:test'
import assert from 'node:assert/strict'
import { groupLedgerRows, isLedgerDueSoon, ledgerGroupPage, ledgerCodeLabel, matchesLedgerSearch } from '../src/ledgerGroups.js'

test('临期组头与台账筛选共用今天至第七天的口径', () => {
  for (const days of [0, 7]) assert.ok(isLedgerDueSoon({ status: 'S2', days_to_due: days }))
  for (const days of [-1, 8, null]) assert.equal(isLedgerDueSoon({ status: 'S2', days_to_due: days }), false)
  for (const status of ['S5', 'S6', 'S7', 'VOID']) assert.equal(isLedgerDueSoon({ status, days_to_due: 1 }), false)
})

test('按首条命中行排列申请，保留同物料多条码及拆分行的顺序和原对象', () => {
  const rows = Object.freeze([
    { id: 12, requisition_id: 9, material_code: 'M1', code: 'A', level: 2, parent_id: 10 },
    { id: 13, requisition_id: 3, material_code: 'M1', code: 'B' },
    { id: 10, requisition_id: 9, material_code: 'M1', code: 'C', level: 1 },
    { id: 11, requisition_id: 9, material_code: 'M1', code: 'D', level: 1 },
    { id: 14, requisition_id: 3, material_code: 'M2', code: 'E' }
  ].map(Object.freeze))
  const groups = groupLedgerRows(rows)
  assert.deepEqual(groups.map(g => g.rows.map(r => r.id)), [[12, 10, 11], [13, 14]])
  assert.equal(groups[0].rows[0], rows[0])
  const [filtered] = groupLedgerRows([rows[0]])
  assert.equal(filtered.key, groups[0].key)
  assert.deepEqual(filtered.rows, [rows[0]])
})

test('申请 ID 优先，缺 ID 时用申请号，均缺失则独立展示每条领用行', () => {
  const rows = [
    { id: 1, requisition_id: 7, requisition_no: null },
    { id: 2, requisition_id: 7, requisition_no: 'REQ-A' },
    { id: 3, requisition_id: 8, requisition_no: 'REQ-A' },
    { id: 4, requisition_no: 'REQ-B' },
    { id: 5, requisition_no: ' REQ-B ' },
    { id: 7, requisition_id: null, requisition_no: ' ' },
    { id: 8 },
    {}, {}
  ]
  const groups = groupLedgerRows(rows)
  assert.deepEqual(groups.map(g => g.rows.length), [2, 1, 2, 1, 1, 1, 1])
  assert.equal(new Set(groups.map(g => g.key)).size, groups.length)
  assert.ok(groups.every(g => typeof g.key === 'string'))
  assert.deepEqual(groupLedgerRows([]), [])
})

test('先分组再分页，跨页位置出现的同申请行也随整组展示', () => {
  const groups = groupLedgerRows([3, 1, 2, 3, 3].map((requisition_id, id) => ({ id, requisition_id })))
  const first = ledgerGroupPage(groups, 1, 2)
  const last = ledgerGroupPage(groups, 2, 2)
  assert.deepEqual(first.map(g => g.rows.map(r => r.id)), [[0, 3, 4], [1]])
  assert.deepEqual(last.map(g => g.rows.map(r => r.id)), [[2]])
  assert.deepEqual([...first, ...last], groups)
  assert.deepEqual(ledgerGroupPage(groups, 3, 2), [])
  assert.deepEqual(ledgerGroupPage([], 1, 20), [])
})

test('行码名称取自后端类型，未知类型不猜测码前缀', () => {
  assert.equal(ledgerCodeLabel({ code_kind: 'WMS', code: 'RM00000001' }), '仓储条码')
  assert.equal(ledgerCodeLabel({ code_kind: 'RM' }), '系统临时码')
  assert.equal(ledgerCodeLabel({ code_kind: 'LINE' }), '签收前行号')
  assert.equal(ledgerCodeLabel({ code_kind: 'OTHER' }), '行码')
  assert.equal(ledgerCodeLabel({}), '行码')
})

test('物料编码、行码与原有检索字段均支持忽略大小写及首尾空白的子串查找', () => {
  for (const field of [
    'material_code', 'code', 'material', 'spec', 'project', 'project_name',
    'customer_code', 'holder', 'requisition_no', 'erp_doc_no', 'location'
  ]) {
    assert.ok(matchesLedgerSearch({ [field]: '研发-AbC-02' }, '  aBc-0 '), field)
  }
  assert.ok(matchesLedgerSearch({ holder: '王晓明' }, '晓明'))
  assert.ok(matchesLedgerSearch({}, '   '))
  assert.ok(matchesLedgerSearch({}, null))
  assert.equal(matchesLedgerSearch({ code: null }, 'null'), false)
  assert.equal(matchesLedgerSearch({}, 'undefined'), false)
  assert.equal(matchesLedgerSearch({ material_code: 'M-1', code: 'RM00001' }, 'M-2'), false)
})
