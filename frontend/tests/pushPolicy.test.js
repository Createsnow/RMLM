import test from 'node:test'
import assert from 'node:assert/strict'
import { describeChanges } from '../src/components/pushPolicy.js'

const status = {
  catalog: [{ code: 'APPROVE', name: '领料申请待审核' }],
  recon: { options: { diff_kinds: [{ code: 'MAT_MISMATCH', name: '物料编码不符' }], roles: [] } }
}
test('保存影响逐项列出开关、接收岗位、重点差异和抄送人', () => {
  const original = { kinds: { APPROVE: true }, claim_roles: ['USER'], diff_kinds: [], extra_user_ids: [] }
  assert.deepEqual(describeChanges(original, original, status, []), [])
  const updated = { kinds: { APPROVE: false }, claim_roles: [], diff_kinds: ['MAT_MISMATCH'], extra_user_ids: [4, 5] }
  const changes = describeChanges(original, updated, status, [{ id: 4, name: '甲', username: 'A' }])
  assert.deepEqual(changes[0], { field: '领料申请待审核', before: '开启', after: '关闭' })
  assert.match(changes[1].before, /全员默认岗/)
  assert.equal(changes[2].after, '物料编码不符')
  assert.equal(changes[3].after, '甲（A）、账号 #5')
})
