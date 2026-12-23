<script setup>
import { computed } from 'vue'
import { hasPerm } from '../../store'
import { qtySum } from '../../utils/reconCompare'
import { lineReturnRows, pendingReturnQty, returnDocStatus } from './drawerReturns'

const props = defineProps({ line: { type: Object, required: true } })
const rows = computed(() => lineReturnRows(props.line))
const registered = computed(() => qtySum([props.line.returned, props.line.scrapped]))
const pending = computed(() => pendingReturnQty(props.line))
const canViewErp = computed(() => hasPerm('erp:view'))
const docs = computed(() => (props.line.erp_downstream_docs || []).map(doc => ({
  ...doc, status: returnDocStatus(doc)
})))
</script>

<template>
  <div class="drawer-returns num">
    <section>
      <div class="heading">
        <h3>本行退仓登记</h3>
        <div class="summary muted">
          <span>初始 {{ line.qty }} {{ line.unit }}</span>
          <span v-if="+line.consumed > 0">正常耗用 {{ line.consumed }} {{ line.unit }}</span>
          <span v-if="+line.loss > 0">损耗 {{ line.loss }} {{ line.unit }}</span>
          <span v-if="+line.split_out > 0">拆出 {{ line.split_out }} {{ line.unit }}</span>
          <span>退仓 {{ registered ?? '—' }} {{ line.unit }}</span>
        </div>
      </div>
      <table v-if="registered !== '0'" aria-label="本行退仓登记">
        <thead>
          <tr><th>退仓类型</th><th>已登记</th><th>已核销</th><th>待核销</th></tr>
        </thead>
        <tbody>
          <tr v-for="row in rows" :key="row.label">
            <th scope="row">{{ row.label }}</th>
            <td>{{ row.registered ?? '—' }}</td>
            <td>{{ row.allocated ?? '—' }}</td>
            <td :class="{ warn: +row.pending > 0 }">{{ row.pending ?? '—' }}</td>
          </tr>
        </tbody>
      </table>
      <p v-else class="empty muted">本行暂无有效退仓登记</p>
    </section>

    <section>
      <div class="heading">
        <h3>金蝶关联退库单</h3>
        <span v-if="canViewErp && line.erp_doc_no" class="muted">
          源出库单　{{ line.erp_doc_no }} <span v-if="line.erp_line_no != null">#{{ line.erp_line_no }}</span>
        </span>
      </div>
      <p v-if="!canViewErp" class="empty muted">当前账号无权查看金蝶退库单明细</p>
      <p v-else-if="!docs.length" class="empty muted">暂无关联的金蝶退库单</p>
      <table v-else aria-label="金蝶关联退库单">
        <thead>
          <tr><th>单号 / 行号</th><th>审核状态</th><th>单行数量</th><th>未分摊</th></tr>
        </thead>
        <tbody>
          <tr v-for="doc in docs" :key="doc.erp_line_id">
            <th scope="row" class="mono">{{ doc.doc_no }} <span v-if="doc.line_no != null">#{{ doc.line_no }}</span></th>
            <td :class="doc.status.tone">{{ doc.status.label }}</td>
            <td>{{ doc.qty ?? '—' }}</td>
            <td>{{ doc.status.unallocated ?? '—' }}</td>
          </tr>
        </tbody>
      </table>
    </section>

    <div v-if="+pending > 0 || (canViewErp && docs.length)" class="notice" :class="{ warn: +pending > 0 }">
      <el-icon aria-hidden="true"><Document /></el-icon>
      <div>
        <template v-if="line.status === 'S6'">本行结存已归零，无需重复退仓。</template>
        <template v-else-if="+pending > 0">已登记的退仓量已扣减结存，无需重复登记。</template>
        <template v-if="canViewErp && docs.length">金蝶未分摊量按已审核且未作废的退库单行统计。</template>
        <template v-if="+pending > 0 && hasPerm('disposal:view')">请到退库核销页核对匹配关系。</template>
      </div>
    </div>
  </div>
</template>

<style scoped>
.drawer-returns {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 16px;
  container-type: inline-size;
  font-size: 13px;
  line-height: 1.5;
  overflow-wrap: anywhere;
}
.heading, .summary { display: flex; align-items: baseline; flex-wrap: wrap; gap: 4px 10px; }
.heading { justify-content: space-between; margin-bottom: 8px; }
.heading h3 { margin: 0; font-size: 14px; }
.summary span + span::before { content: '·'; margin-right: 10px; }
table, .empty {
  margin: 0;
  width: 100%;
  background: var(--surface);
  border: 1px solid var(--line);
  border-radius: 9px;
}
table { table-layout: fixed; border-collapse: separate; border-spacing: 0; overflow: hidden; }
th, td { padding: 10px 12px; text-align: right; font-weight: 400; }
thead th { background: var(--surface-sub); color: var(--ink2); font-size: 12px; }
th:first-child { width: 34%; text-align: left; }
tbody :is(td, th) { border-top: 1px solid var(--line); }
td:last-child { font-weight: 600; }
.empty { text-align: center; padding: 16px 10px; }
.notice {
  display: flex;
  gap: 8px;
  padding: 11px 12px;
  border-radius: 8px;
  font-size: 12px;
  color: var(--ink2);
  background: var(--surface);
}
.notice .el-icon { flex: none; margin-top: 2px; font-size: 14px; }
.notice.warn { background: #fcf4e9; }
.warn { color: #a95706; }
.bad { color: var(--bad); }
.ok { color: var(--ok); }
@container (max-width: 440px) {
  th, td { padding: 9px 4px; font-size: 12px; }
  th:first-child { width: 29%; padding-left: 7px; }
  :is(th, td):last-child { padding-right: 7px; }
  .summary span + span::before { content: none; }
}
</style>
