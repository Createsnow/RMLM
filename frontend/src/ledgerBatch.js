// 操作权限以服务端逐行返回的 actions 为准。删除权限与去向权限互不推导。
export const destinations = [
  { key: 'consume', label: '使用 / 损耗', deduct: true, proof: true, hint: '按行扣减结存，每行需提供照片。' },
  { key: 'return', label: '良品退库', deduct: true, hint: '按实退数量扣减结存，逐行生成退库核销待办。照片选填。' },
  { key: 'scrap', label: '报废退仓', deduct: true, proof: true, hint: '整件实物交仓。按行扣减结存并生成退库核销待办，须逐行附照片。' },
  { key: 'hold', label: 'WIP 暂存', proof: true, hint: '所选行统一暂存到指定库位，结存不变。' },
  { key: 'out', permission: 'go_out', label: '外出登记', proof: true, hint: '仅登记外出位置，持有人和结存不变。' },
  { key: 'move', label: '更新位置', hint: '更新所选行的存放位置，结存不变。' },
  { key: 'transfer', label: '转交他人', hint: '受让人确认接收后才变更持有人，结存不变。' }
]

// 与台账状态列的优先级一致。待转交单独拦截，避免扣完后无法接收。
export function statusBranch(row) {
  if (row.status !== 'S5' && row.lab_pending_count > 0) return 'lab'
  if (row.status === 'S3' && row.out_dest) return 'out'
  return 'normal'
}

function active(row) {
  return row.signed && !row.locked && !row.voided && !row.pending_transfer &&
    row.balance > 0 && ['S1', 'S2', 'S3', 'S4', 'S5'].includes(row.status)
}

function allowed(row, action) {
  return !!row.actions?.[action.permission || action.key]
}

export function canSelectLine(row) {
  return !!row.actions?.delete || (active(row) && destinations.some(action => allowed(row, action)))
}

export function batchOptions(rows) {
  if (rows.length < 2) return { error: '多行办理需至少选择 2 行' }
  if (rows.some(r => r.pending_transfer)) return { error: '存在待确认转交，请单独处理' }
  if (rows.some(r => r.status !== rows[0].status || statusBranch(r) !== statusBranch(rows[0]))) {
    return { error: '状态不同，请勾选相同状态的物料行' }
  }
  if (!rows.every(active)) return { error: '请勾选已签收、有结存且未锁定的在制物料' }
  const actions = destinations.filter(action => rows.every(r => allowed(r, action)))
  return actions.length ? { actions } : { error: '所选行没有共同可办理的去向' }
}

// 单行的报废入口还包括残料清零，整批报废仅支持整件退仓。
export function batchAction(actions, key) {
  return actions.find(action => action.key === (key === 'scrap_whole' ? 'scrap' : key))
}

export function selectionChanged(row, detail, actions) {
  return row.id !== detail.id || row.status !== detail.status || statusBranch(row) !== statusBranch(detail) ||
    row.holder_id !== detail.holder_id || +row.balance !== +detail.balance || !active(detail) ||
    actions.some(action => !allowed(detail, action))
}

export function quantityValid(value, balance) {
  return /^(?:\d+|\d*\.\d{1,3})$/.test(String(value).trim()) && +value > 0 && +value <= +balance
}

export function fillBlankBalances(rows, details) {
  for (const row of rows) {
    const detail = details[row.id]
    if (!String(detail.qty).trim()) detail.qty = String(row.balance)
  }
}

// 录入与核对共用校验结果。每行只定位首个待补字段，合计只计入有效数量。
export function batchProgress(action, rows, details) {
  const issues = []
  const totals = new Map()
  let cleared = 0
  rows.forEach((row, index) => {
    const detail = details[row.id]
    if (action.deduct) {
      if (!quantityValid(detail.qty, row.balance)) {
        issues.push({ index, type: 'qty' })
        return
      }
      // 台账最多三位小数，先换算为千分单位，避免浮点累加误差。
      totals.set(row.unit, (totals.get(row.unit) || 0) + Math.round(+detail.qty * 1000))
      if (+detail.qty === +row.balance) cleared++
    }
    if (detail.busy || (action.proof && !detail.photos.length)) issues.push({ index, type: 'photo' })
  })
  return { issues, cleared, totals: Array.from(totals, ([unit, n]) => `${n / 1000} ${unit}`) }
}

export function commonError(action, form, rows) {
  if (!action) return '请选择去向'
  switch (action.key) {
    case 'consume':
      if (!form.dest) return '请选择使用去向或损耗'
      if (form.dest === 'D01' && !form.ship_no.trim()) return '请填写出货单号'
      if (form.dest === 'D03' && !form.location_id) return '请选择产线工位'
      if (form.dest === 'D10' && !form.note.trim()) return '请填写收样方'
      if (form.dest === 'loss' && !form.loss_reason) return '请选择损耗原因'
      if (form.dest === 'loss' && form.loss_reason === 'L5' && !form.note.trim()) return '请填写损耗说明'
      break
    case 'scrap':
      if (!form.reason) return '请选择报废原因'
      break
    case 'out':
      if (!form.dest) return '请选择外出类型'
      if (!form.location_text.trim()) return '请填写外出位置'
      break
    case 'hold':
    case 'move':
      if (form.use_text ? !form.location_text.trim() : !form.location_id) return '请选择或填写位置'
      break
    case 'transfer':
      if (form.external ? !form.external_name.trim() : !form.to_user_id) return '请指定受让人'
      if (!form.external && rows.some(r => r.holder_id === form.to_user_id)) return '受让人不能是所选行的当前持有人'
      if (!form.reason.trim()) return '请填写转交原因'
      break
  }
  return ''
}

export function destinationError(action, form, rows, details) {
  const problem = commonError(action, form, rows)
  if (problem) return problem
  const issue = batchProgress(action, rows, details).issues[0]
  if (!issue) return ''
  const row = rows[issue.index]
  const name = `${row.material}（${row.code}）`
  if (issue.type === 'qty') {
    return `${name}的数量应大于 0 且不超过 ${row.balance} ${row.unit}，最多 3 位小数`
  }
  return details[row.id].busy ? `${name} 照片上传中` : `请添加${name}的照片`
}

// 只带当前去向的字段。按行保留用户核对过的快照，提交时由后端再校验。
export function destinationRequest(action, form, rows, details) {
  const items = rows.map(row => {
    const detail = details[row.id]
    const item = {
      line_id: row.id, status: row.status, status_branch: statusBranch(row),
      holder_id: row.holder_id, balance: row.balance
    }
    if (action.deduct) item.qty = +detail.qty
    if (action.key !== 'transfer') item.photos = [...detail.photos]
    return item
  })
  const body = { action: action.key, items }
  if (action.key !== 'transfer') body.note = form.note.trim()
  switch (action.key) {
    case 'consume':
      if (form.dest === 'loss') {
        body.is_loss = true
        body.loss_reason = form.loss_reason
      } else {
        body.dest = form.dest
        if (form.dest === 'D01') body.ship_no = form.ship_no.trim()
        if (form.dest === 'D03') body.location_id = form.location_id
      }
      break
    case 'scrap':
      body.reason = form.reason
      if (form.box) body.box = form.box
      break
    case 'out':
      body.dest = form.dest
      body.location_text = form.location_text.trim()
      break
    case 'move':
    case 'hold':
      if (action.key === 'move' && form.use_text) body.location_text = form.location_text.trim()
      else body.location_id = form.location_id
      break
    case 'transfer':
      body.reason = form.reason.trim()
      if (form.external) body.external_name = form.external_name.trim()
      else body.to_user_id = form.to_user_id
      break
  }
  return body
}
