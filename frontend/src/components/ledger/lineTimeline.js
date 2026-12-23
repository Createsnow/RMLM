import { buildLifecycleSteps } from '../../ledgerFlow.js'

// 速览抽屉保留自己的五步引导，完整详情按实物流转展示四个节点。
export function materialSteps(line) {
  const [issue, sign, use] = buildLifecycleSteps(line)
  const pending = line.lab_pending?.length
  if (pending && use.status === 'active') use.desc = pending + ' 次实验待回填'
  const end = {
    S6: ['warning', '等待领料对账员处理'],
    S7: ['done', '已完成'],
    VOID: ['error', '已冲销作废']
  }[line.status] || ['wait', '结存 ' + line.balance + ' ' + line.unit]
  return [
    { ...issue, key: 'archive' },
    { ...sign, key: 'sign' },
    { ...use, key: 'flow' },
    { key: 'close', no: 4, title: '结案', status: end[0], desc: end[1] }
  ]
}

export function timelineGroups(line) {
  const labs = new Set(line.lab_pending)
  const pendingReversals = new Set()
  const reversals = new Set()
  const groups = { all: [...line.events].reverse(), photos: [], labs: [], reversals: [], sign: [], flow: [] }
  for (const e of line.events) {
    if (e.etype !== 'REVERSAL') continue
    reversals.add(e.reverses_id)
    if (e.status === 'PENDING') pendingReversals.add(e.reverses_id)
  }
  for (const e of groups.all) {
    if (e.photos?.length) groups.photos.push(e)
    if (labs.has(e.id)) groups.labs.push(e)
    if (e.etype === 'REVERSAL' || e.reversed || reversals.has(e.id)) groups.reversals.push(e)
    if (['SIGN', 'SPLIT_IN'].includes(e.etype)) groups.sign.push(e)
    else groups.flow.push(e)
  }
  return { groups, labs, pendingReversals }
}

export function canReverseEvent(e, pendingReversals) {
  return ['CONSUME', 'RETURN', 'SCRAP', 'SPLIT_OUT'].includes(e.etype) &&
    e.status === 'EFFECTIVE' && !e.reversed && !pendingReversals.has(e.id)
}
