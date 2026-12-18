<script setup>
import { computed, onDeactivated, ref, shallowRef, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { api } from '../../api'
import { fmtQty, fromMilli, toMilli } from '../../disposalFlow'
import { hasPerm } from '../../store'

const props = defineProps({
  docs: { type: Array, required: true },
  active: Boolean,
  loading: Boolean
})
const emit = defineEmits(['received'])
const canReceive = computed(() => hasPerm('wh:receive'))
const query = ref('')
const includeHistory = ref(false)
const checked = ref(new Set())
const expanded = ref(null)
const confirming = shallowRef([])
const submitting = ref(false)
const states = {
  DONE: { label: '已核销', color: 'ok' },
  PARTIAL: { label: '部分核销', color: 'warn' },
  NONE: { label: '待核销', color: 'muted' }
}
const shown = computed(() => {
  const keyword = query.value.trim().toLowerCase()
  return props.docs.filter(d => (includeHistory.value || !d.history_source_only) && d.searchText.includes(keyword))
})
const selected = computed(() => shown.value.filter(d => checked.value.has(d.id)))
const all = computed(() => shown.value.length > 0 && selected.value.length === shown.value.length)

// 收货对整张单据生效。搜索或切换范围后，不保留已不可见的勾选。
watch(shown, list => {
  const visible = new Set(list.map(d => d.id))
  checked.value = new Set([...checked.value].filter(id => visible.has(id)))
  if (!visible.has(expanded.value)) expanded.value = list[0]?.id
  if (!submitting.value && confirming.value.some(d => !list.includes(d))) {
    confirming.value = []
    ElMessage.warning('待收单据已更新，请重新核对实物')
  }
}, { immediate: true })

watch(() => props.active, active => {
  if (!active) {
    checked.value.clear()
    confirming.value = []
  }
})
onDeactivated(() => { confirming.value = [] })

function focus(doc) {
  checked.value.clear()
  confirming.value = []
  includeHistory.value = doc.history_source_only
  query.value = doc.no
  expanded.value = doc.id
}

function reset() {
  checked.value.clear()
  confirming.value = []
  query.value = ''
  includeHistory.value = false
  expanded.value = shown.value[0]?.id
}

function allocated(line) {
  return line.allocated_qty != null
    ? fmtQty(line.allocated_qty)
    : fromMilli(Math.max(0, toMilli(line.qty) - toMilli(line.unallocated_qty ?? line.qty)))
}

async function receive() {
  const docs = confirming.value
  if (!canReceive.value || props.loading || submitting.value || !docs.length) return
  if (docs.some(d => !shown.value.includes(d) || !d.erp_approved || d.received)) {
    confirming.value = []
    ElMessage.warning('待收单据已更新，请重新核对实物')
    return
  }
  submitting.value = true
  try {
    if (docs.length === 1) {
      await api.post('/api/erp/docs/' + docs[0].id + '/receive')
      ElMessage.success('已确认 ' + docs[0].no + ' 实物收货')
    } else {
      const result = await api.post('/api/erp/docs/receive-batch', { doc_ids: docs.map(d => d.id) })
      ElMessage.success('已确认 ' + result.count + ' 张退库单实物收货')
    }
    confirming.value = []
    docs.forEach(d => checked.value.delete(d.id))
    if (docs.some(d => d.no === query.value.trim())) query.value = ''
    emit('received', docs.map(d => d.id))
  } catch (error) {
    // 接口已提示业务错误，保留原勾选便于核对后重试。
    if (!error.status) ElMessage.error('收货结果暂时无法确认，请刷新后核对')
  } finally {
    submitting.value = false
  }
}
defineExpose({ focus, reset })
</script>

<template>
  <section class="receive">
    <div class="toolbar">
      <h2>待收退库单</h2>
      <span class="muted">共 {{ shown.length }} 张</span>
      <div class="spacer"></div>
      <label class="check"><input type="checkbox" v-model="includeHistory" />包含历史源单</label>
      <label class="search">
        <el-icon><Search /></el-icon>
        <input type="search" aria-label="搜索待收退库单" v-model="query" placeholder="搜索退库单号、源出库单或物料" />
      </label>
    </div>
    <div class="scroll">
      <table v-if="shown.length">
        <thead>
          <tr>
            <th class="tick">
              <input v-if="canReceive" type="checkbox" aria-label="全选当前退库单" :checked="all"
                :indeterminate="!!selected.length && !all"
                @change="checked = new Set($event.target.checked ? shown.map(d => d.id) : [])" />
            </th>
            <th>金蝶退库单号</th><th>单据日期</th><th>源出库单</th><th>物料明细</th><th>核销进度</th><th class="end">操作</th>
          </tr>
        </thead>
        <tbody v-for="d in shown" :key="d.id">
          <tr class="doc" :class="{ chosen: checked.has(d.id), open: expanded === d.id }"
            @click="expanded = expanded === d.id ? null : d.id">
            <td class="tick" @click.stop>
              <input v-if="canReceive" type="checkbox" v-model="checked" :value="d.id" :aria-label="'选择 ' + d.no" />
            </td>
            <td>
              <button class="expander" :aria-expanded="expanded === d.id" :title="expanded === d.id ? '收起明细' : '展开明细'">
                <el-icon :size="15"><ArrowDown v-if="expanded === d.id" /><ArrowRight v-else /></el-icon>{{ d.no }}
              </button>
            </td>
            <td>{{ d.doc_date }}</td>
            <td>
              <span class="clip" :title="d.sourceNos">{{ d.sourceNos }}</span>
              <span v-if="d.history_source_only" class="tag muted">历史</span>
            </td>
            <td>
              <span class="clip" :title="d.lines[0]?.material">{{ d.lines[0]?.material || '—' }}</span>
              <template v-if="d.lines.length > 1"> 等 {{ d.lines.length }} 行</template>
            </td>
            <td>
              <span class="status" :class="states[d.allocState].color"><i class="dot"></i>{{ states[d.allocState].label }}</span>
            </td>
            <td class="end" @click.stop>
              <button v-if="canReceive" class="link" :disabled="loading || submitting" @click="confirming = [d]">确认收货</button>
              <router-link v-else-if="hasPerm('erp:view')" class="link" :to="{ path: '/erp', query: { q: d.no, exact: '1' } }">查看单据</router-link>
              <span v-else class="muted">只读</span>
            </td>
          </tr>
          <tr v-if="expanded === d.id">
            <td colspan="7" class="lines">
              <div class="line source">
                <span>源出库单 {{ d.sourceNos }}</span>
                <span v-if="d.history_source_only">历史源单</span>
                <div class="spacer"></div>
                <router-link v-if="hasPerm('erp:view')" class="link" :to="{ path: '/erp', query: { q: d.no, exact: '1' } }">查看金蝶单据</router-link>
              </div>
              <div class="item" v-for="l in d.lines" :key="l.id">
                <span class="muted">#{{ l.line_no }}</span>
                <b>{{ l.material }}</b>
                <span class="muted">{{ l.material_code }}<template v-if="l.spec"> · {{ l.spec }}</template></span>
                <span>应收 <b>{{ fmtQty(l.qty) }} {{ l.unit }}</b></span>
                <span :class="toMilli(l.unallocated_qty ?? l.qty) > 0 ? 'muted' : 'ok'">
                  已核销 {{ allocated(l) }} / {{ fmtQty(l.qty) }} {{ l.unit }}
                </span>
              </div>
              <div v-if="!d.lines.length" class="muted">暂无物料明细</div>
            </td>
          </tr>
        </tbody>
      </table>
      <div v-else-if="!loading" class="empty">
        <el-icon :size="32"><Search v-if="query" /><Box v-else /></el-icon>
        {{ query ? '没有匹配的退库单' : includeHistory ? '暂无待收退库单' : '暂无在管待收退库单' }}
        <button v-if="query" class="link" @click="query = ''">清空搜索</button>
        <button v-else-if="!includeHistory && docs.length" class="link" @click="includeHistory = true">查看历史源单</button>
      </div>
    </div>
    <footer v-if="canReceive" class="action">
      <span>已选 <strong class="blue">{{ selected.length }}</strong> 张</span>
      <button v-if="selected.length" class="link" @click="checked.clear()">清空已选</button>
      <span v-else class="muted summary">仅显示金蝶已审核的退库单，收货不影响核销进度。</span>
      <div class="spacer"></div>
      <button class="primary" :disabled="!selected.length || loading || submitting" @click="confirming = selected.slice()">
        <el-icon :size="17"><Box /></el-icon>批量确认收货{{ selected.length ? ' (' + selected.length + ')' : '' }}
      </button>
    </footer>
    <el-dialog class="return-dialog" append-to-body width="min(580px, 94vw)" top="8vh" :model-value="!!confirming.length"
      :title="confirming.length > 1 ? '批量确认实物收货' : '确认实物收货'" :show-close="!submitting"
      :close-on-click-modal="!submitting" :close-on-press-escape="!submitting" @close="confirming = []">
      请核对以下 {{ confirming.length }} 张退库单，确认已收到整单实物。
      <div class="review">
        <article v-for="d in confirming" :key="d.id">
          <div><b>{{ d.no }}</b><span v-if="d.history_source_only">历史源单</span><span>源单 {{ d.sourceNos }}</span></div>
          <div v-for="l in d.lines" :key="l.id">
            <span>{{ l.material }} <small>{{ l.material_code }} {{ l.spec }}</small></span>
            <b>{{ fmtQty(l.qty) }} {{ l.unit }}</b>
          </div>
          <div v-if="!d.lines.length">暂无物料明细</div>
        </article>
      </div>
      <template #footer>
        <el-button :disabled="submitting" @click="confirming = []">取消</el-button>
        <el-button type="primary" :loading="submitting" :disabled="!canReceive || loading" @click="receive">
          确认已收货{{ confirming.length > 1 ? ' (' + confirming.length + ')' : '' }}
        </el-button>
      </template>
    </el-dialog>
  </section>
</template>

<style scoped>
.receive { flex: 1; min-height: 0; min-width: 0; display: flex; flex-direction: column; --pad: 24px; }
.toolbar { display: flex; align-items: center; gap: 13px; flex-wrap: wrap; padding: 21px var(--pad); }
.toolbar > .muted { padding: 3px 9px; border-radius: 5px; background: #ebf3ff; color: #2158bb; font-size: 12px; }
.toolbar .search { width: clamp(235px, 26vw, 335px); }
.scroll { flex: 1; min-height: 0; overflow: auto; padding: 0 var(--pad) 16px; }
table { min-width: 810px; white-space: nowrap; }
th { position: sticky; top: 0; z-index: 1; padding-block: 13px; background: #f5f8fc; font-size: 12.5px; color: #526680; }
th, .doc .status, .doc .end .link { white-space: normal; word-break: keep-all; }
.end { text-align: right; padding-right: 18px; }
.doc { cursor: pointer; }
.doc td { height: 62px; }
.doc:hover td { background: #f8fafd; }
.doc.chosen td { background: #f0f6ff; }
.doc.open td { background: #eef5ff; border-color: #dce9fa; }
.doc .status { font-size: 12.5px; }
.doc .end button {
  padding: 6px 11px; border: 1px solid #dce8ff; border-radius: 7px;
  background: #f1f6ff; color: #2054c8; text-decoration: none;
}
.doc.open .end button { background: #fff; }
.doc .end button:enabled:hover { background: var(--blue); color: #fff; }
.doc .clip { max-width: clamp(110px, 14vw, 280px); overflow: hidden; text-overflow: ellipsis; display: inline-block; vertical-align: middle; }
.doc .tag { display: inline-flex; margin-left: 6px; }
.expander {
  display: inline-flex; align-items: center; gap: 8px; max-width: clamp(128px, 22cqi, 300px);
  font-size: 15px; font-weight: 600; color: #23416b; white-space: normal; overflow-wrap: anywhere; text-align: left;
}
.expander .el-icon { color: var(--muted); }
.doc.open .expander, .doc.open .expander .el-icon { color: var(--blue); }
.lines { padding: 8px 4% 12px 6%; background: #f8fafd; white-space: normal; overflow-wrap: anywhere; }
.source { font-size: 12px; color: #496585; padding: 6px 0; flex-wrap: wrap; }
.item { display: grid; grid-template-columns: 34px 1.15fr 2.3fr 1fr 1fr; gap: 10px; align-items: center; min-height: 42px; font-size: 13px; }
.item + .item { border-top: 1px dashed var(--line); }
.review { overflow: auto; max-height: 55vh; margin-top: 12px; }
.review article { border: 1px solid var(--line); border-radius: 8px; overflow: hidden; font-size: 13px; }
.review article + article { margin-top: 12px; }
.review article div { display: flex; align-items: center; justify-content: space-between; padding: 10px 14px; gap: 10px; overflow-wrap: anywhere; }
.review article div:first-child { background: var(--surface-sub); }
.review article div + div { border-top: 1px solid var(--line); }
.review article div:not(:first-child) b { white-space: nowrap; }
.review small { display: block; color: var(--ink2); font-size: 12px; }
@container warehouse (max-width: 1120px) {
  .receive { --pad: 14px; }
  .toolbar { gap: 10px; padding-block: 14px; }
  .summary { display: none; }
}
@container warehouse (max-width: 660px) {
  .toolbar > .muted { padding-inline: 6px; }
  th { padding-block: 10px; }
  .doc td { height: 55px; }
  .doc .expander { font-size: 13px; }
  .doc .end button { padding: 5px 6px; }
  .lines { padding-inline: 5px; }
  .item { min-height: 38px; }
}
@container warehouse (max-width: 360px) {
  .doc .expander { font-size: 12px; }
  .doc .end button { padding-inline: 3px; }
  .doc .status .dot { display: none; }
}
@media (max-width: 660px) {
  .review article div:first-child { flex-wrap: wrap; }
}
</style>
