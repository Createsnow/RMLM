import assert from 'node:assert/strict'
import test from 'node:test'
import { formatScopeSummary, syncSummary } from '../src/components/users/wecomTree.js'

const t = (key, params) => params ? { key, ...params } : key

test('网页配置覆盖默认范围，清空后能预览环境标签', () => {
  const scope = {
    effective_source: 'web', dept_ids: [10, 12], dept_names: { 10: '研发部' },
    include_children: true, env_tag_ids: [4, 5]
  }
  assert.equal(formatScopeSummary(scope, t), '研发部、#12 · wx.children')
  assert.equal(formatScopeSummary({ ...scope, include_children: false }, t), '研发部、#12 · wx.oneDept')
  assert.deepEqual(formatScopeSummary(scope, t, true), { key: 'wx.defaults', depts: '—', tags: '4, 5' })
})

test('环境部门和标签同时显示，均未指定时说明采用应用可见范围', () => {
  const scope = { effective_source: 'env', env_dept_ids: [10], env_tag_ids: [7] }
  assert.deepEqual(formatScopeSummary(scope, t), { key: 'wx.defaults', depts: '10', tags: '7' })
  assert.equal(formatScopeSummary({ effective_source: 'agent_scope' }, t), 'wx.visible')
})

test('空目录和资料零更新不遮蔽上级调整、停用与待清零', () => {
  const result = { scope_empty: true, checked: 5, manager_set: 1, deactivated: 2, blocked: 1, skipped: 1 }
  assert.deepEqual(syncSummary(result, t), {
    key: 'wx.summary', checked: 5, updated: 0, manager: 1, stopped: 2, blocked: 1, skipped: 1
  })
})
