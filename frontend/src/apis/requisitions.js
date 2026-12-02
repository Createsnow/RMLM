/** 领料申请与审核接口（独立域 API 封装，仅依赖基础传输层 api.js）。 */
import { api } from '../api'

export const listRequisitions = ({ scope = 'mine', status = '', q = '' } = {}) => {
  const params = new URLSearchParams({ scope })
  if (status) params.set('status', status)
  if (q) params.set('q', q)
  return api.get(`/api/requisitions?${params.toString()}`)
}

export const getRequisition = id => api.get(`/api/requisitions/${id}`)

export const createRequisition = body => api.post('/api/requisitions', body)

export const updateRequisition = (id, body) => api.put(`/api/requisitions/${id}`, body)

export const deleteRequisition = id => api.del(`/api/requisitions/${id}`)

export const batchDeleteRequisitions = ids => api.post('/api/requisitions/batch-delete', { ids })

export const decideRequisition = (id, body) => api.post(`/api/requisitions/${id}/decide`, body)

export const cancelRequisition = id => api.post(`/api/requisitions/${id}/cancel`)
