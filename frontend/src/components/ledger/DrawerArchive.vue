<script setup>
import { computed } from 'vue'
import { hasPerm } from '../../store'
import { dictName, fmtMoney } from '../../utils'
import { ledgerCodeLabel } from '../../ledgerGroups'
import { pendingRequestSummary } from '../../ledgerFlow'

const props = defineProps({
  line: { type: Object, required: true },
  batch: Boolean
})
const emit = defineEmits(['copy', 'delete', 'close'])
const finished = computed(() => ['S6', 'S7'].includes(props.line.status))
const codeFields = computed(() => [
  { label: '物料编码', value: props.line.material_code },
  { label: ledgerCodeLabel(props.line), value: props.line.code }
])
const reqId = computed(() => props.line.requisition?.id || props.line.requisition_id)
const reqNo = computed(() => props.line.requisition?.no || props.line.requisition_no)
const erpStatus = computed(() => {
  if (props.line.erp_cancel_status === 'B') return '已作废'
  if (props.line.erp_approved === true) return '审核有效'
  if (props.line.erp_approved === false) return '未审核'
  return ''
})
</script>

<template>
  <div class="archive">
    <section class="card">
      <h3>
        物料与持有人
        <el-button v-if="!batch && line.actions?.delete" size="small" type="danger" link @click="emit('delete')">删除领用行</el-button>
      </h3>
      <dl>
        <div v-for="item in codeFields" :key="item.label">
          <dt>{{ item.label }}</dt>
          <dd>
            <button v-if="item.value" type="button" class="copy-value" :title="'复制' + item.label"
              :aria-label="'复制' + item.label + ' ' + item.value" @click="emit('copy', item.value, item.label)">
              <b class="mono">{{ item.value }}</b><el-icon><CopyDocument /></el-icon>
            </button>
            <template v-else>—</template>
          </dd>
        </div>
        <div><dt>规格型号</dt><dd>{{ line.spec || '—' }}</dd></div>
        <div>
          <dt>领用人 / {{ finished ? '最后持有人' : '当前持有人' }}</dt>
          <dd>{{ line.user || '—' }} / {{ line.holder || '—' }}</dd>
        </div>
        <div><dt>{{ finished ? '最后位置' : '当前位置' }}</dt><dd>{{ line.location || '—' }}</dd></div>
        <div>
          <dt>{{ line.parent_id ? '初始拆入' : '初始领用' }} / {{ line.status === 'S0' ? '待签数量' : '结存' }}</dt>
          <dd class="num">
            {{ line.qty }} {{ line.unit }} /
            <span v-if="line.voided">—</span>
            <span v-else :class="{ negative: +line.balance < 0 }">{{ line.status === 'S0' ? line.qty : line.balance }} {{ line.unit }}</span>
          </dd>
        </div>
        <div>
          <dt>参考单价 / 结存金额</dt>
          <dd class="num">{{ line.unit_price ?? '—' }} / {{ line.voided || line.balance_amount == null ? '—' : '¥' + fmtMoney(line.balance_amount) }}</dd>
        </div>
        <div v-if="line.pending_transfer">
          <dt>待确认转交</dt>
          <dd>{{ line.pending_transfer.to_user || line.pending_transfer.external || '—' }}
            <span class="muted">{{ line.pending_transfer.to_user_id ? '等待接收' : '等待指派账号' }}</span>
          </dd>
        </div>
      </dl>
    </section>
    <section class="card">
      <h3>项目与单据</h3>
      <dl>
        <div>
          <dt>项目编码</dt>
          <dd>
            <button v-if="line.project" type="button" class="copy-value" title="复制项目编码"
              :aria-label="'复制项目编码 ' + line.project" @click="emit('copy', line.project, '项目编码')">
              <b class="mono">{{ line.project }}</b><el-icon><CopyDocument /></el-icon>
            </button>
            <template v-else>—</template>
          </dd>
        </div>
        <div><dt>项目名称</dt><dd>{{ line.project_name || '—' }}</dd></div>
        <div><dt>客户代码</dt><dd>{{ line.customer_code || '—' }}</dd></div>
        <div>
          <dt>领料申请</dt>
          <dd>
            <router-link v-if="reqId" :to="'/req/' + reqId" class="mono" @click="emit('close')">{{ reqNo || '#' + reqId }}</router-link>
            <span v-else>{{ reqNo || '—' }}</span>
          </dd>
        </div>
        <div><dt>领料原因</dt><dd>{{ dictName('REASON', line.requisition?.reason_code) || '—' }}</dd></div>
        <div><dt>预计归还日</dt><dd class="num" :class="{ negative: line.overdue }">{{ line.due_date || '—' }}</dd></div>
        <div v-if="line.long_cycle_max"><dt>长周期上限</dt><dd class="num">{{ line.long_cycle_max }}</dd></div>
        <div v-if="line.pending_request"><dt>待审核申请</dt><dd>{{ pendingRequestSummary(line.pending_request) }}</dd></div>
        <div class="erp">
          <dt>金蝶出库单</dt>
          <dd v-if="line.erp_doc_no">
            <router-link v-if="hasPerm('erp:view')" class="mono" @click="emit('close')"
              :to="{ path: '/erp', query: { q: line.erp_doc_no, exact: '1' } }">{{ line.erp_doc_no }}</router-link>
            <span v-else class="mono">{{ line.erp_doc_no }}</span>
            <span v-if="line.erp_line_no != null">#{{ line.erp_line_no }}</span>
            <button type="button" class="copy-value" title="复制 ERP 单号" :aria-label="'复制 ERP 单号 ' + line.erp_doc_no"
              @click="emit('copy', line.erp_doc_no, 'ERP 单号')"><el-icon><CopyDocument /></el-icon></button>
            <el-tag v-if="erpStatus" :type="erpStatus === '审核有效' ? 'success' : 'warning'" size="small" effect="plain">{{ erpStatus }}</el-tag>
          </dd>
          <dd v-else>—</dd>
        </div>
      </dl>
    </section>
  </div>
</template>

<style scoped>
.archive { container-type: inline-size; display: grid; grid-template-columns: repeat(auto-fit, minmax(min(460px, 100%), 1fr)); gap: 12px; }
.card { padding: 14px 16px; border-radius: 9px; margin: 0; min-width: 0; }
.card h3 { margin: 0 0 14px; font-size: 14px; display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; }
dl { margin: 0; display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 13px 18px; }
dt { font-size: 12px; color: var(--ink2); }
dd { margin: 5px 0 0; font-size: 13px; overflow-wrap: anywhere; display: flex; flex-wrap: wrap; align-items: center; gap: 5px; }
.erp { grid-column: span 2; }
dd .el-tag { font-size: 11px; }
.negative { color: var(--bad); }
.copy-value { color: var(--ink); cursor: pointer; display: inline-flex; align-items: center; gap: 5px; border: 0; background: transparent; padding: 0; font: inherit; text-align: left; overflow-wrap: anywhere; min-width: 0; }
.copy-value .el-icon { color: var(--ink2); flex: none; }
.copy-value:hover, .copy-value:hover .el-icon { color: var(--brand); }
@container (min-width: 685px) and (max-width: 931px) {
  dl { grid-template-columns: repeat(3, minmax(0, 1fr)); }
}
@container (max-width: 430px) {
  dl { grid-template-columns: minmax(0, 1fr); }
  .erp { grid-column: auto; }
}
</style>
