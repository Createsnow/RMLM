// 结果栏只预览本次办理的影响，实际结存和状态以提交后返回的领用行为准。
export function lineOpReview({ kind, line, form, scrapMode, locations, recipient, forecast, sumPieces, remainder }) {
  const unit = line.unit || ''
  const quantity = n => `${+n} ${unit}`.trim()
  const stock = quantity(line.balance)

  if (forecast || kind === 'split') {
    const split = kind === 'split'
    const residue = kind === 'scrap' && scrapMode === 'RESIDUE'
    const value = split ? remainder : forecast.balance
    const rows = [['当前结存', stock]]
    if (split) {
      rows.push(['拆出合计', quantity(sumPieces)], ['拆分损耗', quantity(form.loss_qty || 0)])
    } else {
      rows.push([residue ? '残料损耗' : '本次扣减', quantity(forecast.qty)])
    }
    if (value < 0) {
      return {
        label: '超出结存', value: -value, unit, rows, error: true, title: '请调整数量',
        hint: split ? '拆出合计与损耗之和不能超过当前结存。' : '本次扣减不能超过当前结存。'
      }
    }
    if (split) {
      const count = form.pieces.filter(p => +p > 0).length
      const codes = count + (value > 0 ? 1 : 0)
      return {
        label: '原行余量', value, unit, rows,
        title: count ? `预计换发 ${codes} 个新码` : '请填写拆出数量',
        hint: '提交后原码失效。请给每份物料和余量换贴新标签。物料码最多三层。'
      }
    }

    const result = { label: '登记后结存', value, unit, rows }
    if (kind === 'return' || (kind === 'scrap' && !residue)) {
      const goods = kind === 'return' ? '良品' : '报废件'
      return {
        ...result, title: '实物交仓，等待核销',
        hint: `请将${goods}交回仓库，由领料对账员核销金蝶退库单。` +
          (value > 0 ? '余量可继续办理。' : '全部核销后才能结案。')
      }
    }
    const pending = +line.return_pending > 0 || +line.scrap_pending > 0
    const outcome = value > 0 ? '余量可继续办理。' : pending ? '仍有退库单待核销，核销完成后才能结案。' : '结存归零后自动结案。'
    if (residue) return { ...result, title: '无需交仓或新开退库单', hint: outcome }
    if (form.is_loss) return { ...result, title: '按实际损耗扣减', hint: outcome }
    if (form.dest === 'D02') {
      return { ...result, title: '30 天内回填实验结论', hint: '送实验室后，请在物料详情中回填结论。' + outcome }
    }
    if (form.dest === 'D10') {
      return { ...result, title: '送样后不再收回', hint: '请在说明中写明收样单位和联系人。' + outcome }
    }
    return { ...result, title: '按实际耗用扣减', hint: outcome + '委外加工、展会或出差请用「外出登记」。' }
  }

  if (['hold', 'out', 'move'].includes(kind)) {
    const out = kind === 'out'
    const temporary = out || (kind === 'move' && form.use_text)
    const fixed = !temporary && locations.find(l => l.id === form.location_id)
    const place = temporary ? form.location_text?.trim() : fixed && [fixed.code, fixed.name].filter(Boolean).join(' ')
    const result = {
      label: out ? '外出位置' : '变更后位置', value: place || (temporary ? '待填写' : '待选择'),
      rows: [['当前位置', line.location || '—'], ['登记后结存', stock]]
    }
    if (out) {
      return {
        ...result, title: form.out_dest === 'D08' ? '委外加工' : '展会 / 出差',
        hint: '持有人不变。返回后请用「更新位置」选回固定库位。'
      }
    }
    if (kind === 'hold') return { ...result, title: '进入 WIP 暂存', hint: '持有人不变。暂存超过 30 天将列入周报。' }
    return { ...result, title: '只更新位置', hint: '持有人不变。只有外出物料可填写临时位置。' }
  }

  if (kind === 'transfer') {
    const name = form.external ? form.external_name?.trim() : recipient?.name
    return {
      label: '拟转交给', value: name || '待指定',
      rows: [['现持有人', line.holder], ['转交结存', stock]],
      title: form.external ? '外部待认领' : '等待对方确认',
      hint: (form.external ? '由领料对账员先指派系统账号。' : '') + '确认接收前仍由原持有人担责，确认后持有人和超期责任一并转移。'
    }
  }

  const due = line.due_date || '—'
  if (kind === 'qconfirm') {
    return {
      label: '在用状态', value: '本季度仍在用',
      rows: [['归还日', due], ['当前结存', stock]],
      title: '通知直属上级', hint: '确认后继续按长周期管理，归还日和结存不变。'
    }
  }
  if (kind === 'due_change' || kind === 'renew') {
    const renew = kind === 'renew'
    const rows = [['原归还日', due]]
    if (renew && line.long_cycle_max && line.long_cycle_max !== due) rows.push(['长周期上限', line.long_cycle_max])
    if (line.status === 'S5') rows.push(['审核通过前', '仍为超期'])
    if (renew && (!Number.isInteger(form.months) || form.months < 1 || form.months > 12)) {
      return { label: '申请延长', value: '待调整', rows, error: true, title: '请核对月数', hint: '续期月数须为 1 至 12 的整数。' }
    }
    return {
      label: renew ? '申请延长' : '申请归还日', value: renew ? form.months : form.new_date || '待选择',
      unit: renew ? '个月' : '', rows, title: '直属上级审核通过后生效',
      hint: renew ? '从审批日和原归还日中较晚的一天起算，同步延长归还日与长周期上限。' : '新日期须晚于今天。审核通过前仍按原归还日计算。'
    }
  }
  return null
}
