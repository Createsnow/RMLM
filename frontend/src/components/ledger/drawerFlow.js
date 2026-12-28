import { eventStatusLabel, fmtDueCountdown, pendingRequestSummary } from '../../ledgerFlow.js'
import { qtyDiff, qtySum } from '../../utils/reconCompare.js'
import { pendingReturnQty } from './drawerReturns.js'
import { eventTitle } from './lineQuantity.js'
import { canReverseEvent, timelineGroups } from './lineTimeline.js'

const DEDUCT_TYPES = new Set(['CONSUME', 'SPLIT_OUT', 'RETURN', 'SCRAP'])

// 接口返回服务器当地时间。只计算日期加 30 天，保持原送检时刻，不转换浏览器时区。
export function labDeadline(createdAt) {
  if (!createdAt || createdAt.length < 10) return '—'
  const date = new Date(createdAt.slice(0, 10) + 'T00:00:00Z')
  if (Number.isNaN(date.getTime())) return '—'
  date.setUTCDate(date.getUTCDate() + 30)
  return date.toISOString().slice(0, 10) + (createdAt.length >= 16 ? ' ' + createdAt.slice(11, 16) : '')
}

export function eventTone(e, labPending = false) {
  if (e.reversed || e.status === 'CANCELLED' || e.status === 'REJECTED') return 'muted'
  if (e.status === 'PENDING' || labPending) return 'warn'
  switch (e.etype) {
    case 'SIGN':
    case 'SPLIT_IN':
    case 'CONCLUSION':
    case 'QCONFIRM':
    case 'UNLOCK':
      return 'ok'
    case 'CONSUME':
      return e.is_loss ? 'warn' : 'primary'
    case 'SPLIT_OUT':
      return 'purple'
    case 'RETURN':
      return 'teal'
    case 'SCRAP':
      return 'bad'
    case 'HOLD':
    case 'MOVE':
    case 'TRANSFER_REQ':
    case 'TRANSFER_OK':
      return 'indigo'
    case 'RENEW':
    case 'DUE_CHANGE':
      return 'warn'
    case 'REVERSAL':
      return 'muted'
    default:
      return 'primary'
  }
}

export function eventBrief(e, dictName) {
  if (e.etype === 'REVERSAL') return `冲销原记录 #${e.reverses_id}`
  if (e.etype === 'CONCLUSION') return e.extra?.for ? `回填送检 #${e.extra.for}` : '实验结论回填'
  if (e.etype === 'RETURN') return '退回仓库'
  if (e.etype === 'SCRAP') {
    const r = dictName?.('SCRAP_REASON', e.scrap_reason) || e.scrap_reason || '整件报废'
    return e.box ? `${r} · ${e.box}` : r
  }
  if (e.etype === 'CONSUME' && e.is_loss) {
    return dictName?.('LOSS_REASON', e.loss_reason) || e.loss_reason || '损耗'
  }
  if (e.etype === 'CONSUME') {
    const parts = [e.dest ? (dictName?.('DEST', e.dest) || e.dest) : '正常耗用']
    if (e.extra?.ship_no) parts.push(`出货单 ${e.extra.ship_no}`)
    if (e.location) parts.push(e.location)
    return parts.filter(Boolean).join(' · ')
  }
  if (e.etype === 'SPLIT_OUT') {
    const pieces = e.extra?.pieces?.length ? `拆出 ${e.extra.pieces.join(' / ')}` : '拆分换码'
    const count = e.extra?.children?.length ? `${e.extra.children.length} 个子行` : ''
    return [pieces, count].filter(Boolean).join(' · ')
  }
  if (e.etype === 'TRANSFER_REQ') {
    return e.to_user ? `发起转交 → ${e.to_user}` : `外部待认领 · ${e.extra?.external || '—'}`
  }
  if (e.etype === 'TRANSFER_OK') return e.to_user ? `持有人变更为 ${e.to_user}` : '转交确认生效'
  if (e.etype === 'HOLD' || e.etype === 'MOVE') return e.location || e.note || '更新存放位置'
  if (e.etype === 'DUE_CHANGE') return e.extra?.new_date ? `改归还日至 ${e.extra.new_date}` : '申请改归还日'
  if (e.etype === 'RENEW') return e.extra?.months ? `长周期续期 ${e.extra.months} 个月` : '长周期续期'
  if (e.etype === 'SIGN') return e.code ? `签收码 ${e.code}` : '本人签收实物'
  if (e.etype === 'SPLIT_IN') return e.extra?.from ? `拆自 ${e.extra.from}` : '子行拆入生效'
  return e.note || e.reason || e.location || '—'
}

export function drawerTodoCount(line) {
  if (!line || line.voided || line.status === 'VOID') return 0
  let count = line.lab_pending?.length || 0
  const pendingRet = +(pendingReturnQty(line) || 0)
  if (pendingRet > 0) count += 1
  if (line.status === 'S0' || line.locked || line.pending_transfer || line.status === 'S5') count += 1
  return count
}

function erpBadge(line) {
  if (line.erp_cancel_status === 'B') return { label: '已作废', tone: 'bad' }
  if (line.erp_approved === false) return { label: '未审核', tone: 'warn' }
  if (line.erp_approved === true) return { label: '审核有效', tone: 'ok' }
  return { label: line.parent_id ? '子行拆入' : '已生成', tone: 'ok' }
}

/**
 * 构建 F3 左侧完整有向流向链：
 * 1. 源头节点（申请与开单绑定 / 父行拆分生成）
 * 2. 每一个真实发生的流转事件（按时间正序，一步不漏，含逐笔结存推演）
 * 3. 常驻【当前节点】（脉冲高亮物料实时所处环节）
 * 4. 后续待达成节点（虚线箭头指向结案归档）
 */
export function buildFlowNodes(line, dictName) {
  if (!line) return []
  const unit = line.unit || ''
  const events = Array.isArray(line.events) ? line.events : []
  const { labs: labSet, pendingReversals } = timelineGroups({ events, lab_pending: line.lab_pending || [] })
  const byId = new Map(events.map(e => [e.id, e]))
  const conclusionsByLab = new Map()
  for (const e of events) {
    if (e.etype === 'CONCLUSION' && e.status === 'EFFECTIVE' && e.extra?.for) {
      const targetId = Number(e.extra.for)
      if (!conclusionsByLab.has(targetId)) conclusionsByLab.set(targetId, [])
      conclusionsByLab.get(targetId).push(e)
    }
  }

  const nodes = []
  const erp = erpBadge(line)
  const docSub = line.erp_doc_no
    ? `${line.erp_doc_no}${line.erp_line_no != null ? ` #${line.erp_line_no}` : ''}`
    : line.parent_id ? `父行 #${line.parent_id}` : (line.requisition?.no || line.requisition_no || '台账来源')

  nodes.push({
    key: 'bind',
    kind: 'bind',
    stage: 'bind',
    title: line.parent_id ? '父行拆分生成' : '申请与开单绑定',
    sub: docSub,
    balText: `${line.qty ?? '—'}${unit}`,
    tone: erp.tone,
    badge: erp.label,
    isPast: true
  })

  // 逐笔推演结存：有 SIGN/SPLIT_IN 时从 0 启账，否则已签收行从初始量启账。
  const hasStartEvent = events.some(e => (e.etype === 'SIGN' || e.etype === 'SPLIT_IN') && e.status === 'EFFECTIVE')
  let running = line.signed && !hasStartEvent ? String(line.qty ?? '0') : '0'

  for (const e of events) {
    const beforeBal = running
    let delta = '不扣量'
    let balText = `结存 ${running}`

    if ((e.etype === 'SIGN' || e.etype === 'SPLIT_IN') && e.status === 'EFFECTIVE') {
      const initQty = String(line.qty ?? e.qty ?? '0')
      running = initQty
      delta = `+${initQty}`
      balText = `0→${running}`
    } else if (DEDUCT_TYPES.has(e.etype) && e.status === 'EFFECTIVE') {
      const next = qtyDiff(running, e.qty)
      if (next !== null) running = next
      delta = `−${e.qty}`
      balText = `${beforeBal}→${running}`
    } else if (e.etype === 'REVERSAL' && e.status === 'EFFECTIVE') {
      const orig = byId.get(e.reverses_id)
      if (orig && DEDUCT_TYPES.has(orig.etype)) {
        const next = qtySum([running, orig.qty])
        if (next !== null) running = next
        delta = `+${orig.qty}`
        balText = `${beforeBal}→${running}`
      }
    }

    const isLabPending = labSet.has(e.id)
    const isPendingRev = pendingReversals.has(e.id)
    const tone = eventTone(e, isLabPending)
    const statusTag = e.reversed
      ? '已冲销'
      : isPendingRev
        ? '冲销待复核'
        : e.status !== 'EFFECTIVE'
          ? eventStatusLabel(e)
          : isLabPending
            ? '待回填'
            : ''

    nodes.push({
      key: `ev:${e.id}`,
      kind: 'event',
      stage: e.etype === 'SIGN' || e.etype === 'SPLIT_IN' ? 'sign'
        : e.etype === 'RETURN' || e.etype === 'SCRAP' ? 'return' : 'flow',
      event: e,
      title: eventTitle(e, dictName),
      sub: `${e.created_at?.slice(5, 16) || '—'} · ${e.operator || '—'}`,
      brief: eventBrief(e, dictName),
      beforeBal,
      afterBal: running,
      delta,
      balText,
      tone,
      statusTag,
      isLabPending,
      isPendingRev,
      conclusions: conclusionsByLab.get(e.id) || [],
      reversible: canReverseEvent(e, pendingReversals),
      isPast: true
    })
  }

  // 常驻【当前节点】：明确呈现物料此时此刻所处状态
  const pendingRet = pendingReturnQty(line)
  const pendingRetNum = +(pendingRet || 0)
  const labCount = line.lab_pending?.length || 0
  const dueInfo = fmtDueCountdown(line)

  if (line.voided || line.status === 'VOID') {
    nodes.push({
      key: 'now', kind: 'now', stage: 'close', isNow: true,
      title: '已作废',
      sub: '该领用行已因冲销作废，仅供追溯',
      balText: '—',
      tone: 'muted', badge: '当前'
    })
  } else if (line.locked) {
    nodes.push({
      key: 'now', kind: 'now', stage: 'flow', isNow: true,
      title: '结存异常已锁定',
      sub: line.lock_reason || '需管理员核查并冲销修正后解锁',
      balText: `存 ${line.balance}`,
      tone: 'bad', badge: '当前'
    })
    nodes.push({
      key: 'future:close', kind: 'future', stage: 'close', isFuture: true,
      title: '结案归档', sub: '解锁并归零单齐后结案', balText: '待达成', tone: 'muted'
    })
  } else if (line.status === 'S0') {
    const blocked = Boolean(line.sign_mismatch || line.erp_approved === false)
    const sub = line.sign_mismatch
      ? line.sign_mismatch
      : line.erp_cancel_status === 'B'
        ? '金蝶出库单已作废'
        : line.erp_approved === false
          ? '等待金蝶审核生效'
          : `待 ${line.holder} 本人签收`
    nodes.push({
      key: 'now', kind: 'now', stage: 'sign', isNow: true,
      title: blocked ? '待签收（暂不可签）' : '待本人签收',
      sub,
      balText: `待签 ${line.qty}`,
      tone: blocked ? 'bad' : 'warn', badge: '当前'
    })
    nodes.push({
      key: 'future:flow', kind: 'future', stage: 'flow', isFuture: true,
      title: '在制流转', sub: '签收后开启去向登记', balText: '—', tone: 'muted'
    })
    nodes.push({
      key: 'future:close', kind: 'future', stage: 'close', isFuture: true,
      title: '结案归档', sub: '结存归零且单据齐全后结案', balText: '待达成', tone: 'muted'
    })
  } else if (line.status === 'S6') {
    nodes.push({
      key: 'now', kind: 'now', stage: 'return', isNow: true,
      title: '退库待核销',
      sub: `待核销 ${pendingRet ?? '—'} ${unit}（良品 ${line.return_pending} · 报废 ${line.scrap_pending}）`,
      balText: '存 0',
      tone: 'warn', badge: '当前'
    })
    nodes.push({
      key: 'future:close', kind: 'future', stage: 'close', isFuture: true,
      title: '结案归档', sub: '退库单核销满额后自动结案', balText: '待达成', tone: 'muted'
    })
  } else if (line.status === 'S7') {
    nodes.push({
      key: 'now', kind: 'now', stage: 'close', isNow: true,
      title: labCount ? '已结案 · 待补实验结论' : '已结案（流程闭环）',
      sub: labCount ? `实物已结案，尚有 ${labCount} 项 D02 待回填` : '结存已归零且关联单据齐全',
      balText: '存 0',
      tone: labCount ? 'warn' : 'ok', badge: '当前'
    })
  } else {
    const isOver = line.status === 'S5'
    const extras = []
    if (line.pending_transfer) extras.push('转交待确认')
    if (line.pending_request) extras.push(pendingRequestSummary(line.pending_request))
    if (pendingRetNum > 0) extras.push(`待核销 ${pendingRet}`)
    if (labCount > 0) extras.push(`待回填 ${labCount}`)
    const stateTitle = isOver
      ? `超期未结案（${dueInfo.text}）`
      : line.status === 'S3'
        ? (line.out_dest ? `外出中（${line.location || '临时位置'}）` : `WIP 暂存（${line.location || '库位'}）`)
        : `${line.status_name || '在制流转'}（${line.holder}）`
    nodes.push({
      key: 'now', kind: 'now', stage: 'flow', isNow: true,
      title: stateTitle,
      sub: extras.length ? `存 ${line.balance} ${unit} · ${extras.join(' · ')}` : `当前结存 ${line.balance} ${unit} · ${dueInfo.text}`,
      balText: `存 ${line.balance}`,
      tone: isOver ? 'bad' : (labCount || line.pending_transfer) ? 'warn' : 'primary',
      badge: '当前'
    })
    nodes.push({
      key: 'future:close', kind: 'future', stage: 'close', isFuture: true,
      title: '结案归档',
      sub: '结存归零且退库核销齐全后结案',
      balText: '待达成',
      tone: 'muted'
    })
  }

  return nodes
}
