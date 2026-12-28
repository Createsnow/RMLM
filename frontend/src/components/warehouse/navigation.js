import { businessId } from '../../todoLink.js'

// 兼容旧待办与收藏地址，保留单据定位、搜索词和散列。
export function legacyWarehouseLocation({ path, query, hash }, preferReturns = false) {
  const { tab, ...params } = query
  const receive = tab === 'receive' || query.view === 'receive'
  const returns = path.replace(/\/$/, '') !== '/warehouse' || receive || query.doc || query.event !== undefined ||
    ['return', 'returns', 'scrap'].includes(tab) || (!tab && !query.req && !query.view && preferReturns)
  if (receive) params.view = 'receive'
  return { path: returns ? '/returns' : '/issue', query: params, hash }
}

// 明确的跳转目标和用户手动选择优先。默认进入时才根据在管待办选择列表。
export function returnView(query, stats) {
  if (query.view === 'receive' || query.tab === 'receive') return 'receive'
  if (query.view === 'pending' || query.doc || query.event !== undefined ||
    query.req !== undefined || query.ledgerLine !== undefined) return 'pending'
  return stats.pendingEvents === 0 && stats.pendingReceive > 0 ? 'receive' : 'pending'
}

export function positiveRouteId(value) {
  return typeof value === 'string' ? businessId(value) : null
}

// 解析逗号分隔的正整数业务主键列表；任一项非法返回空数组，防止损坏链接误定位。
export function positiveRouteIdList(value) {
  if (typeof value !== 'string') return []
  const parts = value.split(',')
  const ids = []
  const seen = new Set()
  for (const part of parts) {
    const id = positiveRouteId(part)
    if (!id) return []
    if (!seen.has(id)) {
      seen.add(id)
      ids.push(id)
    }
  }
  return ids
}

// null 表示常规进入。失效链接用 0 标记，仍需清空缓存的勾选并提示用户。
export function returnEventId(query) {
  if (query.event === undefined || query.view === 'receive' || query.tab === 'receive') return null
  return positiveRouteId(query.event) ?? 0
}

// null 表示常规进入。失效申请参数返回空数组，落地页禁止回退选中其他无关申请。
export function returnReqIds(query) {
  if (query.req === undefined || query.view === 'receive' || query.tab === 'receive') return null
  return positiveRouteIdList(query.req)
}
