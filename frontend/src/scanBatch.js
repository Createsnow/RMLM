// can_sign 只涵盖领用行权限和状态，金蝶审核状态需单独判断。
export function signableLines(res) {
  if (res?.kind !== 'doc' || res.doc?.erp_approved !== true) return []
  const seen = new Set()
  const result = []
  for (const row of res.rows || []) {
    for (const line of row.lines || []) {
      if (!line.can_sign || line.id == null || seen.has(line.id)) continue
      seen.add(line.id)
      result.push({
        ...line,
        line_no: row.line_no,
        material_code: row.material_code ?? line.material_code,
        material: row.material ?? line.material
      })
    }
  }
  return result
}

export function selectedLines(lines, ids) {
  const selected = new Set(ids)
  return lines.filter(line => selected.has(line.id))
}

// 与后端 batch_sign 一致，只在本次勾选范围内匹配，不能按数量猜测同料行。
export function matchBarcode(lines, docNo, bc) {
  if (bc.out_doc_no && bc.out_doc_no !== docNo) return { error: 'wrongDoc' }
  const matches = lines.filter(line => line.material_code === bc.material_code &&
    (bc.out_line_no == null || line.line_no === bc.out_line_no))
  if (!matches.length) return { error: 'unmatched' }
  if (matches.length > 1) return { error: 'ambiguous' }
  return { line: matches[0] }
}

export function scannedQty(codes, lineId) {
  // 仓储条码数量由服务端规整到三位小数，按千分单位累加。
  let total = 0
  for (const code of codes) {
    if (code.lineId === lineId) total += Math.round(Number(code.qty) * 1000)
  }
  return total / 1000
}
