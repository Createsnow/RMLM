import { test } from 'node:test'
import assert from 'node:assert/strict'
import {
  ambiguousLines, availableLines, buildCandidateOptions, conflictNotice, groupOptionsByDoc,
  lineImpact, mergeDocIntoOptions, multiReqLines, pairFor, reqMatchStats, restoreChecked,
  restoreManualRows, reviewPlan, safeMatches
} from '../src/components/issue/matching.js'
import { filterForRequest, issueGroups, issueProgress, issueStage } from '../src/components/issue/queue.js'
import { simulateAllocation } from '../src/disposalFlow.js'
import { visit } from '../src/tabList.js'
import { legacyWarehouseLocation, returnView } from '../src/components/warehouse/navigation.js'

const item = { id: 1, material_code: 'M1', material: '光缆', unit: '米', remaining_qty: '0.300', max_remaining_qty: '0.310' }
const req = { items: [item] }
const line = (id, qty) => ({ erp_line_id: id, req_item_id: item.id, material_code: item.material_code, qty })

test('待开单按经办阶段互斥分组，全部优先显示本人，保留组内业务顺序', () => {
  const rows = [
    { id: 1, issue_claimed_by_id: 20, has_lines: true },
    { id: 2, issue_claimed_by_id: null, has_lines: true },
    { id: 3, issue_claimed_by_id: 10, has_lines: true },
    { id: 4, issue_claimed_by_id: 10, has_lines: false },
    { id: 5, issue_claimed_by_id: null, has_lines: false },
    { id: 6, issue_claimed_by_id: 20, has_lines: false }
  ]
  const groups = issueGroups(rows, 10)
  assert.deepEqual(groups.全部.map(row => row.id), [3, 4, 2, 5, 1, 6])
  assert.deepEqual(groups.待接单, [rows[1], rows[4]])
  assert.deepEqual(groups.待配单, [rows[3]])
  assert.deepEqual(groups.待补单, [rows[2]])
  assert.equal(issueStage(rows[0], 10), '他人已接')
  assert.equal(filterForRequest(rows[0], 10), '全部')
})

test('开单进度区分整项开齐和只开部分数量', () => {
  const progress = { issued_item_count: 0, partial_item_count: 0, total_item_count: 3 }
  assert.equal(issueProgress(progress), '待开 3 项')
  assert.equal(issueProgress({ ...progress, partial_item_count: 1 }), '1 项部分开单')
  assert.equal(issueProgress({ ...progress, issued_item_count: 2 }), '已开齐 2/3 项')
})

test('接单、部分绑定、释放、重新接单和撤销最后一条绑定后都能定位当前申请', () => {
  const row = { issue_claimed_by_id: null, has_lines: false }
  for (const [owner, hasLines, stage] of [
    [null, false, '待接单'], [10, false, '待配单'], [10, true, '待补单'],
    [null, true, '待接单'], [10, true, '待补单'], [10, false, '待配单']
  ]) {
    row.issue_claimed_by_id = owner
    row.has_lines = hasLines
    assert.equal(filterForRequest(row, 10), stage)
    assert.deepEqual(issueGroups([row], 10)[stage], [row])
  }
})

test('选单和恢复手选仅保留有效单据的正数未绑行，未审核可先配单', () => {
  const doc = { erp_approved: false, lines: [
    { qty: '0.001' }, { qty: '0.000' }, { qty: '-1' }, { qty: '1', bound_line: { id: 3 } }
  ] }
  assert.deepEqual(availableLines(doc), [doc.lines[0]])
  assert.deepEqual(availableLines({ ...doc, erp_cancel_status: 'B' }), [])
})

test('按单号同步后分别复核主表与弹窗勾选，剔除开齐、已绑、作废或数量有变的行', () => {
  const row = { id: 10, material_code: 'M1', qty: '0.2' }
  const doc = { id: 8, no: 'LL-8', erp_approved: true, lines: [row] }
  const items = [item, { ...item, id: 2 }]
  const applied = [pairFor(doc, row, 1)]
  const chosen = [pairFor(doc, row, 2)]
  assert.deepEqual(restoreManualRows(applied, [doc], items), applied)
  assert.deepEqual(restoreManualRows(chosen, [doc], items), chosen)
  assert.deepEqual(restoreManualRows(chosen, [doc], [item, { ...items[1], issue_done: true }]), [])
  assert.deepEqual(restoreManualRows(chosen, [{ ...doc, erp_cancel_status: 'B' }], items), [])
  for (const change of [{ qty: '0.1' }, { bound_line: { id: 9 } }, { material_code: 'M2' }]) {
    assert.deepEqual(restoreManualRows(chosen, [{ ...doc, lines: [{ ...row, ...change }] }], items), [])
  }
})

test('多张出库单分批配齐，数量按千分位计算', () => {
  const rows = [line(10, '0.100'), line(11, '0.200')]
  assert.deepEqual(safeMatches(req, rows, ambiguousLines(rows)), rows)
  const result = reviewPlan(req, rows)
  assert.equal(result.error, '')
  assert.equal(result.finished, 1)
  assert.equal(result.totals.get(1), 300)
})

test('同一出库行匹配多个申请、同物料多明细、作废单均不预选', () => {
  const row = line(10, '0.2')
  assert.deepEqual(safeMatches(req, [row], ambiguousLines([row, { ...row, req_item_id: 2 }])), [])
  assert.deepEqual(safeMatches({ items: [item, { ...item, id: 2 }] }, [row], new Set()), [])
  const cancelled = { ...row, erp_cancel_status: 'B' }
  assert.deepEqual(safeMatches(req, [cancelled], new Set()), [])
  assert.ok(reviewPlan(req, [cancelled]).error)
  assert.ok(reviewPlan(req, [row, row]).error)
})

test('不接受旧配置的超开额度，逐项按待开数量限制单行及合计数量', () => {
  const extra = [line(10, '0.100'), line(11, '0.210')]
  assert.deepEqual(safeMatches(req, extra, new Set()), [])
  assert.match(reviewPlan(req, extra).error, /超过待开数量 0\.01 米/)
  assert.match(reviewPlan(req, [line(10, '0.301')]).error, /超过待开数量 0\.001 米/)
  const overflow = reviewPlan(req, [line(10, '0.300'), line(11, '0.001'), line(12, '0.002')])
  assert.match(overflow.error, /超过待开数量 0\.003 米/)
  assert.equal(overflow.totals.get(1), 303)
  assert.equal(overflow.finished, 0)
})

test('候选合计计入有歧义的行和之前勾选的行，超量时不按顺序截取', () => {
  const rows = [line(1, '0.2'), line(2, '0.15')]
  assert.deepEqual(safeMatches(req, rows, new Set([2])), [])
  const exact = [line(1, '0.1'), line(2, '0.2')]
  assert.deepEqual(safeMatches(req, exact, new Set([2])), [exact[0]])
  assert.deepEqual(safeMatches(req, exact, new Set(), [line(3, '0.001')]), [])
})

test('手工选单仅以同编码和有效数量配对，项目、备注可供核对且不影响分批', () => {
  const doc = { id: 5, no: 'LL-5', remark: 'REQ-OTHER', erp_approved: true }
  const row = { id: 10, qty: '0.2', material_code: 'M1', project_code: 'P-OTHER' }
  const pair = pairFor(doc, row, 1)
  assert.equal(pair.erp_project_code, 'P-OTHER')
  assert.equal(pair.erp_remark, 'REQ-OTHER')
  const result = reviewPlan({ ...req, project: 'P1', no: 'REQ-1' }, [pair])
  assert.equal(result.error, '')
  assert.equal(result.totals.get(1), 200)
  assert.equal(result.finished, 0)
  const mismatch = { ...pair, material_code: 'M2' }
  assert.match(reviewPlan(req, [mismatch]).error, /物料编码不符/)
  assert.deepEqual(safeMatches(req, [mismatch], new Set()), [])
  for (const qty of [0, -1, '0.0001', '0.1001', NaN, Infinity, null, '', true]) {
    const invalid = { ...pair, qty }
    assert.match(reviewPlan(req, [invalid]).error, /出库数量无效/)
    assert.deepEqual(safeMatches(req, [invalid], new Set()), [])
    assert.deepEqual(availableLines({ ...doc, lines: [{ ...row, qty }] }), [])
  }
})

test('同编码多项手选与其他物料分别核算，不能借用其他项的剩余额度', () => {
  const order = { items: [item, { ...item, id: 2, remaining_qty: '0.1' },
    { ...item, id: 3, material_code: 'M2', unit: '只', remaining_qty: '10' }] }
  const pairs = [
    line(10, '0.2'),
    { ...line(11, '0.1'), req_item_id: 2 },
    { ...line(12, '6'), req_item_id: 3, material_code: 'M2' },
    { ...line(13, '4'), req_item_id: 3, material_code: 'M2' }
  ]
  const result = reviewPlan(order, pairs)
  assert.equal(result.error, '')
  assert.equal(result.finished, 2)
  assert.deepEqual([...result.totals], [[1, 200], [2, 100], [3, 10000]])
  assert.match(reviewPlan(order, [...pairs, { ...line(14, '0.001'), req_item_id: 2 }]).error, /0\.001 米/)
  assert.match(reviewPlan(order, [...pairs, { ...line(15, '1'), req_item_id: 3, material_code: 'M2' }]).error, /1 只/)
})

test('切回出库时不重新勾选已取消的行，也不沿用失效或已变化的选项', () => {
  const rows = [10, 11, 12, 13, 14, 15].map(id => ({ ...line(id, '0.1'), erp_approved: true }))
  const current = [
    { ...rows[0], qty: '0.100' }, rows[1], { ...rows[2], qty: '0.2' },
    { ...rows[3], erp_cancel_status: 'B' }, { ...rows[4], erp_approved: false }
  ]
  assert.deepEqual(restoreChecked(rows.filter(r => r.erp_line_id !== 11), current), [current[0]])
})

test('退库优先匹配同源分录，再按时间分摊同源记录，跳过冲销记录', () => {
  const doc = { lines: [{ id: 1, material_code: 'M1', src_bill_no: 'LL1', src_entry_id: 3, unallocated_qty: '0.150' }] }
  const event = id => ({ event_id: id, material_code: 'M1', source_doc: 'LL1', rest: '0.100', created_at: '2026-12-01' })
  const events = [{ ...event(1), reversed: true }, event(5), event(4), { ...event(7), source_erp_entry_id: 3 }]
  const plan = simulateAllocation(doc, events)
  assert.equal(plan.eventPreviews[7].willAlloc, 0.1)
  assert.equal(plan.eventPreviews[4].willAlloc, 0.05)
  assert.equal(plan.eventPreviews[5].willAlloc, 0)
  assert.equal(plan.eventPreviews[1], undefined)
  assert.equal(plan.totalAllocQty, 0.15)
})

test('出库与退库独立缓存，切换收货列表不会重建页面', () => {
  const initial = visit([], { key: '/issue', fullPath: '/issue?req=9' })
  const next = visit(initial, { key: '/issue', fullPath: '/issue', reuseOnQuery: true })
  assert.equal(next[0].ver, initial[0].ver)
  assert.equal(next[0].fullPath, '/issue')
  const pending = visit(next, { key: '/returns', fullPath: '/returns' })
  const receive = visit(pending, { key: '/returns', fullPath: '/returns?view=receive', reuseOnQuery: true })
  assert.deepEqual(receive.map(t => t.key), ['/issue', '/returns'])
  assert.notEqual(receive[0].ver, receive[1].ver)
  assert.equal(receive[1].ver, pending[1].ver)
  assert.equal(receive[1].fullPath, '/returns?view=receive')
  const first = visit(next, { key: '/req/:id', fullPath: '/req/9' })
  const second = visit(first, { key: '/req/:id', fullPath: '/req/10' })
  assert.notEqual(second[1].ver, first[1].ver)
})

test('旧作业链接保留申请、单号与收货定位，默认入口兼容仅退库权限', () => {
  const resolve = (query, path = '/warehouse') => legacyWarehouseLocation({ path, query, hash: '' })
  assert.equal(resolve({}).path, '/issue')
  assert.equal(legacyWarehouseLocation({ path: '/warehouse', query: {} }, true).path, '/returns')
  assert.deepEqual(resolve({ tab: 'issue', req: '9' }), { path: '/issue', query: { req: '9' }, hash: '' })
  assert.deepEqual(resolve({ tab: 'issue', view: 'unbound', q: 'LL1' }).query, { view: 'unbound', q: 'LL1' })
  for (const path of ['/warehouse', '/dispose']) {
    assert.deepEqual(resolve({ tab: 'receive', doc: '5' }, path),
      { path: '/returns', query: { view: 'receive', doc: '5' }, hash: '' })
  }
  assert.equal(resolve({ tab: 'return', doc: '3' }).path, '/returns')
  assert.equal(resolve({ tab: 'return', view: 'receive' }).query.view, 'receive')
  assert.equal(resolve({}, '/scrap').path, '/returns')
})

test('仅有在管待收单据时默认打开待收货，用户指定的目标优先', () => {
  const onlyReceive = { pendingEvents: 0, pendingReceive: 2 }
  assert.equal(returnView({}, onlyReceive), 'receive')
  assert.equal(returnView({ view: 'pending' }, onlyReceive), 'pending')
  assert.equal(returnView({ doc: '5' }, onlyReceive), 'pending')
  assert.equal(returnView({ view: 'receive', doc: '5' }, { pendingEvents: 1 }), 'receive')
  assert.equal(returnView({}, { pendingEvents: 2, pendingReceive: 3 }), 'pending')
  assert.equal(returnView({}, { pendingEvents: 0, pendingReceive: 0 }), 'pending')
})

test('单/多物料对单/多单据候选去重、按单分组、左栏匹配单数统计与冲突提示', () => {
  const reqMulti = {
    items: [
      { id: 1, material_code: 'M1', material: '光缆', unit: '米', remaining_qty: '10' },
      { id: 2, material_code: 'M2', material: '跳线', unit: '根', remaining_qty: '5' }
    ]
  }
  const rows = [
    { req_id: 100, req_item_id: 1, erp_doc_id: 20, erp_doc_no: 'LL-20', erp_line_id: 201, erp_line_no: 2, material_code: 'M1', qty: '6', erp_approved: true },
    { req_id: 100, req_item_id: 1, erp_doc_id: 21, erp_doc_no: 'LL-21', erp_line_id: 211, erp_line_no: 1, material_code: 'M1', qty: '4', erp_approved: false },
    { req_id: 100, req_item_id: 2, erp_doc_id: 20, erp_doc_no: 'LL-20', erp_line_id: 202, erp_line_no: 1, material_code: 'M2', qty: '5', erp_approved: true }
  ]
  const amb = ambiguousLines(rows)
  const stats = reqMatchStats(reqMulti, rows, amb)
  assert.deepEqual(stats, { docCount: 2, lineCount: 3, safeCount: 3, needsReview: false })

  const options = buildCandidateOptions(reqMulti, rows, multiReqLines(rows))
  const grouped = groupOptionsByDoc(options)
  assert.deepEqual(grouped.map(d => d.erp_doc_no), ['LL-20', 'LL-21'])
  assert.deepEqual(grouped[0].lines.map(l => l.erp_line_no), [1, 2])
  assert.equal(conflictNotice(reqMulti, rows, amb, multiReqLines(rows)), '')

  // 同料号多项次：同一 erp_line_id 去重为 1 行候选，不误标为跨申请共享，提示人工指定项次
  const dupReq = {
    items: [
      { id: 11, material_code: 'M1', material: '线束', unit: '条', remaining_qty: '10' },
      { id: 12, material_code: 'M1', material: '线束', unit: '条', remaining_qty: '5' }
    ]
  }
  const dupRows = [
    { req_id: 200, req_item_id: 11, erp_doc_id: 30, erp_doc_no: 'LL-30', erp_line_id: 301, erp_line_no: 1, material_code: 'M1', qty: '10', erp_approved: true },
    { req_id: 200, req_item_id: 12, erp_doc_id: 30, erp_doc_no: 'LL-30', erp_line_id: 301, erp_line_no: 1, material_code: 'M1', qty: '10', erp_approved: true }
  ]
  const dupAmb = ambiguousLines(dupRows)
  const dupShared = multiReqLines(dupRows)
  assert.equal(dupShared.size, 0)
  const dupOpts = buildCandidateOptions(dupReq, dupRows, dupShared)
  assert.equal(dupOpts.length, 1)
  assert.equal(dupOpts[0].is_shared, false)
  assert.equal(reqMatchStats(dupReq, dupRows, dupAmb).needsReview, true)
  assert.match(conflictNotice(dupReq, dupRows, dupAmb, dupShared), /同料号多项次/)

  // 跨多张申请共享同一出库行：标记 is_shared 且给明确提示
  const crossRows = [
    { req_id: 300, req_item_id: 1, erp_doc_id: 40, erp_doc_no: 'LL-40', erp_line_id: 401, erp_line_no: 1, material_code: 'M1', qty: '5', erp_approved: true },
    { req_id: 301, req_item_id: 9, erp_doc_id: 40, erp_doc_no: 'LL-40', erp_line_id: 401, erp_line_no: 1, material_code: 'M1', qty: '5', erp_approved: true }
  ]
  const crossShared = multiReqLines(crossRows)
  assert.equal(crossShared.has(401), true)
  const crossOpts = buildCandidateOptions(reqMulti, [crossRows[0]], crossShared)
  assert.equal(crossOpts[0].is_shared, true)
  assert.match(conflictNotice(reqMulti, [crossRows[0]], ambiguousLines(crossRows), crossShared), /同时关联多份申请/)

  // 候选合计超量：保留全部单据候选供手工勾选，同时标记 needsReview 与超量提示
  const overRows = [
    { req_id: 100, req_item_id: 1, erp_doc_id: 50, erp_doc_no: 'LL-50', erp_line_id: 501, erp_line_no: 1, material_code: 'M1', qty: '7', erp_approved: true },
    { req_id: 100, req_item_id: 1, erp_doc_id: 51, erp_doc_no: 'LL-51', erp_line_id: 511, erp_line_no: 1, material_code: 'M1', qty: '6', erp_approved: true }
  ]
  const overStats = reqMatchStats(reqMulti, overRows, ambiguousLines(overRows))
  assert.deepEqual(overStats, { docCount: 2, lineCount: 2, safeCount: 0, needsReview: true })
  assert.match(conflictNotice(reqMulti, overRows, ambiguousLines(overRows), multiReqLines(overRows)), /超出待开数量/)
})

test('方案1-A 行级绑后状态预判（已凑齐/仍差/超量/勾后预判）与侧滑抽屉安全合单', () => {
  const order = {
    items: [
      { id: 1, material_code: 'M1', material: '模块', spec: '100G', unit: '只', qty: '12', issued_qty: '0', remaining_qty: '12' },
      { id: 2, material_code: 'M2', material: '电阻', spec: '10K', unit: '颗', qty: '20', issued_qty: '4', remaining_qty: '16' }
    ]
  }
  const doc1 = {
    id: 101, no: 'QTCK-01', doc_date: '2026-12-25', erp_approved: true, erp_doc_status_name: '已审核',
    lines: [
      { id: 1011, line_no: 1, material_code: 'M1', material: '模块', spec: '100G', unit: '只', qty: '8' },
      { id: 1012, line_no: 2, material_code: 'M2', material: '电阻', spec: '10K', unit: '颗', qty: '12' },
      { id: 1013, line_no: 3, material_code: 'M9', material: '无关料', spec: '', unit: '个', qty: '5' }
    ]
  }
  const doc2 = {
    id: 102, no: 'QTCK-02', doc_date: '2026-12-25', erp_approved: true, erp_doc_status_name: '已审核',
    lines: [
      { id: 1021, line_no: 1, material_code: 'M1', material: '模块', spec: '100G', unit: '只', qty: '4' },
      { id: 1022, line_no: 2, material_code: 'M2', material: '电阻', spec: '10K', unit: '颗', qty: '6' }
    ]
  }

  // 合入第一张单：忽略无关料 M9，2 条匹配行自动勾选
  const m1 = mergeDocIntoOptions(order, doc1, [], [])
  assert.equal(m1.addedCount, 2)
  assert.deepEqual(m1.options.map(r => r.erp_line_id), [1011, 1012])
  assert.deepEqual(m1.selected.map(r => r.erp_line_id), [1011, 1012])

  // 合入第二张单：M1(4只)恰好补齐自动勾选；M2(6颗)会超出剩余4颗，进入右表但不自动勾选
  const m2 = mergeDocIntoOptions(order, doc2, m1.options, m1.selected)
  assert.equal(m2.addedCount, 2)
  assert.deepEqual(m2.options.map(r => r.erp_line_id), [1011, 1012, 1021, 1022])
  assert.deepEqual(m2.selected.map(r => r.erp_line_id), [1011, 1012, 1021])

  // 重复合入同一张单不产生重复行
  const mDup = mergeDocIntoOptions(order, doc2, m2.options, m2.selected)
  assert.equal(mDup.addedCount, 0)
  assert.equal(mDup.options.length, 4)

  // 行级绑后状态预判
  const rev = reviewPlan(order, m2.selected)
  const selIds = new Set(m2.selected.map(r => r.erp_line_id))
  assert.equal(lineImpact(order, rev, selIds, m2.options[0]).text, '已凑齐')
  assert.equal(lineImpact(order, rev, selIds, m2.options[1]).text, '仍差 4')
  assert.equal(lineImpact(order, rev, selIds, m2.options[3]).text, '勾后超 2')

  // 强行勾选超量行后，两行 M2 均提示超 2
  const overSelected = [...m2.selected, m2.options[3]]
  const overRev = reviewPlan(order, overSelected)
  const overIds = new Set(overSelected.map(r => r.erp_line_id))
  assert.equal(lineImpact(order, overRev, overIds, m2.options[3]).text, '超 2')
  assert.equal(lineImpact(order, overRev, overIds, m2.options[3]).tone, 'bad')
})
