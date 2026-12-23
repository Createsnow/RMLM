import { test } from 'node:test'
import assert from 'node:assert/strict'
import { lineOpReview } from '../src/components/ledger/lineOpReview.js'

const line = {
  balance: '8.25', unit: '米', holder: '陈敏', location: '研发一室',
  return_pending: '0', scrap_pending: '0.000', due_date: '2030-01-31'
}
const full = { qty: 8.25, balance: 0 }
const partial = { qty: 1.125, balance: 7.125 }
const review = (kind, form, options = {}) => lineOpReview({ kind, line, form, forecast: null, ...options })
const next = result => [result.title, result.hint].join(' ')
const values = result => result.rows.map(([, value]) => value).join(' ')

test('全部耗用和残料清零均检查良品、报废两类待核销数量，字符串零不阻止结案', () => {
  for (const kind of ['consume', 'scrap']) {
    const check = patch => review(kind, { dest: 'D01' }, {
      line: { ...line, ...patch }, forecast: full, scrapMode: kind === 'scrap' ? 'RESIDUE' : undefined
    })
    const closed = check({})
    assert.equal(closed.value, 0)
    assert.match(next(closed), /自动结案/)
    for (const field of ['return_pending', 'scrap_pending']) {
      const pending = next(check({ [field]: '0.001' }))
      assert.match(pending, /核销/)
      assert.doesNotMatch(pending, /自动结案/)
    }
  }
})

test('耗用随去向更新提示，切到损耗后不再提示已隐藏的实验待办', () => {
  const use = (dest, is_loss = false) => review('consume', { dest, is_loss }, { forecast: partial })
  const lab = use('D02')
  assert.equal(lab.value, 7.125)
  assert.equal(lab.unit, line.unit)
  assert.match(values(lab), /1\.125/)
  assert.match(next(lab), /30\s*天/)
  assert.match(next(use('D10')), /收样/)
  assert.doesNotMatch(next(use('D03')), /实验|收样/)
  assert.doesNotMatch(next(use('D02', true)), /实验|回填/)
})

test('扣减超出结存时显示差额，避免将负数当作正常余量', () => {
  const result = review('consume', { dest: 'D01' }, { forecast: { qty: 8.251, balance: -0.001 } })
  assert.equal(result.error, true)
  assert.equal(result.value, 0.001)
  assert.doesNotMatch(next(result), /自动结案/)
})

test('良品退库和整件报废即使扣至零仍需交仓核销', () => {
  for (const kind of ['return', 'scrap']) {
    for (const forecast of [partial, full]) {
      const result = review(kind, {}, { forecast, scrapMode: kind === 'scrap' ? 'WHOLE' : undefined })
      assert.equal(result.value, forecast.balance)
      assert.match(next(result), /核销/)
      assert.doesNotMatch(next(result), /自动结案/)
    }
  }
})

test('拆分只为正数份和正余量换码，损耗不换码，超出结存时提示调整', () => {
  const split = (loss_qty, remainder) => review('split', {
    pieces: [2.125, 0, 6], loss_qty
  }, { sumPieces: 8.125, remainder })
  const remaining = split(0.124, 0.001)
  assert.equal(remaining.value, 0.001)
  assert.match(values(remaining), /8\.125/)
  assert.match(values(remaining), /0\.124/)
  assert.match(remaining.title, /3\s*个/)
  const exact = split(0.125, 0)
  assert.equal(exact.value, 0)
  assert.match(exact.title, /2\s*个/)
  assert.equal(split(0.126, -0.001).error, true)
})

test('暂存、外出、更新位置分别使用生效的库位或临时文本，并保留当前位置', () => {
  const form = { location_id: 4, location_text: '展会三号馆', out_dest: 'D09' }
  const locations = [{ id: 4, code: 'A-04', name: '暂存柜' }]
  const away = { ...line, location: '展会二号馆', out_dest: 'D09', status: 'S3' }
  const move = use_text => review('move', { ...form, use_text }, { locations, line: away })
  const hold = review('hold', form, { locations })
  assert.match(hold.value, /暂存柜/)
  assert.match(values(hold), /研发一室/)
  assert.equal(review('out', form).value, form.location_text)
  assert.match(review('out', { ...form, out_dest: 'D08' }).title, /委外/)
  assert.match(move(false).value, /暂存柜/)
  assert.equal(move(true).value, form.location_text)
  assert.match(values(move(true)), /展会二号馆/)
})

test('转交按所选来源展示受让人，外部待指派时仍保留原持有人', () => {
  const recipient = { id: 5, name: '王林' }
  const form = { to_user_id: 5, external_name: '许工（驻场）' }
  const transfer = external => review('transfer', { ...form, external }, { recipient })
  assert.equal(transfer(false).value, recipient.name)
  assert.match(next(transfer(false)), /确认/)
  const external = transfer(true)
  assert.equal(external.value, form.external_name)
  assert.match(values(external), /陈敏/)
  assert.match(next(external), /指派/)
})

test('改归还日、长周期续期保留原期限及审批提示，季度在用确认仅通知', () => {
  const due = review('due_change', { new_date: '2030-02-20' })
  const renew = review('renew', { months: 12 }, { line: { ...line, long_cycle_max: '2030-03-31' } })
  assert.equal(due.value, '2030-02-20')
  assert.equal(renew.value, 12)
  assert.match(renew.unit, /月/)
  assert.match(values(renew), /2030-03-31/)
  for (const result of [due, renew]) {
    assert.ok(values(result).includes(line.due_date))
    assert.match(next(result), /审核|审批/)
  }
  const confirmed = review('qconfirm', {})
  assert.match(next(confirmed), /通知/)
  assert.ok(values(confirmed).includes(line.due_date))
})

test('续期月数的上下限有效，空值、小数、超范围值需调整', () => {
  for (const months of [1, 12]) assert.equal(review('renew', { months }).value, months)
  for (const months of [undefined, null, 0, 1.5, 13]) assert.equal(review('renew', { months }).error, true)
})

test('签收不使用单行办理结果栏', () => {
  assert.equal(review('sign', {}), null)
})
