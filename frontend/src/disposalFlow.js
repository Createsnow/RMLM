/**
 * 退废核销工作台纯逻辑与试算引擎（与后端 disposal.allocate / recon 规则严格对齐）。
 */

export const toMilli = v => Math.round((Number(v) || 0) * 1000)
export const fromMilli = m => +(m / 1000).toFixed(3)

export function fmtQty(v) {
  const n = fromMilli(toMilli(v))
  return String(n)
}

/** 计算单张退库单（其他入库单 TL）的汇总核销进度 */
export function docQtyStats(doc) {
  const lines = doc?.lines || []
  let totalM = 0
  let allocM = 0
  let unallocM = 0
  for (const ln of lines) {
    const q = Math.max(0, toMilli(ln.qty))
    const u = ln.unallocated_qty != null ? Math.max(0, toMilli(ln.unallocated_qty)) : q
    const a = ln.allocated_qty != null ? Math.max(0, toMilli(ln.allocated_qty)) : Math.max(0, q - u)
    totalM += q
    allocM += a
    unallocM += u
  }
  const allocState = totalM <= 0 || unallocM <= 0 ? 'DONE' : allocM > 0 ? 'PARTIAL' : 'NONE'
  const pct = totalM > 0 ? Math.min(100, Math.round((allocM / totalM) * 100)) : 100
  return {
    lineCount: lines.length,
    totalQty: fromMilli(totalM),
    allocatedQty: fromMilli(allocM),
    unallocatedQty: fromMilli(unallocM),
    totalM,
    allocM,
    unallocM,
    allocState,
    pct
  }
}

/** 单据行与待核销事件的匹配层级：0=精确同源分录行，1=同源领料单，2=同物料跨单，3=物料不匹配 */
export function matchTier(docLine, ev) {
  if (!docLine || !ev || docLine.material_code !== ev.material_code) return 3
  if (docLine.src_entry_id && ev.source_erp_entry_id && Number(docLine.src_entry_id) === Number(ev.source_erp_entry_id)) {
    return 0
  }
  if (docLine.src_bill_no && ev.source_doc && docLine.src_bill_no === ev.source_doc) {
    return 1
  }
  return 2
}

/** 某条待分摊事件相对整张单据（仅看仍有待摊余量的行）的最佳匹配层级 */
export function bestEventMatchTier(doc, ev) {
  if (!doc || !ev) return 3
  let best = 3
  for (const ln of doc.lines || []) {
    const remM = toMilli(ln.unallocated_qty ?? ln.qty)
    if (remM <= 0) continue
    const t = matchTier(ln, ev)
    if (t < best) best = t
    if (best === 0) break
  }
  return best
}

/** 统计单据与待核销事件池的匹配条数 */
export function countMatchedEvents(doc, events) {
  let exact = 0
  let sameDoc = 0
  let crossDoc = 0
  for (const ev of events || []) {
    const t = bestEventMatchTier(doc, ev)
    if (t === 0) exact++
    else if (t === 1) sameDoc++
    else if (t === 2) crossDoc++
  }
  return {
    exact,
    sameDoc,
    sourceMatched: exact + sameDoc,
    crossDoc,
    total: exact + sameDoc + crossDoc
  }
}

/** 按物料编码预索引待核销事件，供批量退库单排序复用（将 O(D×E×L) 降至 O(E + D×L)） */
export function indexEventsByMaterial(events) {
  const byMat = new Map()
  for (const ev of events || []) {
    if (!ev?.material_code) continue
    let bucket = byMat.get(ev.material_code)
    if (!bucket) {
      bucket = []
      byMat.set(ev.material_code, bucket)
    }
    bucket.push(ev)
  }
  return byMat
}

/** 基于预索引统计单张退库单与事件池的匹配条数（与 countMatchedEvents 结果严格等价） */
export function countMatchedEventsIndexed(doc, eventsByMat) {
  if (!doc || !eventsByMat || !eventsByMat.size) {
    return { exact: 0, sameDoc: 0, sourceMatched: 0, crossDoc: 0, total: 0 }
  }
  const byMat = new Map()
  for (const ln of doc.lines || []) {
    if (toMilli(ln.unallocated_qty ?? ln.qty) <= 0 || !ln.material_code) continue
    let info = byMat.get(ln.material_code)
    if (!info) {
      info = { entries: null, bills: null }
      byMat.set(ln.material_code, info)
    }
    if (ln.src_entry_id) {
      if (!info.entries) info.entries = new Set()
      info.entries.add(Number(ln.src_entry_id))
    }
    if (ln.src_bill_no) {
      if (!info.bills) info.bills = new Set()
      info.bills.add(ln.src_bill_no)
    }
  }
  let exact = 0
  let sameDoc = 0
  let crossDoc = 0
  for (const [matCode, info] of byMat) {
    const bucket = eventsByMat.get(matCode)
    if (!bucket) continue
    for (const ev of bucket) {
      if (ev.source_erp_entry_id && info.entries?.has(Number(ev.source_erp_entry_id))) exact++
      else if (ev.source_doc && info.bills?.has(ev.source_doc)) sameDoc++
      else crossDoc++
    }
  }
  return {
    exact,
    sameDoc,
    sourceMatched: exact + sameDoc,
    crossDoc,
    total: exact + sameDoc + crossDoc
  }
}

/** 源单归属展示文案与标签色 */
export function srcScopeMeta(doc) {
  if (!doc) return { label: '—', type: 'info' }
  if (doc.src_scope === 'MANAGED') return { label: '在管源单', type: 'success' }
  if (doc.src_scope === 'MIXED') return { label: '混合源单', type: 'warning' }
  if (doc.src_scope === 'HISTORY') return { label: doc.in_history_baseline ? '历史基线' : '历史源单', type: 'info' }
  return { label: '无源单', type: 'info' }
}

/**
 * 分摊试算预演：与后端 disposal.allocate 算法严格一致。
 * 优先级：同物料 → 有源单时 精确分录行(0) > 同源单号(1) > 跨单(2) → 事件创建时间先进先出(FIFO)。
 */
export function simulateAllocation(doc, events) {
  const linePreviews = {}
  const eventPreviews = {}
  if (!doc) {
    return {
      linePreviews,
      eventPreviews,
      allocCount: 0,
      sourceMatchedCount: 0,
      totalAllocQty: 0,
      leftoverLines: [],
      eventRemains: [],
      unmatchedSelected: [],
      crossDoc: false
    }
  }

  const orderedEvents = [...(events || [])]
    .filter(e => !e.reversed && toMilli(e.rest) > 0)
    .sort((a, b) => String(a.created_at || '').localeCompare(String(b.created_at || '')) || (a.event_id - b.event_id))

  const evRemM = new Map()
  const evAllocM = new Map()
  const evBestTier = new Map()
  const byMat = new Map()
  for (const e of orderedEvents) {
    const rm = Math.max(0, toMilli(e.rest))
    evRemM.set(e.event_id, rm)
    evAllocM.set(e.event_id, 0)
    evBestTier.set(e.event_id, bestEventMatchTier(doc, e))
    if (!byMat.has(e.material_code)) byMat.set(e.material_code, [])
    byMat.get(e.material_code).push(e)
  }

  let allocCount = 0
  let sourceMatchedCount = 0
  let totalAllocM = 0
  let hasSrcMismatch = false
  const usedSources = new Set()
  const leftoverLines = []

  const docLines = [...(doc.lines || [])].sort((a, b) => (a.line_no - b.line_no) || (a.id - b.id))
  for (const ln of docLines) {
    const beforeM = Math.max(0, toMilli(ln.unallocated_qty ?? ln.qty))
    let restM = beforeM
    let lineWillAllocM = 0

    const pool = [...(byMat.get(ln.material_code) || [])]
    if (ln.src_entry_id || ln.src_bill_no) {
      pool.sort((a, b) => {
        const ta = matchTier(ln, a)
        const tb = matchTier(ln, b)
        if (ta !== tb) return ta - tb
        return String(a.created_at || '').localeCompare(String(b.created_at || '')) || (a.event_id - b.event_id)
      })
    }

    for (const e of pool) {
      if (restM <= 0) break
      const er = evRemM.get(e.event_id) || 0
      if (er <= 0) continue
      const q = Math.min(restM, er)
      restM -= q
      lineWillAllocM += q
      totalAllocM += q
      evRemM.set(e.event_id, er - q)
      evAllocM.set(e.event_id, (evAllocM.get(e.event_id) || 0) + q)
      allocCount++
      const tier = matchTier(ln, e)
      if (tier < 2) sourceMatchedCount++
      usedSources.add(e.source_doc || '__NONE__')
      if (ln.src_bill_no && e.source_doc && ln.src_bill_no !== e.source_doc) {
        hasSrcMismatch = true
      }
    }

    linePreviews[ln.id] = {
      before: fromMilli(beforeM),
      willAlloc: fromMilli(lineWillAllocM),
      after: fromMilli(restM),
      unit: ln.unit || ''
    }
    if (restM > 0) {
      leftoverLines.push({
        line_no: ln.line_no,
        material: ln.material,
        material_code: ln.material_code,
        after: fromMilli(restM),
        unit: ln.unit || ''
      })
    }
  }

  const eventRemains = []
  const unmatchedSelected = []
  for (const e of orderedEvents) {
    const beforeM = Math.max(0, toMilli(e.rest))
    const willM = evAllocM.get(e.event_id) || 0
    const afterM = evRemM.get(e.event_id) || 0
    const tier = evBestTier.get(e.event_id) ?? 3
    eventPreviews[e.event_id] = {
      before: fromMilli(beforeM),
      willAlloc: fromMilli(willM),
      after: fromMilli(afterM),
      tier,
      matched: tier < 3
    }
    if (tier === 3) {
      unmatchedSelected.push(e)
    } else if (afterM > 0) {
      eventRemains.push({
        event_id: e.event_id,
        code: e.code,
        material: e.material,
        after: fromMilli(afterM),
        unit: e.unit || ''
      })
    }
  }

  return {
    linePreviews,
    eventPreviews,
    allocCount,
    sourceMatchedCount,
    totalAllocQty: fromMilli(totalAllocM),
    leftoverLines,
    eventRemains,
    unmatchedSelected,
    crossDoc: hasSrcMismatch || usedSources.size > 1
  }
}

export const DISPOSAL_CHEATSHEET = [
  {
    channel: '退库核销（含良品与报废）',
    tone: 'primary',
    steps: '持有人登记良品退库或报废退库（S6） → 金蝶统一开具退库单（其他入库单 TL）并审核 → 左勾待核销记录、右选退库单分摊结案（S7）',
    rule: '退库与报废均只开一种退库单（其他入库单），支持混合多对多分摊，优先按源出库单精确匹配，其次按时间先进先出。'
  },
  {
    channel: '残料损耗清零',
    tone: 'warn',
    steps: '残料（用完后的零头）在领用台账直接按损耗 L2 清零结案，无需开具退库单',
    rule: '整件报废退库则进入「退库核销」队列，与良品退库一起核销退库单（其他入库单）。'
  },
  {
    channel: '实物收货确认',
    tone: 'ok',
    steps: '在「退库核销 → 待收货」核对整张退库单后单独或批量确认，也可在核销时一并确认整单实物已收',
    rule: '仅要求金蝶已审核生效，不强卡必须在核销之前或之后；默认隐藏历史源单，可勾选查看补确认。'
  },
  {
    channel: '对账与关账衔接',
    tone: 'bad',
    steps: '退库单核销后自动联动「对账关账」：比对其他入库单源单与绑定其他出库单是否一致、物料编码与数量是否对齐',
    rule: '领料对账员核对本人经手单据并点「确认对账」，由关账复核员复核后决定逐单关账与月末总关账。'
  }
]
