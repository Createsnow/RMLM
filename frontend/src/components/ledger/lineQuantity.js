// 详情页的结存构成与数量收支使用同一套名称、颜色和后端字段。
export const quantityItems = [
  { key: 'qty', label: '初始领用', color: '' },
  { key: 'consumed', label: '正常耗用', color: '#689bdc' },
  { key: 'loss', label: '损耗', color: '#dd982e' },
  { key: 'split_out', label: '拆出', color: '#8871c7' },
  { key: 'returned', label: '良品退库', color: '#329b82' },
  { key: 'scrapped', label: '报废退仓', color: '#db7269' },
  { key: 'balance', label: '结存', color: 'var(--brand)' }
]

function stockKey(event) {
  switch (event.etype) {
    case 'CONSUME': return event.is_loss ? 'loss' : 'consumed'
    case 'SPLIT_OUT': return 'split_out'
    case 'RETURN': return 'returned'
    case 'SCRAP': return 'scrapped'
    default: return ''
  }
}

// 对齐 ledger.calc。冲销待复核时原事件依然有效，生效后由接口标记 reversed。
export function quantityKey(event) {
  return event.status === 'EFFECTIVE' && !event.reversed ? stockKey(event) : ''
}

export function quantitySourceKey(event) {
  if (event.status !== 'EFFECTIVE' || event.reversed) return ''
  if (event.etype === 'SIGN' || event.etype === 'SPLIT_IN') return 'qty'
  return stockKey(event)
}

export function quantitySources(events, part) {
  const sources = []
  const reversed = []
  // 接口按事件 ID 正序返回，来源与时间线均最新在前。
  for (const event of [...events].reverse()) {
    const key = part === 'balance' ? quantityKey(event) : quantitySourceKey(event)
    if (key && (part === 'balance' || key === part)) sources.push(event)
    if (event.reversed && stockKey(event) === part) reversed.push(event)
  }
  return { sources, reversed }
}

const destinations = { D01: '项目成品', D02: '可靠性实验', D03: '产线试用', D10: '外部送样' }

export function eventTitle(event, dictName) {
  switch (event.etype) {
    case 'RETURN': return '良品退库'
    case 'SCRAP': return '报废退仓'
    case 'SPLIT_OUT': return '拆分换码'
    case 'BIND_CODE': return '绑定物料码'
    case 'CONSUME': {
      if (event.scrap_mode === 'RESIDUE') return '残料清零'
      if (event.is_loss) return '损耗'
      const name = dictName?.('DEST', event.dest)
      if (name && name !== event.dest) return name.replace(/^D\d+\s+/, '')
      return destinations[event.dest] || event.etype_name || '正常耗用'
    }
    default: return event.etype_name || event.etype
  }
}

// 子行继续拆分后可能已经换码。保留拆出时的码，只有精确匹配时才关联到当前子行。
export function traceRows(line) {
  const children = new Map(line.children.map(child => [child.code, child]))
  const rows = []
  for (const code of line.codes) {
    const origin = line.events.find(e =>
      (e.etype === 'SPLIT_OUT' && e.extra?.new_code === code.code) ||
      (['SIGN', 'SPLIT_IN'].includes(e.etype) && e.code === code.code))
    const splits = line.events.filter(e => e.etype === 'SPLIT_OUT' && e.code === code.code)
    rows.push({
      ...code, own: true, origin, splits,
      label: origin?.etype === 'SPLIT_OUT' ? '余量新码' : code.parent_code ? '拆入码' : '初始物料码'
    })
    for (const split of splits) {
      const extra = split.extra || {}
      for (const [index, value] of (extra.children || []).entries()) {
        const child = children.get(value)
        rows.push({
          code: value, qty_init: extra.pieces?.[index] ?? child?.qty,
          parent_code: code.code, layer: code.layer + 1, source: code.source,
          child, origin: split, label: '拆出码'
        })
        children.delete(value)
      }
    }
  }
  // 接口按根行汇总子行，可能还包含其他子行再次拆出的物料。无法推断直接上级码。
  for (const child of children.values()) {
    rows.push({ code: child.code, qty_init: child.qty, child, label: '关联子行' })
  }
  return rows
}
