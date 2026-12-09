/** 基础资料（项目、物料、库位/工位/报废箱）接口封装。 */
import { api } from '../api'

export const listProjects = ({ q = '', includeClosed = false } = {}) =>
  api.get(`/api/projects?include_closed=${includeClosed}&q=${encodeURIComponent(q)}`)

export const saveProject = body => api.post('/api/projects', body)

export const deleteProject = id => api.del(`/api/projects/${id}`)

export const batchDeleteProjects = ids => api.post('/api/projects/batch-delete', { ids })

export const listMaterials = ({ q = '', includeInactive = false } = {}) =>
  api.get(`/api/materials?q=${encodeURIComponent(q)}&include_inactive=${includeInactive}`)

export const saveMaterial = body => api.post('/api/materials', body)

export const listLocations = () => api.get('/api/locations')

export const saveLocation = body => api.post('/api/locations', body)

export const importMaster = (kind, file) => api.upload(`/api/master/import/${kind}`, file)

export const getMasterSyncStatus = () => api.get('/api/master/sync/status')

export const syncMaterials = (full = false) => api.post(`/api/master/sync/material?full=${full}`)
