export function businessId(value) {
  if (typeof value !== 'number' && typeof value !== 'string') return null
  return /^[1-9]\d*$/.test(value) && Number.isSafeInteger(Number(value)) ? Number(value) : null
}

export function isSupervision(t) {
  return t.is_notice && (t.level === 2 || t.title?.startsWith('【三级挂账】'))
}

/** 始终传业务对象主键。待办 ID、退库事件、金蝶单据与分录的 ID 不能互换。 */
export function todoLink(t, mobile = false) {
  const p = mobile ? '/m' : ''
  if (isSupervision(t)) {
    return `${p}/todos?from=dashboard&scope=mine&supervision=1&kind=${encodeURIComponent(t.kind || '')}`
  }
  const id = businessId(t.ref_id)
  if (t.ref_type === 'period') {
    const month = String(t.ref_id || '').match(/^(\d{4})(0[1-9]|1[0-2])$/)
    return '/recon?tab=close' + (month ? `&period=${month[1]}-${month[2]}` : '')
  }
  if (!id) return null
  switch (t.ref_type) {
    case 'req': return t.kind === 'ISSUE' ? `/issue?req=${id}` : `${p}/req/${id}`
    case 'line': return `${p}/line/${id}`
    case 'event':
      if (t.kind === 'TRANSFER_CONFIRM') return `${p}/todos?transfer=${id}`
      if (t.kind === 'LINE_APPROVE') return `${p}/approve?event=${id}`
      if (t.kind === 'REVERSAL_REVIEW') return `/recon?tab=reversals&event=${id}`
      if (t.kind === 'RETURN_DOC') return `/returns?view=pending&event=${id}`
      if (t.kind === 'TRANSFER_ASSIGN') return `/ledger?ext=1&event=${id}`
      return null
    case 'docrecon': return `/recon?tab=docs&record=${id}`
    case 'erpdoc': return `/erp?doc=${id}`
    case 'erpline': return `/issue?view=unbound&line=${id}`
    case 'user': return `/team?user=${id}`
    case 'dictchange': return `/dicts?change=${id}`
    default: return null
  }
}
