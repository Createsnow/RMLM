<script setup>
import { computed, nextTick, ref } from 'vue'
import { timelineGroups } from './lineTimeline'

const props = defineProps({ line: { type: Object, required: true } })
const emit = defineEmits(['event', 'conclusion'])
const selectedId = ref(null)
const details = ref(null)
const labs = computed(() => timelineGroups(props.line).groups.labs
  .sort((a, b) => a.created_at.localeCompare(b.created_at) || a.id - b.id))
const current = computed(() => labs.value.find(e => e.id === selectedId.value) || labs.value[0])

async function selectLab(id) {
  selectedId.value = id
  await nextTick()
  details.value?.scrollIntoView({ block: 'nearest' })
}

// 接口返回服务器当地时间。只计算日期加 30 天，保持原送检时刻，不转换浏览器时区。
function deadline(createdAt) {
  const date = new Date(createdAt.slice(0, 10) + 'T00:00:00Z')
  date.setUTCDate(date.getUTCDate() + 30)
  return date.toISOString().slice(0, 10) + ' ' + createdAt.slice(11, 16)
}
</script>

<template>
  <section class="drawer-labs" aria-label="待回填实验">
    <header>
      <h3>待回填实验</h3>
      <span>按送实验时间排序 · 30 天内回填</span>
    </header>
    <div v-if="labs.length" class="options" role="group" aria-label="选择送实验记录">
      <button v-for="e in labs" :key="e.id" type="button" :aria-pressed="current.id === e.id"
        @click="selectLab(e.id)">
        <span class="caption">
          <span>D02 · #{{ e.id }}　{{ e.created_at.slice(5, 10) }} 送检</span>
          <el-icon><Check v-if="current.id === e.id" /><ArrowRight v-else /></el-icon>
        </span>
        <strong><span>{{ e.note || '可靠性实验' }}</span><b>· {{ e.qty }} {{ line.unit }}</b></strong>
        <span class="deadline">{{ deadline(e.created_at) }} 前回填</span>
      </button>
    </div>
    <article v-if="current" ref="details" aria-live="polite">
      <header>
        <h3>实验记录 · #{{ current.id }}</h3>
        <button type="button" class="original" @click="emit('event', current.id)">原始记录 <el-icon><ArrowRight /></el-icon></button>
      </header>
      <div class="metadata">
        <span>{{ current.created_at }}</span>
        <span>经手人 {{ current.operator || '—' }}<template v-if="current.is_proxy">（代录）</template></span>
        <span>送实验 {{ current.qty }} {{ line.unit }}</span>
        <span v-if="current.photos?.length" class="photos"><el-icon><Camera /></el-icon>{{ current.photos.length }} 张</span>
      </div>
      <p>{{ current.note || '可靠性实验' }}</p>
      <footer>
        <span>回填不再扣减结存</span>
        <el-button v-if="line.actions?.conclusion && !line.voided" type="primary"
          @click="emit('conclusion', current)">回填结论</el-button>
        <span v-else>仅查看</span>
      </footer>
    </article>
    <div v-else class="empty">暂无待回填实验</div>
  </section>
</template>

<style scoped>
.drawer-labs {
  container-type: inline-size;
  color: var(--ink);
  font-size: 13px;
  line-height: 1.5;
  overflow-wrap: anywhere;
  font-variant-numeric: tabular-nums;
}
header, .caption, footer, .metadata {
  display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap;
  gap: 6px 12px; font-size: 12px; color: var(--ink2);
}
h3 { margin: 0; font-size: 14px; color: var(--ink); }
.options { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; margin: 14px 0; }
.options button, article { border: 1px solid var(--line); background: var(--surface); border-radius: 8px; }
.options button {
  min-width: 0; color: inherit; font: inherit; text-align: left; padding: 12px;
  display: flex; flex-direction: column; gap: 4px; cursor: pointer;
}
.options button:only-child { grid-column: 1/-1; }
.options button:hover { border-color: #94bdff; }
.options button[aria-pressed=true] {
  background: var(--brand-soft); border-color: var(--brand); box-shadow: inset 0 0 0 1px var(--brand);
}
.caption { flex-wrap: nowrap; }
[aria-pressed=true] .el-icon { color: var(--brand); font-size: 15px; }
strong { display: flex; gap: 4px; align-items: baseline; }
strong span { text-overflow: ellipsis; overflow: hidden; white-space: nowrap; }
strong b { flex: none; max-width: 60%; }
.deadline { color: var(--ink2); font-size: 12px; }
[aria-pressed=true] .deadline { color: var(--warn); }
article { padding: 14px; }
.original, .photos { display: inline-flex; align-items: center; gap: 5px; }
.original { border: 0; padding: 3px 0; background: none; color: var(--brand); cursor: pointer; font: inherit; }
.original:hover { text-decoration: underline; }
.metadata { justify-content: flex-start; margin: 12px 0 8px; }
p { white-space: pre-wrap; margin: 0; }
footer { border-top: 1px solid var(--line); padding-top: 12px; margin-top: 14px; }
.empty { padding: 24px 0; text-align: center; color: var(--ink2); }
@container (max-width: 480px) {
  .options { grid-template-columns: minmax(0, 1fr); }
}
@media (pointer: coarse) {
  .original, footer .el-button { min-height: 42px; }
}
</style>
