// 电脑台账抽屉按当前查看行显示页签。退库核销与实验回填可以同时存在。
export function defaultDrawerTab(line) {
  if (line.status === 'S6') return 'returns'
  if (line.status === 'S7' && line.lab_pending?.length) return 'labs'
  return 'actions'
}

export function drawerTabs(line, canViewErp) {
  const tabs = [
    { key: 'actions' },
    { key: 'quantity' },
    { key: 'timeline', count: line.events?.length }
  ]
  if (+line.split_out > 0 || line.parent_id || line.children?.length || line.codes?.length > 1 ||
    line.events?.some(e => e.etype === 'SPLIT_OUT' || e.etype === 'SPLIT_IN')) {
    tabs.push({ key: 'trace' })
  }
  if (line.status === 'S6' || +line.returned > 0 || +line.scrapped > 0 ||
    (canViewErp && line.erp_downstream_docs?.length)) {
    tabs.push({ key: 'returns' })
  }
  if (line.lab_pending?.length) tabs.push({ key: 'labs', count: line.lab_pending.length })
  tabs.push({ key: 'archive' })
  return tabs
}
