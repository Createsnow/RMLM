import { test } from 'node:test'
import assert from 'node:assert/strict'
import { signableLines, selectedLines, matchBarcode, scannedQty } from '../src/scanBatch.js'

const doc = { no: 'QTCK01', erp_approved: true }
const cable = { line_no: 1, material_code: 'M-CABLE', material: '光缆' }
const first = { id: 21, can_sign: true, qty: '2.125', unit: '米', holder_id: 7 }
const second = { ...first, id: 12, qty: '10' }
const third = { ...first, id: 9, qty: '5', unit: '个' }
const result = {
  kind: 'doc', doc,
  rows: [
    { ...cable, qty: '12.125', lines: [first, { ...second, can_sign: false }] },
    { ...cable, line_no: 2, lines: [second] },
    { line_no: 3, material_code: 'M-MPO', material: '连接器', lines: [third] }
  ]
}
const lines = signableLines(result)
const barcode = { material_code: 'M-CABLE', qty: '10' }

test('只允许已审核有效单据进入勾选，扫码结果缺失时清空选择范围', () => {
  for (const res of [null, { ...result, kind: 'wms' }, { ...result, doc: {} },
    { ...result, doc: { ...doc, erp_approved: false } }]) {
    assert.deepEqual(signableLines(res), [])
  }
})

test('只取可签领用行，保留单据内顺序、实际领用数量和单位，同一 ID 只保留首次出现的可签行', () => {
  const rows = [...result.rows, { ...cable, line_no: 4, lines: [first] }]
  assert.deepEqual(signableLines({ ...result, rows }), [
    { ...first, ...cable },
    { ...second, ...cable, line_no: 2 },
    { ...third, line_no: 3, material_code: 'M-MPO', material: '连接器' }
  ])
  assert.equal(first.line_no, undefined)
})

test('三选二按原单顺序返回，忽略重复、失效的勾选和刷新后已签的行', () => {
  const ids = [third.id, 404, first.id, third.id]
  assert.deepEqual(selectedLines(lines, ids), [lines[0], lines[2]])
  assert.deepEqual(selectedLines(lines.slice(1), ids), [lines[2]])
  assert.deepEqual(selectedLines(lines, []), [])
})

test('条码只匹配选中行，有出库单号和行号时都必须一致', () => {
  const chosen = selectedLines(lines, [first.id, third.id])
  assert.deepEqual(matchBarcode(chosen, doc.no, barcode), { line: lines[0] })
  assert.deepEqual(matchBarcode(chosen, doc.no, { ...barcode, out_doc_no: 'QTCK02' }), { error: 'wrongDoc' })
  assert.deepEqual(matchBarcode(chosen, doc.no, { ...barcode, out_line_no: 2 }), { error: 'unmatched' })
  assert.deepEqual(matchBarcode(chosen, doc.no, { ...barcode, out_line_no: 3 }), { error: 'unmatched' })
  assert.deepEqual(matchBarcode(chosen, doc.no, { material_code: 'OTHER' }), { error: 'unmatched' })
})

test('同物料多个候选不能按数量分配，出库行号唯一匹配时才归入对应行', () => {
  assert.deepEqual(matchBarcode(lines, doc.no, { ...barcode, out_line_no: null }), { error: 'ambiguous' })
  const exact = { ...barcode, out_doc_no: doc.no, out_line_no: 2 }
  assert.deepEqual(matchBarcode(lines, doc.no, exact), { line: lines[1] })
  assert.deepEqual(matchBarcode([...lines, { ...lines[1], id: 88 }], doc.no, exact), { error: 'ambiguous' })
})

test('已扫数量按领用行分开累计，精确到千分位，移除条码后重新计算', () => {
  const codes = [
    { lineId: first.id, qty: '0.100' }, { lineId: second.id, qty: '8.001' },
    { lineId: first.id, qty: 0.2 }, { lineId: first.id, qty: '0.005' }
  ]
  assert.equal(scannedQty(codes, first.id), 0.305)
  assert.equal(scannedQty(codes.slice(0, -1), first.id), 0.3)
  assert.equal(scannedQty(codes, second.id), 8.001)
  assert.equal(scannedQty(codes, third.id), 0)
})
