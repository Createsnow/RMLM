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
          <el-button
            size="small"
            type="primary"
            plain
            :disabled="blocked"
            :loading="previewing"
            @click="$emit('preview')"
          >
            <el-icon><View /></el-icon><span>预览手动汇总</span>
          </el-button>
          <span class="muted">自动推送</span>
          <el-switch
            v-model="form.enabled"
            :disabled="!canEdit"
            inline-prompt
            active-text="开"
            inactive-text="关"
            :aria-label="title + '自动推送'"
          />
        </div>
      </div>

      <p class="manual-note">
        <span v-if="form.mode === 'realtime'">预览按汇总规则计算，名单可能与实时推送不同。</span>
        手动汇总不受自动开关和排期限制，事项未变也可发送。请先预览，核对名单并确认后再发送。
      </p>

      <div v-if="runtime || reconStats" class="cdp-metrics">
        <div class="cdp-metric">
          <span class="mk">已保存的自动策略</span>
          <b class="mv" :class="savedConfig?.enabled ? 'ok' : 'muted-v'">{{ savedStatusTitle }}</b>
          <span class="ms">{{ savedStatusSub }}</span>
        </div>
        <div class="cdp-metric-sep" />
        <div class="cdp-metric">
          <span class="mk">{{ isRecon ? '站内待处理单据' : '站内待处理' }}</span>
          <b class="mv num" :class="openTotal > 0 ? 'bad' : 'ok'">{{ openTotal.toLocaleString() }} {{ isRecon ? '单' : '条' }}</b>
          <span class="ms">{{ openBreakdown }}</span>
        </div>
        <div class="cdp-metric-sep" />
        <div class="cdp-metric">
          <span class="mk">{{ savedConfig?.mode === 'realtime' ? '待发 / 顺延队列' : '定时汇总进度' }}</span>
          <b class="mv num">
            <template v-if="savedConfig?.mode === 'realtime'">
              <template v-if="pendingCount != null">待发 {{ pendingCount }} · </template>顺延 {{ waitCount }}
            </template>
            <template v-else>
              {{ savedConfig?.enabled && nextRunText ? `下次 ${nextRunText}` : '未排期' }}
            </template>
          </b>
          <span class="ms">{{ lastRunDesc }}</span>
        </div>
      </div>
    </section>

    <section v-if="invalidSelections.length" class="invalid-selections" role="alert">
      <b>请核对对账推送配置</b>
      <span>{{ blocked ? '含无效岗位的环节已暂停。差异类型无效时，全部对账推送都会暂停。' : '申请人是全员默认岗位，不能用于自定义对账推送。' }}请移除下方标签并核对接收人。</span>
      <div class="inline-row">
        <el-tag
          v-for="item in invalidSelections"
          :key="item.field + ':' + item.code"
          type="danger"
          :closable="canEdit"
          @close="removeSelection(item)"
        >{{ item.label }}</el-tag>
      </div>
    </section>

    <!-- 关闭状态：极简说明，不展示冗余表单 -->
    <section v-if="!form.enabled" class="card cdp-off-card">
      <div class="cdp-off-body">
        <div class="cdp-off-ic">
          <el-icon :size="20"><MuteNotification /></el-icon>
        </div>
        <div class="cdp-off-text">
          <div class="cdp-off-title">{{ savedConfig?.enabled ? '保存后关闭自动推送' : '自动推送已关闭' }}</div>
          <div class="cdp-off-desc">{{ disabledHint }}</div>
        </div>
        <div class="cdp-off-acts">
          <el-button v-if="canEdit" size="small" type="primary" plain @click="form.enabled = true">配置自动推送</el-button>
        </div>
      </div>
    </section>

    <!-- 开启状态：精简两段核心配置 + 可折叠高级设置 -->
    <template v-else>
      <!-- 一、推送内容与接收人 -->
      <section class="card cdp-sec">
        <div class="cdp-sec-head">
          <h4>推送内容与接收人</h4>
          <span class="muted">仅向已启用并绑定企微的账号发送</span>
        </div>

        <el-form label-width="96px" size="small" :disabled="!canEdit" class="cdp-form">
          <!-- 对账差异专属范围与接收人 -->
          <template v-if="isRecon">
            <el-form-item label="触发环节" required>
              <div class="check-inline">
                <el-checkbox v-model="form.scenes.claim">待确认对账</el-checkbox>
                <el-checkbox v-model="form.scenes.resolve">待关账</el-checkbox>
                <el-checkbox v-model="form.scenes.escalate">升级与挂账</el-checkbox>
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
                <div v-if="form.scenes.resolve" class="field-tip">汇总会纳入全部已确认且待关账的单据，包括无差异单据。</div>
              </div>
            </el-form-item>

            <el-form-item label="接收人">
              <div class="full-w">
                <el-radio-group v-model="form.recipient_mode" style="margin-bottom: 10px">
                  <el-radio-button value="default">系统默认</el-radio-button>
                  <el-radio-button value="custom">自定义岗位和人员</el-radio-button>
                </el-radio-group>

                <div v-if="form.recipient_mode === 'default'" class="rule-note">
                  <span v-if="form.scenes.claim">
                    <b>待确认对账</b>
                    {{ form.mode === 'realtime' ? '按站内待办通知有效经手人和单据负责人。' : '优先通知有权确认本单的负责人。' }}无人可办时通知领料对账员，空岗时由系统管理员接收。
                  </span>
                  <span v-if="form.scenes.resolve">
                    <b>待关账</b>
                    通知具有关账权限的在岗关账复核员，空岗时由系统管理员接收。
                  </span>
                  <span v-if="form.scenes.escalate"><b>升级与挂账</b>按站内升级待办或通知的实际接收人发送。</span>
                  <span v-if="!Object.values(form.scenes).some(Boolean)" class="warn-hint">请至少选择一个触发环节。</span>
                </div>

                <template v-else>
                  <div class="custom-rec-grid">
                    <template v-for="s in reconScenes" :key="s.roles">
                      <div class="cr-cell">
                        <label class="cr-lbl">{{ s.label }}岗位</label>
                        <el-select
                          :model-value="selectedRoles(s.roles)"
                          multiple collapse-tags collapse-tags-tooltip placeholder="选择岗位"
                          :aria-label="s.label + '岗位'"
                          @update:model-value="updateRoles(s.roles, $event)"
                        >
                          <el-option v-for="r in allowedRoles" :key="r.code" :value="r.code" :label="r.name" />
                        </el-select>
                      </div>
                      <div class="cr-cell">
                        <label class="cr-lbl">{{ s.label }}指定人员</label>
                        <el-select v-model="form[s.users]" multiple filterable collapse-tags collapse-tags-tooltip placeholder="指定人员" :aria-label="s.label + '指定人员'">
                          <el-option
                            v-for="u in users" :key="u.id" :value="u.id" :label="userLabel(u)"
                            :disabled="lacksAccess(u) && !form[s.users].includes(u.id)"
                          />
                        </el-select>
                      </div>
                    </template>
                  </div>
                  <div class="field-tip">勾选的环节按所选岗位和指定人员合并去重，替代默认名单。升级与挂账仍按站内接收人发送。</div>
                </template>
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
                包含 48 小时二级升级与 3 天三级挂账提醒
              </el-checkbox>
              <div v-if="form.include_escalate" class="field-tip">二级优先通知直属上级，仅督办，不转移办理权。三级通知全体审核岗，无审核岗时通知系统管理员。</div>
            </el-form-item>
          </template>

          <el-form-item label="额外抄送">
            <el-select
              v-model="form.extra_user_ids"
              multiple
              filterable
              collapse-tags
              collapse-tags-tooltip
              placeholder="可选，选择抄送人员"
              style="width: 100%; max-width: 520px"
            >
              <el-option v-for="u in users" :key="u.id" :value="u.id" :label="userLabel(u)"
                         :disabled="lacksAccess(u) && !form.extra_user_ids.includes(u.id)" />
            </el-select>
            <div class="field-tip">
              抄送覆盖所选环节，不改变站内待办归属。
              <strong v-if="isRecon">所有接收人（含抄送）均须有对账查看权限，且只能收到本人可查看的单据。</strong>
              <strong v-else-if="channel === 'erp_alerts'">单据异常按金蝶查看权限过滤，关账提醒仅抄送具有关账复核权限的人。</strong>
              <strong v-else>仅抄送可查看相应台账的人员。离职和冻结提醒仅抄送直属上级或有解冻权限的人员。</strong>
            </div>
          </el-form-item>
          <template v-if="form.extra_user_ids?.length || (isRecon && form.recipient_mode === 'custom' && (form.claim_user_ids?.length || form.resolve_user_ids?.length))">
            <el-form-item label="例外截止日">
              <el-date-picker v-model="form.personal_until" type="date" value-format="YYYY-MM-DD" placeholder="可选，含当天" clearable />
              <div class="field-tip">对本通道的指定人员和额外抄送生效。留空不设期限，过期后仅保留原有岗位和业务责任关系。</div>
            </el-form-item>
            <el-form-item label="例外说明">
              <el-input v-model="form.personal_reason" maxlength="120" show-word-limit placeholder="例如临时交接范围和原因" />
            </el-form-item>
          </template>
        </el-form>
      </section>

      <!-- 二、推送方式与时间 -->
      <section class="card cdp-sec">
        <div class="cdp-sec-head">
          <h4>推送方式与时间</h4>
          <span class="muted">以下排期仅用于自动推送</span>
        </div>

        <el-form label-width="96px" size="small" :disabled="!canEdit" class="cdp-form">
          <el-form-item label="推送方式">
            <div class="mode-cards">
              <button
                type="button"
                class="mode-card"
                :class="{ active: form.mode === 'digest' }"
                :aria-pressed="form.mode === 'digest'"
                :disabled="!canEdit"
                @click="canEdit && (form.mode = 'digest')"
              >
                <div class="mc-top">
                  <span class="mc-radio" />
                  <b>定时汇总</b>
                  <span class="mc-badge rec">推荐</span>
                </div>
                <span class="mc-desc">到点汇总待处理事项，每人最多 1 张卡片</span>
              </button>

              <button
                type="button"
                class="mode-card"
                :class="{ active: form.mode === 'realtime' }"
                :aria-pressed="form.mode === 'realtime'"
                :disabled="!canEdit"
                @click="canEdit && (form.mode = 'realtime')"
              >
                <div class="mc-top">
                  <span class="mc-radio" />
                  <b>实时逐条</b>
                </div>
                <span class="mc-desc">允许时段内产生新待办即推送，同批超限时折叠</span>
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
                  :aria-pressed="form.weekdays.includes(w.value)"
                  :aria-label="w.label"
                  :disabled="!canEdit"
                  @click="toggleWeekday(w.value)"
                >
                  {{ shortWeekLabel(w.label) }}
                </button>
              </div>
              <el-button link type="primary" @click="form.weekdays = [1, 2, 3, 4, 5]">周一至周五</el-button>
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
                  <span v-else class="muted">所选日期内全天触发</span>
                </div>
              </el-form-item>
            </template>

            <el-form-item label="防打扰">
              <div class="check-inline">
                <el-checkbox v-model="form.skip_when_empty">无待处理事项时不发送</el-checkbox>
                <el-checkbox v-model="form.only_on_change">仅向个人事项有变化的人发送</el-checkbox>
              </div>
              <div v-if="form.only_on_change" class="field-tip">逐人对比上次成功发送的自动汇总。其他人的事项变化不会触发重复提醒。</div>
              <div v-if="!form.skip_when_empty" class="field-tip warn-hint">{{ emptyRecipientHint }}</div>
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

            <el-form-item v-if="form.window_enabled || form.weekdays.length < 7" label="时段外处理">
              <el-radio-group v-model="form.outside_window_policy" class="window-policy">
                <el-radio value="defer">进入允许时段后自动补发</el-radio>
                <el-radio value="skip">直接跳过（仅留站内待办）</el-radio>
              </el-radio-group>
            </el-form-item>
          </template>
        </el-form>
      </section>

      <!-- 三、折叠高级设置（卡片样式、跳转、上限） -->
      <section class="card cdp-adv-card">
        <button type="button" class="adv-toggle" :aria-expanded="advOpen" @click="advOpen = !advOpen">
          <div class="adv-left">
            <el-icon class="adv-arrow" :class="{ open: advOpen }"><ArrowRight /></el-icon>
            <b>高级设置</b>
            <span class="adv-summary">
              前缀「{{ form.title_prefix || '无' }}」· 按钮「{{ form.btn_text || '查看' }}」· 跳转 {{ form.link_path }} ·
              {{ form.mode === 'digest' ? `每卡最多 ${form.digest_max_items} 条` : `单批最多 ${form.realtime_max_per_run} 张/人` }}
            </span>
          </div>
          <span class="adv-action">{{ advOpen ? '收起' : '展开' }}</span>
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
import { invalidReconSelections } from './pushPolicy'

const props = defineProps({
  channel: { type: String, required: true },
  title: { type: String, required: true },
  subtitle: { type: String, default: '' },
  disabledHint: { type: String, default: '站内待办与业务流程照常运行。' },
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
  canEdit: { type: Boolean, default: false },
  previewing: { type: Boolean, default: false }
})

defineEmits(['preview'])

const isRecon = computed(() => props.channel === 'recon')
const advOpen = ref(false)
const newTime = ref('09:00')
const reconScenes = [
  { label: '待确认对账', roles: 'claim_roles', users: 'claim_user_ids' },
  { label: '待关账', roles: 'resolve_roles', users: 'resolve_user_ids' }
]
const allowedRoles = computed(() => props.roleOptions.filter(role => role.code !== 'USER'))
const invalidSelections = computed(() => isRecon.value
  ? invalidReconSelections(props.form, allowedRoles.value, props.diffKindOptions)
  : [])
const blocked = computed(() => invalidSelections.value.some(item => item.blocked))

function selectedRoles(field) {
  const allowed = new Set(allowedRoles.value.map(role => role.code))
  return (props.form[field] || []).filter(code => allowed.has(code))
}

function updateRoles(field, roles) {
  if (!props.canEdit) return
  // 修改其他岗位时保留未确认的选项，避免推送意外恢复。
  const pending = invalidSelections.value.filter(item => item.field === field).map(item => item.code)
  props.form[field] = [...roles, ...pending]
}

function removeSelection({ field, code }) {
  if (props.canEdit) props.form[field] = props.form[field].filter(value => value !== code)
}

const emptyRecipientHint = computed(() => {
  if (isRecon.value) return '没有待处理事项时，所选环节的岗位、指定人员及抄送人仍可能收到空汇总。'
  if (props.channel === 'erp_alerts') return '没有待处理事项时，所选事件对应的岗位和抄送人仍可能收到空汇总。'
  return '没有待处理事项时，仅抄送人可能收到空汇总。'
})

function intervalText(m) {
  return m % 60 ? `${m} 分钟` : `${m / 60} 小时`
}

function shortWeekLabel(lbl) {
  return String(lbl || '').replace(/^周/, '')
}

function lacksAccess(user) {
  const permission = isRecon.value ? 'recon:view' : props.channel === 'erp_alerts' ? 'erp:view' : ''
  return !!permission && Array.isArray(user.perms) && !user.perms.includes(permission)
}

function userLabel(u) {
  const hint = lacksAccess(u) ? ' · 无相应查看权限' : !u.wecom_userid ? ' · 未绑企微' : ''
  return `${u.name}（${u.username}）${hint}`
}

function weekdaysSummary(wds) {
  const s = [...(wds || [])].sort((a, b) => a - b).join(',')
  if (s === '1,2,3,4,5') return '周一至周五'
  if (s === '1,2,3,4,5,6,7') return '每天'
  const map = { 1: '周一', 2: '周二', 3: '周三', 4: '周四', 5: '周五', 6: '周六', 7: '周日' }
  return (wds || []).map(v => map[v] || v).join('、') || '未选日期'
}

const draftModeLabel = computed(() => {
  if (!props.form.enabled) return props.savedConfig?.enabled ? '待关闭' : '自动推送已关闭'
  return props.form.mode === 'digest' ? '定时汇总' : '实时逐条'
})

const savedStatusTitle = computed(() => {
  const c = props.savedConfig
  if (!c?.enabled) return '已关闭'
  if (c.mode === 'digest') {
    if (c.schedule_type === 'interval') return `每 ${intervalText(c.interval_minutes || 60)} 汇总`
    return c.daily_times?.length ? `${weekdaysSummary(c.weekdays)} ${c.daily_times.join(' / ')}` : '定时汇总'
  }
  return '实时逐条'
})

const savedStatusSub = computed(() => {
  const c = props.savedConfig
  if (!c?.enabled) return '站内待办照常流转'
  const wd = weekdaysSummary(c.weekdays)
  if (c.mode === 'digest') {
    if (c.schedule_type === 'interval') return `${wd} · ${c.window_enabled ? c.window_start + '~' + c.window_end : '全天'}`
    return c.only_on_change ? '定时汇总 · 按人判断变化' : '定时汇总 · 每人每次最多 1 张'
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
    return openTotal.value ? `待确认对账 ${c.toLocaleString()} · 待关账 ${r.toLocaleString()}` : '当前无待处理单据'
  }
  const m = props.runtime?.open_by_kind || {}
  const parts = props.kindOptions
    .filter(k => (m[k.code] || 0) > 0)
    .map(k => `${k.name.split('（')[0]} ${Number(m[k.code]).toLocaleString()}`)
  return parts.length ? parts.join(' · ') : '当前无待处理项'
})

const pendingCount = computed(() => props.runtime?.pending_count)
const waitCount = computed(() => Number(props.runtime?.wait_count ?? props.runtime?.pending_wait_count ?? 0))

const nextRunText = computed(() => {
  const nxt = props.runtime?.next_run_at
  return nxt ? String(nxt).slice(5, 16) : ''
})

const lastRunDesc = computed(() => {
  if (!props.savedConfig?.enabled) return '自动推送已关闭'
  if (props.savedConfig?.mode === 'realtime') {
    if (!props.savedConfig.window_enabled && props.savedConfig.weekdays?.length === 7) return '全天即时触发'
    return props.savedConfig.outside_window_policy === 'skip' ? '非允许时段跳过' : '非允许时段顺延'
  }
  const lr = props.runtime?.last_result
  const at = props.runtime?.last_run_at ? String(props.runtime.last_run_at).slice(5, 16) : ''
  if (lr?.failed) return `上次发送失败 ${lr.failed} 人`
  if (lr?.skipped) return at ? `上次 ${at} · ${lr.skipped}` : lr.skipped
  if (at) return `上次汇总 ${at}`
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
.cdp-wrap { display: flex; flex-direction: column; gap: 12px; min-width: 0; container-type: inline-size; }
.cdp-wrap > .card { margin-bottom: 0; min-width: 0; }

.cdp-head-card { padding: 16px 18px; }
.cdp-head-row {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px 16px;
  flex-wrap: wrap;
}
.cdp-head-info { min-width: 0; flex: 1 1 260px; }
.cdp-title-line { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.cdp-title-line h3 { margin: 0; font-size: 16px; font-weight: 700; color: var(--ink); }
.cdp-sub { margin: 4px 0 0; font-size: 12.5px; color: var(--ink2); line-height: 1.45; }
.cdp-head-actions { display: flex; align-items: center; gap: 8px; flex-shrink: 0; flex-wrap: wrap; }
.cdp-head-actions .muted { margin-left: 6px; }
.manual-note { font-size: 12px; line-height: 1.55; margin: 9px 0 0; color: var(--ink2); }
.manual-note > span { color: var(--brand); }
.invalid-selections {
  display: grid;
  gap: 6px;
  padding: 12px 16px;
  border: 1px solid #fed7aa;
  border-radius: 8px;
  background: #fff7ed;
  color: #9a3412;
  font-size: 12.5px;
  line-height: 1.5;
}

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
.cdp-metric .mv { font-size: 14.5px; font-weight: 700; color: var(--ink); line-height: 1.35; white-space: normal; overflow-wrap: anywhere; }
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
.cdp-off-text { flex: 1; min-width: min(200px, 100%); }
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
.cdp-form :deep(.el-form-item__content) { min-width: 0; }
.cdp-form :deep(.el-checkbox), .cdp-form :deep(.el-radio) { height: auto; max-width: 100%; margin-right: 0; white-space: normal; }
.cdp-form :deep(.el-checkbox__label), .cdp-form :deep(.el-radio__label) { line-height: 1.55; white-space: normal; overflow-wrap: anywhere; }
.window-policy { gap: 6px 14px; }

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
.field-tip { width: 100%; font-size: 12px; color: var(--ink2); margin-top: 5px; line-height: 1.5; }
.field-tip strong { font-weight: 500; color: var(--brand); }
.field-tip.warn-hint { color: var(--warn); }

.check-inline { display: flex; align-items: center; gap: 6px 20px; flex-wrap: wrap; }
.full-w { width: 100%; }
.mini-ops { display: flex; align-items: center; gap: 10px; margin-bottom: 8px; flex-wrap: wrap; }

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
.ep-top { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 4px 8px; line-height: 1.4; }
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
  max-width: 100%;
  overflow-wrap: anywhere;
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
.rule-note b { display: inline-block; min-width: 64px; margin-right: 8px; color: var(--ink); font-weight: 600; }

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

@container (max-width: 650px) {
  .cdp-metrics { flex-direction: column; gap: 10px; }
  .cdp-metric { padding: 0; }
  .cdp-metric-sep { width: 100%; height: 1px; margin: 0; }
  .mode-cards, .event-pick-grid, .check-grid-2, .custom-rec-grid, .adv-grid {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 600px) {
  .cdp-head-card, .cdp-off-card, .cdp-sec, .adv-body { padding: 12px; }
  .cdp-head-actions { width: 100%; }
  .cdp-head-actions .muted { margin-left: auto; }
  .cdp-head-actions :deep(.el-button), .cdp-off-acts :deep(.el-button) { min-height: 32px; }
  .cdp-off-body { align-items: flex-start; }
  .cdp-form :deep(.el-form-item) { flex-direction: column; align-items: stretch; }
  .cdp-form :deep(.el-form-item__label) {
    width: auto !important;
    height: auto;
    justify-content: flex-start;
    line-height: 1.45;
    padding: 0 0 7px;
  }
  .cdp-form :deep(.el-checkbox), .cdp-form :deep(.el-radio) { min-height: 26px; }
  .cdp-form :deep(.el-form-item__content) { margin-left: 0 !important; }
  .cdp-form :deep(.el-radio-button__inner) { padding: 8px; }
  .cdp-metric .ms { white-space: normal; overflow-wrap: anywhere; }
  .week-pills { display: grid; grid-template-columns: repeat(7, minmax(0, 1fr)); width: 100%; }
  .week-pill { width: auto; min-height: 32px; }
  .inline-row { width: 100%; }
}
</style>
