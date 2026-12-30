const labels = {
  enabled: '通道开关', mode: '发送方式', weekdays: '生效星期', window_enabled: '限制时段',
  window_start: '开始时间', window_end: '结束时间', outside_window_policy: '时段外处理',
  schedule_type: '汇总周期', daily_times: '汇总时间', interval_minutes: '汇总间隔',
  skip_when_empty: '无事项跳过', only_on_change: '仅个人事项变化时发送',
  auto_native_todo_popup: '自动原生待办', send_card_after_native_todo: '原生待办补卡',
  escalate_enabled: '超时升级', include_escalate: '包含升级', kinds: '纳入事件', diff_kinds: '差异类型',
  recipient_mode: '收件方式', claim_roles: '待确认对账岗位', claim_user_ids: '待确认对账人员',
  resolve_roles: '待关账岗位', resolve_user_ids: '待关账人员', extra_user_ids: '额外抄送',
  personal_until: '人员例外截止日', personal_reason: '人员例外说明',
  title_prefix: '标题前缀', btn_text: '按钮文字', link_path: '跳转路径',
  digest_max_items: '每卡明细上限', realtime_max_per_run: '实时单批上限', max_per_run: '告警单批上限'
}
const modes = {
  realtime: '实时逐条', digest: '定时汇总', defer: '顺延', skip: '跳过',
  daily_times: '固定时间点', interval: '固定间隔', default: '系统默认', custom: '自定义'
}

// 不推测被移除的角色或差异类型应替换成哪个选项，交由管理员确认。
export function invalidReconSelections(form, roles, kinds) {
  const validRoles = new Set(roles.map(r => r.code))
  const validKinds = new Set(kinds.map(k => k.code))
  validRoles.delete('USER')
  const invalid = []
  for (const [field, label, options] of [
    ['claim_roles', '待确认对账', validRoles],
    ['resolve_roles', '待关账', validRoles],
    ['diff_kinds', '差异类型', validKinds]
  ]) {
    for (const code of new Set(form[field] || [])) {
      if (options.has(code)) continue
      const everyone = field !== 'diff_kinds' && code === 'USER'
      invalid.push({
        field, code, label: label + ' · ' + (everyone ? '申请人（全员默认岗）' : code),
        blocked: !everyone || form.recipient_mode === 'custom'
      })
    }
  }
  return invalid
}

// 对比已序列化的提交内容，保留收件人、事件开关和隐藏高级设置的差异。
export function describeChanges(before, after, status, users) {
  const opts = status.recon.options
  const names = new Map([...status.catalog, ...opts.diff_kinds, ...opts.roles].map(x => [x.code, x.name]))
  const people = new Map(users.map(u => [u.id, u.name + '（' + u.username + '）']))
  names.set('USER', '申请人（全员默认岗）')
  function format(k, v) {
    if (typeof v === 'boolean') return v ? '开启' : '关闭'
    if (Array.isArray(v)) {
      return v.map(x => {
        if (k === 'weekdays') return '周' + '一二三四五六日'[x - 1]
        if (k.endsWith('_user_ids')) return people.get(x) || '账号 #' + x
        return names.get(x) || x
      }).join('、') || '无'
    }
    if (k === 'interval_minutes') return v + ' 分钟'
    if (['mode', 'outside_window_policy', 'schedule_type', 'recipient_mode'].includes(k)) return modes[v] || v
    return v === '' || v == null ? '无' : v
  }
  const rows = []
  for (const [k, v] of Object.entries(after)) {
    if (JSON.stringify(before[k]) === JSON.stringify(v)) continue
    if (v && typeof v === 'object' && !Array.isArray(v)) {
      for (const [key, on] of Object.entries(v)) {
        if (before[k]?.[key] !== on) rows.push({
          field: names.get(key) || key, before: format(key, before[k]?.[key]), after: format(key, on)
        })
      }
    } else {
      rows.push({ field: labels[k] || k, before: format(k, before[k]), after: format(k, v) })
    }
  }
  return rows
}
