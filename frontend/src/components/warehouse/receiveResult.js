/** 重复收货沿用首次责任人。单张和批量页面都展示同一结果。 */
export function receiptNotice(docs) {
  const existing = docs.filter(d => d.already_received)
  if (!existing.length) return ''
  const first = existing[0]
  const who = first.received_by ? '由' + first.received_by : ''
  const when = first.received_at ? '于 ' + first.received_at + ' ' : ''
  const count = docs.length > 1 ? `本次新收 ${docs.length - existing.length} 张，已有 ${existing.length} 张收货。` : ''
  return `${count}${first.no} 已${who}${when}确认收货，保留首次记录。`
}
