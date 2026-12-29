import { businessId } from './todoLink.js'

export const ERP_STATUS_NAMES = {
  Z: '暂存',
  A: '创建',
  B: '审核中',
  C: '已审核',
  D: '重新审核'
}

export const SOURCE_NAMES = {
  API: '金蝶同步',
  API_REF: '源单补拉',
  IMPORT: 'Excel导入',
  MANUAL: '手工录入'
}

export const SOURCE_BADGES = {
  API_REF: '源单补拉',
  IMPORT: '导入',
  MANUAL: '手工'
}

export const DOC_DIR_SHORT = {
  LL: '出',
  TL: '入',
  AB: 'A转B'
}

export const DOC_TYPE_FALLBACK = {
  LL: '其他出库单',
  TL: '其他入库单',
  AB: 'A 转 B 单'
}

export const MANUAL_DOC_OPTIONS = [
  { value: 'LL', label: 'LL 其他出库单（领料）' },
  { value: 'TL', label: 'TL 其他入库单（退库 / 报废）' },
  { value: 'AB', label: 'AB A 转 B 单' }
]

export const ALL_BIZ_STATES = [
  { value: 'UNBOUND', label: '未绑完出库单', types: ['LL', 'AB'] },
  { value: 'UNALLOC', label: '待核销退库单', types: ['TL'] },
  { value: 'PENDING_RECEIVE', label: '待确认实物', types: ['TL'] },
  { value: 'RECON_CLOSED', label: '对账已关账', types: ['LL', 'AB'] },
  { value: 'HAS_DIFF', label: '对账有异常', types: ['LL', 'AB'] }
]

export const SRC_SCOPE_NAMES = {
  MANAGED: '在管源单',
  HISTORY: '历史源单',
  NONE: '无源单'
}

const VALID_TYPES = new Set(['', 'LL', 'AB', 'TL'])
const REQ_NO_RE = /(REQ-\d{8}-\d{4})/g

export function filtersFromErpQuery(query = {}) {
  const docType = String(query.doc_type || '').toUpperCase()
  const q = typeof query.q === 'string' ? query.q.trim() : ''
  const erpStatus = typeof query.erp_doc_status === 'string' ? query.erp_doc_status.trim().toUpperCase() : ''
  const srcScope = typeof query.src_scope === 'string' ? query.src_scope.trim().toUpperCase() : ''
  return {
    docId: businessId(query.doc),
    docType: VALID_TYPES.has(docType) ? docType : '',
    erpBillType: typeof query.erp_bill_type === 'string' ? query.erp_bill_type : '',
    erpStatus,
    bizState: typeof query.biz_state === 'string' ? query.biz_state.trim().toUpperCase() : '',
    srcScope: docType === 'TL' ? srcScope : '',
    period: typeof query.period === 'string' ? query.period : '',
    exact: !!q && query.exact === '1',
    q
  }
}

export function intervalText(minutes) {
  const m = Number(minutes)
  if (!Number.isFinite(m) || m <= 0) return '15 分钟'
  return m % 60 ? `${m} 分钟` : `${m / 60} 小时`
}

export function canEditErpStatus(row, canManage) {
  return Boolean(
    canManage &&
    row &&
    row.source !== 'API' &&
    row.source !== 'API_REF' &&
    !row.period_closed
  )
}

export function describeKingdeeStatus(row) {
  if (!row) return { label: '—', tone: 'none' }
  if (row.erp_cancel_status === 'B') {
    return { label: '已作废', tone: 'danger' }
  }
  const code = row.erp_doc_status
  if (!code) return { label: '—', tone: 'none' }
  const label = row.erp_doc_status_name || ERP_STATUS_NAMES[code] || code
  if (code === 'C') return { label, tone: 'success' }
  if (code === 'B' || code === 'D') return { label, tone: 'warning' }
  return { label, tone: 'muted' }
}

export function describePlatformStatus(row, { outsideReconLabel = '未纳入对账' } = {}) {
  if (!row) return { label: '—', tone: 'none', detailLines: [] }
  const lineCount = Array.isArray(row.lines) ? row.lines.length : 0
  const detailLines = [`共 ${lineCount} 条明细行`]
  const isOut = row.doc_type === 'LL' || row.doc_type === 'AB'
  const isIn = row.doc_type === 'TL'

  if (isOut) {
    const bound = Number(row.bound_line_count || 0)
    detailLines.push(`出库绑定：已绑 ${bound} / ${lineCount} 行`)
    if (row.recon_state === 'CLOSED') detailLines.push('对账状态：已关账')
    else if (row.recon_state === 'CONFIRMED') detailLines.push('对账状态：待财务关账')
    else if (row.recon_in_scope === false) detailLines.push(`对账范围：${outsideReconLabel}`)
    if (Number(row.open_diff_count || 0) > 0) {
      detailLines.push(`对账异常：${row.recon_check_status_name || `存在 ${row.open_diff_count} 项差异`}`)
    }
    if (Number(row.downstream_count || 0) > 0) {
      detailLines.push(`下游退库：关联 ${row.downstream_count} 张退库单`)
    }

    if (Number(row.open_diff_count || 0) > 0) {
      return {
        label: row.recon_check_status_name || `异常 ${row.open_diff_count}`,
        tone: 'danger',
        detailLines
      }
    }
    if (lineCount > 0 && bound >= lineCount) {
      return { label: `已绑齐 ${bound}/${lineCount}`, tone: 'success', detailLines }
    }
    if (bound > 0) {
      return { label: `已绑 ${bound}/${lineCount}`, tone: 'warning', detailLines }
    }
    return { label: '未绑定', tone: 'muted', detailLines }
  }

  if (isIn) {
    const unalloc = Number(row.unallocated_qty || 0)
    const alloc = Number(row.allocated_qty || 0)
    if (row.history_source_only) {
      detailLines.push(row.in_history_baseline ? '来源归属：历史基线（免核销）' : '来源归属：历史源单（免核销）')
    } else {
      detailLines.push(`退库核销：已核 ${row.allocated_qty ?? 0} / 总计 ${row.total_qty ?? 0}`)
    }
    if (row.received) detailLines.push('实物收货：已收实物')
    else if (row.erp_approved) detailLines.push('实物收货：待收实物')
    if (row.src_bill_nos?.length) {
      const head = row.src_bill_nos.slice(0, 2).join('、')
      detailLines.push(`源出库单：${head}${row.src_bill_nos.length > 2 ? ` 等${row.src_bill_nos.length}单` : ''}`)
    }

    if (Number(row.open_diff_count || 0) > 0) {
      return {
        label: row.recon_check_status_name || `异常 ${row.open_diff_count}`,
        tone: 'danger',
        detailLines
      }
    }
    if (row.history_source_only) {
      return { label: '免核销', tone: 'muted', detailLines }
    }
    if (unalloc <= 0) {
      return { label: '已核销', tone: 'success', detailLines }
    }
    return {
      label: `待核 ${row.unallocated_qty}`,
      tone: alloc > 0 ? 'warning' : 'primary',
      detailLines
    }
  }

  return { label: '—', tone: 'none', detailLines }
}

export function splitRemarkParts(remark) {
  const text = String(remark ?? '')
  if (!text) return []
  const parts = []
  let last = 0
  for (const match of text.matchAll(REQ_NO_RE)) {
    const idx = match.index ?? 0
    if (idx > last) parts.push({ text: text.slice(last, idx), isReq: false })
    parts.push({ text: match[0], isReq: true })
    last = idx + match[0].length
  }
  if (last < text.length) parts.push({ text: text.slice(last), isReq: false })
  return parts
}

export function countActiveErpFacets(filter) {
  if (!filter) return 0
  let n = 0
  if (filter.erpBillType) n += 1
  if (filter.erpStatus) n += 1
  if (filter.bizState) n += 1
  if (filter.docType === 'TL' && filter.srcScope) n += 1
  if (filter.period) n += 1
  return n
}

export function activeErpFilterChips(filter) {
  if (!filter) return []
  const chips = []
  if (filter.docId) {
    chips.push({ key: 'docId', label: '待办单据', primary: true })
  }
  if (filter.erpBillType) {
    chips.push({ key: 'erpBillType', label: `类型 ${filter.erpBillType}` })
  }
  if (filter.erpStatus) {
    const name = filter.erpStatus === 'CANCELLED'
      ? '已作废'
      : `${filter.erpStatus} ${ERP_STATUS_NAMES[filter.erpStatus] || ''}`.trim()
    chips.push({ key: 'erpStatus', label: `金蝶状态 ${name}` })
  }
  if (filter.bizState) {
    const biz = ALL_BIZ_STATES.find(o => o.value === filter.bizState)?.label || filter.bizState
    chips.push({ key: 'bizState', label: biz, primary: true })
  }
  if (filter.docType === 'TL' && filter.srcScope) {
    chips.push({ key: 'srcScope', label: `源单 ${SRC_SCOPE_NAMES[filter.srcScope] || filter.srcScope}` })
  }
  if (filter.period) {
    chips.push({ key: 'period', label: `月份 ${filter.period}` })
  }
  return chips
}
