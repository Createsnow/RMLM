<template>
  <el-select
    v-model="model"
    filterable
    remote
    remote-show-suffix
    default-first-option
    clearable
    :value-on-clear="clearValue"
    :remote-method="onRemoteSearch"
    :loading="loading"
    :placeholder="placeholderText"
    :no-data-text="emptyText"
    style="width: 100%"
    @change="onChange"
  >
    <el-option
      v-if="fallbackOption"
      v-show="!lastQuery"
      :key="`init-${fallbackOption.id}`"
      :value="fallbackOption.id"
      :label="label(fallbackOption)"
    >
      <span>{{ label(fallbackOption) }}</span>
      <span v-if="hint(fallbackOption)" class="muted" style="margin-left: 8px">{{ hint(fallbackOption) }}</span>
    </el-option>
    <el-option v-for="o in options" :key="o.id" :value="o.id" :label="label(o)">
      <span>{{ label(o) }}</span>
      <span v-if="hint(o)" class="muted" style="margin-left: 8px">{{ hint(o) }}</span>
    </el-option>
  </el-select>
</template>

<script setup>
import { computed, onActivated, onMounted, onUnmounted, ref } from 'vue'
import { api } from '../api'

// kind: project | material | user
const props = defineProps({
  kind: { type: String, required: true },
  purpose: { type: String, default: 'transfer' },
  placeholder: { type: String, default: '' },
  exclude: { type: Array, default: () => [] },
  initialOption: { type: Object, default: null }
})
const model = defineModel()
const emit = defineEmits(['picked', 'loaded'])
const options = ref([])
const loading = ref(false)
const lastQuery = ref('')
let seq = 0
let debounceTimer = null

const fallbackOption = computed(() => {
  const init = props.initialOption
  if (!init || init.id == null || model.value !== init.id) return null
  if (options.value.some(o => o.id === init.id)) return null
  return init
})

const clearValue = () => null
const urls = { project: '/api/projects', material: '/api/materials', user: '/api/user-options' }
const defaultPlaceholders = {
  project: '请选择或输入项目编码 / 名称搜索',
  material: '请选择或输入物料编码 / 名称 / 规格搜索',
  user: '请选择或输入姓名 / 账号 / 工号搜索'
}
const emptyTexts = {
  project: '暂无可选项目',
  material: '暂无可选物料',
  user: '暂无可选人员'
}
const placeholderText = computed(() => props.placeholder || defaultPlaceholders[props.kind] || '请选择或输入关键字搜索')
const emptyText = computed(() => emptyTexts[props.kind] || '暂无数据')

const label = o => props.kind === 'user' ? (o.display_ref ? `${o.name} · ${o.display_ref}` : o.name) : `${o.code} ${o.name}`
const hint = o => props.kind === 'project' ? ''
  : props.kind === 'material' ? `${o.spec || ''} / ${o.unit}` : (o.title || o.username)

function onRemoteSearch(q = '') {
  clearTimeout(debounceTimer)
  const kw = String(q ?? '')
  if (!kw.trim()) {
    search('')
    return
  }
  loading.value = true
  debounceTimer = setTimeout(() => search(kw), 250)
}
async function search(q = '') {
  clearTimeout(debounceTimer)
  const id = ++seq
  lastQuery.value = q
  loading.value = true
  try {
    const params = new URLSearchParams({ q })
    if (props.kind === 'user') params.set('purpose', props.purpose)
    const rows = await api.get(`${urls[props.kind]}?${params}`)
    if (id !== seq) return
    const filtered = rows.filter(r => !props.exclude.includes(r.id))
    options.value = filtered
    emit('loaded', { query: q, count: filtered.length })
  } finally {
    if (id === seq) loading.value = false
  }
}
function onChange(v) {
  const picked = options.value.find(o => o.id === v)
    || (fallbackOption.value?.id === v ? fallbackOption.value : null)
  emit('picked', picked)
}
onMounted(() => search(''))
onActivated(() => { if (!model.value) search('') })
onUnmounted(() => clearTimeout(debounceTimer))
defineExpose({ options, search })
</script>
