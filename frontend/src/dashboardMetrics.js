// 看板按已签收且有结存统计。在制流转和已超期均有结存，待签收不计入。
export function hasActiveBalance(row) {
  return row.signed && row.status !== 'VOID' && Number(row.balance) > 0
}

function ledgerPath(status) {
  return `/ledger?status=${status}&scope=visible&from=dashboard`
}

export function dashboardTodoPath(kind) {
  return '/todos?scope=mine&from=dashboard' + (kind ? `&kind=${encodeURIComponent(kind)}` : '')
}

export function dashboardMetrics({ counts, todoCount, ops, canReturn, reconScope, disposal, recon }) {
  const cards = []
  if (canReturn) {
    cards.push(
      { key: 'returns', label: '待退库核销', value: disposal?.return_pending_events, unit: '条',
        hint: '良品与整件报废', path: '/returns?view=pending&from=dashboard', tone: 'warn' },
      { key: 'receive', label: '待收货', value: disposal?.return_pending_receive, unit: '单',
        hint: '按金蝶退库单', path: '/returns?view=receive&from=dashboard', tone: 'warn' }
    )
  } else if (ops) {
    // 无退库权限的岗位只保留原有报废行数，不请求作业明细或全量退库汇总。
    cards.push({ key: 'scrap', label: '报废待核销', value: counts.scrap_pending, unit: '行',
      hint: '仅结存归零行', tone: 'warn' })
  }
  if (reconScope) {
    cards.push({ key: 'recon', label: '对账异常', value: recon?.unclosed_issue_docs, unit: '单',
      hint: reconScope === 'mine' ? '本人经手 · 未关账' : '全部 · 未关账',
      path: `/recon?tab=docs&scope=${reconScope}&issues=1&unclosed=1`, tone: 'danger' })
  } else if (ops) {
    cards.push({ key: 'recon', label: '对账异常', value: counts.recon_open, unit: '单',
      hint: '全部 · 未关账', tone: 'danger' })
  }
  const active = { key: 'active', label: '在制结存', value: counts.active, unit: '行',
    hint: '已签收且有结存', path: ledgerPath('active') }
  const toSign = { key: 'to_sign', label: '待签收', value: counts.to_sign, unit: '行',
    hint: '可见范围', path: ledgerPath('S0'), tone: 'primary' }
  const pending = { key: 'doc_pending', label: '结存归零待核销', value: counts.doc_pending, unit: '行',
    hint: '按领用行统计', path: ledgerPath('S6'), tone: 'warn' }
  const todos = { key: 'todos', label: '待我处理', value: todoCount, unit: '项',
    hint: '任务与通知', path: dashboardTodoPath(), tone: 'primary' }
  const overdue = { key: 'overdue', label: '超期未结案', value: counts.overdue, unit: '行',
    hint: '已过归还日', path: ledgerPath('S5'), tone: 'danger' }
  const lines = { key: 'lines', label: '累计领用行', value: counts.lines, unit: '行',
    hint: '可见范围', path: ledgerPath('all') }
  // 退库岗位优先展示核销和收货，其余岗位保持原顺序，首项仍是个人待办。
  return canReturn
    ? [...cards, active, toSign, pending, todos, overdue, lines]
    : [todos, active, toSign, overdue, pending, ...cards, lines]
}
