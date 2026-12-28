import { businessId } from '../todoLink.js'

function indexByDocId(docs) {
  const byId = new Map()
  for (const doc of docs) {
    const id = businessId(doc.doc_id)
    if (id) byId.set(id, doc)
  }
  return byId
}

// 仅按金蝶单据主键关联。跨单核销时行量、计入量和核销量口径不同，保留服务端原值。
export function buildReturnGroups(row) {
  const groups = (row?.in_docs || []).map(doc => ({ ...doc, lines: [] }))
  const byId = indexByDocId(groups)
  for (const [index, material] of (row?.materials || []).entries()) {
    for (const ref of material.in_refs || []) {
      const group = byId.get(businessId(ref?.doc_id))
      if (group) group.lines.push({ material, ref, index })
    }
  }
  for (const group of groups) group.lines.sort((a, b) => a.ref.line_no - b.ref.line_no)
  return groups
}

// 主出库单的下一层是退库单，孤立退库单的下一层直接是物料行。
export function canExpandDoc(row) {
  if (!row?.in_docs?.length) return false
  if (row.doc_type !== 'TL') return true
  const byId = indexByDocId(row.in_docs)
  return !!row.materials?.some(m => m.in_refs?.some(ref => byId.has(businessId(ref?.doc_id))))
}

export function unlinkedMaterials(row) {
  const byId = indexByDocId(row?.in_docs || [])
  return (row?.materials || [])
    .map((material, index) => ({ material, index }))
    .filter(({ material }) => !material.in_refs?.some(ref => byId.has(businessId(ref?.doc_id))))
}

// 出库单下同物料已合并，孤立退库单则按分录返回，同编码多行要分别定位。
export function materialKey(material, index) {
  const id = businessId(material.material_id)
  if (!id) return `i${index}`
  if (!material.in_out_doc && material.in_refs?.length === 1) {
    const ref = material.in_refs[0]
    const docId = businessId(ref?.doc_id)
    const line = ref?.line_no
    if (docId && Number.isSafeInteger(line)) return `m${id}-d${docId}-l${line}`
    return `m${id}-i${index}`
  }
  return `m${id}`
}

// 跳转和页签内切换共用定位规则。主单用对账记录 ID，退库单用金蝶单据 ID。
export function materialLocation(recordId, scope, item) {
  const query = { scope: String(scope) }
  if (item) {
    query.material = materialKey(item.material, item.index)
    if (item.ref) query.line = String(item.ref.line_no)
  }
  return { name: 'recon-materials', params: { id: recordId }, query }
}

export const qtyColumns = [
  ['out_qty', '出库量'], ['consumed_qty', '中台耗用'], ['reg_return_qty', '登记退库'],
  ['in_qty', '退库单合计'], ['out_minus_in', '出库−退库'], ['balance_qty', '中台结存']
]

export function relatedReturns(row, material) {
  const byId = indexByDocId(row?.in_docs || [])
  return (material?.in_refs || []).map(ref => ({ ref, doc: byId.get(businessId(ref.doc_id)) }))
}

export const erpLink = q => ({ path: '/erp', query: { q } })

function positiveDecimal(val) {
  const match = /^([+-]?\d+)(?:\.(\d+))?$/.exec(String(val ?? '').trim())
  if (!match || match[1].startsWith('-')) return false
  return /[1-9]/.test(match[1] + (match[2] || ''))
}

function decimalGt(a, b) {
  const pa = /^([+-]?\d+)(?:\.(\d+))?$/.exec(String(a ?? '').trim())
  const pb = /^([+-]?\d+)(?:\.(\d+))?$/.exec(String(b ?? '').trim())
  if (!pa || !pb) return false
  const scale = Math.max(pa[2]?.length || 0, pb[2]?.length || 0)
  const ba = BigInt(pa[1] + (pa[2] || '').padEnd(scale, '0'))
  const bb = BigInt(pb[1] + (pb[2] || '').padEnd(scale, '0'))
  return ba > bb
}

/** 判定该对账单据是否存在待核销退库事项（含未核平退库事件或未摊完关联退库单）。 */
export function hasPendingReturnWork(row) {
  if (!row) return false
  if (['RETURN_NO_DOC', 'UNALLOCATED'].includes(row.check_status)) return true
  if ((row.materials || []).some(m =>
    ['RETURN_NO_DOC', 'UNALLOCATED'].includes(m.status) || decimalGt(m.reg_return_qty, m.allocated_qty)
  )) return true
  return (row.in_docs || []).some(d => positiveDecimal(d.unallocated_qty))
}

/** 生成从对账单据跳转至「退库核销」并精准定位申请单（及未摊退库单）的路由目标。 */
export function reconReturnsLocation(row) {
  if (!row) return null
  if (row.doc_type === 'TL') {
    return row.erp_doc_id
      ? { path: '/returns', query: { view: 'pending', doc: String(row.erp_doc_id), from: 'recon' } }
      : null
  }
  const reqIds = [...new Set((row.req_ids || []).map(businessId).filter(Boolean))]
  const unallocDocIds = [...new Set((row.in_docs || [])
    .filter(d => positiveDecimal(d.unallocated_qty))
    .map(d => businessId(d.doc_id))
    .filter(Boolean))]
  if (!reqIds.length && !unallocDocIds.length) return null
  const query = { view: 'pending', from: 'recon' }
  if (reqIds.length) query.req = reqIds.join(',')
  if (row.erp_doc_no) query.outDoc = row.erp_doc_no
  if (unallocDocIds.length) query.doc = unallocDocIds.join(',')
  return { path: '/returns', query }
}

/** 对账主表行双击智能分流：优先按权限与待办直达对应作业页，其余打开只读物料核对抽屉。 */
export function reconRowDoubleClickTarget(row, hasPerm) {
  if (!row) return { kind: 'drawer' }
  if (hasPendingReturnWork(row) && hasPerm('disposal:view')) {
    const to = reconReturnsLocation(row)
    if (to) return { kind: 'route', target: 'returns', to }
  }
  if (row.check_status === 'UNBOUND' && row.doc_type !== 'TL' && hasPerm('issue:view') && hasPerm('erp:view')) {
    return {
      kind: 'route',
      target: 'issue',
      to: { path: '/issue', query: { view: 'unbound', q: row.erp_doc_no } }
    }
  }
  return { kind: 'drawer' }
}

export function materialAction(doc, mat, hasPerm) {
  if (!mat || !doc) return null
  if (mat.status === 'UNBOUND' && hasPerm('issue:view')) {
    return { label: '去出库配单', to: { path: '/issue', query: { view: 'unbound', q: doc.erp_doc_no } } }
  }
  if (['RETURN_NO_DOC', 'UNALLOCATED'].includes(mat.status) && hasPerm('disposal:view')) {
    if (doc.doc_type === 'TL' && doc.erp_doc_id) {
      return { label: '去退库核销', to: { path: '/returns', query: { doc: doc.erp_doc_id } } }
    }
    const reqIds = [...new Set((doc.req_ids || []).map(businessId).filter(Boolean))]
    const query = reqIds.length
      ? { view: 'pending', req: reqIds.join(','), ...(doc.erp_doc_no ? { outDoc: doc.erp_doc_no } : {}), from: 'recon' }
      : { view: 'pending' }
    return { label: '去退库核销', to: { path: '/returns', query } }
  }
  if ((mat.status === 'ERP_INVALID' || !mat.ledger_line_ids?.length) && hasPerm('erp:view')) {
    return { label: '查金蝶单', to: erpLink(doc.erp_doc_no) }
  }
  return null
}

export function checkTagType(st) {
  if (st === 'MATCHED') return 'success'
  if (st === 'IN_USE') return 'primary'
  if (st === 'UNBOUND' || st === 'RETURN_NO_DOC' || st === 'UNALLOCATED') return 'warning'
  return 'danger'
}

export function linkTagType(st) {
  if (st === 'MATCH') return 'success'
  if (st === 'UNALLOCATED') return 'warning'
  return 'danger'
}
