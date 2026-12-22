/** 企微部门树与范围展示纯函数工具（零外部依赖）。 */

export function isWxActive(m) {
  return !!(m && (m.status === 1 || m.status === 4))
}

export function buildDeptTree(depts) {
  const byId = new Map()
  for (const d of depts || []) {
    byId.set(d.id, { ...d, children: [] })
  }
  const roots = []
  for (const node of byId.values()) {
    if (node.parent_id && byId.has(node.parent_id) && node.parent_id !== node.id) {
      byId.get(node.parent_id).children.push(node)
    } else {
      roots.push(node)
    }
  }
  return roots
}

export function buildDeptSubtreeMap(depts) {
  const children = new Map()
  for (const d of depts || []) {
    if (!children.has(d.parent_id)) children.set(d.parent_id, [])
    children.get(d.parent_id).push(d.id)
  }
  const cache = new Map()
  function walk(id, visiting) {
    if (cache.has(id)) return cache.get(id)
    const set = new Set([id])
    visiting.add(id)
    for (const cid of children.get(id) || []) {
      if (!visiting.has(cid)) {
        for (const sub of walk(cid, visiting)) set.add(sub)
      }
    }
    visiting.delete(id)
    cache.set(id, set)
    return set
  }
  for (const d of depts || []) walk(d.id, new Set())
  return cache
}

export function buildSyncedDeptSet(depts) {
  const list = depts || []
  const synced = new Set(list.filter(d => d.members_synced_at || d.member_count > 0).map(d => d.id))
  const byId = new Map(list.map(d => [d.id, d]))
  const out = new Set(synced)
  for (const id of synced) {
    let cur = byId.get(id)
    const seen = new Set([id])
    while (cur && cur.parent_id && !seen.has(cur.parent_id)) {
      seen.add(cur.parent_id)
      out.add(cur.parent_id)
      cur = byId.get(cur.parent_id)
    }
  }
  return out
}

export function formatScopeSummary(sc, t, fallback = false) {
  if (!fallback && sc?.effective_source === 'web' && sc.dept_ids?.length) {
    const names = sc.dept_ids.map(id => sc.dept_names?.[String(id)] || `#${id}`)
    return names.join('、') + ' · ' + t(sc.include_children ? 'wx.children' : 'wx.oneDept')
  }
  const depts = sc?.env_dept_ids || []
  const tags = sc?.env_tag_ids || []
  if (depts.length || tags.length) {
    return t('wx.defaults', { depts: depts.join(', ') || '—', tags: tags.join(', ') || '—' })
  }
  return t('wx.visible')
}

export function syncSummary(r, t) {
  return t('wx.summary', {
    checked: r.checked ?? 0, updated: r.updated ?? 0, manager: r.manager_set ?? 0,
    stopped: r.deactivated ?? 0, blocked: r.blocked ?? 0, skipped: r.skipped ?? 0
  })
}
