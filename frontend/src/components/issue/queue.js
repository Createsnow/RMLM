// 只对已审批且未开齐的申请分组。释放接单不影响已有领用行。
export const stageTones = { 待接单: 'warn', 待配单: 'blue', 待补单: 'purple', 他人已接: 'muted' }

export function issueStage(req, userId) {
  if (!req.issue_claimed_by_id) return '待接单'
  if (req.issue_claimed_by_id !== userId) return '他人已接'
  return req.has_lines ? '待补单' : '待配单'
}

export function issueProgress(req) {
  if (req.issued_item_count) return `已开齐 ${req.issued_item_count}/${req.total_item_count} 项`
  if (req.partial_item_count) return `${req.partial_item_count} 项部分开单`
  return `待开 ${req.total_item_count} 项`
}

export function issueGroups(requests, userId) {
  const groups = { 全部: [], 待接单: [], 待配单: [], 待补单: [] }
  const mine = []
  const others = []
  for (const req of requests) {
    const stage = issueStage(req, userId)
    if (stage === '他人已接') {
      others.push(req)
    } else {
      groups[stage].push(req)
      if (stage !== '待接单') mine.push(req)
    }
  }
  // 同一优先级内保持接口顺序，待配和待补不彼此插队。
  groups.全部 = [...mine, ...groups.待接单, ...others]
  return groups
}

export function filterForRequest(req, userId) {
  const stage = issueStage(req, userId)
  return stage === '他人已接' ? '全部' : stage
}
