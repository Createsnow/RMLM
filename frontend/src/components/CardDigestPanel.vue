<template>
  <div class="cdp-wrap">
    <!-- 顶部通道概要与实时状态 -->
    <section class="card cdp-head-card">
      <div class="cdp-head-row">
        <div class="cdp-head-info">
          <div class="cdp-title-line">
            <h3>{{ title }}</h3>
            <span class="state-pill" :class="form.enabled ? 'on' : 'off'">
              {{ draftModeLabel }}
            </span>
            <span v-if="dirty" class="dirty-pill">待保存</span>
          </div>
          <p class="cdp-sub">{{ subtitle }}</p>
        </div>

        <div class="cdp-head-actions">
          <el-button size="small" :loading="previewing" @click="$emit('preview')">
            <el-icon><View /></el-icon><span>预览效果</span>
          </el-button>
          <el-button
            v-if="canEdit"
            size="small"
            type="warning"
            plain
            :disabled="!configured"
            :loading="sending"
            @click="$emit('send-now')"
          >
            <el-icon><Promotion /></el-icon><span>立即发一次</span>
          </el-button>
          <el-switch
            v-model="form.enabled"
            :disabled="!canEdit"
            inline-prompt
            active-text="开"
            inactive-text="关"
            aria-label="推送开关"
          />
        </div>
      </div>

      <!-- 轻量三栏态势条 -->
      <div v-if="runtime || reconStats" class="cdp-metrics">
        <div class="cdp-metric">
          <span class="mk">当前已生效</span>
          <b class="mv" :class="savedConfig?.enabled ? 'ok' : 'muted-v'">{{ savedStatusTitle }}</b>
          <span class="ms">{{ savedStatusSub }}</span>
        </div>
        <div class="cdp-metric-sep" />
        <div class="cdp-metric">
          <span class="mk">{{ isRecon ? '当前未平差异' : '站内待处理' }}</span>
          <b class="mv num" :class="openTotal > 0 ? 'bad' : 'ok'">{{ openTotal.toLocaleString() }} 条</b>
          <span class="ms">{{ openBreakdown }}</span>
        </div>
        <div class="cdp-metric-sep" />
        <div class="cdp-metric">
          <span class="mk">{{ savedConfig?.mode === 'realtime' ? '待发 / 顺延队列' : '定时汇总进度' }}</span>
          <b class="mv num">
            <template v-if="savedConfig?.mode === 'realtime'">
              待发 {{ pendingCount }} · 顺延 {{ waitCount }}
            </template>
            <template v-else>
              {{ savedConfig?.enabled && nextRunText ? `下次 ${nextRunText}` : '未排期' }}
            </template>
          </b>
          <span class="ms">{{ lastRunDesc }}</span>
        </div>
      </div>
    </section>

    <!-- 关闭状态：极简说明，不展示冗余表单 -->
    <section v-if="!form.enabled" class="card cdp-off-card">
      <div class="cdp-off-body">
        <div class="cdp-off-ic">
          <el-icon :size="20"><MuteNotification /></el-icon>
        </div>
        <div class="cdp-off-text">
          <div class="cdp-off-title">当前已关闭企业微信推送</div>
          <div class="cdp-off-desc">{{ disabledHint }}</div>
        </div>
        <div class="cdp-off-acts">
          <el-button size="small" :loading="previewing" @click="$emit('preview')">预览当前待处理项</el-button>
          <el-button v-if="canEdit" size="small" type="primary" plain @click="form.enabled = true">开启推送</el-button>
        </div>
      </div>
    </section>

    <!-- 开启状态：精简两段核心配置 + 可折叠高级设置 -->
    <template v-else>
      <!-- 一、推送方式与时间 -->
      <section class="card cdp-sec">
        <div class="cdp-sec-head">
          <h4>推送方式与时间</h4>
          <span class="muted">决定消息按定时汇总还是实时逐条发出</span>
        </div>

        <el-form label-width="96px" size="small" :disabled="!canEdit" class="cdp-form">
          <el-form-item label="推送方式">
            <div class="mode-cards">
              <button
                type="button"
                class="mode-card"
                :class="{ active: form.mode === 'digest' }"
                :disabled="!canEdit"
                @click="canEdit && (form.mode = 'digest')"
              >
                <div class="mc-top">
                  <span class="mc-radio" />
                  <b>定时汇总</b>
                  <span class="mc-badge rec">推荐</span>
                </div>
                <span class="mc-desc">到点将每人的待处理项合并为 1 张卡片，防刷屏</span>
              </button>

              <button
                type="button"
                class="mode-card"
                :class="{ active: form.mode === 'realtime' }"
                :disabled="!canEdit"
                @click="canEdit && (form.mode = 'realtime')"
              >
                <div class="mc-top">
                  <span class="mc-radio" />
                  <b>实时逐条</b>
                </div>
                <span class="mc-desc">产生新待办立即推送，单批过多时自动折叠</span>
              </button>
            </div>
          </el-form-item>

          <el-form-item label="生效日期" required>
            <div class="inline-row">
              <div class="week-pills">
                <button
                  v-for="w in weekdayOptions"
                  :key="w.value"
                  type="button"
                  class="week-pill"
                  :class="{ on: form.weekdays.includes(w.value) }"
                  :disabled="!canEdit"
                  @click="toggleWeekday(w.value)"
                >
                  {{ shortWeekLabel(w.label) }}
                </button>
              </div>
              <el-button link type="primary" @click="form.weekdays = [1, 2, 3, 4, 5]">工作日</el-button>
              <el-button link type="primary" @click="form.weekdays = [1, 2, 3, 4, 5, 6, 7]">每天</el-button>
            </div>
          </el-form-item>

          <!-- 定时汇总参数 -->
          <template v-if="form.mode === 'digest'">
            <el-form-item label="发送周期">
              <el-radio-group v-model="form.schedule_type">
                <el-radio-button value="daily_times">固定时间点</el-radio-button>
                <el-radio-button value="interval">固定间隔</el-radio-button>
              </el-radio-group>
            </el-form-item>

            <el-form-item v-if="form.schedule_type === 'daily_times'" label="发送时间" required>
              <div class="times-box">
                <div class="times-row">
                  <el-tag
                    v-for="t in form.daily_times"
                    :key="t"
                    :closable="canEdit"
                    type="primary"
                    effect="light"
                    @close="removeTime(t)"
                  >
                    <span class="num">{{ t }}</span>
                  </el-tag>
                  <span v-if="!form.daily_times.length" class="warn-hint">请至少添加 1 个时间点</span>
                  <div v-if="canEdit" class="time-adder">
                    <el-time-select
                      v-model="newTime"
                      start="00:00"
                      step="00:15"
                      end="23:45"
                      placeholder="选择时间"
                      style="width: 112px"
                    />
                    <el-button @click="addTime">添加</el-button>
                  </div>
                </div>
                <div class="field-tip">后台每 15 分钟巡检一次，到达时间点后的首次巡检发出（最多 12 个）</div>
              </div>
            </el-form-item>

            <template v-else>
              <el-form-item label="推送间隔">
                <div class="inline-row">
                  <el-select v-model="form.interval_minutes" style="width: 150px">
                    <el-option v-for="m in intervalOptions" :key="m" :value="m" :label="`每 ${intervalText(m)}`" />
                  </el-select>
                  <el-switch v-model="form.window_enabled" style="margin-left: 8px" />
                  <span class="muted">限定时段</span>
                  <template v-if="form.window_enabled">
                    <el-input v-model="form.window_start" placeholder="09:00" style="width: 78px" />
                    <span class="muted">至</span>
                    <el-input v-model="form.window_end" placeholder="18:00" style="width: 78px" />
                  </template>
                  <span v-else class="muted">（全天触发）</span>
                </div>
              </el-form-item>
            </template>

            <el-form-item label="防打扰">
              <div class="check-inline">
                <el-checkbox v-model="form.skip_when_empty">无待处理事项时不发送</el-checkbox>
                <el-checkbox v-model="form.only_on_change">仅当事项较上次有变化时发送</el-checkbox>
              </div>
            </el-form-item>
          </template>

          <!-- 实时逐条参数 -->
          <template v-else>
            <el-form-item label="允许时段">
              <div class="inline-row">
                <el-switch v-model="form.window_enabled" />
                <template v-if="form.window_enabled">
                  <el-input v-model="form.window_start" placeholder="09:00" style="width: 82px" />
                  <span class="muted">至</span>
                  <el-input v-model="form.window_end" placeholder="18:00" style="width: 82px" />
                  <span class="muted">（支持跨夜，如 22:00 至 06:00）</span>
                </template>
                <span v-else class="muted">生效日期内全天实时发送</span>
              </div>
            </el-form-item>

            <el-form-item v-if="form.window_enabled" label="时段外处理">
              <el-radio-group v-model="form.outside_window_policy">
                <el-radio value="defer">进入允许时段后自动补发</el-radio>
                <el-radio value="skip">直接跳过（仅留站内待办）</el-radio>
              </el-radio-group>
            </el-form-item>
          </template>
        </el-form>
      </section>

      <!-- 二、推送内容与接收人 -->
      <section class="card cdp-sec">
        <div class="cdp-sec-head">
          <h4>推送内容与接收人</h4>
          <span class="muted">勾选需要推送的业务场景，仅向已绑定企微账号的启用人员发卡</span>
        </div>

        <el-form label-width="96px" size="small" :disabled="!canEdit" class="cdp-form">
          <!-- 对账差异专属范围与接收人 -->
          <template v-if="isRecon">
            <el-form-item label="触发环节" required>
              <div class="check-inline">
                <el-checkbox v-model="form.scenes.claim">待认领差异</el-checkbox>
                <el-checkbox v-model="form.scenes.resolve">待关闭差异</el-checkbox>
                <el-checkbox v-model="form.scenes.escalate">超时升级与三级挂账</el-checkbox>
              </div>
            </el-form-item>

            <el-form-item label="差异类型" required>
              <div class="full-w">
                <div class="mini-ops">
                  <span class="muted">已选 {{ form.diff_kinds.length }}/{{ diffKindOptions.length }} 项</span>
                  <el-button link type="primary" @click="form.diff_kinds = diffKindOptions.map(x => x.code)">全选</el-button>
                  <el-button link type="primary" @click="form.diff_kinds = []">清空</el-button>
                </div>
                <el-checkbox-group v-model="form.diff_kinds" class="check-grid-2">
                  <el-checkbox v-for="k in diffKindOptions" :key="k.code" :value="k.code">{{ k.name }}</el-checkbox>
                </el-checkbox-group>
              </div>
            </el-form-item>

            <el-form-item label="接收人">
              <div class="full-w">
                <el-radio-group v-model="form.recipient_mode" style="margin-bottom: 10px">
                  <el-radio-button value="default">按系统默认岗位</el-radio-button>
                  <el-radio-button value="custom">自定义岗位 / 人员</el-radio-button>
                </el-radio-group>

                <div v-if="form.recipient_mode === 'default'" class="rule-note">
                  <span><b>待认领</b>：对账专员（未设则兜底领料专员）+ 经手人</span>
                  <span><b>待关闭</b>：关账复核员 + 系统管理员（自动避开认领人）</span>
                  <span><b>升级挂账</b>：直属上级 / 系统管理员</span>
                </div>

                <div v-else class="custom-rec-grid">
                  <div class="cr-cell">
                    <label class="cr-lbl">待认领接收岗位</label>
                    <el-select v-model="form.claim_roles" multiple collapse-tags collapse-tags-tooltip placeholder="选择岗位" style="width: 100%">
                      <el-option v-for="r in roleOptions" :key="r.code" :value="r.code" :label="r.name" />
                    </el-select>
                  </div>
                  <div class="cr-cell">
                    <label class="cr-lbl">待认领指定人员</label>
                    <el-select v-model="form.claim_user_ids" multiple filterable collapse-tags collapse-tags-tooltip placeholder="可选：指定人员" style="width: 100%">
                      <el-option v-for="u in users" :key="u.id" :value="u.id" :label="userLabel(u)" />
                    </el-select>
                  </div>
                  <div class="cr-cell">
                    <label class="cr-lbl">待关闭接收岗位</label>
                    <el-select v-model="form.resolve_roles" multiple collapse-tags collapse-tags-tooltip placeholder="选择岗位" style="width: 100%">
                      <el-option v-for="r in roleOptions" :key="r.code" :value="r.code" :label="r.name" />
                    </el-select>
                  </div>
                  <div class="cr-cell">
                    <label class="cr-lbl">待关闭指定人员</label>
                    <el-select v-model="form.resolve_user_ids" multiple filterable collapse-tags collapse-tags-tooltip placeholder="可选：指定人员" style="width: 100%">
                      <el-option v-for="u in users" :key="u.id" :value="u.id" :label="userLabel(u)" />
                    </el-select>
                  </div>
                </div>
              </div>
            </el-form-item>
          </template>

          <!-- ERP / 台账通道事件勾选 -->
          <template v-else>
            <el-form-item label="纳入事件" required>
              <div class="full-w">
                <div class="mini-ops">
                  <span class="muted">已选 {{ form.kinds.length }}/{{ kindOptions.length }} 项</span>
                  <el-button link type="primary" @click="form.kinds = kindOptions.map(x => x.code)">全选</el-button>
                  <el-button link type="primary" @click="form.kinds = []">清空</el-button>
                </div>
                <div class="event-pick-grid">
                  <div
                    v-for="k in kindOptions"
                    :key="k.code"
                    class="event-pick-item"
                    :class="{ checked: form.kinds.includes(k.code), disabled: !canEdit }"
                    @click="toggleKind(k.code)"
                  >
                    <div class="ep-top">
                      <el-checkbox
                        :model-value="form.kinds.includes(k.code)"
                        :disabled="!canEdit"
                        @click.stop
                        @change="toggleKind(k.code)"
                      >
                        {{ k.name }}
                      </el-checkbox>
                      <span class="ep-rec">{{ k.recipients }}</span>
                    </div>
                    <div class="ep-desc">{{ k.desc }}</div>
                  </div>
                </div>
              </div>
            </el-form-item>

            <el-form-item label="超时升级">
              <el-checkbox v-model="form.include_escalate">
                包含上述事项的 48 小时二级升级与 3 天三级挂账提醒
              </el-checkbox>
            </el-form-item>
          </template>

          <el-form-item label="额外抄送">
            <el-select
              v-model="form.extra_user_ids"
              multiple
              filterable
              collapse-tags
              collapse-tags-tooltip
              placeholder="可选：追加抄送给指定负责人（不改变站内待办归属）"
              style="width: 100%; max-width: 520px"
            >
              <el-option v-for="u in users" :key="u.id" :value="u.id" :label="userLabel(u)" />
            </el-select>
          </el-form-item>
        </el-form>
      </section>

      <!-- 三、折叠高级设置（卡片样式、跳转、上限） -->
      <section class="card cdp-adv-card">
        <button type="button" class="adv-toggle" @click="advOpen = !advOpen">
          <div class="adv-left">
            <el-icon class="adv-arrow" :class="{ open: advOpen }"><ArrowRight /></el-icon>
            <b>高级设置</b>
            <span class="adv-summary">
              前缀「{{ form.title_prefix || '无' }}」· 按钮「{{ form.btn_text || '查看' }}」· 跳转 {{ form.link_path }} ·
              {{ form.mode === 'digest' ? `每卡最多 ${form.digest_max_items} 条` : `单批最多 ${form.realtime_max_per_run} 张/人` }}
            </span>
          </div>
          <span class="adv-action">{{ advOpen ? '收起' : '展开修改' }}</span>
        </button>

        <div v-show="advOpen" class="adv-body">
          <el-form label-width="96px" size="small" :disabled="!canEdit" class="cdp-form">
            <div class="adv-grid">
              <el-form-item label="标题前缀">
                <el-input v-model="form.title_prefix" maxlength="20" show-word-limit placeholder="留空不加前缀" />
              </el-form-item>
              <el-form-item label="按钮文案">
                <el-input v-model="form.btn_text" maxlength="8" placeholder="默认：查看" />
              </el-form-item>
            </div>

            <el-form-item label="跳转路径">
              <el-select
                v-model="form.link_path"
                filterable
                allow-create
                default-first-option
                placeholder="选择或输入以 / 开头的站内路径"
                style="width: 100%; max-width: 420px"
              >
                <el-option v-for="p in linkPresets" :key="p.value" :value="p.value" :label="p.label" />
              </el-select>
            </el-form-item>

            <div class="adv-grid">
              <el-form-item label="汇总明细上限">
                <el-input-number v-model="form.digest_max_items" :min="1" :max="20" controls-position="right" />
                <span class="muted" style="margin-left: 8px">条 / 卡（超出折叠显示）</span>
              </el-form-item>
              <el-form-item label="实时单批上限">
                <el-input-number v-model="form.realtime_max_per_run" :min="1" :max="100" controls-position="right" />
                <span class="muted" style="margin-left: 8px">张 / 人（超出合并成 1 张）</span>
              </el-form-item>
            </div>
          </el-form>
        </div>
      </section>
    </template>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import { ElMessage } from 'element-plus'

const props = defineProps({
  channel: { type: String, required: true },
  title: { type: String, required: true },
  subtitle: { type: String, default: '' },
  disabledHint: { type: String, default: '站内待办与业务流程照常运行，仅不发送企业微信消息。' },
  form: { type: Object, required: true },
  savedConfig: { type: Object, default: null },
  runtime: { type: Object, default: null },
  reconStats: { type: Object, default: null },
  dirty: { type: Boolean, default: false },
  kindOptions: { type: Array, default: () => [] },
  diffKindOptions: { type: Array, default: () => [] },
  roleOptions: { type: Array, default: () => [] },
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

const isRecon = computed(() => props.channel === 'recon')
const advOpen = ref(false)
const newTime = ref('09:00')

function intervalText(m) {
  return m % 60 ? `${m} 分钟` : `${m / 60} 小时`
}

function shortWeekLabel(lbl) {
  return String(lbl || '').replace(/^周/, '')
}

function userLabel(u) {
  return `${u.name}（${u.username}）${u.wecom_userid ? '' : ' · 未绑企微'}`
}

function weekdaysSummary(wds) {
  const s = [...(wds || [])].sort((a, b) => a - b).join(',')
  if (s === '1,2,3,4,5') return '工作日'
  if (s === '1,2,3,4,5,6,7') return '每天'
  const map = { 1: '周一', 2: '周二', 3: '周三', 4: '周四', 5: '周五', 6: '周六', 7: '周日' }
  return (wds || []).map(v => map[v] || v).join('、') || '未选日期'
}

const draftModeLabel = computed(() => {
  if (!props.form.enabled) return '已关闭'
  return props.form.mode === 'digest' ? '定时汇总' : '实时逐条'
})

const savedStatusTitle = computed(() => {
  const c = props.savedConfig
  if (!c?.enabled) return '已关闭'
  if (c.mode === 'digest') {
    if (c.schedule_type === 'interval') return `每 ${intervalText(c.interval_minutes || 60)} 汇总`
    return c.daily_times?.length ? `每日 ${c.daily_times.join(' / ')}` : '定时汇总'
  }
  return '实时逐条'
})

const savedStatusSub = computed(() => {
  const c = props.savedConfig
  if (!c?.enabled) return '仅站内保留，不发企微消息'
  const wd = weekdaysSummary(c.weekdays)
  if (c.mode === 'digest') {
    if (c.schedule_type === 'interval' && c.window_enabled) return `${wd} · ${c.window_start}~${c.window_end}`
    return `${wd}定时汇总`
  }
  const win = c.window_enabled ? `${c.window_start}~${c.window_end}` : '全天'
  return `${wd} ${win}（当前${props.runtime?.in_window_now ? '在时段内' : '时段外'}）`
})

const openTotal = computed(() => {
  if (isRecon.value) return Number(props.reconStats?.total ?? 0)
  return Number(props.runtime?.open_count ?? 0)
})

const openBreakdown = computed(() => {
  if (isRecon.value) {
    const c = props.reconStats?.claim ?? 0
    const r = props.reconStats?.resolve ?? 0
    return openTotal.value ? `待认领 ${c.toLocaleString()} · 待关闭 ${r.toLocaleString()}` : '当前无未平差异'
  }
  const m = props.runtime?.open_by_kind || {}
  const parts = props.kindOptions
    .filter(k => (m[k.code] || 0) > 0)
    .map(k => `${k.name.split('（')[0]} ${Number(m[k.code]).toLocaleString()}`)
  return parts.length ? parts.join(' · ') : '当前无待处理项'
})

const pendingCount = computed(() => Number(props.runtime?.pending_count ?? 0))
const waitCount = computed(() => Number(props.runtime?.wait_count ?? props.runtime?.pending_wait_count ?? 0))

const nextRunText = computed(() => {
  const nxt = props.runtime?.next_run_at
  return nxt ? String(nxt).slice(5, 16) : ''
})

const lastRunDesc = computed(() => {
  if (props.savedConfig?.mode === 'realtime') {
    return props.savedConfig?.window_enabled ? '非允许时段按策略顺延或跳过' : '全天即时触发'
  }
  const lr = props.runtime?.last_result
  const at = props.runtime?.last_run_at ? String(props.runtime.last_run_at).slice(5, 16) : ''
  if (lr?.skipped) return at ? `上次 ${at}：${lr.skipped}` : `上次：${lr.skipped}`
  if (at) return `上次汇总：${at}`
  return '尚未执行过定时汇总'
})

function toggleKind(code) {
  if (!props.canEdit) return
  const cur = props.form.kinds || []
  props.form.kinds = cur.includes(code) ? cur.filter(x => x !== code) : [...cur, code]
}

function toggleWeekday(val) {
  if (!props.canEdit) return
  const cur = props.form.weekdays || []
  if (cur.includes(val)) {
    props.form.weekdays = cur.filter(x => x !== val)
  } else {
    props.form.weekdays = [...cur, val].sort((a, b) => a - b)
  }
}

function addTime() {
  const val = (newTime.value || '').trim()
  if (!/^([01]\d|2[0-3]):[0-5]\d$/.test(val)) {
    ElMessage.warning('请选择或输入合法时间（HH:MM）')
    return
  }
  if (!props.form.daily_times.includes(val)) {
    if (props.form.daily_times.length >= 12) {
      ElMessage.warning('最多设置 12 个时间点')
      return
    }
    props.form.daily_times = [...props.form.daily_times, val].sort()
  }
}

function removeTime(t) {
  props.form.daily_times = props.form.daily_times.filter(x => x !== t)
}
</script>

<style scoped>
.cdp-wrap { display: flex; flex-direction: column; gap: 12px; }
.cdp-wrap > .card { margin-bottom: 0; }

.cdp-head-card { padding: 16px 18px; }
.cdp-head-row {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px 16px;
  flex-wrap: wrap;
}
.cdp-head-info { min-width: 0; flex: 1; }
.cdp-title-line { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.cdp-title-line h3 { margin: 0; font-size: 16px; font-weight: 700; color: var(--ink); }
.cdp-sub { margin: 4px 0 0; font-size: 12.5px; color: var(--ink2); line-height: 1.45; }
.cdp-head-actions { display: flex; align-items: center; gap: 8px; flex-shrink: 0; flex-wrap: wrap; }

.state-pill {
  display: inline-flex; align-items: center; height: 21px; padding: 0 8px;
  border-radius: 999px; font-size: 11.5px; font-weight: 600;
}
.state-pill.on { background: #e7f6ee; color: var(--ok); }
.state-pill.off { background: #f1f5f9; color: var(--ink2); }
.dirty-pill {
  display: inline-flex; align-items: center; height: 20px; padding: 0 7px;
  border-radius: 999px; font-size: 11px; font-weight: 600;
  background: #fef3c7; color: var(--warn);
}

.cdp-metrics {
  display: flex;
  align-items: stretch;
  gap: 0;
  margin-top: 14px;
  padding: 10px 14px;
  background: var(--surface-sub);
  border: 1px solid var(--line-soft);
  border-radius: 8px;
}
.cdp-metric {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 0 12px;
}
.cdp-metric:first-child { padding-left: 0; }
.cdp-metric:last-child { padding-right: 0; }
.cdp-metric-sep { width: 1px; background: var(--line); margin: 2px 0; }
.cdp-metric .mk { font-size: 11.5px; color: var(--ink2); }
.cdp-metric .mv { font-size: 14.5px; font-weight: 700; color: var(--ink); line-height: 1.35; }
.cdp-metric .mv.ok { color: var(--ok); }
.cdp-metric .mv.bad { color: var(--bad); }
.cdp-metric .mv.muted-v { color: var(--ink2); }
.cdp-metric .ms {
  font-size: 11.5px; color: var(--ink2);
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}

.cdp-off-card { padding: 20px 18px; }
.cdp-off-body {
  display: flex;
  align-items: center;
  gap: 14px;
  flex-wrap: wrap;
}
.cdp-off-ic {
  width: 40px; height: 40px; border-radius: 10px; flex-shrink: 0;
  background: #f1f5f9; color: var(--ink2);
  display: grid; place-items: center;
}
.cdp-off-text { flex: 1; min-width: 200px; }
.cdp-off-title { font-size: 14px; font-weight: 600; color: var(--ink); }
.cdp-off-desc { font-size: 12.5px; color: var(--ink2); margin-top: 3px; line-height: 1.5; }
.cdp-off-acts { display: flex; align-items: center; gap: 8px; flex-shrink: 0; }

.cdp-sec { padding: 16px 18px; }
.cdp-sec-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
  padding-bottom: 10px;
  margin-bottom: 14px;
  border-bottom: 1px solid var(--line-soft);
}
.cdp-sec-head h4 { margin: 0; font-size: 14px; font-weight: 700; color: var(--ink); }
.cdp-form > :deep(.el-form-item:last-child) { margin-bottom: 0; }
.cdp-form :deep(.el-form-item__label) { color: #475569; font-weight: 500; }

.mode-cards {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
  width: 100%;
  max-width: 560px;
}
.mode-card {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 4px;
  padding: 10px 12px;
  border-radius: 8px;
  border: 1px solid var(--line);
  background: var(--surface);
  text-align: left;
  cursor: pointer;
  outline: none;
  transition: border-color 0.14s, background 0.14s, box-shadow 0.14s;
}
.mode-card:focus-visible,
.week-pill:focus-visible,
.adv-toggle:focus-visible { outline: 2px solid var(--brand); outline-offset: 1px; }
.mode-card:hover:not(:disabled) { border-color: #aac7ef; background: #fafcff; }
.mode-card.active {
  border-color: var(--brand);
  background: var(--brand-soft);
  box-shadow: 0 0 0 1px rgba(27, 101, 212, 0.12);
}
.mode-card:disabled { opacity: 0.65; cursor: not-allowed; }
.mc-top { display: flex; align-items: center; gap: 7px; font-size: 13px; color: var(--ink); }
.mc-radio {
  width: 14px; height: 14px; border-radius: 50%; flex-shrink: 0;
  border: 1.5px solid #cbd5e1; background: #fff; position: relative;
}
.mode-card.active .mc-radio { border-color: var(--brand); }
.mode-card.active .mc-radio::after {
  content: ''; position: absolute; inset: 3px; border-radius: 50%; background: var(--brand);
}
.mc-badge {
  font-size: 10.5px; font-weight: 600; padding: 1px 6px; border-radius: 4px;
}
.mc-badge.rec { background: #dbeafe; color: var(--brand); }
.mc-desc { font-size: 12px; color: var(--ink2); line-height: 1.4; padding-left: 21px; }

.inline-row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.week-pills { display: inline-flex; gap: 4px; flex-wrap: wrap; }
.week-pill {
  width: 30px; height: 26px; border-radius: 6px; border: 1px solid var(--line);
  background: var(--surface); color: var(--ink2); font-size: 12px; font-weight: 600;
  cursor: pointer; outline: none; transition: all 0.14s;
}
.week-pill:hover:not(:disabled) { border-color: #a9c8ec; color: var(--brand); }
.week-pill.on { background: var(--brand); border-color: var(--brand); color: #fff; }
.week-pill:disabled { opacity: 0.6; cursor: not-allowed; }

.times-box { width: 100%; }
.times-row { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.time-adder { display: inline-flex; align-items: center; gap: 6px; }
.warn-hint { font-size: 12px; color: var(--warn); }
.field-tip { font-size: 11.5px; color: var(--ink2); margin-top: 5px; line-height: 1.45; }

.check-inline { display: flex; align-items: center; gap: 6px 20px; flex-wrap: wrap; }
.full-w { width: 100%; }
.mini-ops { display: flex; align-items: center; gap: 10px; margin-bottom: 8px; }

.check-grid-2 {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 6px 14px;
  padding: 10px 12px;
  background: var(--surface-sub);
  border: 1px solid var(--line-soft);
  border-radius: 8px;
  font-size: 13px;
  line-height: 1.5;
}

.event-pick-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
  width: 100%;
  font-size: 13px;
  line-height: 1.45;
}
.event-pick-item {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 9px 11px;
  border-radius: 8px;
  border: 1px solid var(--line);
  background: var(--surface);
  cursor: pointer;
  user-select: none;
  transition: border-color 0.14s, background 0.14s;
}
.event-pick-item.disabled { opacity: 0.7; cursor: not-allowed; }
.event-pick-item:hover:not(.disabled) { border-color: #b7d2fa; }
.event-pick-item.checked { background: #f8fbff; border-color: #c5dbf8; }
.ep-top { display: flex; align-items: center; justify-content: space-between; gap: 8px; line-height: 1.4; }
.ep-top :deep(.el-checkbox) { height: auto; margin-right: 0; align-items: center; }
.ep-top :deep(.el-checkbox__label) { font-weight: 600; font-size: 12.5px; color: var(--ink); white-space: normal; line-height: 1.35; }
.ep-rec {
  flex-shrink: 0;
  font-size: 11px;
  line-height: 1.4;
  color: var(--ink2);
  background: #f1f5f9;
  padding: 1px 6px;
  border-radius: 4px;
  white-space: nowrap;
}
.ep-desc { font-size: 11.5px; color: var(--ink2); padding-left: 22px; line-height: 1.45; }

.rule-note {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 9px 12px;
  border-radius: 8px;
  background: var(--surface-sub);
  border: 1px solid var(--line-soft);
  font-size: 12px;
  color: var(--ink2);
  line-height: 1.5;
}
.rule-note b { color: var(--ink); font-weight: 600; }

.custom-rec-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px 14px;
  padding: 12px;
  border-radius: 8px;
  background: var(--surface-sub);
  border: 1px solid var(--line-soft);
}
.cr-cell { display: flex; flex-direction: column; gap: 4px; min-width: 0; }
.cr-lbl { font-size: 12px; font-weight: 500; color: #475569; }

.cdp-adv-card { padding: 0; overflow: hidden; }
.adv-toggle {
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 12px 18px;
  border: 0;
  background: transparent;
  cursor: pointer;
  outline: none;
  text-align: left;
  transition: background 0.14s;
}
.adv-toggle:hover { background: var(--surface-sub); }
.adv-left { display: flex; align-items: center; gap: 8px; min-width: 0; flex: 1; }
.adv-left b { font-size: 13.5px; color: var(--ink); flex-shrink: 0; }
.adv-arrow { color: var(--ink2); transition: transform 0.16s; flex-shrink: 0; }
.adv-arrow.open { transform: rotate(90deg); color: var(--brand); }
.adv-summary {
  font-size: 12px; color: var(--ink2);
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
.adv-action { font-size: 12px; color: var(--brand); font-weight: 500; flex-shrink: 0; }
.adv-body {
  padding: 14px 18px 16px;
  border-top: 1px solid var(--line-soft);
  background: #fcfdff;
}
.adv-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 14px 18px;
  align-items: start;
  margin-bottom: 14px;
}
.adv-grid:last-child { margin-bottom: 0; }
.adv-grid :deep(.el-form-item) { margin-top: 0 !important; margin-bottom: 0 !important; }

@media (max-width: 820px) {
  .cdp-metrics { flex-direction: column; gap: 10px; }
  .cdp-metric { padding: 0; }
  .cdp-metric-sep { width: 100%; height: 1px; margin: 0; }
  .mode-cards, .event-pick-grid, .check-grid-2, .custom-rec-grid, .adv-grid {
    grid-template-columns: 1fr;
  }
}
</style>
