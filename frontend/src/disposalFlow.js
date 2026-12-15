/**
 * 退废核销工作台纯逻辑与试算引擎（与后端 disposal.allocate / recon 规则严格对齐）。
 */

export const toMilli = v => Math.round((Number(v) || 0) * 1000)
export const fromMilli = m => +(m / 1000).toFixed(3)

export function fmtQty(v) {
  const n = fromMilli(toMilli(v))
  return String(n)
}

/** 计算单张退料（TL）/ 报废（BF）单据的汇总核销进度 */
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
    channel: '退库核销',
    tone: 'primary',
    steps: '持有人登记退库（S6） → 金蝶开退料单（TL）并审核 → 左选退料单、右勾退库记录分摊（S7 结案） → 单据卡片一键确认实物收货',
    rule: '支持多对多分摊（一单摊多行 / 一行分多单），系统优先按源领料单精确匹配，其次按时间先进先出。'
  },
  {
    channel: '报废核销',
    tone: 'warn',
    steps: '整件报废贴标入箱（S6） → 步骤① 按箱生成批次 → 步骤② 选批次挂金蝶报废单（BF）核销（S7 结案） → 在关联报废单卡片确认实物交仓',
    rule: '仅整件报废走本流程；残料已在台账按损耗直接清零结案。报废单数量不够时可分次挂多张单直至摊满。'
  },
  {
    channel: '实物收货确认',
    tone: 'ok',
    steps: '直接内嵌在每张退料 / 报废单据卡片头部，并在队列「待收实物」视图支持勾选批量确认',
    rule: '仅要求金蝶已审核生效，不强卡必须在核销之前或之后，也不阻断月末关账；默认隐藏历史源单，可勾选查看补确认。'
  },
  {
    channel: '对账与超期衔接',
    tone: 'bad',
    steps: '退库或整件报废超 7 天 / 跨月未核销，或单据核销后仍有余量 → 自动进入「对账关账」差异池',
    rule: '界面标红「超期·进差异」的记录请优先开单核销；已核销完的单据由对账专员在「对账关账」确认过账。'
  }
]
