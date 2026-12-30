/**
 * 对账关账页顶部 5 格态势总览条（方案 A）：
 * 1. 对账单据（总单数；副文案汇总已关账 / 已对平 / 在制进度）
 * 2. 未关账异常（固定统计未关账异常单据，与首页「对账异常」同口径；有已关账历史异常时在副文案补充）
 * 3. 待对账（领料对账员核对确认；存在公共待认领单且当前非公共池视角时提供独立可点副链直达公共池）
 * 4. 待关账复核（关账复核员审阅并逐单关账）
 * 5. 待复核冲销（月结门禁②，按冲销查看/复核权限展示）
 */
export function reconStatItems({
  sum,
  canViewReversals = false,
  canClose = false,
  tab = 'docs',
  recordId = null,
  scope = 'all',
  stateFilter = '',
  onlyIssues = false,
  checkStatusFilter = ''
} = {}) {
  if (!sum) return []

  const total = Number(sum.docs ?? 0)
  const matched = Number(sum.matched_docs ?? 0)
  const inUse = Number(sum.in_use_docs ?? 0)
  const closed = Number(sum.closed_docs ?? 0)
  const totalIssues = Number(sum.issue_docs ?? 0)
  const unclosedIssues = Number(sum.unclosed_issue_docs ?? 0)
  const closedIssues = Math.max(0, totalIssues - unclosedIssues)
  const pendingConfirm = Number(sum.pending_confirm ?? 0)
  const pendingClose = Number(sum.pending_close ?? 0)
  const unclaimed = Number(sum.unclaimed_docs ?? 0)
  const pendingReversals = Number(sum.pending_reversals ?? 0)

  const inDocsList = tab === 'docs' && recordId === null && !checkStatusFilter

  const items = [
    {
      key: 'total',
      label: '对账单据',
      value: total,
      unit: '张',
      valClass: total > 0 ? 'ink' : 'muted-v',
      tone: '',
      note: `已关账 ${closed} · 已对平 ${matched} · 在制 ${inUse}`,
      noteTitle: `已关账 ${closed} 张，已对平 ${matched} 张，在制使用中 ${inUse} 张`,
      active: inDocsList && !stateFilter && !onlyIssues,
      action: { type: 'docs', state: '', onlyIssues: false }
    },
    {
      key: 'issues',
      label: '未关账异常',
      value: unclosedIssues,
      unit: '张',
      valClass: unclosedIssues > 0 ? 'bad' : 'muted-v',
      tone: unclosedIssues > 0 ? 'danger' : '',
      note: closedIssues > 0
        ? `待处理异常（另有 ${closedIssues} 张已关账）`
        : '源单 / 物料 / 数量异常',
      noteTitle: closedIssues > 0
        ? `当前有 ${unclosedIssues} 张未关账异常单据；另有 ${closedIssues} 张含异常的历史单据已由关账复核员关账`
        : '核对退库源单、物料编码与数量一致性',
      active: inDocsList && stateFilter === 'UNCLOSED' && onlyIssues,
      action: { type: 'docs', state: 'UNCLOSED', onlyIssues: true }
    },
    {
      key: 'pending',
      label: '待对账',
      value: pendingConfirm,
      unit: '张',
      valClass: pendingConfirm > 0 ? 'a' : 'muted-v',
      tone: pendingConfirm > 0 ? 'warn' : '',
      note: '领料对账员核对确认',
      noteTitle: '待领料对账员核对并确认对账',
      subLink: unclaimed > 0 && scope !== 'unclaimed'
        ? {
            label: `待认领 ${unclaimed}`,
            title: '查看公共待认领池，认领后归入「我经手的单据」',
            tone: 'warn',
            action: { type: 'unclaimed' }
          }
        : null,
      active: inDocsList && stateFilter === 'PENDING' && !onlyIssues,
      action: { type: 'docs', state: 'PENDING', onlyIssues: false }
    },
    {
      key: 'confirmed',
      label: '待关账复核',
      value: pendingClose,
      unit: '张',
      valClass: pendingClose > 0 ? 'b' : 'muted-v',
      tone: pendingClose > 0 && canClose ? 'warn' : '',
      note: '关账复核员逐单关账',
      noteTitle: '经手人已确认对账，等待关账复核员审阅并逐单关账',
      active: inDocsList && stateFilter === 'CONFIRMED' && !onlyIssues,
      action: { type: 'docs', state: 'CONFIRMED', onlyIssues: false }
    }
  ]

  if (canViewReversals) {
    items.push({
      key: 'reversals',
      label: '待复核冲销',
      value: pendingReversals,
      unit: '笔',
      strongDividerBefore: true,
      tag: pendingReversals > 0 ? { text: '月结门禁', cls: 'gate' } : null,
      valClass: pendingReversals > 0 ? 'a' : 'muted-v',
      tone: pendingReversals > 0 ? 'warn' : '',
      note: canClose ? '可复核本人发起的冲销' : '进度跟踪 · 关账复核员处理',
      noteTitle: '月结前须由具有关账复核权限的人员处理，发起人具备权限时也可复核',
      active: tab === 'reversals',
      action: { type: 'tab', tab: 'reversals' }
    })
  }

  return items
}
