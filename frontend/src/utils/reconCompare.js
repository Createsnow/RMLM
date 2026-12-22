import { buildReturnGroups, canExpandDoc } from './reconMaterials.js'

// 对账接口用十进制文本传数量。按最大小数位对齐，差异提示不取整，也不把缺失值当成 0。
function combine(values, subtract) {
  const parts = values.map(value => /^([+-]?\d+)(?:\.(\d+))?$/.exec(String(value).trim()))
  if (parts.some(part => !part)) return null
  const scale = parts.reduce((max, part) => Math.max(max, part[2]?.length || 0), 0)
  const total = parts.reduce((sum, [, whole, fraction = ''], i) => {
    const amount = BigInt(whole + fraction.padEnd(scale, '0'))
    return subtract && i === 1 ? sum - amount : sum + amount
  }, BigInt(0))
  if (!scale) return total.toString()
  const digits = (total < 0 ? -total : total).toString().padStart(scale + 1, '0')
  return (total < 0 ? '-' : '') + digits.slice(0, -scale) + ('.' + digits.slice(-scale)).replace(/\.?0+$/, '')
}

export const qtyDiff = (a, b) => combine([a, b], true)
export const qtySum = values => combine(values, false)

export function isIssue(material) {
  return !['MATCHED', 'IN_USE'].includes(material.status)
}

export function hasComparison(row) {
  return row.doc_type !== 'TL' && !!row.materials?.length
}

export const canOpenDoc = row => hasComparison(row) || canExpandDoc(row)

// 异常筛选只裁剪展示行，仍使用原始下标定位物料，单据合计保留服务端口径。
export function comparisonData(row, onlyIssues) {
  const items = row.materials.map((material, index) => ({ material, index }))
  const issues = items.filter(item => isIssue(item.material))
  const groups = buildReturnGroups(row)
  if (!onlyIssues || !issues.length) return { items, issues, groups }
  return {
    items: issues, issues,
    groups: groups.map(doc => ({
      ...doc, lines: doc.lines.filter(line => isIssue(line.material))
    })).filter(doc => doc.lines.length)
  }
}

export function sourceLabel(material, ref) {
  if (!material.in_out_doc) return '无同料行'
  if (!ref.src_matched) {
    if (!ref.src_bill_no?.trim()) return '缺源单'
    const diff = qtyDiff(ref.doc_line_qty, ref.qty)
    return diff && diff !== '0' ? '跨单分摊' : '来源不符'
  }
  // src_matched 只确认来源单据。同料多行时接口没有指定逐行分摊比例。
  const lines = material.out_line_nos || []
  return lines.length === 1 ? '对应 #' + lines[0] : lines.length ? '同料合计' : '同料匹配'
}

export function quantityChecks(material) {
  return [
    ['金蝶出库', '绑定领用', material.out_qty, material.bound_qty],
    ['登记退库', '本单核销', material.reg_return_qty, material.allocated_qty],
    ['退库计入', '本单核销', material.in_qty, material.allocated_qty]
  ].map(([left, right, a, b]) => ({ left, right, a, b, diff: qtyDiff(a, b) }))
}

const reasons = {
  ERP_INVALID: '有关联单据未审核或已作废，请核对金蝶单据状态。',
  MAT_MISMATCH: '出库单中找不到同编码物料，请核对退库行的物料编码。',
  OVER_RETURN: '计入本单的退库量超过出库量，请检查是否重复退库或关联错误。',
  SRC_MISMATCH: '退库来源未匹配本单，请核对原单行量、来源及分摊记录。',
  UNBOUND: '出库量尚未绑定领用，请核对出库配单。',
  RETURN_NO_DOC: '登记退库量大于本单核销量，请核对退库单和核销记录。',
  UNALLOCATED: '计入本单的退库量大于本单核销量，请核对退库核销记录。',
  QTY_MISMATCH: '请核对出库绑定和退库核销记录。',
  IN_USE: '数量核对一致，仍有在制结存。',
  MATCHED: '出库与绑定、登记退库与核销、退库计入与核销均一致。'
}

export function explainMaterial(material) {
  const refs = material.in_refs || []
  const invalid = refs.find(ref => ref.erp_approved === false)
  const source = refs.find(ref => ref.src_matched === false)
  const difference = refs.find(ref => {
    const diff = qtyDiff(ref.qty, ref.allocated_qty)
    return diff !== null && diff !== '0'
  })
  const ref = invalid || source || difference
  const reason = reasons[material.status] || material.status_name
  if (!ref) return reason
  const line = ref.doc_no + ' 第 ' + ref.line_no + ' 行'
  if (ref === invalid) return line + '未审核或已作废。' + reason
  if (ref === source) return line + '来源为' + (ref.src_bill_no || '空') + '。' + reason
  const unit = material.unit ? ' ' + material.unit : ''
  return line + '计入 ' + ref.qty + unit + '，核销 ' + ref.allocated_qty + unit + '，相差 ' +
    qtyDiff(ref.qty, ref.allocated_qty).replace(/^-/, '') + unit + '。' + reason
}
