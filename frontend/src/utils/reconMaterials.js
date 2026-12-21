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
