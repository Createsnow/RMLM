import test from 'node:test'
import assert from 'node:assert/strict'
import { isSupervision, todoLink } from '../src/todoLink.js'

test('二三级督办只打开个人待办，审批升级仍定位到申请', () => {
  for (const t of [
    { is_notice: true, level: 2, kind: 'JOB_FAIL', ref_id: null },
    { is_notice: true, level: 1, kind: 'NOTICE', title: '【三级挂账】系统告警', ref_id: null }
  ]) {
    assert.equal(isSupervision(t), true)
    const path = '/todos?from=dashboard&scope=mine&supervision=1&kind=' + t.kind
    assert.equal(todoLink(t), path)
    assert.equal(todoLink(t, true), '/m' + path)
  }
  const approval = { is_notice: false, level: 2, kind: 'APPROVE', ref_type: 'req', ref_id: 72 }
  assert.equal(isSupervision(approval), false)
  assert.equal(todoLink(approval), '/req/72')
})

test('待办和业务对象编号不同，落点带上具体业务对象', () => {
  for (const [kind, ref_type, path] of [
    ['RETURN_DOC', 'event', '/returns?view=pending&event=72'],
    ['ERP_UNBOUND', 'erpline', '/issue?view=unbound&line=72'],
    ['ERP_UNPOSTED', 'erpdoc', '/erp?doc=72'],
    ['LINE_APPROVE', 'event', '/approve?event=72'],
    ['REVERSAL_REVIEW', 'event', '/recon?tab=reversals&event=72'],
    ['TRANSFER_ASSIGN', 'event', '/ledger?ext=1&event=72'],
    ['DICT_APPROVE', 'dictchange', '/dicts?change=72'],
    ['OFFBOARD', 'user', '/team?user=72'],
    ['RECON', 'docrecon', '/recon?tab=docs&record=72'],
    ['ISSUE', 'req', '/issue?req=72'],
    ['APPROVE', 'req', '/req/72'],
    ['SIGN', 'line', '/line/72'],
    ['TRANSFER_CONFIRM', 'event', '/todos?transfer=72']
  ]) {
    const todo = { kind, ref_type, id: 999, ref_id: 72 }
    assert.equal(todoLink(todo), path)
    const mobile = ['LINE_APPROVE', 'APPROVE', 'SIGN', 'TRANSFER_CONFIRM'].includes(kind)
    assert.equal(todoLink(todo, true), mobile ? '/m' + path : path)
  }
})

test('关账按账期定位，缺失或无效引用不能误开业务对象', () => {
  assert.equal(todoLink({ ref_type: 'period', ref_id: 202602 }), '/recon?tab=close&period=2026-02')
  assert.equal(todoLink({ ref_type: 'period', ref_id: 202613 }), '/recon?tab=close')
  for (const ref_id of [null, undefined, 0, -1, 1.2, '2e2', true, [42], '42&tab=other']) {
    assert.equal(todoLink({ kind: 'RETURN_DOC', ref_type: 'event', id: 999, ref_id }), null)
  }
})
