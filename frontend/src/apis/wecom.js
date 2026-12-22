/** 企业微信通讯录同步与开通接口（独立域 API 封装，仅依赖基础传输层 api.js）。 */
import { api } from '../api'

export const getWeComStatus = () => api.get('/api/admin/wecom/status')

export const getWeComSyncScope = () => api.get('/api/admin/wecom/sync-scope')

export const saveWeComSyncScope = body => api.put('/api/admin/wecom/sync-scope', body)

export const syncWeComDepts = () => api.post('/api/admin/wecom/sync-depts')

export const syncWeComContacts = (payload = {}) => api.post('/api/admin/wecom/sync-contacts', payload)

export const getWeComDirectory = ({ includeInactive = false } = {}) =>
  api.get(`/api/admin/wecom/directory?include_inactive=${includeInactive}`)

export const provisionWeComMembers = body => api.post('/api/admin/wecom/provision', body)

export const confirmWeComBinding = body => api.post('/api/admin/wecom/confirm-binding', body)
