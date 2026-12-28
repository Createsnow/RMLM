<script setup>
import { computed, nextTick, ref, watch } from 'vue'
import { ArrowDown, ArrowUp, CopyDocument, Delete, FullScreen, MoreFilled, Printer, ScaleToOriginal, TopRight } from '@element-plus/icons-vue'
import { hasPerm } from '../../store'
import { dictName, fmtMoney, STATUS_TYPE } from '../../utils'
import { fmtDueCountdown, pendingRequestSummary } from '../../ledgerFlow'
import { ledgerCodeLabel } from '../../ledgerGroups'

const props = defineProps({
  rows: { type: Array, required: true },
  line: { type: Object, required: true },
  index: { type: Number, default: 0 },
  wide: Boolean
})
const emit = defineEmits(['change', 'copy', 'resize', 'close', 'delete', 'labels', 'open-detail'])

const list = ref(null)
const compact = ref(false)
const archiveOpen = ref(false)
const multiple = computed(() => props.rows.length > 1)
const finished = computed(() => ['S6', 'S7'].includes(props.line.status))
const dueInfo = computed(() => fmtDueCountdown(props.line))
const canViewErp = computed(() => hasPerm('erp:view'))
const reqId = computed(() => props.line.requisition?.id || props.line.requisition_id)
const reqNo = computed(() => props.line.requisition?.no || props.line.requisition_no)
const erpStatus = computed(() => {
  if (props.line.erp_cancel_status === 'B') return { label: '已作废', type: 'danger' }
  if (props.line.erp_approved === true) return { label: '审核有效', type: 'success' }
  if (props.line.erp_approved === false) return { label: '未审核', type: 'warning' }
  return null
})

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

const equationTerms = computed(() => {
  const l = props.line
  return [
    { key: 'consumed', label: '耗用', val: l.consumed },
    { key: 'loss', label: '损耗', val: l.loss },
    { key: 'split_out', label: '拆出', val: l.split_out },
    { key: 'returned', label: '退库', val: l.returned },
    { key: 'scrapped', label: '报废', val: l.scrapped }
  ].filter(item => +(item.val || 0) > 0)
})

const balTone = computed(() => {
  const l = props.line
  if (+l.balance < 0 || l.status === 'S5' || l.locked) return 'bad'
  if (+l.balance === 0 && l.signed) return 'zero'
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

function onMoreCommand(cmd) {
  if (cmd === 'labels') emit('labels')
  else if (cmd === 'detail') emit('open-detail')
  else if (cmd === 'delete') emit('delete')
}

watch(() => props.line?.id, () => { archiveOpen.value = false })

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
  <div class="dh">
    <template v-if="!multiple">
      <header class="dh-r1">
        <h3 class="dh-title" :title="[line.material, line.spec].filter(Boolean).join(' · ')">{{ line.material || '物料办理' }}</h3>
        <el-tag :type="STATUS_TYPE[line.status] || 'primary'" size="small">{{ line.status === 'S6' ? '退库待核销' : line.status_name }}</el-tag>
        <el-tag v-for="flag in line.flags" :key="flag" size="small" type="warning" effect="plain">{{ flag }}</el-tag>
        <el-tag
          v-if="line.pending_transfer?.to_user_id"
          size="small" type="warning" effect="plain"
          :title="line.pending_transfer.to_user"
        >{{ line.actions?.confirm_transfer ? '待确认转交' : '转交待确认' }}</el-tag>
        <el-tag
          v-if="line.pending_request"
          size="small" type="info" effect="plain"
          :title="pendingRequestSummary(line.pending_request)"
        >{{ line.pending_request.etype === 'RENEW' ? '续期待审核' : '改期待审核' }}</el-tag>

        <div class="controls">
          <button type="button" class="icon" title="全页详情" aria-label="全页详情" @click="emit('open-detail')">
            <el-icon><TopRight /></el-icon>
          </button>
          <button
            type="button" class="icon"
            :title="wide ? '恢复宽度' : '加宽抽屉'"
            :aria-label="wide ? '恢复宽度' : '加宽抽屉'"
            @click="emit('resize')"
          >
            <el-icon><ScaleToOriginal v-if="wide" /><FullScreen v-else /></el-icon>
          </button>
          <el-dropdown trigger="click" placement="bottom-end" @command="onMoreCommand">
            <button type="button" class="icon" title="更多操作" aria-label="更多操作">
              <el-icon><MoreFilled /></el-icon>
            </button>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item v-if="line.signed || !line.actions?.sign_needs_codes" command="labels">
                  <el-icon><Printer /></el-icon>打印标签
                </el-dropdown-item>
                <el-dropdown-item command="detail">
                  <el-icon><TopRight /></el-icon>全页详情
                </el-dropdown-item>
                <el-dropdown-item v-if="line.actions?.delete" divided command="delete" class="danger-item">
                  <el-icon><Delete /></el-icon>删除领用行
                </el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
          <button type="button" class="icon" aria-label="关闭抽屉" @click="emit('close')">
            <el-icon><Close /></el-icon>
          </button>
        </div>
      </header>

      <div class="dh-meta">
        <button v-if="line.code" type="button" class="copy-pill mono" :title="'复制' + ledgerCodeLabel(line)" @click="emit('copy', line.code, ledgerCodeLabel(line))">
          {{ line.code }}<el-icon><CopyDocument /></el-icon>
        </button>
        <span class="meta-txt">{{ finished ? '最后持有人' : '持有人' }} <b>{{ line.holder || '—' }}</b></span>
        <span v-if="line.location" class="meta-txt truncate">{{ line.location }}</span>
        <span class="meta-txt num" :class="{ bad: line.overdue }" :title="line.due_date ? `预计归还日：${line.due_date}` : ''">
          {{ dueInfo.text }}
        </span>
        <button type="button" class="doc-toggle" :aria-expanded="archiveOpen" @click="archiveOpen = !archiveOpen">
          {{ archiveOpen ? '收起档案' : '单据档案' }}
          <el-icon><ArrowUp v-if="archiveOpen" /><ArrowDown v-else /></el-icon>
        </button>
      </div>

      <!-- 会计等式结存条 -->
      <div class="eq-strip num">
        <template v-if="line.voided || line.status === 'VOID'">
          <span class="eq-pill">初始 <b>{{ line.qty }} {{ line.unit }}</b></span>
          <span class="eq-pill bad">已作废</span>
        </template>
        <template v-else-if="line.status === 'S0'">
          <span class="eq-pill bal">待签收 <b>{{ line.qty }} {{ line.unit }}</b></span>
          <span v-if="line.balance_amount != null" class="eq-amt">¥{{ fmtMoney(line.balance_amount) }}</span>
        </template>
        <template v-else>
          <span class="eq-pill">{{ line.parent_id ? '拆入' : '初始' }} <b>{{ line.qty }}</b></span>
          <span class="eq-op">=</span>
          <template v-for="term in equationTerms" :key="term.key">
            <span class="eq-pill">{{ term.label }} <b>{{ term.val }}</b></span>
            <span class="eq-op">+</span>
          </template>
          <span class="eq-pill bal" :class="balTone">结存 <b>{{ line.balance }} {{ line.unit }}</b></span>
          <span v-if="line.balance_amount != null" class="eq-amt">¥{{ fmtMoney(line.balance_amount) }}</span>
        </template>
      </div>

      <!-- 折叠单据档案 -->
      <dl v-if="archiveOpen" class="doc-grid">
        <div>
          <dt>物料编码</dt>
          <dd>
            <button v-if="line.material_code" type="button" class="copy-txt mono" @click="emit('copy', line.material_code, '物料编码')">
              {{ line.material_code }}<el-icon><CopyDocument /></el-icon>
            </button>
            <span v-else>—</span>
          </dd>
        </div>
        <div><dt>规格型号</dt><dd>{{ line.spec || '—' }}</dd></div>
        <div><dt>研发项目</dt><dd>{{ [line.project, line.project_name].filter(Boolean).join(' · ') || '—' }}</dd></div>
        <div><dt>客户代码</dt><dd>{{ line.customer_code || '—' }}</dd></div>
        <div><dt>领料原因</dt><dd>{{ dictName('REASON', line.requisition?.reason_code || line.reason_code) || '—' }}</dd></div>
        <div><dt>领用人 / {{ finished ? '最后持有人' : '持有人' }}</dt><dd>{{ line.user || '—' }} / {{ line.holder || '—' }}</dd></div>
        <div>
          <dt>领料申请</dt>
          <dd>
            <router-link v-if="reqId" :to="`/req/${reqId}`" class="mono" @click="emit('close')">{{ reqNo || '#' + reqId }}</router-link>
            <span v-else>{{ reqNo || '—' }}</span>
          </dd>
        </div>
        <div>
          <dt>金蝶出库单</dt>
          <dd v-if="line.erp_doc_no">
            <router-link v-if="canViewErp" class="mono" :to="{ path: '/erp', query: { q: line.erp_doc_no, exact: '1' } }" @click="emit('close')">{{ line.erp_doc_no }}</router-link>
            <span v-else class="mono">{{ line.erp_doc_no }}</span>
            <span v-if="line.erp_line_no != null"> #{{ line.erp_line_no }}</span>
            <button type="button" class="copy-txt" title="复制 ERP 单号" @click="emit('copy', line.erp_doc_no, 'ERP 单号')"><el-icon><CopyDocument /></el-icon></button>
            <el-tag v-if="erpStatus" :type="erpStatus.type" size="small" effect="plain">{{ erpStatus.label }}</el-tag>
          </dd>
          <dd v-else>—</dd>
        </div>
        <div>
          <dt>单价 / 预计归还日</dt>
          <dd class="num">{{ line.unit_price != null ? '¥' + line.unit_price : '—' }} · {{ line.due_date || '—' }}</dd>
        </div>
        <div v-if="line.long_cycle_max"><dt>长周期上限</dt><dd class="num">{{ line.long_cycle_max }}</dd></div>
      </dl>

      <div v-if="stopReason" class="stop-bar" role="status">{{ stopReason }}</div>
    </template>

    <!-- 多行批量办理头部 -->
    <template v-else>
      <header class="dh-r1">
        <h3 class="dh-title">批量办理 · {{ rows.length }} 行物料</h3>
        <el-tag :type="STATUS_TYPE[line.status] || 'primary'" size="small">{{ line.status_name }}</el-tag>
        <div class="controls">
          <button type="button" class="icon" :title="wide ? '恢复宽度' : '加宽抽屉'" @click="emit('resize')">
            <el-icon><ScaleToOriginal v-if="wide" /><FullScreen v-else /></el-icon>
          </button>
          <button type="button" class="icon" aria-label="关闭抽屉" @click="emit('close')">
            <el-icon><Close /></el-icon>
          </button>
        </div>
      </header>
      <div class="batch-head">
        <span>当前查看 <b class="mono">{{ line.code }}</b>（第 {{ index + 1 }} / {{ rows.length }} 行）</span>
        <button type="button" class="doc-toggle" :aria-expanded="!compact" @click="compact = !compact">
          {{ compact ? '展开清单' : '收起清单' }}
          <el-icon><ArrowDown v-if="compact" /><ArrowUp v-else /></el-icon>
        </button>
      </div>
      <div ref="list" class="batch-table">
        <table aria-label="批量办理物料清单">
          <thead>
            <tr>
              <th scope="col">物料名称</th>
              <th scope="col">行码</th>
              <th scope="col">持有人</th>
              <th scope="col" class="r">结存</th>
              <th scope="col" class="r">归还日</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="(r, i) in rows"
              v-show="!compact || i === index"
              :key="r.id"
              class="record selectable"
              :class="{ on: index === i }"
              @click="change(i)"
            >
              <td :title="[r.material, r.material_code, r.spec].filter(Boolean).join(' · ')">
                <button
                  type="button"
                  class="switch-line"
                  :tabindex="i === index ? 0 : -1"
                  @click.stop="change(i)"
                  @keydown.down.prevent="change(i + 1, true)"
                  @keydown.up.prevent="change(i - 1, true)"
                  @keydown.home.prevent="change(0, true)"
                  @keydown.end.prevent="change(rows.length - 1, true)"
                >{{ r.material }}</button>
              </td>
              <td class="mono" :title="r.code">{{ r.code || '—' }}</td>
              <td>{{ r.holder || '—' }}</td>
              <td class="r num" :class="{ bad: +r.balance < 0 }">{{ quantity(r) }}</td>
              <td class="r num" :class="{ bad: r.overdue }" :title="dueTitle(r)">{{ r.due_date || '—' }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <div v-if="rows.length > 4 || compact" class="paging">
        <button type="button" :disabled="index === 0" @click="change(index - 1)">‹ 上一行</button>
        <button type="button" :disabled="index === rows.length - 1" @click="change(index + 1)">下一行 ›</button>
      </div>
    </template>
  </div>
</template>

<style scoped>
.dh {
  flex: none;
  padding: 13px 18px 10px;
  background: var(--surface);
  border-bottom: 1px solid var(--line);
  display: flex;
  flex-direction: column;
  gap: 8px;
  container-type: inline-size;
}
.dh-r1, .dh-meta, .controls, .batch-head, .paging { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.dh-title {
  margin: 0;
  font-size: 16px;
  font-weight: 700;
  color: var(--ink);
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 440px;
}
.controls { margin-left: auto; flex-wrap: nowrap; gap: 3px; }
button { cursor: pointer; color: inherit; font: inherit; border: 0; background: transparent; padding: 0; }
button:disabled { opacity: .42; cursor: default; }
.icon { width: 28px; height: 28px; border-radius: 6px; display: inline-grid; place-items: center; color: var(--ink2); }
.icon:hover { background: var(--brand-soft); color: var(--brand); }

.dh-meta { font-size: 12px; color: var(--ink2); gap: 6px 10px; }
.meta-txt b { color: var(--ink); font-weight: 600; }
.truncate { max-width: 180px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.copy-pill {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 1px 7px;
  border-radius: 5px;
  background: var(--surface-sub);
  border: 1px solid var(--line);
  color: var(--ink);
  font-size: 11.5px;
}
.copy-pill:hover { border-color: var(--brand); color: var(--brand); background: var(--brand-soft); }
.doc-toggle {
  margin-left: auto;
  display: inline-flex;
  align-items: center;
  gap: 3px;
  color: var(--brand);
  font-size: 12px;
  font-weight: 600;
}
.doc-toggle:hover { text-decoration: underline; }

/* 会计等式结存条 */
.eq-strip {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 5px;
  padding: 6px 10px;
  border-radius: 8px;
  background: var(--surface-sub);
  border: 1px solid var(--line);
  font-size: 12px;
}
.eq-pill {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 2px 7px;
  border-radius: 5px;
  background: var(--surface);
  border: 1px solid var(--line);
}
.eq-pill b { font-weight: 700; color: var(--ink); }
.eq-pill.bal { background: var(--brand-soft); border-color: #c7defd; color: var(--brand); }
.eq-pill.bal b { color: var(--brand); }
.eq-pill.bal.zero { background: #ebf8f2; border-color: #bce5d3; color: var(--ok); }
.eq-pill.bal.zero b { color: var(--ok); }
.eq-pill.bal.bad, .eq-pill.bad { background: #fef1f0; border-color: #f7c7c3; color: var(--bad); }
.eq-pill.bal.bad b { color: var(--bad); }
.eq-op { color: var(--ink3); font-weight: 700; }
.eq-amt { margin-left: auto; color: var(--ink2); font-size: 12px; }

/* 折叠单据档案 */
.doc-grid {
  margin: 0;
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px 14px;
  padding: 10px 12px;
  border-radius: 8px;
  background: var(--surface-sub);
  border: 1px solid var(--line);
  font-size: 12px;
}
.doc-grid dt { font-size: 11px; color: var(--ink3); }
.doc-grid dd {
  margin: 2px 0 0;
  font-weight: 600;
  color: var(--ink);
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px;
  overflow-wrap: anywhere;
}
.copy-txt { display: inline-flex; align-items: center; gap: 4px; color: inherit; }
.copy-txt:hover { color: var(--brand); }

.stop-bar {
  padding: 7px 11px;
  border-radius: 7px;
  background: #fef1f0;
  border: 1px solid #f7c7c3;
  color: var(--bad);
  font-size: 12px;
  font-weight: 600;
}
.bad { color: var(--bad); }

/* 批量多行清单 */
.batch-head { justify-content: space-between; font-size: 12px; color: var(--ink2); }
.batch-table {
  border: 1px solid var(--line);
  border-radius: 8px;
  max-height: 156px;
  overflow: auto;
  scrollbar-width: thin;
}
table { width: 100%; min-width: 520px; border-spacing: 0; table-layout: fixed; text-align: left; font-size: 12.5px; }
th, td { padding: 0 8px; overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
th { position: sticky; top: 0; z-index: 1; background: var(--surface-sub); color: var(--ink2); font-size: 11.5px; font-weight: 600; height: 30px; }
td { height: 32px; border-top: 1px solid var(--line-soft); }
.r { text-align: right; }
.selectable { cursor: pointer; }
.selectable:hover { background: #f4f8ff; }
.record.on { color: var(--brand); background: var(--brand-soft); font-weight: 600; }
.record.on td:first-child { box-shadow: inset 3px 0 var(--brand); }
.switch-line { width: 100%; text-align: left; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.paging { justify-content: flex-end; gap: 12px; font-size: 12px; color: var(--brand); }
.danger-item { color: var(--bad); }

@container (max-width: 580px) {
  .doc-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@container (max-width: 400px) {
  .doc-grid { grid-template-columns: minmax(0, 1fr); }
}
</style>
