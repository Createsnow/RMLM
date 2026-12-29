/** 领料申请、审核、专员接单/退单与 ERP 多单绑定/撤绑接口封装。 */
import { api } from '../api'

export const listRequisitions = ({ scope = 'mine', status = '', q = '', pending_only = false } = {}) => {
  const params = new URLSearchParams({ scope })
  if (pending_only) params.set('pending_only', 'true')
  if (status) params.set('status', status)
  if (q) params.set('q', q)
  return api.get(`/api/requisitions?${params.toString()}`)
}

export const getRequisition = id => api.get(`/api/requisitions/${id}`)

export const createRequisition = body => api.post('/api/requisitions', body)

export const updateRequisition = (id, body) => api.put(`/api/requisitions/${id}`, body)

export const deleteRequisition = id => api.del(`/api/requisitions/${id}`)

export const batchDeleteRequisitions = ids => api.post('/api/requisitions/batch-delete', { ids })

export const deleteLedgerLine = (id, reason = '') =>
  api.del(`/api/lines/${id}${reason ? `?reason=${encodeURIComponent(reason)}` : ''}`)

export const batchDeleteLedgerLines = (ids, reason = '') =>
  api.post('/api/lines/batch-delete', { ids, reason })

export const deleteLineRequest = id => api.del(`/api/line-requests/${id}`)

export const deleteReversal = id => api.del(`/api/reversals/${id}`)

export const deleteTodo = id => api.del(`/api/todos/${id}`)

export const batchDeleteTodos = ids => api.post('/api/todos/batch-delete', { ids })

export function formatCascadeHint(res) {
  if (!res) return ''
  const parts = []
  if (res.deleted_lines) parts.push(`${res.deleted_lines} 条领用行`)
  if (res.deleted_events) parts.push(`${res.deleted_events} 条事件`)
  if (res.deleted_allocs) parts.push(`${res.deleted_allocs} 条退库分摊`)
  return parts.length ? `（级联清理 ${parts.join('、')}，已刷新对账）` : ''
}

export const decideRequisition = (id, body) => api.post(`/api/requisitions/${id}/decide`, body)

export const cancelRequisition = id => api.post(`/api/requisitions/${id}/cancel`)

export const claimIssueRequisition = (id, checkedClaimantId) =>
  api.post(`/api/requisitions/${id}/issue-claim`, checkedClaimantId ? { checked_claimant_id: checkedClaimantId } : undefined)

export const releaseIssueRequisition = id => api.post(`/api/requisitions/${id}/issue-release`)

export const returnRequisition = (id, reason) => api.post(`/api/requisitions/${id}/return`, { reason })

export const bindErpLine = (req_item_id, erp_line_id) => api.post('/api/erp/bind', { req_item_id, erp_line_id })

export const bindErpBatch = items => api.post('/api/erp/bind-batch', { items })

export const unbindErpLine = (lineId, reason = '') => api.post(`/api/erp/unbind/${lineId}`, { reason })

export const unbindErpBatch = (line_ids, reason = '') => api.post('/api/erp/unbind-batch', { line_ids, reason })

export const listErpSuggestions = () => api.get('/api/erp/suggestions')

export const listErpDocs = ({
  doc_id = null,
  line_id = null,
  doc_type = '',
  doc_types = '',
  erp_bill_type = '',
  erp_approved = '',
  biz_state = '',
  src_scope = '',
  exclude_history_src = false,
  compact = false,
  unbound_only = false,
  exclude_cancelled = false,
  exclude_closed = false,
  q = '',
  exact_no = '',
  no_contains = '',
  material_codes = '',
  date_from = '',
  date_to = '',
  page = null,
  page_size = null
} = {}) => {
  const params = new URLSearchParams()
  if (doc_id != null) params.set('doc_id', String(doc_id))
  if (line_id != null) params.set('line_id', String(line_id))
  if (doc_type) params.set('doc_type', doc_type)
  if (doc_types) params.set('doc_types', doc_types)
  if (erp_bill_type) params.set('erp_bill_type', erp_bill_type)
  if (erp_approved) params.set('erp_approved', erp_approved)
  if (biz_state) params.set('biz_state', biz_state)
  if (src_scope) params.set('src_scope', src_scope)
  if (exclude_history_src) params.set('exclude_history_src', 'true')
  if (compact) params.set('compact', 'true')
  if (exact_no) params.set('exact_no', exact_no)
  if (no_contains) params.set('no_contains', no_contains)
  if (unbound_only) params.set('unbound_only', 'true')
  if (exclude_cancelled) params.set('exclude_cancelled', 'true')
  if (exclude_closed) params.set('exclude_closed', 'true')
  if (q && String(q).trim()) params.set('q', String(q).trim())
  const codes = Array.isArray(material_codes)
    ? material_codes.map(c => String(c || '').trim()).filter(Boolean).join(',')
    : String(material_codes || '').trim()
  if (codes) params.set('material_codes', codes)
  if (date_from) params.set('date_from', date_from)
  if (date_to) params.set('date_to', date_to)
  if (page != null) params.set('page', String(page))
  if (page_size != null) params.set('page_size', String(page_size))
  const qs = params.toString()
  return api.get(`/api/erp/docs${qs ? `?${qs}` : ''}`)
}

export const getErpDocSyncStatus = () => api.get('/api/erp/docs/sync/status')

export const syncErpDocs = (opts = false) => {
  if (typeof opts === 'boolean') {
    return api.post(`/api/erp/docs/sync${opts ? '?full=true' : ''}`)
  }
  return api.post('/api/erp/docs/sync', opts || {})
}

export const fetchErpDoc = (no, doc_type = '') =>
  api.post('/api/erp/docs/fetch', { no: String(no || '').trim(), doc_type })
