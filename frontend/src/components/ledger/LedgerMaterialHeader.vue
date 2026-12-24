<script setup>
import { computed, nextTick, ref, watch } from 'vue'
import { ArrowUp, FullScreen, ScaleToOriginal } from '@element-plus/icons-vue'
import { buildLifecycleSteps, fmtDueCountdown, pendingRequestSummary } from '../../ledgerFlow'
import { STATUS_TYPE } from '../../utils'
import { pendingReturnQty } from './drawerReturns'

const props = defineProps({
  rows: { type: Array, required: true },
  line: { type: Object, required: true },
  index: { type: Number, default: 0 },
  wide: Boolean
})
const emit = defineEmits(['change', 'copy', 'resize', 'close', 'step', 'labs'])
const list = ref(null)
const compact = ref(false)
const multiple = computed(() => props.rows.length > 1)
const finished = computed(() => ['S6', 'S7'].includes(props.line.status))
const steps = computed(() => buildLifecycleSteps(props.line))
const pending = computed(() => pendingReturnQty(props.line) ?? '—')
const stopReason = computed(() => {
  const l = props.line
  if (l.voided || l.status === 'VOID') return '已作废，仅供追溯'
  if (l.locked) return '该行已锁定 · ' + (l.lock_reason || '待核查')
  if (l.sign_mismatch) return l.sign_mismatch
  if (l.status === 'S0' && l.erp_approved === false) {
    return l.erp_cancel_status === 'B' ? '金蝶出库单已作废，不能签收' : '金蝶审核未生效，暂不能签收'
  }
  return ''
})

function quantity(row) {
  if (row.voided || row.status === 'VOID') return '—'
  const value = row.status === 'S0' ? row.qty : row.balance
  return value == null ? '—' : [value, row.unit].filter(v => v != null).join(' ')
}

function dueTitle(row) {
  const { text } = fmtDueCountdown(row)
  return text === row.due_date ? text : [row.due_date, text].filter(Boolean).join(' · ')
}

function change(i, focus = false) {
  if (i < 0 || i >= props.rows.length || i === props.index) return
  emit('change', i)
  if (focus) nextTick(() => list.value?.querySelector('.on .switch-line')?.focus({ preventScroll: true }))
}

// 只滚动物料清单，避免切行时将抽屉下方的表单或页签一起滚走。
watch([() => props.index, compact, list], () => {
  const box = list.value
  const current = box?.querySelector('.on')
  if (!current) return
  const rect = current.getBoundingClientRect()
  const top = box.getBoundingClientRect().top + box.clientTop
  const start = top + box.querySelector('thead').offsetHeight
  if (rect.top < start) box.scrollTop += rect.top - start
  else if (rect.bottom > top + box.clientHeight) box.scrollTop += rect.bottom - top - box.clientHeight
}, { flush: 'post' })
</script>

<template>
  <div class="fh">
    <header>
      <strong>物料办理</strong>
      <el-tag :type="STATUS_TYPE[line.status] || 'primary'" size="small">{{ line.status === 'S6' ? '退库待核销' : line.status_name }}</el-tag>
      <el-tag v-for="flag in line.flags" :key="flag" size="small" type="warning" effect="plain">{{ flag }}</el-tag>
      <el-tag v-if="line.pending_transfer?.to_user_id" size="small" type="warning" effect="plain"
        :title="line.pending_transfer.to_user">{{ line.actions?.confirm_transfer ? '待确认转交' : '转交待确认' }}</el-tag>
      <el-tag v-if="line.pending_request" size="small" type="info" effect="plain"
        :title="pendingRequestSummary(line.pending_request)">{{ line.pending_request.etype === 'RENEW' ? '续期待审核' : '改期待审核' }}</el-tag>
      <div class="controls">
        <button type="button" class="icon" :title="wide ? '恢复宽度' : '加宽抽屉'"
          :aria-label="wide ? '恢复宽度' : '加宽抽屉'" @click="emit('resize')">
          <el-icon><ScaleToOriginal v-if="wide" /><FullScreen v-else /></el-icon>
        </button>
        <button type="button" class="icon" aria-label="关闭抽屉" @click="emit('close')"><el-icon><Close /></el-icon></button>
      </div>
    </header>
    <nav class="progress" aria-label="当前物料办理进度">
      <template v-for="(step, i) in steps" :key="step.no">
        <i v-if="i" :class="{ done: steps[i - 1].status === 'done' }" aria-hidden="true" />
        <button type="button" class="step" :class="step.status" :title="step.desc"
          :aria-current="step.status === 'active' ? 'step' : undefined" @click="emit('step', i)">
          <b aria-hidden="true"><el-icon v-if="step.status === 'done'"><Check /></el-icon><template v-else>{{ step.no }}</template></b>
          {{ i === 4 && line.status !== 'S7' ? '结案' : step.title }}
        </button>
      </template>
    </nav>
    <div class="list-label">
      <strong>物料清单</strong>
      <span class="count">{{ rows.length }} 行</span>
      <span v-if="multiple" class="watching" aria-live="polite">当前查看　<span class="mono">{{ line.code }}</span></span>
      <button v-if="multiple" type="button" class="collapse" :aria-expanded="!compact" @click="compact = !compact">
        <el-icon><ArrowDown v-if="compact" /><ArrowUp v-else /></el-icon>{{ compact ? '展开清单' : '收起清单' }}
      </button>
    </div>
    <div ref="list" class="table">
      <table aria-label="物料清单">
        <thead>
          <tr>
            <th scope="col">物料名称</th>
            <th scope="col">行码</th>
            <th scope="col">{{ finished ? '最后持有人' : '持有人' }}</th>
            <th scope="col">{{ line.status === 'S0' ? '待签数量' : '本行结存' }}</th>
            <th scope="col">预计归还日</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="(r, i) in rows" v-show="!compact || i === index" :key="r.id" :data-row="i"
            :aria-current="index === i ? 'true' : undefined"
            class="record" :class="{ on: index === i, selectable: multiple }" @click="change(i)">
            <td :title="[r.material, r.material_code, r.spec].filter(Boolean).join('　')">
              <button v-if="multiple" type="button" class="switch-line" :tabindex="i === index ? 0 : -1"
                :aria-pressed="index === i" :aria-label="`查看第 ${i + 1} 行 ${r.material} ${r.code}`"
                @click.stop="change(i)" @keydown.down.prevent="change(i + 1, true)" @keydown.up.prevent="change(i - 1, true)"
                @keydown.home.prevent="change(0, true)" @keydown.end.prevent="change(rows.length - 1, true)">
                {{ r.material }}
              </button>
              <template v-else>{{ r.material }}</template>
            </td>
            <td>
              <div class="code">
                <span class="mono" :title="r.code">{{ r.code || '—' }}</span>
                <button v-if="r.code" type="button" class="copy" title="复制行码" :aria-label="'复制行码 ' + r.code"
                  :tabindex="i === index ? 0 : -1" @click.stop="emit('copy', r.code, '行码')">
                  <el-icon><CopyDocument /></el-icon>
                </button>
              </div>
            </td>
            <td :title="[r.holder, r.location].filter(Boolean).join(' · ')">{{ r.holder || '—' }}</td>
            <td class="num" :class="{ negative: +r.balance < 0 }" :title="quantity(r)">{{ quantity(r) }}</td>
            <td class="num" :class="{ negative: r.overdue }" :title="dueTitle(r)">{{ r.due_date || '—' }}</td>
          </tr>
        </tbody>
      </table>
    </div>
    <div v-if="rows.length > 4 || (compact && multiple)" class="paging">
      <span>当前第 {{ index + 1 }} / {{ rows.length }} 行</span>
      <button type="button" :disabled="index === 0" @click="change(index - 1)">上一行</button>
      <button type="button" :disabled="index === rows.length - 1" @click="change(index + 1)">下一行</button>
    </div>
    <div v-if="stopReason" class="caution stop" role="status">{{ stopReason }}</div>
    <div v-else-if="line.status === 'S6'" class="caution">
      <el-icon><Clock /></el-icon><b>待核销 {{ pending }} {{ line.unit }}</b>
      <span>良品 {{ line.return_pending }} · 报废 {{ line.scrap_pending }}</span>
      <button type="button" @click="emit('step', 3)">查看核销明细<el-icon><ArrowRight /></el-icon></button>
    </div>
    <div v-if="line.lab_pending?.length && !line.voided" class="caution">
      <el-icon><Clock /></el-icon>待回填 {{ line.lab_pending.length }} 次实验结论
      <button type="button" @click="emit('labs')">查看实验待办<el-icon><ArrowRight /></el-icon></button>
    </div>
  </div>
</template>

<style scoped>
.fh { padding: 0 18px 4px; flex: none; container-type: inline-size; background: var(--surface); }
header, .controls, .paging, .step, .caution, .progress, .collapse, .caution button, .list-label, .code {
  display: flex; align-items: center; gap: 7px;
}
header, .list-label, .caution { flex-wrap: wrap; }
button { cursor: pointer; color: inherit; font: inherit; border: 0; background: transparent; padding: 0; }
button:disabled { opacity: .45; cursor: default; }
button:not(:disabled):hover { color: var(--brand); }
button:focus-visible { outline: 2px solid var(--brand); outline-offset: -2px; border-radius: 4px; }
header { padding: 15px 0; gap: 9px; }
header strong { font-size: 16px; }
.controls, .collapse, .caution button { margin-left: auto; }
.icon, .copy { display: inline-grid; place-items: center; flex: none; color: var(--ink2); }
.icon { width: 26px; height: 26px; font-size: 16px; border-radius: 5px; }
.icon:hover { background: var(--brand-soft); }
.progress { gap: 10px; padding-bottom: 15px; border-bottom: 1px solid var(--line); }
.progress i { flex: 1; background: #dbe2ef; height: 1px; }
.progress i.done { background: #9ad0c0; }
.step { color: var(--ink2); font-size: 12px; white-space: nowrap; min-height: 24px; }
.step b { border: 1px solid #d9e1ec; width: 20px; height: 20px; display: grid; place-items: center; border-radius: 50%; font-size: 11px; font-weight: 500; }
.step.done { color: #435672; }
.step.done b { border-color: #cae9de; background: #ebf8f4; color: #168566; }
.step.active { color: var(--brand); font-weight: 600; }
.step.active b { background: var(--brand); border-color: var(--brand); color: white; }
.step.error, .step.warning { color: #a95400; }
.step.warning b, .step.error b { border-color: #ffe1ad; background: #fff4db; }
.step:hover { text-decoration: underline; }
.list-label { gap: 8px; padding: 15px 0 9px; font-size: 14px; }
.count, .watching, .collapse { font-size: 12px; color: var(--ink2); }
.watching { overflow-wrap: anywhere; padding-left: 12px; border-left: 1px solid var(--line); }
.table { border: 1px solid var(--line); border-radius: 8px; max-height: 181px; overflow: auto; scrollbar-width: thin; }
table { width: 100%; min-width: 550px; border-spacing: 0; table-layout: fixed; text-align: left; font-size: 13px; }
th, td { padding: 0 5px; overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
th { position: sticky; top: 0; z-index: 1; background: var(--surface-sub); color: var(--ink2); font-size: 12px; font-weight: 500; height: 34px; }
th:nth-child(2) { width: 22%; }
th:nth-child(3) { width: 14%; }
th:nth-child(4) { width: 17%; }
th:nth-child(5) { width: max(18%, 104px); }
th:first-child, td:first-child { padding-left: 12px; }
th:last-child, td:last-child { padding-right: 12px; }
th:nth-child(n+4), td:nth-child(n+4) { text-align: right; }
td { height: 36px; border-top: 1px solid var(--line-soft); }
.selectable { cursor: pointer; }
.selectable:hover { background: #f4f8ff; }
.record.on { color: var(--brand); background: var(--brand-soft); }
.record.on td:first-child { box-shadow: inset 3px 0 var(--brand); }
.record.on td:first-child, .record.on td:nth-child(4) { font-weight: 600; }
.switch-line, .code .mono { display: block; overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
.switch-line { text-align: left; width: 100%; min-height: 28px; }
.code { font-size: 12px; gap: 3px; }
.copy { width: 21px; height: 24px; font-size: 13px; }
@media (hover: hover) {
  .record:not(.on, :hover, :focus-within) .copy { opacity: 0; }
}
.paging { justify-content: flex-end; padding-top: 8px; color: var(--ink2); font-size: 12px; gap: 13px; }
.paging > span { margin-right: auto; }
.paging button, .caution button { color: var(--brand); font-size: 12px; }
.caution { color: #965006; background: #fff7e6; font-size: 13px; border-radius: 6px; padding: 9px 12px; margin-top: 12px; overflow-wrap: anywhere; }
.stop { background: #fff3f2; }
.stop, .negative { color: var(--bad); }
@media (max-height: 810px) {
  .table { max-height: 157px; }
  td { height: 31px; }
  th { height: 30px; }
  .progress { padding-bottom: 9px; }
  .list-label { padding: 9px 0 7px; }
  header { padding: 9px 0; }
  .paging { padding-top: 4px; }
}
@container (max-width: 570px) {
  .progress, .step, header { gap: 5px; }
  .step { flex-direction: column; }
  .watching { order: 1; width: 100%; padding: 0; border: 0; }
}
@container (max-width: 330px) {
  .progress { overflow-x: auto; }
}
</style>
