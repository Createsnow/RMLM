function reconEntry(canOpen, hasPerm) {
  if (!canOpen('/recon')) {
    return {
      path: '/reports?tab=metrics', dest: '查看对账关账率',
      hint: '仅查看全局汇总指标，单据明细及关账操作由授权岗位办理。'
    }
  }
  // 对账关账菜单也向仅能查看冲销的账号开放。
  if (!hasPerm('recon:view')) {
    return { path: '/recon?tab=reversals', dest: '冲销复核', hint: '查看冲销记录和复核进度' }
  }
  return {
    path: '/recon?tab=docs', dest: hasPerm('recon:view_all') ? '全部对账单据' : '我的经手单据',
    hint: '核对源单、物料与数量，确认对账后由关账复核员复核关账'
  }
}

// mine 只标识负责的环节，其他岗位也可从同一节点查询进度。
export function dashboardFlow(canOpen, hasPerm) {
  const approve = canOpen('/approve')
  const issue = canOpen('/issue')
  const returns = canOpen('/returns')
  return [
    {
      no: 1, name: '提交申请', who: '申请人', mine: true,
      path: '/apply', dest: '新建申请', hint: '选择项目、物料和数量，填写领料原因'
    },
    {
      no: 2, name: '审核把关', who: '主审 / 代理人', mine: approve,
      path: approve ? '/approve?tab=reqs' : '/reqs?scope=mine&status=PENDING',
      dest: approve ? '领用审核' : '我的待审申请',
      hint: approve ? '处理分派给您的申请，领料申请 4 小时提醒、24 小时升级' : '查看我的申请中正在等待审核的单据。'
    },
    {
      no: 3, name: '出库配单', who: '领料对账员', mine: issue,
      path: issue ? '/issue?view=pending' : '/reqs?scope=mine&status=APPROVED',
      dest: issue ? '接单与配单' : '查看开单进度',
      hint: issue ? '接单后绑定金蝶出库单，无法开单时退回申请' : '查看我的已通过申请，跟进接单和开单情况。'
    },
    {
      no: 4, name: '本人签收', who: '使用人', mine: true,
      path: '/scan', dest: '扫码签收', hint: '扫码或选择本人待签收的领料单，拍照签收'
    },
    {
      no: 5, name: '使用·暂存·转交', who: '持有人', mine: true,
      path: '/ledger?scope=mine&status=active&from=dashboard', dest: '我的在制结存',
      hint: '选择本人持有的物料，登记使用、暂存、转交或退库'
    },
    {
      no: 6, name: '退库核销', who: '持有人 → 领料对账员', mine: true,
      path: returns ? '/returns?view=pending&from=dashboard' : '/ledger?scope=mine&status=S6&from=dashboard',
      dest: returns ? '办理退库核销' : '结存归零待核销',
      hint: returns ? '按金蝶退库单核销良品和报废退库记录' : '查看结存归零后等待核销的退库记录。登记退库请从在制结存中选择物料。'
    },
    {
      no: 7, name: '对账关账', who: '领料对账员·关账复核员', mine: hasPerm('recon:confirm', 'recon:close'),
      ...reconEntry(canOpen, hasPerm)
    }
  ]
}
