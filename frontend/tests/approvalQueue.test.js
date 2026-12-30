import { test } from 'node:test'
import assert from 'node:assert/strict'
import { setImmediate } from 'node:timers/promises'
import { ref } from 'vue'
import { useApprovalQueue } from '../src/useApprovalQueue.js'

const assigned = { id: 1, can_approve: true }
const other = { id: 2, can_approve: false }
const reviewed = { id: 3, can_approve: false }
const history = '/api/requisitions?scope=approved_by_me'
const mine = ['/api/requisitions?scope=approve', '/api/line-requests', history]
const manage = ['/api/requisitions?scope=manage', '/api/line-requests?scope=manage', history]

test('管理员默认仅见获派申请，显示全部时保留单据审核资格，失去管理岗后立即退回个人范围', async () => {
  const admin = ref(true)
  const calls = []
  const queue = useApprovalQueue(async url => {
    calls.push(url)
    return url === history ? [reviewed] : [assigned, other]
  }, () => admin.value)
  await queue.load()
  assert.deepEqual(calls.splice(0), mine)
  assert.deepEqual(queue.reqs.value, [assigned])
  assert.deepEqual(queue.lineReqs.value, [assigned])
  assert.deepEqual(queue.reviewedReqs.value, [reviewed])

  queue.showAll.value = true
  await setImmediate()
  assert.deepEqual(calls.splice(0), manage)
  assert.deepEqual(queue.reqs.value, [assigned, other])
  assert.deepEqual(queue.lineReqs.value, [assigned, other])
  assert.deepEqual(queue.reviewedReqs.value, [reviewed])

  admin.value = false
  assert.equal(queue.showAll.value, false)
  assert.deepEqual(queue.reqs.value, [])
  assert.deepEqual(queue.lineReqs.value, [])
  await setImmediate()
  assert.deepEqual(calls, mine)
  assert.deepEqual(queue.reqs.value, [assigned])
  assert.deepEqual(queue.lineReqs.value, [assigned])
})

test('关闭显示全部后，迟到的管理请求不能覆盖个人待审列表', async () => {
  let finish
  const slow = new Promise(resolve => { finish = resolve })
  const queue = useApprovalQueue(async url => {
    if (url === history) return [reviewed]
    return url.endsWith('scope=manage') ? slow : [assigned]
  }, () => true)
  queue.showAll.value = true
  assert.equal(queue.loading.value, true)
  queue.showAll.value = false
  await setImmediate()
  assert.equal(queue.loading.value, false)
  finish([other])
  await setImmediate()
  assert.deepEqual(queue.reqs.value, [assigned])
  assert.deepEqual(queue.lineReqs.value, [assigned])
})
