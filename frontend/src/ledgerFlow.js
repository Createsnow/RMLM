/**
 * 领用台账全生命周期流程引擎（PC 台账、物料详情、速览抽屉与移动端共用）。
 *
 * 将后端状态（S0–S7 / VOID）、待处理事件（转交、D02 实验结论、延期审批、退废待挂单、锁行）
 * 与当前登录人权限结合，统一推导出：
 *   1. 5 步全生命周期进度（开单绑定 → 本人签收 → 在制流转 → 退废核销 → 已结案）
 *   2. 当前责任方与「下一步该做什么」明确指引
 *   3. 聚焦主动作 & 按业务场景分组的可执行操作
 */

export const PIPELINE_STAGES = [
  {
    key: 'S0',
    step: 1,
    label: '待签收',
    short: '待签收',
    sub: '本人拍照签收',
    tone: 'warning',
    guideTitle: '① 实物交接签收阶段',
    guide: '领料对账员已在金蝶开单并绑定生成台账行。收到实物后由使用人本人点击「立即签收」拍照留证（接仓储须扫实物条码）；签收后自动进入「在制流转」。若绑错单据请联系领料对账员撤销绑定。'
  },
  {
    key: 'in_use',
    step: 2,
    label: '在制流转',
    short: '在制流转',
    sub: '使用 · 暂存 · 转交',
    tone: 'primary',
    guideTitle: '② 在制使用与流转阶段',
    guide: '已签收且结存 > 0 的在制物料。按实际去向登记：用掉记「使用 / 损耗」、拆份记「拆分换码」、暂不用记「WIP 暂存 / 外出」、交同事记「转交」；用完清零直接结案，余料可用请「退库」、判废请「报废」。'
  },
  {
    key: 'S5',
    step: 2,
    isAlert: true,
    label: '超期未结案',
    short: '超期',
    sub: '须清零或改期',
    tone: 'danger',
    guideTitle: '超期催办处置（禁止暂存 / 外出）',
    guide: '已超过预计归还日且仍有结存（标准类超期满 14 天且无动作将自动冻结新领用）。请尽快三选一：① 补登已发生的使用 / 损耗 ② 将余料「退库」或「报废」清零 ③ 确需继续使用则申请「改归还日 / 续期」待审核。'
  },
  {
    key: 'S6',
    step: 3,
    label: '待单据核销',
    short: '待单据',
    sub: '等领料对账员核销退库单',
    tone: 'warning',
    guideTitle: '③ 等待金蝶退库单核销阶段',
    guide: '持有人已完成实物退库或报废退库（结存已归零，持有人无需再扣料）。当前由领料对账员在「出入库作业 → 退库核销」匹配金蝶退库单（其他入库单），核销满额后自动结案。'
  },
  {
    key: 'S7',
    step: 4,
    label: '已结案',
    short: '已结案',
    sub: '结存归零闭环',
    tone: 'success',
    guideTitle: '④ 已结案归档',
    guide: '实物结存已归零且关联单据齐全。可点开任意行追溯事件流水与现场照片。如有误登，请联系具备冲销发起或关账复核权限的人员发起冲销。'
  }
]

export const STAGE_GUIDE_MAP = {
  todo: {
    tone: 'primary',
    guideTitle: '待我立即处理的台账',
    guide: '聚合当前需要您本人操作或确认的物料（待本人签收、待确认接收转交、超期未结案、7 日内到期、待回填实验结论、待核销退库单、待指派外部转交等），按紧急程度排序，办结后自动移出。'
  },
  active: {
    tone: 'neutral',
    guideTitle: '未结案物料总览（待签收 + 在制流转 + 超期）',
    guide: '全生命周期主线：① 待签收 → ② 在制流转（超期标红） → ③ 待单据核销（退 / 废时）→ ④ 已结案。点击上方任意阶段节点可按流程聚焦，行右侧可直接办理当前一步。'
  },
  all: {
    tone: 'neutral',
    guideTitle: '全量领用台账',
    guide: '展示当前权限范围内的全部领用行（含待单据核销与已结案），默认按待办紧急度排序；点击上方阶段节点可聚焦单个环节。'
  },
  ...Object.fromEntries(PIPELINE_STAGES.map(s => [s.key, { tone: s.tone, guideTitle: s.guideTitle, guide: s.guide }]))
}

export const IN_USE_SUBFILTERS = [
  { key: '', label: '全部流转' },
  { key: 'S1', label: '在制未使用' },
  { key: 'S2', label: '使用中' },
  { key: 'S3', label: 'WIP 暂存 / 外出' },
  { key: 'S4', label: '已转交' },
  { key: 'due_soon', label: '7 日内到期' }
]

const sharedScenarios = [
  { when: '刚拿到实物（S0 待签收）', action: '本人签收', detail: '使用人本人拍照留证（接仓储须扫实物条码），不允许代签；签收后开启在制流转。' },
  { when: '研发用掉了 / 送实验 / 送样', action: '使用 / 损耗', detail: '扣减结存并拍照：D01 填出货单、D02 须 30 天内回填实验结论、D03 选产线工位、D10 写收样方；损耗选 L1–L5。' },
  { when: '一盘 / 一件要拆成多份', action: '拆分换码', detail: '拆出 + 损耗 + 余量 = 当前结存；原码失效，子份与余量均换新码并打印新标签。' },
  { when: '暂时不用但后续还要用', action: 'WIP 暂存 / 外出', detail: '不扣结存仅记位置；暂存选固定库位（超 30 天进周报），委外 / 展会 / 出差用「外出」；超期行禁止暂存或外出。' },
  { when: '实物交给同事继续使用', action: '转交他人', detail: '对方确认接收后持有人与超期责任同步转移；通讯录外人员由领料对账员先指派账号。' },
]
const returnScenario = { when: '用完有剩余且物料仍可用', action: '退库', detail: '登记后立即扣减结存；实物交仓后由领料对账员在「出入库作业 → 退库核销」匹配金蝶退库单（其他入库单）结案。' }
const extendScenario = { when: '临近到期或超期仍需使用', action: '改归还日 / 续期', detail: '优先由持有人的直属上级主审，有效代理人也可审核。持有人具备审核权限时可自审。通过后延长归还日。长周期物料每季度初须做「季度在用确认」。' }

export const SCENARIO_CHEATSHEET = [
  ...sharedScenarios, returnScenario,
  { when: '用完残料 或 实物判废', action: '报废退库', detail: '残料按损耗 L2 直接清零结案；整件报废拍照后实物交仓，由领料对账员在「出入库作业 → 退库核销」统一匹配金蝶退库单（其他入库单）核销。' },
  extendScenario
]
export const LEDGER_SCENARIOS = [
  {
    ledgerOnly: true, when: '勾选一行或多行物料', action: '办理所选物料',
    detail: '勾选 1 行打开单行办理。勾选多行时，状态须相同。点击物料行切换查看，统一选择去向，逐行核对数量和照片后整批提交。'
  },
  ...sharedScenarios, { ...returnScenario, action: '良品退库' },
  { when: '整件实物判废', action: '报废退仓', detail: '填写退仓数量、选择原因并拍照，交回仓库后由领料对账员核销。' },
  { when: '用完后残料无法回收', action: '残料清零', detail: '在单行弹窗中拍照确认，全部余量按 L2 损耗清零，无需退仓。' },
  extendScenario
]

export function stageKeyOf(line) {
  if (!line) return 'all'
  const st = line.status
  if (st === 'S0') return 'S0'
  if (st === 'S5') return 'S5'
  if (st === 'S6') return 'S6'
  if (st === 'S7') return 'S7'
  if (['S1', 'S2', 'S3', 'S4'].includes(st)) return 'in_use'
  return st || 'all'
}

export function fmtDueCountdown(line) {
  if (!line?.due_date) return { text: '—', tone: 'muted' }
  if (['S6', 'S7', 'VOID'].includes(line.status)) {
    return { text: line.due_date, tone: 'muted' }
  }
  const d = line.days_to_due
  if (typeof d !== 'number' || Number.isNaN(d)) {
    return { text: line.due_date, tone: line.overdue ? 'danger' : 'normal' }
  }
  if (d < 0) return { text: `超期 ${Math.abs(d)} 天`, tone: 'danger' }
  if (d === 0) return { text: '今日到期', tone: 'warning' }
  if (d <= 7) return { text: `剩 ${d} 天`, tone: 'warning' }
  return { text: `剩 ${d} 天`, tone: 'muted' }
}

function pendingDocSummary(line) {
  const parts = []
  if (+(line.return_pending || 0) > 0) parts.push(`退库 ${line.return_pending}${line.unit || ''}`)
  if (+(line.scrap_pending || 0) > 0) parts.push(`报废 ${line.scrap_pending}${line.unit || ''}`)
  return parts.join('、')
}

export function eventStatusLabel(e) {
  if (e.status === 'PENDING') {
    if (e.etype === 'REVERSAL') return '待复核'
    return e.etype === 'TRANSFER_REQ' && !e.to_user ? '待认领' : '待确认'
  }
  if (e.etype === 'REVERSAL' && e.status === 'REJECTED') return '已驳回'
  return { ASSIGNED: '已指派', CANCELLED: '已撤回' }[e.status] || '已拒绝'
}

export function pendingRequestSummary(req) {
  if (!req) return ''
  if (req.etype === 'RENEW') return `续期 ${req.extra?.months || ''} 个月`
  if (req.etype === 'DUE_CHANGE') return `改归还日至 ${req.extra?.new_date || ''}`
  return req.etype_name || '延期申请'
}

/**
 * 构建 5 步全生命周期进度条数据
 */
export function buildLifecycleSteps(line) {
  const st = line.status
  const unit = line.unit || ''
  const pendingTxt = pendingDocSummary(line)
  const labCnt = line.lab_pending_count ?? line.lab_pending?.length ?? 0
  const daysOver = typeof line.days_to_due === 'number' && line.days_to_due < 0 ? Math.abs(line.days_to_due) : 1
  const hasDispose = +(line.returned || 0) > 0 || +(line.scrapped || 0) > 0

  // 1. 开单绑定
  let s1Status = 'done'
  let s1Desc = line.erp_doc_no
    ? `${line.erp_doc_no}${line.erp_line_no ? ` #${line.erp_line_no}` : ''}`
    : (line.level === 2 ? '由父行拆分生成' : '已生成领用行')
  if (line.erp_approved === false) {
    s1Status = 'warning'
    s1Desc = `${line.erp_doc_no || '金蝶单据'} · 未审核/作废`
  }

  // 2. 本人签收
  let s2Status = 'done'
  let s2Desc = line.level === 2 ? '随拆分自动生效' : '已签收确认'
  if (st === 'S0') {
    s2Status = line.sign_mismatch || line.erp_approved === false ? 'error' : 'active'
    s2Desc = line.sign_mismatch ? '待核对出库行'
      : line.erp_approved === false ? '等金蝶审核后签收' : `待 ${line.holder} 本人签收`
  } else if (st === 'VOID') {
    s2Status = line.signed ? 'done' : 'wait'
    s2Desc = line.signed ? '已签收' : '未签收'
  }

  // 3. 在制流转
  let s3Status = 'wait'
  let s3Desc = '签收后登记去向'
  if (['S1', 'S2', 'S3', 'S4'].includes(st)) {
    s3Status = 'active'
    s3Desc = `${line.status_name} · 存 ${line.balance} ${unit}`
  } else if (st === 'S5') {
    s3Status = 'error'
    s3Desc = `超期 ${daysOver} 天 · 存 ${line.balance} ${unit}`
  } else if (st === 'S6' || st === 'S7') {
    s3Status = 'done'
    s3Desc = '实物结存已归零'
  } else if (st === 'VOID') {
    s3Status = 'error'
    s3Desc = '该行已作废'
  }

  // 4. 退库核销
  let s4Status = 'wait'
  let s4Desc = pendingTxt ? `含待核销：${pendingTxt}` : '退库 / 报废退库时触发'
  if (st === 'S6') {
    s4Status = 'warning'
    s4Desc = pendingTxt ? `待领料对账员核销（${pendingTxt}）` : '待领料对账员匹配退库单'
  } else if (st === 'S7') {
    s4Status = 'done'
    s4Desc = hasDispose ? '退库单已核销齐全' : '全耗用 / 残料，无需退库单'
  }

  // 5. 已结案
  let s5Status = 'wait'
  let s5Desc = '归零且单齐后结案'
  if (st === 'S7') {
    s5Status = labCnt > 0 ? 'warning' : 'done'
    s5Desc = labCnt > 0 ? `已结案 · 待补实验结论(${labCnt})` : '流程已闭环'
  } else if (st === 'VOID') {
    s5Status = 'error'
    s5Desc = '已冲销作废'
  }

  return [
    { no: 1, title: '开单绑定', desc: s1Desc, status: s1Status },
    { no: 2, title: '本人签收', desc: s2Desc, status: s2Status },
    { no: 3, title: '在制流转', desc: s3Desc, status: s3Status },
    { no: 4, title: '退库核销', desc: s4Desc, status: s4Status },
    { no: 5, title: '已结案', desc: s5Desc, status: s5Status }
  ]
}

/**
 * 构建按业务场景分组的操作面板（消除 12 个平铺按钮的困惑）
 */
export function buildActionGroups(line, { ledgerDrawer = false } = {}) {
  const a = line?.actions || {}
  const groups = []

  const consumeClose = []
  if (a.consume) {
    consumeClose.push({
      key: 'consume',
      label: '使用 / 损耗',
      hint: '登记耗用去向或损耗',
      btnType: line.status === 'S5' ? 'danger' : 'primary',
      plain: false
    })
  }
  if (a.return) {
    consumeClose.push({
      key: 'return',
      label: ledgerDrawer ? '良品退库' : '退库',
      hint: '余料仍可用退回仓库',
      btnType: 'success',
      plain: true
    })
  }
  if (a.scrap && ledgerDrawer) {
    // 共用报废权限和接口，抽屉的两个入口各自固定一种处理方式。
    consumeClose.push({
      key: 'scrap_whole', kind: 'scrap', scrapMode: 'WHOLE',
      label: '报废退仓', hint: '整件判废，拍照后交仓并等待退库核销',
      btnType: 'danger', plain: true
    }, {
      key: 'scrap_residue', kind: 'scrap', scrapMode: 'RESIDUE',
      label: '残料清零', hint: '将全部剩余结存按残料损耗（L2）清零，无需退仓'
    })
  } else if (a.scrap) {
    consumeClose.push({
      key: 'scrap',
      label: '报废',
      hint: '残料清零 / 整件入箱',
      btnType: 'danger',
      plain: true
    })
  }
  if (consumeClose.length) {
    groups.push({
      key: 'consume_close',
      title: ledgerDrawer ? '去向处理' : '消耗与清零',
      subtitle: ledgerDrawer ? '按实际用途登记，退仓后等待核销' : '扣减结存，用完 / 退废后走向结案',
      items: consumeClose
    })
  }

  const flowHold = []
  if (a.split) flowHold.push({ key: 'split', label: '拆分换码', hint: '拆出多份并换新标签' })
  if (a.hold) flowHold.push({ key: 'hold', label: 'WIP 暂存', hint: '暂不用放回固定库位' })
  if (a.go_out) flowHold.push({ key: 'out', label: '外出登记', hint: '委外加工 / 展会 / 出差' })
  if (a.move) flowHold.push({ key: 'move', label: '更新位置', hint: line.out_dest ? '返回固定库位或换地点' : '更换暂存库位' })
  if (a.transfer) flowHold.push({ key: 'transfer', label: '转交他人', hint: '更换持有人与归还责任' })
  if (flowHold.length || (consumeClose.length && line.status === 'S5')) {
    groups.push({
      key: 'flow_hold',
      title: '留存与流转',
      subtitle: line.status === 'S5'
        ? '超期状态已禁止暂存 / 外出，可拆分或转交，建议优先清零或延期'
        : '不扣减结存或拆分子件，责任继续跟踪',
      items: flowHold
    })
  }

  const termUtil = []
  if (a.due_change && !line.long_cycle_max) {
    termUtil.push({
      key: 'due_change',
      label: '改归还日',
      hint: '提交延期申请，审核通过后生效',
      btnType: line.status === 'S5' ? 'warning' : 'default',
      plain: true
    })
  }
  if (a.renew) {
    termUtil.push({
      key: 'renew',
      label: '长周期续期',
      hint: '延长长周期最长期限',
      btnType: line.status === 'S5' ? 'warning' : 'default',
      plain: true
    })
  }
  if (a.qconfirm) {
    termUtil.push({ key: 'qconfirm', label: '季度在用确认', hint: '长周期每季度初必做' })
  }
  if (line.signed || !a.sign_needs_codes) {
    termUtil.push({ key: 'labels', label: '打印标签', hint: '50×30mm 二维码标签' })
  }
  if (a.unbind) {
    termUtil.push({ key: 'unbind', label: '撤销绑定', hint: '未签收错绑退回待开单', btnType: 'danger', plain: true })
  }
  if (termUtil.length) {
    groups.push({
      key: 'term_util',
      title: '期限与辅助',
      subtitle: '管理归还期限、长周期确认与实物标签',
      items: termUtil
    })
  }

  return groups
}

/**
 * 计算单条领用行的流程指引、责任归属、优先级与主操作
 */
export function describeLineFlow(line, user, hasPermFn = () => false, { ledgerDrawer = false } = {}) {
  const a = line?.actions || {}
  const st = line?.status || ''
  const uid = user?.id
  const isHolder = uid != null && line.holder_id === uid
  const labCnt = line.lab_pending_count ?? line.lab_pending?.length ?? 0
  const pt = line.pending_transfer
  const preq = line.pending_request
  const pendingTxt = pendingDocSummary(line)
  const canDispose = hasPermFn('disposal:allocate') || hasPermFn('disposal:view')
  const days = typeof line.days_to_due === 'number' ? line.days_to_due : null
  const daysOver = days !== null && days < 0 ? Math.abs(days) : 1
  const steps = buildLifecycleSteps(line)

  const base = {
    stageKey: stageKeyOf(line),
    steps,
    urgency: 'normal', // critical | action | waiting | normal | done
    needsMyAction: false,
    priority: 50,
    ownerLabel: line.holder ? `持有人 ${line.holder}` : '—',
    ownerIsMe: false,
    shortNext: '',
    detailTitle: '',
    detailGuide: '',
    primaryAction: null,
    canOperate: Boolean(a.consume || a.sign || a.confirm_transfer || a.assign_transfer || a.move || a.unlock),
    isProxy: !isHolder && Boolean(a.consume || a.move)
  }

  // 0. 异常锁行（最高优先级）
  if (line.locked) {
    return {
      ...base,
      urgency: 'critical',
      needsMyAction: Boolean(a.unlock),
      priority: a.unlock ? 100 : 88,
      ownerLabel: a.unlock ? '待您解锁' : '待系统管理员',
      ownerIsMe: Boolean(a.unlock),
      shortNext: a.unlock ? '结存异常已锁 · 请核查后解锁' : '结存异常已锁 · 请联系系统管理员',
      detailTitle: `该行已锁定（${line.lock_reason || '结存异常'}）`,
      detailGuide: a.unlock
        ? '请核查事件流水并通过冲销修正结存至正常范围后，点击「管理员解锁」恢复操作。'
        : '系统检测到结存异常并自动锁定，暂不可继续操作。请联系领料对账员或系统管理员核查修正。',
      primaryAction: a.unlock ? { key: 'unlock', label: '管理员解锁', type: 'danger' } : null
    }
  }

  // 1. 已作废
  if (st === 'VOID') {
    return {
      ...base,
      urgency: 'done',
      priority: 1,
      ownerLabel: '已作废',
      shortNext: '该行已因冲销作废，无需操作',
      detailTitle: '该领用行已作废',
      detailGuide: '该领用行已冲销作废，不计入结存与对账，仅留档追溯。'
    }
  }

  // 2. S0 待签收
  if (st === 'S0') {
    if (line.sign_mismatch) {
      return {
        ...base,
        urgency: 'waiting',
        needsMyAction: false,
        priority: 62,
        ownerLabel: '待领料对账员核对',
        shortNext: '出库行与配单不一致，暂不能签收',
        detailTitle: '请核对出库行',
        detailGuide: line.sign_mismatch,
        primaryAction: a.unbind ? { key: 'unbind', label: '撤销绑定', type: 'danger', plain: true } : null
      }
    }
    if (line.erp_approved === false) {
      const cancelled = line.erp_cancel_status === 'B'
      return {
        ...base,
        urgency: 'waiting',
        needsMyAction: false,
        priority: 62,
        ownerLabel: cancelled ? '待领料对账员核对' : '待金蝶审核',
        shortNext: cancelled ? '出库单已作废，无法签收' : '金蝶审核通过后可签收',
        detailTitle: cancelled ? '关联的金蝶出库单已作废' : '等待金蝶领料单审核生效',
        detailGuide: cancelled
          ? '请联系领料对账员在申请详情中核对并撤销未签收行的绑定，重新配单。'
          : '金蝶审核通过后，由使用人本人签收。若单据有误，领料对账员可在申请详情撤销绑定。',
        primaryAction: a.unbind ? { key: 'unbind', label: '撤销绑定', type: 'danger', plain: true } : null
      }
    }
    if (a.sign && isHolder) {
      return {
        ...base,
        urgency: 'action',
        needsMyAction: true,
        priority: 95,
        ownerLabel: '需您本人',
        ownerIsMe: true,
        shortNext: a.sign_needs_codes ? '收到实物后扫仓储条码并拍照签收' : '收到实物后拍照签收，开启在制流转',
        detailTitle: '下一步：使用人本人签收实物',
        detailGuide: a.sign_needs_codes
          ? '领料单已审核绑定。拿到实物后请本人扫描实物上的仓储条码并拍摄现场照片确认签收（一个码自动对应一条领用行），签收后方可登记使用、暂存或退库。'
          : '领料单已审核绑定。拿到实物后请本人点击「本人签收」并拍摄现场照片留证（签收不支持他人代录），签收后即可登记使用、暂存、转交或退库。',
        primaryAction: { key: 'sign', label: '立即签收', type: 'primary' }
      }
    }
    return {
      ...base,
      urgency: 'waiting',
      needsMyAction: false,
      priority: 66,
      ownerLabel: `待 ${line.holder} 签收`,
      shortNext: `等待使用人 ${line.holder} 本人拍照签收`,
      detailTitle: `等待使用人「${line.holder}」本人签收`,
      detailGuide: '签收必须由使用人本人完成，不支持普通同事或领料对账员代签；如确属开单绑定错误，领料对账员可执行「撤销绑定」退回待开单队列。',
      primaryAction: a.sign
        ? { key: 'sign', label: '代签收', type: 'primary', plain: true }
        : (a.unbind ? { key: 'unbind', label: '撤销绑定', type: 'danger', plain: true } : null)
    }
  }

  // 3. 存在待处理的转交（在制且有待确认 / 待指派转交）
  if (pt) {
    if (a.confirm_transfer) {
      return {
        ...base,
        urgency: 'critical',
        needsMyAction: true,
        priority: 98,
        ownerLabel: '需您确认',
        ownerIsMe: true,
        shortNext: `确认接收来自 ${line.holder} 的物料转交`,
        detailTitle: '下一步：确认是否接收此物料转交',
        detailGuide: `当前持有人「${line.holder}」已发起转交（原因：${pt.reason || '—'}）。确认接收后您将成为新持有人并承接后续预计归还日责任；若实物未交接请点击「拒绝转交」。`,
        primaryAction: { key: 'accept_transfer', label: '确认接收', type: 'primary' }
      }
    }
    if (!pt.to_user && a.assign_transfer) {
      return {
        ...base,
        urgency: 'action',
        needsMyAction: true,
        priority: 92,
        ownerLabel: '待您指派',
        ownerIsMe: true,
        shortNext: `外部受让人「${pt.external}」待指派系统账号`,
        detailTitle: '下一步：为外部转交指派承接账号',
        detailGuide: `持有人将物料转交给了通讯录外人员「${pt.external}」，请指派一位系统内承接账号，再由该账号确认接收。`,
        primaryAction: { key: 'detail', label: '去指派账号', type: 'warning' }
      }
    }
    if (!pt.to_user) {
      return {
        ...base,
        urgency: 'waiting',
        needsMyAction: false,
        priority: 64,
        ownerLabel: '待领料对账员',
        shortNext: `外部转交（${pt.external}）等待领料对账员指派账号`,
        detailTitle: `外部转交待认领（${pt.external}）`,
        detailGuide: '在领料对账员指派系统账号并经对方确认前，持有人仍保持不变；如不再转交可点「撤回转交」。',
        primaryAction: a.cancel_transfer ? { key: 'cancel_transfer', label: '撤回转交', type: 'default' } : null
      }
    }
    return {
      ...base,
      urgency: 'waiting',
      needsMyAction: false,
      priority: 65,
      ownerLabel: `待 ${pt.to_user} 确认`,
      shortNext: `已转交给 ${pt.to_user}，等待对方确认接收`,
      detailTitle: `等待受让人「${pt.to_user}」确认接收`,
      detailGuide: '受让人确认前持有人不变、原持有人仍担超期责任；若转错人可点击「撤回转交」。',
      primaryAction: a.cancel_transfer ? { key: 'cancel_transfer', label: '撤回转交', type: 'default' } : null
    }
  }

  // 4. S5 超期未结案
  if (st === 'S5') {
    const reqText = preq ? `（已提${pendingRequestSummary(preq)}，待审核）` : ''
    if (isHolder) {
      return {
        ...base,
        urgency: 'critical',
        needsMyAction: true,
        priority: preq ? 86 : 96,
        ownerLabel: preq ? '待审核' : '需您立即处理',
        ownerIsMe: !preq,
        shortNext: preq
          ? `已超期 ${daysOver} 天 · ${pendingRequestSummary(preq)}审核中`
          : `已超期 ${daysOver} 天 · 请补登耗用、退库 / 报废或改期`,
        detailTitle: `已超预计归还日 ${daysOver} 天，请立即处置${reqText}`,
        detailGuide: preq
          ? `您已提交「${pendingRequestSummary(preq)}」，等待审核。若物料已用完或不再使用，也可直接登记使用、退库或报废清零。`
          : '超期物料禁止暂存或外出；标准类超期满 14 天且无动作将自动冻结新领用权限。请尽快三选一：① 登记已发生的使用 / 损耗 ② 余料退库或报废清零 ③ 申请改归还日 / 续期。',
        primaryAction: a.consume
          ? { key: 'consume', label: '记使用', type: 'danger' }
          : (a.return ? { key: 'return', label: '退库清零', type: 'danger' } : null)
      }
    }
    return {
      ...base,
      urgency: 'critical',
      needsMyAction: false,
      priority: 82,
      ownerLabel: preq ? '待审核' : `待 ${line.holder} 处理`,
      shortNext: preq
        ? `已超期 ${daysOver} 天 · 延期审核中`
        : `已超期 ${daysOver} 天 · 待持有人清零或改期`,
      detailTitle: `已超预计归还日 ${daysOver} 天（持有人：${line.holder}）`,
      detailGuide: '该物料已超期且仍有结存，请提醒持有人及时登记消耗、退库 / 报废或提交延期申请；同组成员、直属上级或领料对账员可代录（将留痕并通知持有人）。',
      primaryAction: a.consume ? { key: 'consume', label: '代记使用', type: 'danger', plain: true } : null
    }
  }

  // 5. S6 待单据核销
  if (st === 'S6') {
    const what = pendingTxt || '退库 / 报废'
    if (canDispose) {
      const route = `/returns?view=pending&ledgerLine=${line.id}`
      return {
        ...base,
        urgency: 'action',
        needsMyAction: true,
        priority: 80,
        ownerLabel: '待核销退库单',
        ownerIsMe: true,
        shortNext: `待匹配金蝶退库单（${what}）`,
        detailTitle: `下一步：前往「出入库作业 → 退库核销」匹配金蝶退库单`,
        detailGuide: `持有人已完成实物退库或报废退库登记且结存归零，当前待核销：${what}。请在金蝶开具退库单（其他入库单）并审核后，于「出入库作业 → 退库核销」匹配核销，满额后自动结案。`,
        primaryAction: { key: 'go_dispose', label: '去退库核销', type: 'warning', route }
      }
    }
    return {
      ...base,
      urgency: 'waiting',
      needsMyAction: false,
      priority: 40,
      ownerLabel: '待领料对账员',
      shortNext: `结存已归零 · 等领料对账员核销退库单（${what}）`,
      detailTitle: '实物已处置清零，等待领料对账员核销退库单结案',
      detailGuide: `您已完成良品退库或报废退库登记（待核销：${what}），当前结存为 0，无需持有人再进行扣料操作。待领料对账员匹配已审核的金蝶退库单（其他入库单）后，本行将自动变为「已结案」。`,
      primaryAction: null
    }
  }

  // 6. S7 已结案（仍需检查是否有 D02 可靠性实验未回填结论）
  if (st === 'S7') {
    if (labCnt > 0) {
      const canFill = Boolean(a.conclusion)
      return {
        ...base,
        urgency: 'action',
        needsMyAction: isHolder && canFill,
        priority: isHolder ? 89 : 55,
        ownerLabel: isHolder ? '需您回填结论' : `待 ${line.holder} 回填`,
        ownerIsMe: isHolder,
        shortNext: `已结案 · 但有 ${labCnt} 条可靠性实验待回填结论`,
        detailTitle: `有 ${labCnt} 条可靠性实验（D02）待回填结论`,
        detailGuide: '实物结存虽已归零结案，但送可靠性实验（D02）须在 30 天内回填实验结论，超期将触发预警待办。请在下方事件流水中点「回填实验结论」。',
        primaryAction: canFill ? { key: 'conclusion', label: '填实验结论', type: 'warning' } : null
      }
    }
    return {
      ...base,
      urgency: 'done',
      needsMyAction: false,
      priority: 10,
      ownerLabel: '已闭环',
      shortNext: '结存已归零且单据齐全，流程闭环',
      detailTitle: '全生命周期已结案',
      detailGuide: '该领用行结存已为 0 且关联金蝶单据已齐全，无需再操作。可查阅下方事件流水与现场照片。如有误登，请联系具备冲销发起或关账复核权限的人员发起冲销。'
    }
  }

  // 7. S1 / S2 / S3 / S4 在制流转
  const dueSoon = days !== null && days >= 0 && days <= 7
  const hasLab = labCnt > 0
  const hasPendingDoc = Boolean(pendingTxt)
  const locText = line.location || '未登记位置'
  const returnLabel = ledgerDrawer ? '良品退库' : '退库'

  let shortNext = ''
  let detailTitle = ''
  let detailGuide = ''
  let urgency = 'normal'
  let priority = isHolder ? 58 : 42
  let needsMyAction = false
  let ownerLabel = isHolder ? '由您跟进' : `持有人 ${line.holder}`

  if (hasLab) {
    urgency = 'action'
    needsMyAction = isHolder
    priority = isHolder ? 90 : 60
    ownerLabel = isHolder ? '需回填实验结论' : `待 ${line.holder}`
    shortNext = `有 ${labCnt} 条可靠性实验待回填结论 · 存 ${line.balance} ${line.unit || ''}`
    detailTitle = `在制中 · 有 ${labCnt} 条可靠性实验（D02）待回填结论`
    detailGuide = '送实验室测试后须在 30 天内于下方事件流水回填实验结论；同时可继续登记剩余结存的使用、退库或报废。'
  } else if (dueSoon) {
    urgency = 'action'
    needsMyAction = isHolder && !preq
    priority = isHolder ? (preq ? 68 : 85) : 56
    ownerLabel = preq ? '待审核' : (isHolder ? '即将到期' : `待 ${line.holder}`)
    const dayStr = days === 0 ? '今日到期' : `还剩 ${days} 天到期`
    shortNext = preq
      ? `${dayStr} · ${pendingRequestSummary(preq)}审核中`
      : `${dayStr} · 请完成耗用 / 退库或提前改期`
    detailTitle = `即将到期（${dayStr}）· 当前结存 ${line.balance} ${line.unit || ''}`
    detailGuide = preq
      ? `已提交「${pendingRequestSummary(preq)}」等待审核。若物料已用完或不再使用，可直接登记使用、退库或报废清零。`
      : '预计归还日临近，请及时登记实际消耗、将不再使用的余料退库 / 报废清零，或提前点击「改归还日 / 续期」申请延期，避免进入超期。'
  } else if (st === 'S3' && line.out_dest) {
    const outName = { D08: '委外加工', D09: '展会 / 出差' }[line.out_dest] || '外出'
    shortNext = `${outName}中（${locText}）· 返回后更新位置或登记使用`
    detailTitle = `物料当前处于「${outName}」状态（${locText}）`
    detailGuide = '外出不扣减结存，持有人责任保持不变。实物返回后请点「更新位置」选回固定库位，或直接登记使用 / 退库 / 报废。'
  } else if (st === 'S3') {
    shortNext = `WIP 暂存于 ${locText} · 启用记使用，不用请退库`
    detailTitle = `物料当前 WIP 暂存于「${locText}」`
    detailGuide = `暂存仅记录存放库位、不扣减结存（暂存超 30 天将进入周报挂账清单）。重新启用时直接点「使用 / 损耗」或「转交」，换库位点「更新位置」，确认不用请「${returnLabel}」。`
  } else if (st === 'S1') {
    shortNext = '已签收未使用 · 领用后记使用 / 暂存，不用请退库'
    detailTitle = '已签收，等待登记后续去向'
    detailGuide = `您已签收实物但尚未登记消耗。投入使用时点「使用 / 损耗」，需拆给多人点「拆分换码」，暂放库位点「WIP 暂存」，移交同事点「转交」，不用时请「${returnLabel}」。`
  } else if (st === 'S4') {
    shortNext = `已转交至 ${line.holder} · 继续登记耗用或退库结案`
    detailTitle = `已由转交承接 · 当前结存 ${line.balance} ${line.unit || ''}`
    detailGuide = '持有人与归还期限责任已随转交生效。请继续按实际去向登记耗用、暂存或再次转交，结存归零后即可结案。'
  } else {
    shortNext = hasPendingDoc
      ? `使用中（已有 ${pendingTxt} 待挂单）· 结存用完或退 / 废后结案`
      : '使用中 · 继续登记耗用，余料退库 / 报废后结案'
    detailTitle = `使用中 · 当前剩余结存 ${line.balance} ${line.unit || ''}`
    detailGuide = ledgerDrawer
      ? '按实际用量登记「使用 / 损耗」。完好余料选「良品退库」，整件判废选「报废退仓」，无法回收的残料选「残料清零」。结存归零且无待核销退库单时自动结案。'
      : '继续按实际进展登记使用 / 损耗；全部耗用（或残料报废）清零后将自动结案，若有退库或整件报废则进入「待单据核销」由专员挂金蝶单。'
  }

  let primaryAction = null
  if (hasLab && a.conclusion) {
    primaryAction = { key: 'conclusion', label: '填实验结论', type: 'warning' }
  } else if (a.consume) {
    primaryAction = {
      key: 'consume',
      label: isHolder ? '记使用' : '代记使用',
      type: 'primary',
      plain: !isHolder
    }
  }

  return {
    ...base,
    urgency,
    needsMyAction,
    priority,
    ownerLabel,
    ownerIsMe: isHolder && (needsMyAction || urgency === 'action'),
    shortNext,
    detailTitle,
    detailGuide,
    primaryAction
  }
}

/**
 * 领用台账行排序（紧急待办优先 → 我持有优先 → 临近到期优先 → 最新创建）
 */
export function compareLedgerRows(a, b) {
  if (b._flow.priority !== a._flow.priority) return b._flow.priority - a._flow.priority
  const da = typeof a.days_to_due === 'number' ? a.days_to_due : 9999
  const db = typeof b.days_to_due === 'number' ? b.days_to_due : 9999
  if (da !== db) return da - db
  return (b.id || 0) - (a.id || 0)
}
