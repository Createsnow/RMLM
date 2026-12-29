import assert from 'node:assert/strict'
import test from 'node:test'
import { legacyHolders, personLabels, personOptions } from '../src/utils/personLabels.js'
import { receiptNotice } from '../src/components/warehouse/receiveResult.js'

test('同名按账号分开，重复工号或缺失工号以账号 ID 区分', () => {
  const users = [{ id: 1, name: '同名', emp_no: 'T101' }, { id: 2, name: '同名', emp_no: 'T102' }]
  assert.deepEqual([...personLabels(users).values()], ['同名 · T101', '同名 · T102'])
  users.push({ id: 3, name: '同名', emp_no: 'T101' }, { id: 4, name: '同名' })
  assert.deepEqual([...personLabels(users).values()], ['同名 · #1', '同名 · T102', '同名 · #3', '同名 · #4'])
})

test('旧链接按可见账号去重后才解析唯一持有人', () => {
  const first = { id: 10, name: '同名' }
  const second = { id: 20, name: '同名' }
  assert.equal(legacyHolders(personOptions([first, first]), '同名').length, 1)
  assert.equal(legacyHolders(personOptions([first, first, second]), '同名').length, 2)
  assert.deepEqual(legacyHolders(personOptions([first]), '旧名'), [])
})

test('单张与混合批次如实展示首次收货结果', () => {
  const first = { no: 'TL-1', already_received: true, received_by: '接任乙' }
  assert.equal(receiptNotice([{ no: 'TL-2' }]), '')
  assert.match(receiptNotice([first]), /TL-1 已由接任乙确认收货/)
  assert.match(receiptNotice([first, { no: 'TL-2' }]), /本次新收 1 张，已有 1 张收货/)
})
