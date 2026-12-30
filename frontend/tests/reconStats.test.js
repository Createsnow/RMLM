import { test } from 'node:test'
import assert from 'node:assert/strict'
import { reconStatItems } from '../src/utils/reconStats.js'
import { canReviewReversal, canSelfReviewReversal } from '../src/reviewIdentity.js'

const emptySum = {
  docs: 0,
  matched_docs: 0,
  in_use_docs: 0,
  issue_docs: 0,
  unclosed_issue_docs: 0,
  pending_confirm: 0,
  pending_close: 0,
  closed_docs: 0,
  unclaimed_docs: 0,
  pending_reversals: 0
}

test('全零空态输出 5 格并统一使用弱化灰，避免零值红绿冲突', () => {
  const items = reconStatItems({ sum: emptySum, canViewReversals: true, canClose: true })
  assert.deepEqual(items.map(i => i.label), ['对账单据', '未关账异常', '待对账', '待关账复核', '待复核冲销'])
  assert.deepEqual(items.map(i => i.valClass), ['muted-v', 'muted-v', 'muted-v', 'muted-v', 'muted-v'])
  assert.deepEqual(items.map(i => i.tone), ['', '', '', '', ''])
  assert.equal(items[0].active, true)
  assert.equal(items.filter(i => i.active).length, 1)
  assert.equal(items[2].subLink, null)
  assert.equal(items[4].tag, null)
})

test('未关账异常固定按 unclosed_issue_docs 统计，已关账历史异常不再亮红灯', () => {
  const closedOnly = {
    ...emptySum,
    docs: 10,
    matched_docs: 7,
    in_use_docs: 0,
    issue_docs: 3,
    unclosed_issue_docs: 0,
    closed_docs: 10
  }
  const items = reconStatItems({ sum: closedOnly, canViewReversals: true, canClose: true })
  const issues = items.find(i => i.key === 'issues')
  assert.equal(issues.value, 0)
  assert.equal(issues.valClass, 'muted-v')
  assert.equal(issues.tone, '')
  assert.match(issues.note, /另有 3 张已关账/)

  const withOpen = reconStatItems({
    sum: { ...closedOnly, unclosed_issue_docs: 2, closed_docs: 8, pending_confirm: 2 },
    canViewReversals: true,
    canClose: true,
    stateFilter: 'UNCLOSED',
    onlyIssues: true
  })
  const openIssues = withOpen.find(i => i.key === 'issues')
  assert.equal(openIssues.value, 2)
  assert.equal(openIssues.valClass, 'bad')
  assert.equal(openIssues.tone, 'danger')
  assert.equal(openIssues.active, true)
  assert.match(openIssues.note, /另有 1 张已关账/)
  assert.equal(withOpen.filter(i => i.active).length, 1)
})

test('领料对账员视角下公共池待认领提供独立可点副链，进入公共池后隐藏重复副链', () => {
  const sum = { ...emptySum, docs: 3, pending_confirm: 0, pending_close: 2, closed_docs: 1, unclaimed_docs: 2, pending_reversals: 1 }
  const mine = reconStatItems({ sum, canViewReversals: true, canClose: false, scope: 'mine' })
  const pending = mine.find(i => i.key === 'pending')
  const confirmed = mine.find(i => i.key === 'confirmed')
  const rev = mine.find(i => i.key === 'reversals')

  assert.equal(pending.value, 0)
  assert.deepEqual(pending.subLink?.action, { type: 'unclaimed' })
  assert.equal(pending.subLink?.label, '待认领 2')
  // 非关账复核员不给待关账复核加暖色背景，冲销提示由关账复核员处理
  assert.equal(confirmed.tone, '')
  assert.match(rev.note, /关账复核员处理/)
  assert.equal(rev.tag?.text, '月结门禁')

  const inPool = reconStatItems({ sum, canViewReversals: true, canClose: false, scope: 'unclaimed' })
  assert.equal(inPool.find(i => i.key === 'pending').subLink, null)
})

test('冲销需关账复核权限和服务端许可，允许复核本人发起的待复核记录', () => {
  const row = { status: 'PENDING', can_review: true, operator_id: 5 }
  assert.equal(canReviewReversal(row, true), true)
  assert.equal(canSelfReviewReversal(row, true, 5), true)
  assert.equal(canSelfReviewReversal(row, true, 6), false)
  assert.equal(canReviewReversal(row, false), false)
  assert.equal(canSelfReviewReversal(row, false, 5), false)
  assert.equal(canReviewReversal({ ...row, can_review: false }, true), false)
  assert.equal(canReviewReversal({ ...row, status: 'EFFECTIVE' }, true), false)
  assert.equal(canReviewReversal({ status: 'PENDING', operator_id: 5 }, true), false)
  const rev = reconStatItems({ sum: emptySum, canViewReversals: true, canClose: true })
    .find(i => i.key === 'reversals')
  assert.match(rev.note, /可复核本人发起/)
})

test('各卡片高亮状态互斥，存在核对结论下拉或仅看全部异常时不误高亮', () => {
  const base = { sum: { ...emptySum, docs: 5, pending_confirm: 2, unclosed_issue_docs: 1 }, canViewReversals: true, canClose: true }
  const pendingWithIssues = reconStatItems({ ...base, stateFilter: 'PENDING', onlyIssues: true })
  assert.equal(pendingWithIssues.filter(i => i.active).length, 0)

  const withCheckStatus = reconStatItems({ ...base, stateFilter: 'PENDING', checkStatusFilter: 'UNBOUND' })
  assert.equal(withCheckStatus.filter(i => i.active).length, 0)

  const revTab = reconStatItems({ ...base, tab: 'reversals' })
  assert.deepEqual(revTab.filter(i => i.active).map(i => i.key), ['reversals'])

  const noRevPerm = reconStatItems({ ...base, canViewReversals: false })
  assert.equal(noRevPerm.length, 4)
})
