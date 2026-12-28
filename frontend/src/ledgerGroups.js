// 输入是已按可见范围筛选、排好序的领用行。组顺序由各组首条命中行决定。
export function groupLedgerRows(rows) {
  const groups = new Map()
  rows.forEach((row, index) => {
    const no = row.requisition_no?.trim()
    let key
    if (row.requisition_id) key = `req:${row.requisition_id}`
    else if (no) key = `no:${no}`
    else key = row.id != null ? `line:${row.id}` : `index:${index}`
    if (!groups.has(key)) groups.set(key, { key, rows: [] })
    groups.get(key).rows.push(row)
  })
  return [...groups.values()]
}

// 按申请分页，同一组的领用行始终保留在同一页。
export function ledgerGroupPage(groups, page, pageSize) {
  const start = (page - 1) * pageSize
  return groups.slice(start, start + pageSize)
}

export function isLedgerDueSoon(row) {
  return !['S5', 'S6', 'S7', 'VOID'].includes(row.status) &&
    typeof row.days_to_due === 'number' && row.days_to_due >= 0 && row.days_to_due <= 7
}

export function ledgerCodeLabel(row) {
  switch (row?.code_kind) {
    case 'WMS': return '仓储条码'
    case 'RM': return '系统临时码'
    case 'LINE': return '签收前行号'
    default: return '行码'
  }
}

const searchFields = [
  'code', 'material_code', 'material', 'spec', 'project', 'project_name',
  'customer_code', 'reason_code', 'holder', 'requisition_no', 'erp_doc_no', 'location'
]

export function matchesLedgerSearch(row, kw, extraText = '') {
  const term = String(kw ?? '').trim().toLowerCase()
  if (!term) return true
  if (extraText && String(extraText).toLowerCase().includes(term)) return true
  return searchFields.some(field => String(row[field] ?? '').toLowerCase().includes(term))
}

function inUseLabel(row) {
  if (row.status === 'S3') return row.out_dest ? '外出中' : 'WIP 暂存'
  if (row.status === 'S1') return '未使用'
  if (row.status === 'S4') return '已转交'
  return row.status_name || '使用中'
}

function inUseTone(row) {
  return row.status === 'S3' ? 'indigo' : 'primary'
}

function pickSecondaryHint(counts, skipKey, total) {
  const order = [
    ['S5', '超期'],
    ['S0', '待签'],
    ['S6', '待核销'],
    ['transfer', '待转交'],
    ['inUse', '在制'],
    ['S7', '已结']
  ]
  for (const [k, lbl] of order) {
    if (k === skipKey || !counts[k]) continue
    return `${lbl} ${counts[k]}`
  }
  return `共 ${total} 行`
}

// 汇总单组申请的主表信息与聚合状态（只统计当前可见且命中筛选的行）。
export function summarizeLedgerGroup(group) {
  const rows = group.rows || []
  const first = rows[0] || {}
  let reqNo = ''
  let customerCode = ''
  let reasonCode = ''
  let longCycle = false
  let longCycleMax = ''
  const materials = new Set()
  const docMap = new Map()
  const counts = {
    locked: 0,
    S5: 0,
    S0: 0,
    s0Cancelled: 0,
    s0Mismatch: 0,
    s0Unapproved: 0,
    S6: 0,
    transfer: 0,
    transferNeedsConfirm: 0,
    inUse: 0,
    S7: 0,
    voided: 0,
    soon: 0,
    lab: 0
  }

  for (const row of rows) {
    if (!reqNo && row.requisition_no?.trim()) reqNo = row.requisition_no.trim()
    if (!customerCode && row.customer_code?.trim()) customerCode = row.customer_code.trim()
    if (!reasonCode && row.reason_code?.trim()) reasonCode = row.reason_code.trim()
    if (row.long_cycle) {
      longCycle = true
      if (!longCycleMax && row.long_cycle_max) longCycleMax = row.long_cycle_max
    }
    materials.add(row.material_id ?? row.material_code ?? row.material ?? row.id)

    const docNo = row.erp_doc_no?.trim()
    if (docNo) {
      let doc = docMap.get(docNo)
      if (!doc) {
        doc = { no: docNo, approved: row.erp_approved, cancelled: row.erp_cancel_status === 'B' }
        docMap.set(docNo, doc)
      } else {
        if (row.erp_cancel_status === 'B') doc.cancelled = true
        if (row.erp_approved === false) doc.approved = false
      }
    }

    if (row.locked) {
      counts.locked++
      continue
    }
    if (row.status === 'VOID') {
      counts.voided++
      continue
    }
    if ((row.lab_pending_count || 0) > 0) counts.lab++
    if (isLedgerDueSoon(row)) counts.soon++

    if (row.status === 'S5') {
      counts.S5++
    } else if (row.status === 'S0') {
      counts.S0++
      if (row.erp_cancel_status === 'B') counts.s0Cancelled++
      if (row.sign_mismatch) counts.s0Mismatch++
      if (row.erp_approved === false) counts.s0Unapproved++
    } else if (row.status === 'S6') {
      counts.S6++
    } else if (row.pending_transfer) {
      counts.transfer++
      if (row.actions?.confirm_transfer) counts.transferNeedsConfirm++
    } else if (['S1', 'S2', 'S3', 'S4'].includes(row.status)) {
      counts.inUse++
    } else if (row.status === 'S7') {
      counts.S7++
    } else {
      counts.inUse++
    }
  }

  const total = rows.length
  let primary
  let extra = ''

  if (counts.locked > 0) {
    primary = { label: counts.locked === total ? '已锁定' : `已锁定 ${counts.locked}`, tone: 'danger' }
    if (counts.locked < total) extra = pickSecondaryHint(counts, 'locked', total)
  } else if (counts.S5 > 0) {
    primary = { label: counts.S5 === total ? '超期未结案' : `超期 ${counts.S5}`, tone: 'danger' }
    if (counts.S5 < total) extra = pickSecondaryHint(counts, 'S5', total)
  } else if (counts.S0 > 0) {
    if (counts.S0 === total) {
      if (counts.s0Cancelled > 0) primary = { label: '金蝶已作废', tone: 'danger' }
      else if (counts.s0Mismatch > 0) primary = { label: '待核对出库行', tone: 'danger' }
      else if (counts.s0Unapproved === counts.S0) primary = { label: '金蝶未审核', tone: 'warning' }
      else if (counts.s0Unapproved > 0) primary = { label: '待签收 · 含未审', tone: 'warning' }
      else primary = { label: '待签收', tone: 'warning' }
    } else {
      const hasErr = counts.s0Cancelled > 0 || counts.s0Mismatch > 0
      primary = { label: `待签收 ${counts.S0}`, tone: hasErr ? 'danger' : 'warning' }
      extra = pickSecondaryHint(counts, 'S0', total)
    }
  } else if (counts.S6 > 0) {
    primary = { label: counts.S6 === total ? '退库待核销' : `待核销 ${counts.S6}`, tone: 'orange' }
    if (counts.S6 < total) extra = pickSecondaryHint(counts, 'S6', total)
  } else if (counts.transfer > 0) {
    const label = counts.transfer === total
      ? (counts.transferNeedsConfirm > 0 ? '待确认转交' : '转交待确认')
      : `待转交 ${counts.transfer}`
    primary = { label, tone: 'warning' }
    if (counts.transfer < total) extra = pickSecondaryHint(counts, 'transfer', total)
  } else if (counts.inUse > 0) {
    const uniformInUse = counts.inUse === total &&
      rows.every(r => r.status === first.status && (r.status !== 'S3' || Boolean(r.out_dest) === Boolean(first.out_dest)))
    primary = uniformInUse
      ? { label: inUseLabel(first), tone: inUseTone(first) }
      : { label: '在制中', tone: 'primary' }
    if (counts.soon > 0) extra = `临期 ${counts.soon}`
    else if (counts.lab > 0) extra = `待填实验 ${counts.lab}`
    else if (counts.S7 > 0) extra = `已结 ${counts.S7}/${total}`
  } else if (counts.S7 > 0) {
    if (counts.lab > 0) {
      primary = counts.lab === total
        ? { label: '待填实验', tone: 'warning' }
        : { label: '已结案', tone: 'success' }
      if (counts.lab < total) extra = `待填实验 ${counts.lab}`
    } else {
      primary = { label: '已结案', tone: 'success' }
    }
  } else {
    primary = { label: '已作废', tone: 'muted' }
  }

  const breakdown = []
  if (counts.locked) breakdown.push(`已锁定 ${counts.locked} 行`)
  if (counts.S5) breakdown.push(`超期未结案 ${counts.S5} 行`)
  if (counts.S0) {
    const note = counts.s0Cancelled ? '（含已作废）'
      : counts.s0Mismatch ? '（含待核对）'
        : counts.s0Unapproved ? `（含 ${counts.s0Unapproved} 行金蝶未审核）` : ''
    breakdown.push(`待签收 ${counts.S0} 行${note}`)
  }
  if (counts.S6) breakdown.push(`退库待核销 ${counts.S6} 行`)
  if (counts.transfer) breakdown.push(`转交待确认 ${counts.transfer} 行`)
  if (counts.inUse) breakdown.push(`在制流转 ${counts.inUse} 行${counts.soon ? `（临期 ${counts.soon}）` : ''}`)
  if (counts.S7) breakdown.push(`已结案 ${counts.S7} 行`)
  if (counts.voided) breakdown.push(`已作废 ${counts.voided} 行`)
  if (counts.lab) breakdown.push(`待填实验结论 ${counts.lab} 行`)

  return {
    group,
    first,
    title: reqNo || (first.requisition_id ? `申请 #${first.requisition_id}` : `未关联申请 · ${first.code || first.id}`),
    project: first.project || '',
    projectName: first.project_name || '',
    customerCode,
    reasonCode,
    longCycle,
    longCycleMax,
    docs: [...docMap.values()],
    materialCount: materials.size,
    rowCount: total,
    counts,
    primary,
    extra,
    breakdown
  }
}
