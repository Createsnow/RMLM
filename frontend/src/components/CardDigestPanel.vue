<template>
  <div>
    <div v-if="runtime" class="cdp-bar">
      <div class="cdp-stat">
        <span class="l">当前状态</span>
        <b :class="savedConfig?.enabled ? 'ok' : ''">{{ statusTitle }}</b>
        <span class="muted">{{ statusDesc }}</span>
      </div>
      <div class="cdp-stat">
        <span class="l">站内未处理</span>
        <b :class="runtime.open_count ? 'bad' : 'ok'">{{ runtime.open_count ?? 0 }} 条</b>
        <span class="muted">{{ openBreakdown }}</span>
      </div>
      <div class="cdp-stat">
        <span class="l">{{ savedConfig?.mode === 'realtime' ? '待发 / 顺延队列' : '下次定时汇总' }}</span>
        <b>
          <template v-if="savedConfig?.mode === 'realtime'">
            待发 {{ runtime.pending_count ?? 0 }} · 顺延 {{ runtime.wait_count ?? 0 }}
          </template>
          <template v-else>{{ savedConfig?.enabled && runtime.next_run_at ? runtime.next_run_at.slice(5) : '—' }}</template>
        </b>
        <span class="muted">
          <template v-if="savedConfig?.mode === 'realtime'">超出允许时段按策略顺延或跳过</template>
          <template v-else>{{ runtime.last_run_at ? `上次汇总：${runtime.last_run_at.slice(5, 16)}` : '尚未执行过汇总推送' }}</template>
        </span>
      </div>
      <div class="cdp-act">
        <el-button v-if="canEdit" type="warning" plain size="small" :disabled="!configured" :loading="sending" @click="$emit('send-now')">
          <el-icon><Promotion /></el-icon>立即发送一次汇总
        </el-button>
      </div>
    </div>

    <div class="rcp-grid">
      <div class="rcp-left">
        <div class="card">
          <h3>一、开关与时间配置</h3>
          <el-form label-width="120px" size="small">
            <el-form-item label="通道总开关">
              <div class="rcp-inline">
                <el-switch v-model="form.enabled" active-text="开启" inactive-text="关闭" />
                <span class="muted">{{ switchHint }}</span>
              </div>
            </el-form-item>

            <el-form-item label="推送模式">
              <el-radio-group v-model="form.mode">
                <el-radio-button value="digest">定时汇总推送（推荐，防刷屏）</el-radio-button>
                <el-radio-button value="realtime">实时逐条推送</el-radio-button>
              </el-radio-group>
            </el-form-item>

            <el-form-item label="生效星期" required>
              <div class="rcp-inline">
                <el-checkbox-group v-model="form.weekdays">
                  <el-checkbox-button v-for="w in weekdayOptions" :key="w.value" :value="w.value">{{ w.label }}</el-checkbox-button>
                </el-checkbox-group>
                <el-button link type="primary" @click="form.weekdays = [1, 2, 3, 4, 5]">工作日</el-button>
                <el-button link type="primary" @click="form.weekdays = [1, 2, 3, 4, 5, 6, 7]">每天</el-button>
              </div>
            </el-form-item>

            <template v-if="form.mode === 'digest'">
              <el-form-item label="定时方式">
                <el-radio-group v-model="form.schedule_type">
                  <el-radio-button value="daily_times">每天固定时间点</el-radio-button>
                  <el-radio-button value="interval">按固定间隔</el-radio-button>
                </el-radio-group>
              </el-form-item>

              <el-form-item v-if="form.schedule_type === 'daily_times'" label="发送时间点" required>
                <div class="rcp-times">
                  <div class="rcp-tags">
                    <el-tag v-for="t in form.daily_times" :key="t" closable size="default" @close="removeTime(t)">{{ t }}</el-tag>
                    <span v-if="!form.daily_times.length" class="muted">请至少添加一个时间点</span>
                  </div>
                  <div class="rcp-inline" style="margin-top: 8px">
                    <el-time-select v-model="newTime" start="00:00" step="00:15" end="23:45" placeholder="选择时间" style="width: 150px" />
                    <el-input v-model="customTime" placeholder="或手填 HH:MM" style="width: 120px" @keyup.enter="addTime" />
                    <el-button @click="addTime">添加时间点</el-button>
                  </div>
                  <div class="muted" style="margin-top: 4px">最多 12 个时间点；调度器每 15 分钟巡检一次，到达时间点后的首次巡检发出。</div>
                </div>
              </el-form-item>

              <template v-else>
                <el-form-item label="推送间隔">
                  <el-select v-model="form.interval_minutes" style="width: 200px">
                    <el-option v-for="m in intervalOptions" :key="m" :value="m" :label="`每 ${intervalText(m)}`" />
                  </el-select>
                </el-form-item>
                <el-form-item label="限定发送时段">
                  <div class="rcp-inline">
                    <el-switch v-model="form.window_enabled" />
                    <template v-if="form.window_enabled">
                      <el-input v-model="form.window_start" placeholder="09:00" style="width: 90px" />
                      <span>至</span>
                      <el-input v-model="form.window_end" placeholder="18:00" style="width: 90px" />
                      <span class="muted">HH:MM（支持跨夜时段）</span>
                    </template>
                    <span v-else class="muted">生效星期内全天 24 小时均可触发</span>
                  </div>
                </el-form-item>
              </template>

              <el-form-item label="防打扰规则">
                <div class="rcp-col">
                  <el-checkbox v-model="form.skip_when_empty">无符合条件的待处理事项时跳过发送（不发空报）</el-checkbox>
                  <el-checkbox v-model="form.only_on_change">仅当待处理事项较上次推送有新增或变化时才发送</el-checkbox>
                </div>
              </el-form-item>
            </template>

            <template v-else>
              <el-form-item label="允许发送时段">
                <div class="rcp-inline">
                  <el-switch v-model="form.window_enabled" />
                  <template v-if="form.window_enabled">
                    <el-input v-model="form.window_start" placeholder="09:00" style="width: 90px" />
                    <span>至</span>
                    <el-input v-model="form.window_end" placeholder="18:00" style="width: 90px" />
                    <span class="muted">HH:MM（支持跨夜时段）</span>
                  </template>
                  <span v-else class="muted">生效星期内全天实时发送</span>
                </div>
              </el-form-item>
              <el-form-item label="非允许时段处理">
                <el-radio-group v-model="form.outside_window_policy">
                  <el-radio value="defer">暂存顺延，进入允许时段后自动补发</el-radio>
                  <el-radio value="skip">直接跳过不发消息卡（仅保留站内待办）</el-radio>
                </el-radio-group>
              </el-form-item>
            </template>
          </el-form>
        </div>

        <div class="card">
          <h3>二、纳入事件与抄送</h3>
          <el-form label-width="120px" size="small">
            <el-form-item label="纳入推送的事件" required>
              <div style="width: 100%">
                <div class="rcp-inline" style="margin-bottom: 6px">
                  <el-button link type="primary" @click="form.kinds = kindOptions.map(x => x.code)">全选</el-button>
                  <el-button link type="primary" @click="form.kinds = []">清空</el-button>
                </div>
                <el-checkbox-group v-model="form.kinds" class="cdp-kind-list">
                  <label v-for="k in kindOptions" :key="k.code" class="cdp-kind-item">
                    <el-checkbox :value="k.code">{{ k.name }}</el-checkbox>
                    <span class="muted">{{ k.desc }} · 责任人：{{ k.recipients }}</span>
                  </label>
                </el-checkbox-group>
              </div>
            </el-form-item>

            <el-form-item label="超时升级与挂账">
              <el-checkbox v-model="form.include_escalate">
                包含上述事件的 48 小时二级升级与 3 天三级挂账提醒（关闭后升级通知仅留站内）
              </el-checkbox>
            </el-form-item>

            <el-form-item label="额外抄送人">
              <el-select v-model="form.extra_user_ids" multiple filterable collapse-tags collapse-tags-tooltip placeholder="可选：追加抄送给指定人员（如主管 / 负责人）" style="width: 100%">
                <el-option v-for="u in users" :key="u.id" :value="u.id" :label="userLabel(u)" />
              </el-select>
              <div class="muted">按原待办责任人分别聚合推送，仅向已绑定企微账号的启用用户发卡。</div>
            </el-form-item>
          </el-form>
        </div>

        <div class="card">
          <h3>三、卡片文案、跳转与防刷屏</h3>
          <el-form label-width="120px" size="small">
            <el-row :gutter="12">
              <el-col :span="14">
                <el-form-item label="卡片标题前缀">
                  <el-input v-model="form.title_prefix" maxlength="20" show-word-limit placeholder="留空不加前缀" />
                </el-form-item>
              </el-col>
              <el-col :span="10">
                <el-form-item label="按钮文案" label-width="80px">
                  <el-input v-model="form.btn_text" maxlength="8" placeholder="默认：查看" />
                </el-form-item>
              </el-col>
            </el-row>

            <el-form-item label="点击跳转路径">
              <el-select v-model="form.link_path" filterable allow-create default-first-option placeholder="选择或输入以 / 开头的站内路径" style="width: 100%">
                <el-option v-for="p in linkPresets" :key="p.value" :value="p.value" :label="p.label" />
              </el-select>
            </el-form-item>

            <el-row :gutter="12">
              <el-col :span="12">
                <el-form-item label="汇总明细上限">
                  <el-input-number v-model="form.digest_max_items" :min="1" :max="20" />
                  <span class="muted" style="margin-left: 6px">条 / 卡</span>
                </el-form-item>
              </el-col>
              <el-col :span="12">
                <el-form-item label="实时单批上限">
                  <el-input-number v-model="form.realtime_max_per_run" :min="1" :max="100" />
                  <span class="muted" style="margin-left: 6px">张 / 人</span>
                </el-form-item>
              </el-col>
            </el-row>
            <div class="muted" style="margin-left: 120px">
              汇总模式每人只发 1 张卡片；实时模式单批超出上限时，超出部分自动折叠为 1 张汇总卡片防刷屏。
            </div>
          </el-form>
        </div>
      </div>

      <div class="rcp-right">
        <div class="card rcp-sticky">
          <div class="rcp-preview-head">
            <h3 style="margin: 0">{{ previewTitle }}</h3>
            <el-button size="small" :loading="previewing" @click="$emit('preview')">
              <el-icon><Refresh /></el-icon>按当前表单预览
            </el-button>
          </div>
          <div class="muted" style="margin: 6px 0 10px">使用左侧当前表单配置（无需先保存即可预览，不会真实发企微）</div>

          <div v-if="preview">
            <div class="rcp-preview-meta">
              <span>匹配事项 <b>{{ preview.matched_items ?? 0 }}</b> 条</span>
              <span>升级 <b>{{ preview.escalate_count ?? 0 }}</b> 条</span>
              <span>预计发卡 <b>{{ preview.recipient_count ?? 0 }}</b> 人</span>
            </div>
            <el-alert v-if="preview.skip_reason" type="info" :closable="false" :title="preview.skip_reason" style="margin-bottom: 10px" />
            <el-alert
              v-if="preview.unlinked_recipients?.length"
              type="warning"
              :closable="false"
              style="margin-bottom: 10px"
              :title="`以下 ${preview.unlinked_recipients.length} 人符合规则但未绑企微账号，不会收卡：${preview.unlinked_recipients.map(u => u.user_name).join('、')}`"
            />
            <div v-for="m in preview.messages" :key="m.wecom_userid" class="rcp-wx-card">
              <div class="rcp-wx-head">
                <span><b>{{ m.user_name }}</b> <span class="muted">({{ m.wecom_userid }})</span></span>
                <el-tag size="small" effect="plain">{{ m.item_count }} 条</el-tag>
              </div>
              <div class="rcp-wx-title">{{ m.title }}</div>
              <pre class="rcp-wx-desc">{{ m.description }}</pre>
              <div class="rcp-wx-foot">
                <span class="muted mono">{{ m.url || form.link_path }}</span>
                <span class="rcp-wx-btn">{{ m.btn_text }} &gt;</span>
              </div>
            </div>
          </div>
          <el-empty v-else description="点击上方「按当前表单预览」查看效果" :image-size="56" />
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import { ElMessage } from 'element-plus'

const props = defineProps({
  form: { type: Object, required: true },
  savedConfig: { type: Object, default: null },
  runtime: { type: Object, default: null },
  preview: { type: Object, default: null },
  previewTitle: { type: String, default: '汇总卡片预览' },
  switchHint: { type: String, default: '关闭后站内待办照常生成与流转，仅不发送企微消息卡' },
  kindOptions: { type: Array, default: () => [] },
  weekdayOptions: { type: Array, default: () => [] },
  intervalOptions: { type: Array, default: () => [15, 30, 60, 120, 240, 480, 720, 1440] },
  linkPresets: { type: Array, default: () => [] },
  users: { type: Array, default: () => [] },
  configured: { type: Boolean, default: false },
  canEdit: { type: Boolean, default: false },
  previewing: { type: Boolean, default: false },
  sending: { type: Boolean, default: false }
})

defineEmits(['preview', 'send-now'])

const newTime = ref('09:00')
const customTime = ref('')

function intervalText(m) { return m % 60 ? `${m} 分钟` : `${m / 60} 小时` }
function userLabel(u) { return `${u.name}（${u.username}）${u.wecom_userid ? ' · 已绑企微' : ' · 未绑企微'}` }

const statusTitle = computed(() => {
  const c = props.savedConfig
  if (!c?.enabled) return '已关闭'
  return c.mode === 'digest' ? '已开启 · 定时汇总' : '已开启 · 实时逐条'
})

const statusDesc = computed(() => {
  const c = props.savedConfig
  if (!c?.enabled) return '仅保留站内待办，不发送企微消息卡'
  if (c.mode === 'digest') {
    if (c.schedule_type === 'interval') {
      const iv = `每 ${intervalText(c.interval_minutes || 60)}`
      return c.window_enabled ? `${iv}（${c.window_start}~${c.window_end}）` : iv
    }
    return c.daily_times?.length ? `每日 ${c.daily_times.join('、')}` : '固定时间点'
  }
  const win = c.window_enabled ? `允许时段 ${c.window_start}~${c.window_end}` : '全天实时'
  return `${win}（当前${props.runtime?.in_window_now ? '在时段内' : '在时段外'}）`
})

const openBreakdown = computed(() => {
  const m = props.runtime?.open_by_kind || {}
  const parts = props.kindOptions
    .filter(k => (m[k.code] || 0) > 0)
    .map(k => `${k.name.split('（')[0]} ${m[k.code]}`)
  return parts.length ? parts.join(' · ') : '当前无未处理待办'
})

function addTime() {
  const val = (customTime.value || newTime.value || '').trim()
  if (!/^([01]\d|2[0-3]):[0-5]\d$/.test(val)) {
    ElMessage.warning('时间格式应为 HH:MM（如 09:00 或 14:30）')
    return
  }
  if (!props.form.daily_times.includes(val)) {
    if (props.form.daily_times.length >= 12) {
      ElMessage.warning('最多设置 12 个时间点')
      return
    }
    props.form.daily_times = [...props.form.daily_times, val].sort()
  }
  customTime.value = ''
}

function removeTime(t) {
  props.form.daily_times = props.form.daily_times.filter(x => x !== t)
}
</script>

<style scoped>
.cdp-bar { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)) auto; gap: 12px; align-items: center; background: #f8fafd; border: 1px solid var(--line); border-radius: 8px; padding: 12px 14px; margin-bottom: 14px; }
@media (max-width: 960px) { .cdp-bar { grid-template-columns: 1fr; } }
.cdp-stat { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.cdp-stat .l { font-size: 12px; color: var(--ink2); }
.cdp-stat b { font-size: 15px; color: var(--ink); }
.cdp-stat b.ok { color: #1c7f47; }
.cdp-stat b.bad { color: #c0392b; }
.cdp-act { display: flex; justify-content: flex-end; }
.cdp-kind-list { display: flex; flex-direction: column; gap: 8px; width: 100%; }
.cdp-kind-item { display: flex; flex-direction: column; gap: 2px; padding: 6px 10px; border: 1px solid var(--line); border-radius: 6px; background: #fbfcfe; cursor: pointer; }
.cdp-kind-item .muted { padding-left: 22px; }
.rcp-grid { display: grid; grid-template-columns: minmax(0, 1.35fr) minmax(320px, 0.85fr); gap: 14px; align-items: start; }
@media (max-width: 1120px) { .rcp-grid { grid-template-columns: 1fr; } }
.rcp-sticky { position: sticky; top: 12px; }
.rcp-inline { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.rcp-col { display: flex; flex-direction: column; align-items: flex-start; gap: 2px; }
.rcp-times { width: 100%; }
.rcp-tags { display: flex; gap: 6px; flex-wrap: wrap; align-items: center; }
.rcp-preview-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.rcp-preview-meta { display: flex; gap: 12px; flex-wrap: wrap; font-size: 12.5px; margin-bottom: 10px; }
.rcp-wx-card { border: 1px solid var(--line); border-radius: 8px; padding: 12px 14px; margin-bottom: 10px; background: #fafcff; }
.rcp-wx-head { display: flex; align-items: center; justify-content: space-between; margin-bottom: 6px; font-size: 12.5px; }
.rcp-wx-title { font-weight: 700; font-size: 14px; color: var(--ink); margin-bottom: 6px; }
.rcp-wx-desc { margin: 0; font: inherit; font-size: 12.5px; color: var(--ink2); white-space: pre-wrap; word-break: break-word; line-height: 1.55; }
.rcp-wx-foot { display: flex; justify-content: space-between; align-items: center; margin-top: 8px; padding-top: 8px; border-top: 1px dashed var(--line); font-size: 12px; gap: 8px; }
.rcp-wx-foot .mono { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.rcp-wx-btn { color: var(--brand); font-weight: 600; flex-shrink: 0; }
</style>
