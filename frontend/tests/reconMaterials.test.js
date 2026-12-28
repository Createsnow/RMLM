import { test } from 'node:test'
import assert from 'node:assert/strict'
import {
  buildReturnGroups, canExpandDoc, unlinkedMaterials, materialKey, materialLocation, checkTagType, linkTagType,
  relatedReturns, materialAction, hasPendingReturnWork, reconReturnsLocation, reconRowDoubleClickTarget
} from '../src/utils/reconMaterials.js'

test('主出库单只在有关联退库单时可展开，未退库物料仍可从汇总查看', () => {
  const materials = [{ material_id: 12, in_refs: [] }]
  for (const doc_type of ['LL', 'AB']) {
    const row = { id: 1, doc_type, materials, in_docs: [] }
    assert.equal(canExpandDoc(row), false)
    assert.equal(unlinkedMaterials(row).length, 1)
    assert.equal(canExpandDoc({ ...row, in_docs: [{ doc_id: 7 }] }), true)
  }
  assert.equal(canExpandDoc(null), false)
})

test('孤立退库单展开直接显示物料，空行或无效引用不产生空白展开区', () => {
  const row = { doc_type: 'TL', in_docs: [{ doc_id: 8 }] }
  assert.equal(canExpandDoc(row), false)
  assert.equal(canExpandDoc({ ...row, materials: [{ in_refs: [{ doc_id: 7 }] }] }), false)
  assert.equal(canExpandDoc({ ...row, materials: [{ in_refs: [{ doc_id: 8, line_no: 0 }] }] }), true)
})

test('按退库单原序分组，同一物料的多次退库逐条列示，按数值行号排序并保留原物料下标', () => {
  const in_docs = Object.freeze([{ doc_id: 8 }, { doc_id: 5 }, { doc_id: 2 }].map(Object.freeze))
  const first = { doc_id: 8, line_no: 10 }
  const second = { doc_id: 5, line_no: 1 }
  const third = { doc_id: 8, line_no: 2 }
  const cable = { material_id: 11, in_out_doc: true, in_refs: Object.freeze([first, second, third]) }
  const plug = { material_id: 12, in_out_doc: true, in_refs: [{ doc_id: 8, line_no: 3 }] }
  const row = { in_docs, materials: Object.freeze([cable, plug]) }
  const groups = buildReturnGroups(row)
  assert.deepEqual(groups.map(g => g.doc_id), [8, 5, 2])
  assert.deepEqual(groups[0].lines, [
    { material: cable, ref: third, index: 0 },
    { material: plug, ref: plug.in_refs[0], index: 1 },
    { material: cable, ref: first, index: 0 }
  ])
  assert.deepEqual(groups[1].lines, [{ material: cable, ref: second, index: 0 }])
  assert.deepEqual(groups[2].lines, [])
  assert.deepEqual(unlinkedMaterials(row), [])
  assert.equal(materialKey(cable, 0), materialKey({ ...cable, in_refs: [] }, 2))
})

test('跨单分摊使用后端提供的计入量、原行量、核销和待核销原值，不对小数做减法', () => {
  const doc = { doc_id: 7, qty: '0.501', allocated_qty: '0.3', unallocated_qty: '0.051' }
  const ref = { doc_id: 7, line_no: 1, qty: '0.301', doc_line_qty: '0.301', allocated_qty: '0.1', src_matched: true }
  const cross = { doc_id: 7, line_no: 2, qty: '0.2', doc_line_qty: '1.5', allocated_qty: '0.2', src_matched: false }
  const material = { material_id: 1, in_refs: [ref, cross], in_qty: '0.501', balance_qty: '4.999' }
  const [group] = buildReturnGroups({ in_docs: [doc], materials: [material] })
  assert.deepEqual(group, { ...doc, lines: [{ material, ref, index: 0 }, { material, ref: cross, index: 0 }] })
  assert.equal(group.lines[1].ref, cross)
  assert.equal(group.lines[0].material, material)
})

test('孤立退库单同编码多行分别定位，排序或重新加载不改变定位键', () => {
  const materials = [9, 2].map(line_no => ({
    material_id: 31, material_code: 'M-CABLE', in_out_doc: false, in_refs: [{ doc_id: 21, line_no }]
  }))
  const row = { doc_type: 'TL', in_docs: [{ doc_id: 21 }], materials }
  const [group] = buildReturnGroups(row)
  assert.deepEqual(group.lines.map(l => l.index), [1, 0])
  assert.deepEqual(unlinkedMaterials(row), [])
  const keys = materials.map(materialKey)
  assert.notEqual(keys[0], keys[1])
  assert.equal(materialKey({ ...materials[0] }, 1), keys[0])
  assert.equal(typeof keys[0], 'string')
})

test('未关联和引用失效的物料仍按原序展示，有有效引用的物料不重复列入', () => {
  const missing = { doc_id: 77, doc_no: 'TL8', line_no: 1 }
  const materials = [
    { material_id: 22, in_refs: [] },
    { material_id: 23, in_refs: [missing, { doc_id: '8', line_no: 3 }] },
    { material_id: 24, in_refs: [missing] },
    { material_id: 25 }
  ]
  const row = { materials, in_docs: [{ doc_id: 8, doc_no: 'TL8' }] }
  assert.deepEqual(buildReturnGroups(row)[0].lines.map(l => l.index), [1])
  assert.deepEqual(unlinkedMaterials(row), [0, 2, 3].map(index => ({ material: materials[index], index })))
  assert.deepEqual(unlinkedMaterials({ materials }), materials.map((material, index) => ({ material, index })))
  assert.deepEqual(buildReturnGroups({ materials }), [])
  assert.deepEqual(unlinkedMaterials(null), [])
  assert.deepEqual(buildReturnGroups(null), [])
})

test('物料详情用对账记录定位主单，范围和行号分别定位退库单及物料，切换汇总后清除退库行', () => {
  const item = { material: { material_id: 11, in_out_doc: true }, ref: { doc_id: 7, line_no: 3 }, index: 0 }
  assert.deepEqual(materialLocation(42, 7, item), {
    name: 'recon-materials', params: { id: 42 }, query: { scope: '7', material: 'm11', line: '3' }
  })
  assert.deepEqual(materialLocation(42, 'all', { ...item, ref: null }).query, { scope: 'all', material: 'm11' })
  assert.deepEqual(materialLocation(42, 'unlinked').query, { scope: 'unlinked' })
})

test('物料弹窗按当前分录定位，同一物料跨单、同单多行和缺失单头均保留原记录', () => {
  const in_docs = [{ doc_id: 8 }, { doc_id: 5 }]
  const material = { in_refs: [
    { doc_id: 5, line_no: 1, qty: '11' },
    { doc_id: '8', line_no: 2, qty: '5' },
    { doc_id: 8, line_no: 1, qty: '3' },
    { doc_id: 77, line_no: 1, qty: '2' }
  ] }
  const row = { in_docs, materials: [material] }
  const clicked = buildReturnGroups(row)[0].lines[1]
  const records = relatedReturns(row, clicked.material)
  assert.deepEqual(records.map(r => r.doc), [in_docs[1], in_docs[0], in_docs[0], undefined])
  assert.equal(records[1].ref, clicked.ref)
  assert.equal(records[1].ref.qty, '5')
  assert.deepEqual(relatedReturns(null, null), [])
})

test('物料弹窗和整单页按同一权限提供处理入口，孤立退库单核销定位到本单', () => {
  const doc = { doc_type: 'LL', erp_doc_no: 'LL8' }
  const orphan = { doc_type: 'TL', erp_doc_id: 9 }
  const can = perm => p => p === perm
  const mat = { status: 'UNALLOCATED', ledger_line_ids: [1] }
  assert.equal(materialAction(doc, mat, () => false), null)
  assert.deepEqual(materialAction(doc, mat, can('disposal:view')).to, { path: '/returns', query: { view: 'pending' } })
  assert.deepEqual(materialAction(orphan, mat, can('disposal:view')).to, { path: '/returns', query: { doc: 9 } })
  assert.deepEqual(materialAction(doc, { status: 'UNBOUND' }, can('issue:view')).to,
    { path: '/issue', query: { view: 'unbound', q: 'LL8' } })
  assert.deepEqual(materialAction(doc, { status: 'ERP_INVALID' }, can('erp:view')).to,
    { path: '/erp', query: { q: 'LL8' } })
  assert.equal(materialAction(doc, { ...mat, status: 'MATCHED' }, () => true), null)
})

test('物料核对与单对单核对使用各自的状态值和原有标签颜色', () => {
  assert.equal(checkTagType('MATCHED'), 'success')
  assert.equal(checkTagType('IN_USE'), 'primary')
  for (const status of ['UNBOUND', 'RETURN_NO_DOC', 'UNALLOCATED']) assert.equal(checkTagType(status), 'warning')
  assert.equal(checkTagType('QTY_MISMATCH'), 'danger')
  assert.equal(linkTagType('MATCH'), 'success')
  assert.equal(linkTagType('UNALLOCATED'), 'warning')
  assert.equal(linkTagType('SRC_MISSING'), 'danger')
})

test('对账行智能分流双击：按岗位权限与单据待办分流，关账复核员及无待核退库打开抽屉', () => {
  const permsOf = list => p => list.includes(p)
  const keeper = permsOf(['recon:view', 'disposal:view', 'issue:view', 'erp:view'])
  const finance = permsOf(['recon:view', 'recon:view_all', 'recon:close', 'erp:view'])

  // 1. 单申请待核退库：领料对账员跳退库核销并带 req/outDoc/doc，财务打开抽屉
  const retRow = {
    doc_type: 'LL', erp_doc_no: 'QTCK-0318', check_status: 'RETURN_NO_DOC',
    req_ids: [18], in_docs: [{ doc_id: 102, unallocated_qty: '23' }],
    materials: [{ status: 'RETURN_NO_DOC', reg_return_qty: '25', allocated_qty: '2' }]
  }
  assert.equal(hasPendingReturnWork(retRow), true)
  assert.deepEqual(reconRowDoubleClickTarget(retRow, keeper), {
    kind: 'route', target: 'returns',
    to: { path: '/returns', query: { view: 'pending', from: 'recon', req: '18', outDoc: 'QTCK-0318', doc: '102' } }
  })
  assert.deepEqual(reconRowDoubleClickTarget(retRow, finance), { kind: 'drawer' })

  // 2. 多申合单 + 源单不符但仍存在未核事件：多 req 逗号拼接，支持自动多选联核
  const multiRow = {
    doc_type: 'LL', erp_doc_no: 'QTCK-0411', check_status: 'SRC_MISMATCH',
    req_ids: [25, 29, 25], in_docs: [{ doc_id: 115, unallocated_qty: '10' }, { doc_id: 118, unallocated_qty: '0' }],
    materials: [{ status: 'SRC_MISMATCH', reg_return_qty: '12', allocated_qty: '0' }]
  }
  assert.deepEqual(reconReturnsLocation(multiRow), {
    path: '/returns', query: { view: 'pending', from: 'recon', req: '25,29', outDoc: 'QTCK-0411', doc: '115' }
  })
  assert.equal(reconRowDoubleClickTarget(multiRow, keeper).target, 'returns')

  // 3. 出库未绑定且无待核退库：有 issue:view + erp:view 分流至出库配单未绑定出库单，否则开抽屉
  const unboundRow = {
    doc_type: 'LL', erp_doc_no: 'QTCK-0440', check_status: 'UNBOUND',
    req_ids: [33], in_docs: [],
    materials: [{ status: 'UNBOUND', reg_return_qty: '0', allocated_qty: '0' }]
  }
  assert.equal(hasPendingReturnWork(unboundRow), false)
  assert.deepEqual(reconRowDoubleClickTarget(unboundRow, keeper), {
    kind: 'route', target: 'issue',
    to: { path: '/issue', query: { view: 'unbound', q: 'QTCK-0440' } }
  })
  assert.deepEqual(reconRowDoubleClickTarget(unboundRow, permsOf(['issue:view'])), { kind: 'drawer' })

  // 4. 已对平、在制、或已核平仅源单不符：队列无待核记录，统一打开右侧核对抽屉
  for (const row of [
    { doc_type: 'LL', erp_doc_no: 'QTCK-1', check_status: 'MATCHED', req_ids: [12], in_docs: [{ doc_id: 88, unallocated_qty: '0' }], materials: [{ status: 'MATCHED', reg_return_qty: '8', allocated_qty: '8' }] },
    { doc_type: 'LL', erp_doc_no: 'QTCK-2', check_status: 'IN_USE', req_ids: [8], in_docs: [], materials: [{ status: 'IN_USE', reg_return_qty: '0', allocated_qty: '0' }] },
    { doc_type: 'LL', erp_doc_no: 'QTCK-3', check_status: 'SRC_MISMATCH', req_ids: [21], in_docs: [{ doc_id: 97, unallocated_qty: '0' }], materials: [{ status: 'SRC_MISMATCH', reg_return_qty: '5', allocated_qty: '5' }] }
  ]) {
    assert.equal(hasPendingReturnWork(row), false)
    assert.deepEqual(reconRowDoubleClickTarget(row, keeper), { kind: 'drawer' })
  }

  // 5. 物料详情的「去退库核销」按钮在具备 req_ids 时携带申请单精准定位
  const act = materialAction(retRow, retRow.materials[0], keeper)
  assert.deepEqual(act.to, { path: '/returns', query: { view: 'pending', req: '18', outDoc: 'QTCK-0318', from: 'recon' } })
})
