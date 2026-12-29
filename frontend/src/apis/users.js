/** 用户与角色管理接口（独立域 API 封装，仅依赖基础传输层 api.js）。 */
import { api } from '../api'

export const listUsers = ({ q = '', includeInactive = false } = {}) =>
  api.get(`/api/users?q=${encodeURIComponent(q)}&include_inactive=${includeInactive}`)

export const listAllUsers = () => api.get('/api/users')

export const listRoles = () => api.get('/api/roles')

export const getMe = () => api.get('/api/auth/me')

export const createUser = body => api.post('/api/users', body)

export const updateUser = (id, body) => api.put(`/api/users/${id}`, body)

export const setUserActive = (id, active) => api.post(`/api/users/${id}/active`, { active })

export const deleteUser = id => api.del(`/api/users/${id}`)

export const batchDeleteUsers = ids => api.post('/api/users/batch-delete', { ids })

export const batchUpdateUserRoles = (ids, roles) => api.post('/api/users/batch-roles', { ids, roles })

export const getUserClearance = id => api.get(`/api/users/${id}/clearance`)

export const getHandoverPreview = ids => api.post('/api/users/handover-preview', { ids })
