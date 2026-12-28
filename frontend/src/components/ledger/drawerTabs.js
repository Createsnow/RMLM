import { drawerTodoCount } from './drawerFlow.js'

// 电脑台账抽屉固定保留两个高聚合页签：流向办理（actions）与流转记录（timeline）。
export function defaultDrawerTab() {
  return 'actions'
}

export function drawerTabs(line) {
  const stepCount = (line?.events?.length || 0) + (line ? 1 : 0)
  return [
    { key: 'actions', todo: drawerTodoCount(line) },
    { key: 'timeline', count: stepCount, labPending: line?.lab_pending?.length || 0 }
  ]
}
