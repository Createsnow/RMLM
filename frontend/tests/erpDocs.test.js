import { test } from 'node:test'
import assert from 'node:assert/strict'
import {
  activeErpFilterChips,
  canEditErpStatus,
  countActiveErpFacets,
  describeKingdeeStatus,
  describePlatformStatus,
  filtersFromErpQuery,
  intervalText,
  splitRemarkParts
} from '../src/erpDocs.js'

test('URL 查询参数解析兼容待办定位、精确单号、对账跳转与非法方向兜底', () => {
  assert.deepEqual(filtersFromErpQuery({ doc: '72' }), {
    docId: 72,
    docType: '',
    erpBillType: '',
    erpStatus: '',
    bizState: '',
    srcScope: '',
    period: '',
    exact: false,
    q: ''
  })

  assert.deepEqual(filtersFromErpQuery({ q: ' QTCK-001 ', exact: '1', biz_state: 'unbound' }), {
    docId: null,
    docType: '',
    erpBillType: '',
    erpStatus: '',
    bizState: 'UNBOUND',
    srcScope: '',
    period: '',
    exact: true,
    q: 'QTCK-001'
  })

  assert.equal(filtersFromErpQuery({ doc_type: 'tl', src_scope: 'history' }).srcScope, 'HISTORY')
  assert.equal(filtersFromErpQuery({ doc_type: 'LL', src_scope: 'HISTORY' }).srcScope, '')
  assert.equal(filtersFromErpQuery({ doc_type: 'INVALID' }).docType, '')
})

test('金蝶状态按作废优先、已审核绿、审核中/重审黄、创建/暂存灰展示', () => {
  assert.deepEqual(describeKingdeeStatus({ erp_doc_status: 'C', erp_cancel_status: 'B' }), {
    label: '已作废',
    tone: 'danger'
  })
  assert.deepEqual(describeKingdeeStatus({ erp_doc_status: 'C', erp_doc_status_name: '已审核', erp_cancel_status: 'A' }), {
    label: '已审核',
    tone: 'success'
  })
  assert.deepEqual(describeKingdeeStatus({ erp_doc_status: 'B', erp_cancel_status: 'A' }), {
    label: '审核中',
    tone: 'warning'
  })
  assert.deepEqual(describeKingdeeStatus({ erp_doc_status: 'A', erp_cancel_status: 'A' }), {
    label: '创建',
    tone: 'muted'
  })
  assert.deepEqual(describeKingdeeStatus({}), { label: '—', tone: 'none' })
})

test('中台状态聚合出库绑定、退库核销与对账异常，并生成悬浮明细', () => {
  const boundAll = describePlatformStatus({
    doc_type: 'LL',
    lines: [{ id: 1 }, { id: 2 }],
    bound_line_count: 2,
    recon_state: 'CLOSED',
    open_diff_count: 0
  })
  assert.equal(boundAll.label, '已绑齐 2/2')
  assert.equal(boundAll.tone, 'success')
  assert.ok(boundAll.detailLines.includes('对账状态：已关账'))

  const pendingClose = describePlatformStatus({
    doc_type: 'LL',
    lines: [{ id: 1 }],
    bound_line_count: 1,
    recon_state: 'CONFIRMED',
    open_diff_count: 0
  })
  assert.ok(pendingClose.detailLines.includes('对账状态：待关账复核'))

  const partial = describePlatformStatus({
    doc_type: 'LL',
    lines: [{ id: 1 }, { id: 2 }],
    bound_line_count: 1,
    open_diff_count: 0
  })
  assert.equal(partial.label, '已绑 1/2')
  assert.equal(partial.tone, 'warning')

  const unbound = describePlatformStatus({
    doc_type: 'LL',
    lines: [{ id: 1 }],
    bound_line_count: 0,
    recon_in_scope: false,
    open_diff_count: 0
  })
  assert.equal(unbound.label, '未绑定')
  assert.equal(unbound.tone, 'muted')
  assert.ok(unbound.detailLines.includes('对账范围：未纳入对账'))

  const diffDoc = describePlatformStatus({
    doc_type: 'LL',
    lines: [{ id: 1 }],
    bound_line_count: 1,
    open_diff_count: 1,
    recon_check_status_name: '单据反审核'
  })
  assert.equal(diffDoc.label, '单据反审核')
  assert.equal(diffDoc.tone, 'danger')

  const tlPending = describePlatformStatus({
    doc_type: 'TL',
    lines: [{ id: 1 }],
    history_source_only: false,
    allocated_qty: '1',
    unallocated_qty: '2',
    total_qty: '3',
    received: false,
    erp_approved: true
  })
  assert.equal(tlPending.label, '待核 2')
  assert.equal(tlPending.tone, 'warning')
  assert.ok(tlPending.detailLines.includes('实物收货：待收实物'))

  const tlHistory = describePlatformStatus({
    doc_type: 'TL',
    lines: [{ id: 1 }],
    history_source_only: true,
    in_history_baseline: true,
    unallocated_qty: '5'
  })
  assert.equal(tlHistory.label, '免核销')
  assert.equal(tlHistory.tone, 'muted')
  assert.ok(tlHistory.detailLines.includes('来源归属：历史基线（免核销）'))
})

test('备注拆分准确识别多个中台申请号且不破坏原文本', () => {
  assert.deepEqual(splitRemarkParts('领用 REQ-20261226-0018 及 REQ-20261227-0021 测试'), [
    { text: '领用 ', isReq: false },
    { text: 'REQ-20261226-0018', isReq: true },
    { text: ' 及 ', isReq: false },
    { text: 'REQ-20261227-0021', isReq: true },
    { text: ' 测试', isReq: false }
  ])
  assert.deepEqual(splitRemarkParts(''), [])
})

test('仅非关账月份的手工或导入单据允许修改金蝶状态', () => {
  assert.equal(canEditErpStatus({ source: 'MANUAL', period_closed: false }, true), true)
  assert.equal(canEditErpStatus({ source: 'IMPORT', period_closed: false }, true), true)
  assert.equal(canEditErpStatus({ source: 'API', period_closed: false }, true), false)
  assert.equal(canEditErpStatus({ source: 'API_REF', period_closed: false }, true), false)
  assert.equal(canEditErpStatus({ source: 'MANUAL', period_closed: true }, true), false)
  assert.equal(canEditErpStatus({ source: 'MANUAL', period_closed: false }, false), false)
})

test('筛选计数、激活条件标签与同步间隔文案准确', () => {
  const f = {
    docId: 9,
    docType: 'TL',
    erpBillType: '研发退料其他入库单',
    erpStatus: 'CANCELLED',
    bizState: 'UNALLOC',
    srcScope: 'MANAGED',
    period: '2026-12'
  }
  assert.equal(countActiveErpFacets(f), 5)
  const chips = activeErpFilterChips(f)
  assert.deepEqual(chips.map(c => c.key), ['docId', 'erpBillType', 'erpStatus', 'bizState', 'srcScope', 'period'])
  assert.equal(chips.find(c => c.key === 'erpStatus').label, '金蝶状态 已作废')
  assert.equal(intervalText(15), '15 分钟')
  assert.equal(intervalText(120), '2 小时')
})
