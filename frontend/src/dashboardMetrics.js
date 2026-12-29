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

function fmtAmountHint(amount) {
  if (amount == null || amount === '') return '已签收且有结存'
  const num = Number(amount)
  if (!Number.isFinite(num)) return '已签收且有结存'
  return `在制金额 ¥${num.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`
}

/**
 * 首页 5 格核心态势条（所有岗位统一严格输出 5 项，消除冗余与折行挤压）：
 * - 退库 + 对账岗（领料对账员 / 管理员）：待我处理、退库待核销（附待收实物副入口）、对账异常、在制结存（附待签收副入口）、超期未结案
 * - 仅退库岗：待我处理、退库待核销（附待收实物副入口）、待签收、在制结存、超期未结案
 * - 仅对账岗（关账复核员）：待我处理、对账异常（附待关账提示）、在制结存、超期未结案、待核销行
 * - 审核 / 管理只读岗：待我处理、待签收、在制结存、超期未结案、对账异常（只读）
 * - 普通申请人：待我处理、待签收、在制结存、超期未结案、待核销行
 */
export function dashboardMetrics({ counts = {}, todoCount, ops, canReturn, reconScope, disposal, recon }) {
  const todos = {
    key: 'todos',
    label: '待我处理',
    value: todoCount,
    unit: '项',
    hint: '任务与通知',
    path: dashboardTodoPath(),
    tone: 'primary'
  }

  const toSign = {
    key: 'to_sign',
    label: '待签收',
    value: counts.to_sign,
    unit: '行',
    hint: '可见范围待签',
    path: ledgerPath('S0'),
    tone: 'primary'
  }

  const active = {
    key: 'active',
    label: '在制结存',
    value: counts.active,
    unit: '行',
    hint: fmtAmountHint(counts.balance_amount),
    path: ledgerPath('active')
  }

  const overdue = {
    key: 'overdue',
    label: '超期未结案',
    value: counts.overdue,
    unit: '行',
    hint: '已过预计归还日',
    path: ledgerPath('S5'),
    tone: 'danger'
  }

  const docPending = {
    key: 'doc_pending',
    label: '待核销行',
    value: counts.doc_pending,
    unit: '行',
    hint: '结存归零待核销',
    path: ledgerPath('S6'),
    tone: 'warn'
  }

  const returnsCard = canReturn
    ? {
        key: 'returns',
        label: '退库待核销',
        value: disposal?.return_pending_events,
        unit: '条',
        hint: '良品与整件报废',
        path: '/returns?view=pending&from=dashboard',
        tone: 'warn',
        subLink: disposal?.return_pending_receive != null
          ? {
              key: 'receive',
              label: `待收实物 ${Number(disposal.return_pending_receive).toLocaleString('zh-CN')} 单`,
              value: disposal.return_pending_receive,
              path: '/returns?view=receive&from=dashboard'
            }
          : null
      }
    : null

  const pendingCloseHint = reconScope === 'all' && counts.recon_pending_close != null
    ? `全部 · 待关账 ${Number(counts.recon_pending_close).toLocaleString('zh-CN')} 单`
    : (reconScope === 'mine' ? '本人经手 · 未关账' : '全部 · 未关账')

  const reconCard = reconScope
    ? {
        key: 'recon',
        label: '对账异常',
        value: recon?.unclosed_issue_docs,
        unit: '单',
        hint: pendingCloseHint,
        path: `/recon?tab=docs&scope=${reconScope}&issues=1&unclosed=1`,
        tone: 'danger'
      }
    : ops
      ? {
          key: 'recon',
          label: '对账异常',
          value: counts.recon_open,
          unit: '单',
          hint: '全部 · 未关账',
          tone: 'danger'
        }
      : null

  if (returnsCard && reconScope) {
    return [
      todos,
      returnsCard,
      reconCard,
      {
        ...active,
        subLink: counts.to_sign != null
          ? {
              key: 'to_sign',
              label: `待签收 ${Number(counts.to_sign).toLocaleString('zh-CN')} 行`,
              value: counts.to_sign,
              path: ledgerPath('S0')
            }
          : null
      },
      overdue
    ]
  }
  if (returnsCard) {
    return [todos, returnsCard, toSign, active, overdue]
  }
  if (reconScope) {
    return [todos, reconCard, active, overdue, docPending]
  }
  if (ops) {
    return [todos, toSign, active, overdue, reconCard]
  }
  return [todos, toSign, active, overdue, docPending]
}
