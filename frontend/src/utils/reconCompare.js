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

// 标记只在当前主单内生效。取整单原始下标，筛选后不重排，超过 Z 继续 AA、AB。
export function materialMark(index) {
  if (!Number.isSafeInteger(index) || index < 0) return ''
  let label = ''
  for (let n = index; n >= 0; n = Math.floor(n / 26) - 1) {
    label = String.fromCharCode(65 + n % 26) + label
  }
  return label
}

const markColors = ['#1a64cd', '#007d71', '#7748ac', '#496480', '#186d93', '#9a4676']
export const materialColor = index => markColors[index % markColors.length]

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

// 只有筛选后的全部物料单位一致时才在工具栏统一标注。
export function comparisonUnit(items) {
  const unit = items[0]?.material.unit?.trim()
  return unit && items.every(({ material }) => material.unit?.trim() === unit) ? unit : ''
}

// 每种物料只计一次，按筛选后的可见物料汇总。不同单位或单位缺失时仅显示行量。
export function comparisonTotals(items) {
  const unit = comparisonUnit(items)
  if (!unit) return null
  const sum = field => qtySum(items.map(({ material }) => material[field]))
  const incoming = sum('in_qty')
  const allocated = sum('allocated_qty')
  return {
    unit, outgoing: sum('out_qty'), consumed: sum('consumed_qty'),
    incoming, allocated, diff: qtyDiff(incoming, allocated)
  }
}

// 各视图共用单头匹配结果。缺单头的快照排在已挂接的分录之后，不凭单号补配。
export function missingReturnLines(items, groups) {
  const linked = new Set(groups.flatMap(doc => doc.lines.map(line => line.ref)))
  return items.flatMap(({ material, index }) => (material.in_refs || [])
    .filter(ref => !linked.has(ref)).map(ref => ({ material, index, ref })))
}

export function returnEntries(items, groups) {
  const visible = new Set(items.map(item => item.index))
  const rows = []
  for (const doc of groups) {
    for (const line of doc.lines) {
      if (!visible.has(line.index)) continue
      rows.push({ doc, line, ref: line.ref, key: doc.doc_id + '-' + line.ref.line_no })
    }
  }
  for (const [i, line] of missingReturnLines(items, groups).entries()) {
    rows.push({ line, ref: line.ref, key: 'missing-' + line.index + '-' + i })
  }
  return rows
}

// 出库字段每种物料只展示一次，退库按分录逐行对齐，差额使用本单计入量。
export function pairRows(items, groups) {
  const byIndex = new Map(items.map(item => [item.index, []]))
  for (const entry of returnEntries(items, groups)) {
    const { line, ref } = entry
    byIndex.get(line.index)?.push({
      ...entry, qty: ref.qty, allocated: ref.allocated_qty, delta: qtyDiff(ref.qty, ref.allocated_qty)
    })
  }
  return items.map(({ material, index }) => {
    const lines = byIndex.get(index)
    return { material, index, count: lines.length, lines: lines.length ? lines : [{}] }
  })
}

function isSplitReturn(ref) {
  if (ref.src_matched !== false || !ref.src_bill_no?.trim()) return false
  const diff = qtyDiff(ref.doc_line_qty, ref.qty)
  return diff !== null && diff !== '0'
}

export function sourceLabel(material, ref) {
  if (!material.in_out_doc) return '无同料行'
  if (ref.src_matched == null) return '待核实'
  if (!ref.src_matched) {
    if (!ref.src_bill_no?.trim()) return '缺源单'
    return isSplitReturn(ref) ? '跨单分摊' : '源单不符'
  }
  // src_matched 只确认来源单据。同料多行时接口没有指定逐行分摊比例。
  const lines = material.out_line_nos || []
  return lines.length === 1 ? '出库行 ' + lines[0] : lines.length ? '同料合计' : '同料匹配'
}

// 同一分录在连线、复核和详情中共用核查提示。来源异常不能被相等的核销量掩盖。
export function returnCheck(material, ref) {
  if (ref.erp_approved === false) return { label: '单据异常', warning: '未审/作废' }
  if (material.mat_ok === false || material.in_out_doc === false) return { label: '物料异常', warning: '编码不符' }
  if (ref.src_matched === false) {
    return { label: '来源异常', warning: ref.src_bill_no?.trim() ? '源单不符' : '缺源单' }
  }
  const diff = qtyDiff(ref.qty, ref.allocated_qty)
  if (diff === null || ref.src_matched == null) return { label: '待核实', warning: '待核实' }
  if (diff === '0') return { label: '', warning: '' }
  return { label: '数量差异', warning: '差 ' + diff + (material.unit ? ' ' + material.unit : '') }
}

export const returnWarning = (material, ref) => returnCheck(material, ref).warning

// 详情逐料定位异常时优先未审核、来源、数量分录。
export function issueRef(material) {
  const refs = material.in_refs || []
  return refs.find(ref => ref.erp_approved === false)
    || refs.find(ref => ref.src_matched === false)
    || refs.find(ref => returnWarning(material, ref))
}

// 详情逐料定位异常。仅有出库异常或缺少对应退库单头时，仍可在主列表核查。
export function detailIssues({ issues, groups }) {
  const byRef = new Map()
  for (const doc of groups) {
    for (const line of doc.lines) byRef.set(line.ref, { doc, line })
  }
  return issues.map(({ material }) => byRef.get(issueRef(material))).filter(Boolean)
}
