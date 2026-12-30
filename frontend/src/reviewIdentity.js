// 资格由服务端逐单判定。姓名、代提交人或代理身份都不能用来推断本人操作。
export function canSelfApprove(row, userId) {
  return userId != null && row?.can_approve === true && (row.holder_id ?? row.user_id) === userId
}

export function canReviewReversal(row, canClose) {
  return canClose && row?.status === 'PENDING' && row.can_review === true
}

export function canSelfReviewReversal(row, canClose, userId) {
  return userId != null && canReviewReversal(row, canClose) && row.operator_id === userId
}
