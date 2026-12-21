<template>
  <div class="recon-expand" @click.stop>
    <section class="panel">
      <header class="heading">
        <h3>{{ orphan ? '孤立退库单' : '关联退库单' }} <small v-if="!orphan">{{ groups.length }} 张</small></h3>
        <router-link v-if="hasPerm('erp:view')" class="original" :to="erpLink(row.erp_doc_no)">
          {{ orphan ? '查看退库单' : '查看出库单' }} ↗
        </router-link>
        <span v-if="orphan" class="bad">无对应出库单</span>
        <router-link v-else :to="materialsLink('all')">全部物料（{{ row.materials.length }}）</router-link>
        <div v-if="!orphan" class="checks">
          <span v-if="groups.length" :class="row.src_ok ? 'ok' : 'bad'">{{ row.src_ok ? '源单一致' : '源单异常' }}</span>
          <span :class="row.mat_ok ? 'ok' : 'bad'">{{ row.mat_ok ? '编码一致' : '编码不符' }}</span>
          <span :class="row.qty_ok ? 'ok' : 'bad'">{{ row.qty_ok ? '数量已对平' : '数量有差异' }}</span>
        </div>
      </header>

      <div v-if="!groups.length" class="empty">
        暂无关联退库单<span v-if="+row.totals.reg_return_qty > 0">，已有退库登记，请核对相应退库单。</span>
      </div>
      <div v-else-if="!orphan" class="return-grid labels">
        <span>退库单号</span><span>退库单源单号</span><span>金蝶状态</span>
        <span class="num">退库量</span><span class="num">已核销</span><span class="num">待核销</span>
        <span class="operator">核销记录</span><span class="result">核对结论</span><span class="end">物料明细</span>
      </div>
      <article v-for="doc in groups" :key="doc.doc_id">
        <div v-if="!orphan" class="return-grid return-row"
          :class="[linkTagType(doc.link_status), { open: expanded.has(doc.doc_id) }]"
          @click="toggle(doc)">
          <div class="bill">
            <button type="button" class="toggle return-toggle" :aria-expanded="expanded.has(doc.doc_id)"
              :aria-controls="groupId(doc)" @click.stop="toggle(doc)">
              <code>{{ doc.doc_no }}</code>
            </button>
            <div class="sub">
              <small>{{ doc.doc_date }}</small>
              <router-link v-if="hasPerm('erp:view')" :to="erpLink(doc.doc_no)"
                :aria-label="'查看原单 ' + doc.doc_no" @click.stop>原单 ↗</router-link>
            </div>
          </div>
          <div class="source" data-label="源单号">
            <code v-for="no in doc.src_bill_nos" :key="no" :class="{ bad: doc.link_status === 'SRC_MISMATCH' }">{{ no }}</code>
            <span v-if="!doc.src_bill_nos.length" :class="{ bad: doc.link_status === 'SRC_MISSING' }">未填源单号</span>
          </div>
          <span class="erp" data-label="金蝶状态" :class="{ bad: !doc.erp_approved }">{{ erpStatus(doc) }}</span>
          <span class="num" data-label="退库量">{{ doc.qty }}</span>
          <span class="num" data-label="已核销">{{ doc.allocated_qty }}</span>
          <span class="num" data-label="待核销" :class="{ warn: +doc.unallocated_qty > 0 }">{{ doc.unallocated_qty }}</span>
          <div class="operator" data-label="核销记录">
            {{ doc.allocated_at ? doc.allocated_by || '—' : '尚未核销' }}
            <small v-if="doc.allocated_at">{{ shortTime(doc.allocated_at) }}</small>
          </div>
          <span class="result">
            <el-tag size="small" :type="linkTagType(doc.link_status)">{{ doc.link_status_name }}</el-tag>
          </span>
          <button type="button" class="end" :aria-expanded="expanded.has(doc.doc_id)"
            :aria-controls="groupId(doc)" @click.stop="toggle(doc)">
            {{ expanded.has(doc.doc_id) ? '收起' : '展开' }} {{ doc.lines.length }} 行
          </button>
        </div>
        <div v-else class="orphan-heading">
          <code>{{ doc.doc_no }}</code><span>{{ doc.doc_date }}</span><span>{{ erpStatus(doc) }}</span>
          <span>退库量 {{ doc.qty }}</span><span>已核销 {{ doc.allocated_qty }}</span>
          <span class="warn">待核销 {{ doc.unallocated_qty }}</span>
          <el-tag size="small" :type="linkTagType(doc.link_status)">{{ doc.link_status_name }}</el-tag>
        </div>

        <section v-if="orphan || expanded.has(doc.doc_id)" :id="groupId(doc)" class="lines" :aria-label="doc.doc_no + ' 的物料'">
          <div v-for="line in doc.lines" :key="line.ref.line_no" class="material">
            <span class="material-code"><small>#{{ line.ref.line_no }}</small><code>{{ line.material.material_code }}</code></span>
            <span class="name">{{ line.material.material_name }}</span>
            <span class="qty"><small>退库</small> {{ line.ref.qty }} {{ line.material.unit }}</span>
            <span class="qty"><small>已核销</small> {{ line.ref.allocated_qty ?? '—' }} {{ line.material.unit }}</span>
            <router-link :to="materialsLink(doc.doc_id, line)" class="end">物料详情</router-link>
          </div>
          <div v-if="!doc.lines.length" class="empty">暂无对应物料行</div>
        </section>
      </article>
      <div v-if="!orphan && groups.length && unlinkedCount" class="unlinked">
        另有 {{ unlinkedCount }} 种出库物料未关联退库单
        <router-link :to="materialsLink('unlinked')">查看物料详情</router-link>
      </div>
    </section>

    <section class="panel">
      <div class="meta">
        <span>项目 <code>{{ row.projects.join('、') || '—' }}</code></span>
        <span>领用人 <b>{{ row.applicants.join('、') || '—' }}</b></span>
        <span>当前持有人 <b>{{ row.holders.join('、') || '—' }}</b></span>
        <span>领料对账员 <b>{{ row.handlers.join('、') || '待认领' }}</b></span>
        <button type="button" class="toggle" :aria-expanded="showTime" :aria-controls="'times-' + row.id"
          @click="showTime = !showTime">时间记录（{{ timeNodes.length }}）</button>
      </div>
      <div v-if="showTime" :id="'times-' + row.id" class="timeline">
        <span v-for="[label, val] in timeNodes" :key="label">{{ label }}<b>{{ val || '—' }}</b></span>
      </div>
      <div v-if="row.remark || row.confirm_note || row.close_note" class="notes">
        <template v-if="row.remark"><span>单据备注</span><span>{{ row.remark }}</span></template>
        <template v-if="row.confirm_note">
          <span>对账说明</span><span>{{ row.confirmed_by || '领料对账员' }}　{{ row.confirm_note }}</span>
        </template>
        <template v-if="row.close_note">
          <span>关账 / 退回备注</span><span>{{ row.closed_by || '关账复核员' }}　{{ row.close_note }}</span>
        </template>
      </div>
    </section>
  </div>
</template>

<script setup>
import { computed, reactive, ref } from 'vue'
import { hasPerm } from '../../store'
import { buildReturnGroups, linkTagType, materialLocation, unlinkedMaterials } from '../../utils/reconMaterials'

const props = defineProps({ row: { type: Object, required: true } })
const orphan = computed(() => props.row.doc_type === 'TL')
const groups = computed(() => buildReturnGroups(props.row))
const unlinkedCount = computed(() => unlinkedMaterials(props.row).length)
const expanded = reactive(new Set())
const showTime = ref(false)
const groupId = doc => `return-${props.row.id}-${doc.doc_id}`
const erpLink = q => ({ path: '/erp', query: { q } })
const erpStatus = doc => doc.erp_cancel_status === 'B' ? '已作废' : doc.erp_approved ? '已审核' : doc.erp_doc_status_name || '未审核'
const shortTime = time => time?.slice(0, 16)

function toggle(doc) {
  if (expanded.has(doc.doc_id)) expanded.delete(doc.doc_id)
  else expanded.add(doc.doc_id)
}

const materialsLink = (scope, item) => materialLocation(props.row.id, scope, item)

const timeNodes = computed(() => {
  const t = props.row.times || {}
  return [
    ['提交申请', shortTime(t.req_created_at)], ['审核通过', shortTime(t.req_approved_at)],
    ['出库单日期', t.out_doc_date], ['出库绑定', shortTime(t.bound_at)],
    ['使用人签收', shortTime(t.signed_at)], ['退库登记', shortTime(t.return_event_at)],
    ['退库单日期', t.in_doc_dates?.join(' / ')], ['退库核销', shortTime(t.allocated_at)],
    ['确认对账', shortTime(t.confirmed_at)], ['财务关账', shortTime(t.closed_at)]
  ]
})
</script>

<style scoped>
.recon-expand {
  position: sticky;
  left: 0;
  width: min(100%, 100cqi);
  padding: 12px;
  background: var(--bg);
  color: var(--ink);
  font-size: 13px;
  font-variant-numeric: tabular-nums;
  line-height: 1.55;
  overflow-wrap: anywhere;
}
.panel { border: 1px solid var(--line); background: var(--surface); border-radius: 7px; overflow: hidden; }
.panel + .panel { margin-top: 10px; }
code { font-family: Consolas, Menlo, monospace; }
small { color: var(--ink2); font-size: 12px; font-weight: 400; }
button { cursor: pointer; border: 0; color: var(--brand); background: none; font: inherit; padding: 0; }
button:hover { text-decoration: underline; }
.toggle { display: inline-flex; align-items: center; gap: 10px; text-align: left; }
.toggle::before {
  content: '';
  flex: none;
  width: 6px;
  height: 6px;
  border: solid currentColor;
  border-width: 0 1px 1px 0;
  transform: rotate(-45deg);
}
.toggle[aria-expanded="true"]::before { transform: rotate(45deg); }
.heading, .checks, .orphan-heading { display: flex; flex-wrap: wrap; gap: 12px; align-items: center; }
.heading, .orphan-heading { padding: 9px 14px; }
.orphan-heading { border-top: 1px solid var(--line); }
h3 { margin: 0; font-size: 14px; }
h3 small { margin-left: 6px; }
.original { padding-left: 12px; border-left: 1px solid var(--line); }
.checks { margin-left: auto; gap: 18px; font-size: 12px; }
.checks span::before {
  display: inline-grid;
  place-items: center;
  width: 14px;
  height: 14px;
  margin-right: 5px;
  border-radius: 50%;
  border: 1px solid;
  content: '✓';
  line-height: 1;
}
.checks .bad::before { content: '!'; }
.ok { color: var(--ok); }
.bad { color: var(--bad); }
.warn { color: var(--warn); font-weight: 600; }

/* 退库量和已核销两列在表头、单据、物料上共用同一组网格线。 */
.return-grid, .material {
  display: grid;
  grid-template-columns: 17% 15% 8% 8% 8% 8% 15% 12% 9%;
  align-items: center;
  padding: 7px 14px;
  border-top: 1px solid #e6edf7;
}
.return-grid > *, .material > * { min-width: 0; }
.labels { color: #50647e; background: #f6f8fb; font-size: 12px; }
.return-row { cursor: pointer; }
.return-row.open, .return-row:hover { background: #f3f8ff; }
.return-row.open { box-shadow: inset 3px 0 #4788eb; }
.return-row.warning { box-shadow: inset 3px 0 #eba335; background: #fffbf3; }
.return-row.danger { box-shadow: inset 3px 0 #d96256; background: #fff8f7; }
.return-row.warning:hover, .return-row.danger:hover { background: #fff3e6; }
.return-toggle { font-weight: 600; font-size: 14px; }
.sub { display: flex; flex-wrap: wrap; gap: 2px 10px; padding-left: 17px; font-size: 12px; }
.source code, .operator small { display: block; }
.return-row .num { font-size: 14px; }
.num, .qty { text-align: right; padding-left: 6px; }
.operator { padding-left: clamp(14px, 2.8cqi, 48px); }
.result { text-align: center; }
.end { justify-self: end; }
.lines { background: #f7faff; box-shadow: inset 3px 0 #caddf5; }
.material { padding-block: 8px; }
.material-code { display: flex; align-items: center; gap: 12px; padding-left: 18px; }
.material-code small { flex: none; }
.name { grid-column: 2 / 4; }
.material .end { grid-column: 7 / -1; }
.empty, .unlinked { border-top: 1px solid var(--line); color: var(--ink2); padding: 7px 14px; }
.unlinked a { margin-left: 6px; }

.meta, .timeline, .notes { display: grid; gap: 6px 12px; color: var(--ink2); padding: 9px 14px; font-size: 12.5px; }
.meta { grid-template-columns: repeat(4, minmax(0, 1fr)) auto; }
.meta code, .meta b, .timeline b, .notes span:nth-child(even) { color: var(--ink); font-weight: 500; }
.timeline, .notes { border-top: 1px solid var(--line); }
.timeline { grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 12px; }
.timeline b { display: block; }
.notes { grid-template-columns: auto minmax(0, 1fr); gap: 2px 10px; }
.notes span:nth-child(even) { white-space: pre-wrap; }

@container (max-width: 1080px) {
  .return-grid, .material { padding-inline: 10px; }
  .operator { padding-left: 12px; }
  .sub { gap: 5px; padding-left: 0; }
  .material-code { padding-left: 6px; gap: 6px; }
  .return-row + .lines .qty small { display: none; }
  .operator small { font-size: 11px; }
}
@container (max-width: 815px) {
  .labels { display: none; }
  .return-row, .material { grid-template-columns: repeat(3, minmax(0, 1fr)); padding: 10px 12px; gap: 8px; }
  [data-label]::before { content: attr(data-label); font-size: 12px; color: var(--ink2); display: block; }
  .num, .qty { text-align: left; padding-left: 0; }
  .bill, .material-code { grid-column: 1 / 3; }
  .result { grid-area: 1 / 3; text-align: right; }
  .source { grid-area: 2 / 1 / 3 / 3; }
  .operator { grid-column: 1 / 3; padding: 0; }
  .material-code { padding: 0; }
  .material .end, .name { grid-column: 3; }
  .return-row + .lines .qty small { display: inline; }
  .meta, .timeline { grid-template-columns: repeat(3, minmax(0, 1fr)); }
}
@container (max-width: 610px) {
  .checks { width: 100%; gap: 10px; }
  .meta, .timeline { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .recon-expand { padding: 6px; font-size: 12px; }
}
</style>
