import assert from 'node:assert/strict'
import test from 'node:test'
import { personLabels, personOptions } from '../src/utils/personLabels.js'
import { receiptNotice } from '../src/components/warehouse/receiveResult.js'

test('同名按账号分开，重复工号或缺失工号以账号 ID 区分', () => {
  const users = [{ id: 1, name: '同名', emp_no: 'T101' }, { id: 2, name: '同名', emp_no: 'T102' }]
  assert.deepEqual([...personLabels(users).values()], ['同名 · T101', '同名 · T102'])
  users.push({ id: 3, name: '同名', emp_no: 'T101' }, { id: 4, name: '同名' })
  assert.deepEqual([...personLabels(users).values()], ['同名 · #1', '同名 · T102', '同名 · #3', '同名 · #4'])
})

test('持有人列表按账号去重，同名账号可按 ID 分别筛选', () => {
  const first = { id: 10, name: '同名' }
  const second = { id: 20, name: '同名' }
  assert.deepEqual(personOptions([first, first, second]), [
    { id: 10, name: '同名', label: '同名 · #10' },
    { id: 20, name: '同名', label: '同名 · #20' }
  ])
})

test('单张与混合批次如实展示首次收货结果', () => {
  const first = { no: 'TL-1', already_received: true, received_by: '接任乙' }
  assert.equal(receiptNotice([{ no: 'TL-2' }]), '')
  assert.match(receiptNotice([first]), /TL-1 已由接任乙确认收货/)
  assert.match(receiptNotice([first, { no: 'TL-2' }]), /本次新收 1 张，已有 1 张收货/)
})
