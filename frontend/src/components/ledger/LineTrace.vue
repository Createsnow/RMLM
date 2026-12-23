<script setup>
import { computed, ref } from 'vue'
import { dictName } from '../../utils'
import { eventTitle, traceRows } from './lineQuantity'

const props = defineProps({ line: { type: Object, required: true }, mobile: Boolean })
const emit = defineEmits(['event'])
const rows = computed(() => traceRows(props.line))
const selection = ref('')
const current = computed(() => rows.value.find(row => row.code === selection.value) ||
  rows.value.find(row => row.code === props.line.code) || rows.value[0])
const currentEvents = computed(() => [current.value?.origin, ...(current.value?.splits || [])].filter(Boolean))
const level = computed(() => props.line.codes[0]?.layer || 1)

function detailPath(id) {
  return `${props.mobile ? '/m' : ''}/line/${id}`
}
function flag(row) {
  if (row.child?.voided || (row.own && props.line.voided)) return '已作废'
  if (row.origin?.reversed && !row.own) return '已冲销'
  if (row.own) return row.state === 'B4' ? '已替换' : '本行'
  return row.child ? `子行 #${row.child.id}` : '拆出时'
}
function qtyLabel(row) {
  if (!row.own) return '拆出量'
  if (row.origin?.etype === 'SPLIT_OUT') return '换码时余量'
  if (row.parent_code) return '拆入量'
  return props.line.signed ? '签收量' : '初始量'
}
</script>

<template>
  <div class="trace">
    <section class="card">
      <div class="section-head">
        <h3><el-icon><Connection /></el-icon>物料码与拆分关系</h3>
        <router-link v-if="line.parent_id" :to="detailPath(line.parent_id)">查看父行 #{{ line.parent_id }} ›</router-link>
      </div>
      <div v-if="rows.length" class="tree">
        <div v-for="row in rows" :key="row.code" class="node"
          :class="{ branch: row.layer > level }"
          :style="{ '--depth': Math.max(0, (row.layer || level) - level) }">
          <button type="button" class="node-btn" :aria-pressed="current.code === row.code" @click="selection = row.code">
            <span>
              <span class="label"><b>{{ row.label }}</b>
                <el-tag size="small" :type="row.state === 'B4' || row.child?.voided || row.origin?.reversed ? 'info' : row.own ? 'primary' : 'success'">
                  {{ flag(row) }}
                </el-tag>
              </span>
              <span class="mono">{{ row.code }}</span>
            </span>
            <span class="qty">
              <b v-if="row.qty_init != null" class="num">{{ row.qty_init }} {{ line.unit }}</b>
              <small>{{ qtyLabel(row) }}</small>
            </span>
          </button>
        </div>
      </div>
      <p v-else class="muted">{{ line.signed ? '暂无物料码或拆分记录' : '签收后可查看物料码及拆分记录' }}</p>
    </section>

    <section v-if="current" class="card" aria-live="polite">
      <div class="section-head">
        <h3><el-icon><Tickets /></el-icon>物料码详情</h3>
        <router-link v-if="current.child" :to="detailPath(current.child.id)">查看子行 #{{ current.child.id }} ›</router-link>
        <span v-else class="muted">{{ flag(current) }}</span>
      </div>
      <div class="selected-code">
        <b class="mono">{{ current.code }}</b>
        <div v-if="current.state" class="muted">{{ dictName('CODE_STATUS', current.state) }}</div>
      </div>
      <dl>
        <div v-if="current.own || current.child"><dt>所属领用行</dt><dd>#{{ current.own ? line.id : current.child.id }}</dd></div>
        <div v-if="current.source"><dt>码来源</dt><dd>{{ current.source === 'WMS' ? '仓储条码' : '系统临时码（RM）' }}</dd></div>
        <div v-if="current.layer"><dt>物料码层级</dt><dd>第 {{ current.layer }} 层</dd></div>
        <div v-if="current.own || current.parent_code"><dt>上级码</dt><dd class="mono">{{ current.parent_code || '—' }}</dd></div>
        <div v-if="current.qty_init != null"><dt>{{ qtyLabel(current) }}</dt><dd class="num">{{ current.qty_init }} {{ line.unit }}</dd></div>
        <div v-if="current.replaced_at"><dt>替换时间</dt><dd class="num">{{ current.replaced_at }}</dd></div>
        <div v-if="current.own && current.code === line.code && !line.voided">
          <dt>本行当前结存</dt><dd class="num balance">{{ line.balance }} {{ line.unit }}</dd>
        </div>
      </dl>
      <div v-if="currentEvents.length" class="related">
        <button v-for="e in currentEvents" :key="e.id" type="button" @click="emit('event', e.id)">
          {{ e.created_at?.slice(0, 10) }} · {{ eventTitle(e) }} #{{ e.id }}{{ e.reversed ? '（已冲销）' : '' }} ›
        </button>
      </div>
      <p v-if="current.child?.voided || (current.origin?.reversed && !current.own)" class="hint">此拆出记录已失效，不计入有效拆出量。</p>
      <p v-else-if="current.child" class="hint">这里展示拆出时的数量。当前结存请查看对应子行。</p>
      <p v-else-if="!current.own" class="hint">此处仅保留拆出时的物料码，当前子行可能已换码。</p>
      <p v-else-if="current.state === 'B4'" class="hint">此码已失效，仅用于追溯历史记录。</p>
    </section>
  </div>
</template>

<style scoped>
.trace { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; font-size: 13px; line-height: 1.55; }
.card { margin: 0; padding: 15px; min-width: 0; overflow-wrap: anywhere; }
.card:only-child { grid-column: 1 / -1; }
.section-head h3 { margin: 0; }
.section-head .el-icon, .balance { color: var(--brand); }
.tree { --indent: 24px; max-height: 420px; overflow-y: auto; overflow-x: hidden; padding: 2px; }
.node { position: relative; margin-left: min(24%, calc(var(--indent) * var(--depth))); }
.node + .node { padding-top: 10px; }
.branch::before {
  content: ''; position: absolute; top: 0; bottom: calc(50% - 5px); right: 100%;
  width: calc(var(--indent) / 2); border: solid var(--line); border-width: 0 0 1px 1px;
}
.branch:has(+ .branch)::after {
  content: ''; position: absolute; top: calc(50% + 5px); bottom: 0; right: calc(100% + var(--indent) / 2);
  border-right: 1px solid var(--line);
}
button { font: inherit; color: inherit; cursor: pointer; background: transparent; text-align: left; overflow-wrap: anywhere; }
.node-btn { display: flex; align-items: center; justify-content: space-between; gap: 8px; width: 100%; padding: 10px 12px; border: 1px solid var(--line); border-radius: 7px; }
.node-btn > span { min-width: 0; }
.node-btn:hover, .node-btn[aria-pressed=true] { border-color: var(--brand); color: var(--brand); background: var(--brand-soft); }
.node-btn[aria-pressed=true] { box-shadow: inset 3px 0 var(--brand); }
.label { display: flex; flex-wrap: wrap; align-items: center; gap: 5px; margin-bottom: 3px; }
.qty { text-align: right; flex: 0 0 32%; }
.qty small { display: block; color: var(--ink2); font-size: 12px; }
.selected-code { background: var(--surface-sub); padding: 12px; border-radius: 7px; }
.selected-code .mono { font-size: 15px; }
dl { margin: 10px 0; }
dl > div { display: flex; justify-content: space-between; align-items: baseline; gap: 10px; padding: 8px 0; border-bottom: 1px solid var(--line-soft); }
dt { flex-shrink: 0; color: var(--ink2); }
dd { margin: 0; text-align: right; font-weight: 500; }
.related { display: flex; flex-wrap: wrap; gap: 4px 14px; }
.related button { color: var(--brand); border: 0; padding: 4px 0; }
.related button:hover { text-decoration: underline; }
.hint { padding: 10px 12px; background: var(--brand-soft); color: var(--brand); border-radius: 7px; margin: 10px 0 0; }
@container (max-width: 720px) {
  .trace { grid-template-columns: minmax(0, 1fr); }
  .card { padding: 12px; }
  .tree { --indent: 16px; max-height: 320px; }
  .node-btn { padding-inline: 8px; }
}
@media (pointer: coarse) {
  .related button { min-height: 44px; }
}
</style>
