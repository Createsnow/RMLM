/** 领料申请、审核、专员接单/退单与错绑撤绑接口封装。 */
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

export const claimIssueRequisition = id => api.post(`/api/requisitions/${id}/issue-claim`)

export const releaseIssueRequisition = id => api.post(`/api/requisitions/${id}/issue-release`)

export const returnRequisition = (id, reason) => api.post(`/api/requisitions/${id}/return`, { reason })

export const unbindErpLine = (lineId, reason = '') => api.post(`/api/erp/unbind/${lineId}`, { reason })
