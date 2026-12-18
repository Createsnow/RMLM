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
  if (query.view === 'pending' || query.doc || query.event !== undefined) return 'pending'
  return stats.pendingEvents === 0 && stats.pendingReceive > 0 ? 'receive' : 'pending'
}

export function positiveRouteId(value) {
  return typeof value === 'string' ? businessId(value) : null
}

// null 表示常规进入。失效链接用 0 标记，仍需清空缓存的勾选并提示用户。
export function returnEventId(query) {
  if (query.event === undefined || query.view === 'receive' || query.tab === 'receive') return null
  return positiveRouteId(query.event) ?? 0
}
