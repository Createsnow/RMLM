import test from 'node:test'
import assert from 'node:assert/strict'
import { canOpenDoc, comparisonData, comparisonTotals, comparisonUnit, detailIssues, explainMaterial, hasComparison,
  isIssue, issueRef, materialMark, missingReturnLines, pairRows, qtyDiff, qtySum, quantityChecks, returnCheck,
  returnEntries, returnWarning, sourceLabel } from '../src/utils/reconCompare.js'

const matched = { status: 'MATCHED', in_out_doc: true, out_line_nos: [3], in_refs: [] }
const ref = { doc_id: 15, doc_no: 'TL15', line_no: 2, qty: '12', allocated_qty: '8', doc_line_qty: '12', src_matched: true }
const issue = {
  ...matched, status: 'UNALLOCATED', unit: '件', out_qty: '80', bound_qty: '80',
  reg_return_qty: '26', allocated_qty: '26', in_qty: '30',
  in_refs: [ref, { ...ref, doc_id: 8, doc_no: 'TL08', line_no: 1, qty: '18', allocated_qty: '18', doc_line_qty: '18' }]
}

test('按接口十进制精度展示差额，缺失或无效数量不作为零', () => {
  assert.equal(qtyDiff('0.30', '0.100'), '0.2')
  assert.equal(qtyDiff(0, '0.0001'), '-0.0001')
  assert.equal(qtyDiff('45', '45.000'), '0')
  assert.equal(qtyDiff('9007199254740993.1250', '1.125'), '9007199254740992')
  assert.equal(qtySum(['-0.10', 0.3, 0.8]), '1')
  assert.equal(qtySum(['0.1', 0.2]), '0.3')
  assert.equal(qtySum(['20', undefined]), null)
  assert.equal(qtyDiff('0', null), null)
  assert.equal(qtyDiff('0', ''), null)
})

test('列表合计按物料及本单计入量汇总，多次退库与跨单分摊不重复计量', () => {
  const other = { ...matched, unit: '件 ', out_qty: '3.1', consumed_qty: '1.6',
    in_qty: '1.5', allocated_qty: '1.5', in_refs: [{ ...ref, qty: '1.5', doc_line_qty: '10' }] }
  const row = { materials: [{ ...issue, consumed_qty: '0.1' }, other] }
  assert.deepEqual(comparisonTotals(comparisonData(row, false).items), {
    unit: '件', outgoing: '83.1', consumed: '1.7', incoming: '31.5', allocated: '27.5', diff: '4'
  })
  other.unit = '箱'
  assert.equal(comparisonTotals(comparisonData(row, false).items), null)
  assert.equal(comparisonTotals(comparisonData(row, true).items).incoming, '30')
  assert.equal(comparisonTotals([{ material: matched }]), null)
  assert.equal(comparisonTotals([{ material: { ...issue, allocated_qty: null } }]).diff, null)
})

test('两种视图按筛选后的可见物料判断单位，缺单位时逐行显示', () => {
  const row = { materials: [issue, { ...matched, unit: '箱' }] }
  assert.equal(comparisonUnit(comparisonData(row, false).items), '')
  assert.equal(comparisonUnit(comparisonData(row, true).items), '件')
  assert.equal(comparisonUnit([{ material: issue }, { material: matched }]), '')
  assert.equal(comparisonUnit([{ material: { ...issue, unit: ' 件 ' } }]), '件')
  assert.equal(comparisonUnit([]), '')
})

test('逐行对照按出库物料分组，退库按单头和行号排序，切换汇总不重复出库或跨单分摊量', () => {
  const split = { ...ref, line_no: 1, qty: '0.11', allocated_qty: '0.1', doc_line_qty: '8', src_matched: false }
  const row = {
    materials: [matched, { ...issue, in_refs: [...issue.in_refs, split], in_qty: '30.11', allocated_qty: '26.1' }],
    in_docs: [{ doc_id: 8 }, { doc_id: 15 }]
  }
  const { items, groups } = comparisonData(row, true)
  const pairs = pairRows(items, groups, false)
  assert.equal(pairs.length, 1)
  assert.equal(pairs[0].material, row.materials[1])
  assert.equal(pairs[0].index, 1)
  assert.equal(pairs[0].count, 3)
  assert.deepEqual(pairs[0].lines.map(l => l.delta), ['0', '0.01', '4'])
  assert.equal(pairs[0].lines[1].line, groups[1].lines[0])
  assert.equal(pairs[0].lines[1].ref, split)
  assert.equal(pairs[0].lines[1].doc, groups[1])
  const [summary] = pairRows(items, groups, true)
  assert.equal(summary.count, 3)
  assert.deepEqual(summary.lines, [{ qty: '30.11', allocated: '26.1', delta: '4.01' }])
})

test('缺单头保留快照且不关联同号单据，无退库物料依然有一行可核对', () => {
  const missing = { ...ref, doc_id: 99, allocated_qty: null }
  const row = {
    materials: [matched, { ...issue, in_refs: [missing, ref] }],
    in_docs: [{ doc_id: 15, doc_no: ref.doc_no }]
  }
  const { items, groups } = comparisonData(row, false)
  const [empty, pair] = pairRows(items, groups, false)
  assert.equal(empty.count, 0)
  assert.deepEqual(empty.lines, [{}])
  assert.equal(pair.count, 2)
  assert.equal(pair.lines[0].ref, ref)
  assert.equal(pair.lines[1].ref, missing)
  assert.equal(pair.lines[1].doc, undefined)
  assert.equal(pair.lines[1].delta, null)
  assert.equal(missingReturnLines(items, groups)[0].ref, missing)
  assert.equal(returnEntries(items, groups)[1].ref, missing)
  assert.deepEqual(returnEntries([items[0]], groups), [])
  assert.equal(pairRows(items, groups, true)[1].count, 2)
})

test('右侧详情只跳到有单头且能定位的异常原行，保留原物料序号', () => {
  const row = {
    materials: [matched, { ...issue, in_refs: [] }, { ...issue, in_refs: [{ ...ref, doc_id: 99 }] }, issue],
    in_docs: [{ doc_id: '15' }, { doc_id: 8 }]
  }
  for (const filtered of [false, true]) {
    const data = comparisonData(row, filtered)
    const entries = detailIssues(data)
    assert.equal(entries.length, 1)
    assert.equal(entries[0].line.index, 3)
    assert.equal(entries[0].line.ref, ref)
    assert.equal(entries[0].doc, data.groups[0])
  }
})

test('在制且无退库仍能核对，孤立退库沿用原有分录', () => {
  const material = { ...matched, status: 'IN_USE' }
  assert.equal(isIssue(material), false)
  assert.equal(canOpenDoc({ doc_type: 'LL', materials: [material] }), true)
  assert.equal(canOpenDoc({ doc_type: 'AB', materials: [material] }), true)
  assert.equal(canOpenDoc({ doc_type: 'LL', materials: [] }), false)
  const orphan = { doc_type: 'TL', materials: [issue], in_docs: [{ doc_id: 15 }] }
  assert.equal(hasComparison(orphan), false)
  assert.equal(canOpenDoc(orphan), true)
})

test('按物料筛查保留多次退库、原索引、单据完整汇总和原始行对象', () => {
  const row = {
    materials: [{ ...matched, in_refs: [{ ...ref, line_no: 1 }] }, issue, matched],
    in_docs: [{ doc_id: 15, qty: '20' }, { doc_id: 8 }, { doc_id: 9 }]
  }
  const { groups, items } = comparisonData(row, true)
  assert.deepEqual(items.map(item => item.index), [1])
  assert.deepEqual(groups.map(doc => doc.doc_id), [15, 8])
  assert.equal(groups[0].lines.length, 1)
  assert.equal(groups[0].lines[0].ref, ref)
  assert.equal(groups[0].lines[0].index, 1)
  assert.equal(groups[0].qty, '20')
  assert.equal(comparisonData(row, false).groups[0].lines.length, 2)
  assert.equal(comparisonData({ materials: [matched] }, true).items.length, 1)
})

test('按出库与绑定、登记与核销、计入与核销分别核对，提示指向差异分录', () => {
  assert.deepEqual(quantityChecks(issue).map(p => p.diff), ['0', '0', '4'])
  assert.match(explainMaterial(issue), /TL15 第 2 行计入 12 件，核销 8 件，相差 4 件/)
  assert.equal(sourceLabel(issue, ref), '出库行 3')
  assert.equal(sourceLabel({ ...issue, out_line_nos: [3, 5] }, ref), '同料合计')
  assert.equal(sourceLabel({ ...issue, in_out_doc: false }, ref), '无同料行')
})

test('跨单原行量 30 只计入 10，数量一致时仍保留来源异常', () => {
  const cross = { ...ref, src_matched: false, src_bill_no: 'LL99', doc_line_qty: '30', qty: '10', allocated_qty: '10' }
  const m = { ...issue, status: 'SRC_MISMATCH', reg_return_qty: '10', in_qty: '10', allocated_qty: '10', in_refs: [cross] }
  assert.equal(isIssue(m), true)
  assert.equal(sourceLabel(m, cross), '跨单分摊')
  assert.equal(sourceLabel(m, { ...cross, src_bill_no: null }), '缺源单')
  assert.deepEqual(quantityChecks(m).map(p => p.diff), ['0', '0', '0'])
  assert.match(explainMaterial(m), /LL99/)
  assert.match(explainMaterial(m), /原行 30 件，计入 10 件，核销 10 件/)
  assert.equal(returnWarning(m, cross), '源单不符')
  assert.doesNotMatch(explainMaterial(m), /相差/)
})

test('物料标记按主单原序生成，超过 Z 继续编号，筛选不重排', () => {
  assert.deepEqual([0, 1, 25, 26, 27, 51, 52, 701, 702].map(materialMark),
    ['A', 'B', 'Z', 'AA', 'AB', 'AZ', 'BA', 'ZZ', 'AAA'])
  const row = { materials: [issue, matched, { ...issue, in_refs: [] }], in_docs: [{ doc_id: 15 }] }
  const { items, groups } = comparisonData(row, true)
  assert.deepEqual(items.map(item => materialMark(item.index)), ['A', 'C'])
  assert.equal(materialMark(groups[0].lines[0].index), 'A')
})

test('查看异常行定位原始分录，优先未审核、来源、数量，缺数据不视为已平', () => {
  const ok = issue.in_refs[1]
  const cross = { ...ok, src_matched: false, src_bill_no: 'LL99' }
  const invalid = { ...ok, erp_approved: false }
  assert.equal(issueRef({ ...issue, in_refs: [ok, ref, cross, invalid] }), invalid)
  assert.equal(issueRef({ ...issue, in_refs: [ok, ref, cross] }), cross)
  assert.equal(issueRef({ ...issue, in_refs: [ok, ref] }), ref)
  assert.equal(issueRef({ ...issue, in_refs: [ok] }), undefined)
  assert.equal(returnWarning(issue, ok), '')
  assert.equal(returnWarning(issue, ref), '差 4 件')
  assert.equal(returnWarning(issue, { ...ref, qty: '8.0001' }), '差 0.0001 件')
  assert.equal(returnWarning(issue, { ...ref, allocated_qty: null }), '待核实')
  assert.equal(returnWarning(issue, { ...cross, src_bill_no: '' }), '缺源单')
  assert.equal(returnWarning(issue, invalid), '未审/作废')
  assert.equal(returnWarning({ ...issue, mat_ok: false }, ok), '编码不符')
  assert.deepEqual(returnCheck({ ...issue, mat_ok: false }, cross), { label: '物料异常', warning: '编码不符' })
  assert.deepEqual(returnCheck(issue, ref), { label: '数量差异', warning: '差 4 件' })
})
