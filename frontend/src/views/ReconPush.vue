<template>
  <div>
    <div class="page-head">
      <h2>对账消息卡</h2>
      <span class="sub">配置对账差异的企业微信消息卡开关、发送时间、触发范围、接收人与卡片样式（不影响站内待办及其他业务推送）</span>
      <span class="grow" />
      <el-button v-if="canEdit" @click="resetDefault">恢复默认</el-button>
      <el-button v-if="canEdit" type="warning" plain :disabled="!status?.configured" :loading="sending" @click="doSendNow">
        <el-icon><Promotion /></el-icon>立即发送一次汇总
      </el-button>
      <el-button v-if="canEdit" type="primary" :loading="saving" @click="save">
        <el-icon><Check /></el-icon>保存配置
      </el-button>
    </div>

    <el-alert
      v-if="status && !status.configured"
      type="warning"
      :closable="false"
      style="margin-bottom: 12px"
      title="当前未配置企业微信应用参数（.env 缺 WECOM_CORP_ID / WECOM_AGENT_ID / WECOM_SECRET），配置可先保存，配齐企微后自动生效。"
    />
    <el-alert
      v-else-if="status && !status.public_url_configured"
      type="warning"
      :closable="false"
      style="margin-bottom: 12px"
      title="当前未配置 RMLM_PUBLIC_URL，消息卡片的跳转链接可能无法在企业微信内打开。"
    />
    <el-alert
      v-if="status && !status.scheduler"
      type="info"
      :closable="false"
      style="margin-bottom: 12px"
      title="后台定时任务未启动（.env RMLM_SCHEDULER=0），定时汇总和时段外顺延补发不会自动触发。"
    />

    <div v-if="status" class="kpis">
      <div class="kpi" :class="status.config?.enabled ? 'ok' : ''">
        <div class="l">当前状态</div>
        <div class="v" style="font-size: 20px">
          {{ status.config?.enabled ? (status.config.mode === 'digest' ? '已开启 · 定时汇总' : '已开启 · 实时逐条') : '已关闭' }}
        </div>
        <div class="s">
          <template v-if="status.config?.enabled && status.config.mode === 'digest'">{{ savedScheduleText }}</template>
          <template v-else-if="status.config?.enabled">{{ savedWindowText }}（当前{{ status.in_window_now ? '在时段内' : '在时段外' }}）</template>
          <template v-else>仅保留站内待办，不发送企微消息卡</template>
        </div>
      </div>
      <div class="kpi" :class="status.open_diff_stats?.total ? 'bad' : 'ok'">
        <div class="l">当前未平差异</div>
        <div class="v">{{ status.open_diff_stats?.total ?? 0 }}</div>
        <div class="s">待认领 {{ status.open_diff_stats?.claim ?? 0 }} 条 · 待关闭 {{ status.open_diff_stats?.resolve ?? 0 }} 条</div>
      </div>
      <div class="kpi b">
        <div class="l">{{ status.config?.mode === 'realtime' ? '时段外待顺延' : '下次定时汇总' }}</div>
        <div class="v" style="font-size: 20px">
          <template v-if="status.config?.mode === 'realtime'">{{ status.pending_wait_count ?? 0 }} 条</template>
          <template v-else>{{ status.config?.enabled && status.next_run_at ? status.next_run_at.slice(5) : '—' }}</template>
        </div>
        <div class="s">
          <template v-if="status.config?.mode === 'realtime'">进入允许时段后的首次巡检自动补发</template>
          <template v-else>{{ status.config?.enabled ? '到达该时间点后的首次 15 分钟巡检发出' : '开启定时汇总后自动计算' }}</template>
        </div>
      </div>
      <div class="kpi">
        <div class="l">最近汇总推送</div>
        <div class="v" style="font-size: 18px">{{ status.last_run_at ? status.last_run_at.slice(5, 16) : '尚未推送' }}</div>
        <div class="s">
          <template v-if="status.last_result?.skipped">已跳过：{{ status.last_result.skipped }}</template>
          <template v-else-if="status.last_result">
            成功 {{ status.last_result.sent ?? 0 }} 人 · 失败 {{ status.last_result.failed ?? 0 }} 人{{ status.last_result.manual ? '（手动）' : '' }}
          </template>
          <template v-else>
            <template v-if="status.updated_at">上次保存：{{ status.updated_by || '管理员' }} {{ status.updated_at.slice(5, 16) }}</template>
            <template v-else>尚未自定义（默认关闭）</template>
          </template>
        </div>
      </div>
    </div>

    <div class="rcp-grid">
      <!-- 左侧：全量配置表单 -->
      <div class="rcp-left">
        <div class="card">
          <h3>一、开关与时间配置</h3>
          <el-form label-width="120px" size="small">
            <el-form-item label="消息卡总开关">
              <div class="rcp-inline">
                <el-switch v-model="form.enabled" active-text="开启" inactive-text="关闭" />
                <span class="muted">关闭后站内待办与对账认领/关闭流程照常，仅不发企微消息卡</span>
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

            <!-- 定时汇总模式时间配置 -->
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
                  <div class="muted" style="margin-top: 4px">
                    最多 12 个时间点；调度器每 15 分钟巡检一次，在到达时间点后的首次巡检发出（同一时间点当天不重发）。
                  </div>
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
                  <el-checkbox v-model="form.skip_when_empty">无符合条件的未平差异时跳过发送（不发空报）</el-checkbox>
                  <el-checkbox v-model="form.only_on_change">仅当未平差异较上次推送有新增或变化时才发送</el-checkbox>
                </div>
              </el-form-item>
            </template>

            <!-- 实时逐条模式时间配置 -->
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
          <h3>二、触发范围与差异类型</h3>
          <el-form label-width="120px" size="small">
            <el-form-item label="触发环节" required>
              <div class="rcp-col">
                <el-checkbox v-model="form.scenes.claim">待认领差异（新发现对账差异，提醒对账专员 / 领料专员认领）</el-checkbox>
                <el-checkbox v-model="form.scenes.resolve">待关闭差异（差异已认领，提醒关账复核员 / 系统管理员复核关闭）</el-checkbox>
                <el-checkbox v-model="form.scenes.escalate">超时升级与三级挂账（48 小时二级升级、3 天三级挂账督办）</el-checkbox>
              </div>
            </el-form-item>
            <el-form-item label="差异类型" required>
              <div style="width: 100%">
                <div class="rcp-inline" style="margin-bottom: 6px">
                  <el-button link type="primary" @click="form.diff_kinds = diffKindOptions.map(x => x.code)">全选</el-button>
                  <el-button link type="primary" @click="form.diff_kinds = []">清空</el-button>
                </div>
                <el-checkbox-group v-model="form.diff_kinds" class="rcp-kind-grid">
                  <el-checkbox v-for="k in diffKindOptions" :key="k.code" :value="k.code">{{ k.name }}</el-checkbox>
                </el-checkbox-group>
              </div>
            </el-form-item>
          </el-form>
        </div>

        <div class="card">
          <h3>三、接收人配置</h3>
          <el-form label-width="120px" size="small">
            <el-form-item label="接收人策略">
              <el-radio-group v-model="form.recipient_mode">
                <el-radio-button value="default">按系统默认岗位</el-radio-button>
                <el-radio-button value="custom">自定义岗位 / 指定人员</el-radio-button>
              </el-radio-group>
            </el-form-item>

            <div v-if="form.recipient_mode === 'default'" class="rcp-hint-box">
              待认领差异 → <b>对账专员</b>（未配置时兜底领料专员）+ 经手人；待关闭差异 → <b>关账复核员 + 系统管理员</b>（自动避开认领人）；超时升级 → 对应上级 / 管理员。
            </div>

            <template v-else>
              <el-form-item label="待认领接收岗位">
                <el-select v-model="form.claim_roles" multiple collapse-tags collapse-tags-tooltip placeholder="选择岗位" style="width: 100%">
                  <el-option v-for="r in roleOptions" :key="r.code" :value="r.code" :label="`${r.name} (${r.code})`" />
                </el-select>
              </el-form-item>
              <el-form-item label="待认领指定人员">
                <el-select v-model="form.claim_user_ids" multiple filterable collapse-tags collapse-tags-tooltip placeholder="可额外或单独指定人员" style="width: 100%">
                  <el-option v-for="u in users" :key="u.id" :value="u.id" :label="userLabel(u)" />
                </el-select>
              </el-form-item>
              <el-form-item label="待关闭接收岗位">
                <el-select v-model="form.resolve_roles" multiple collapse-tags collapse-tags-tooltip placeholder="选择岗位" style="width: 100%">
                  <el-option v-for="r in roleOptions" :key="r.code" :value="r.code" :label="`${r.name} (${r.code})`" />
                </el-select>
              </el-form-item>
              <el-form-item label="待关闭指定人员">
                <el-select v-model="form.resolve_user_ids" multiple filterable collapse-tags collapse-tags-tooltip placeholder="可额外或单独指定人员" style="width: 100%">
                  <el-option v-for="u in users" :key="u.id" :value="u.id" :label="userLabel(u)" />
                </el-select>
              </el-form-item>
            </template>

            <el-form-item label="额外抄送人">
              <el-select v-model="form.extra_user_ids" multiple filterable collapse-tags collapse-tags-tooltip placeholder="可选：追加抄送给指定人员（如主管 / 关账负责人）" style="width: 100%">
                <el-option v-for="u in users" :key="u.id" :value="u.id" :label="userLabel(u)" />
              </el-select>
              <div class="muted">仅向已绑定企业微信账号的启用用户发卡；不改变站内待办派单和岗位权限。</div>
            </el-form-item>
          </el-form>
        </div>

        <div class="card">
          <h3>四、卡片文案、跳转与防刷屏</h3>
          <el-form label-width="120px" size="small">
            <el-row :gutter="12">
              <el-col :span="14">
                <el-form-item label="卡片标题前缀">
                  <el-input v-model="form.title_prefix" maxlength="20" show-word-limit placeholder="如 【对账差异】，留空不加" />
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
              汇总卡片超出上限时显示「另有 N 条」；实时模式单次同步差异过多时，超出部分自动折叠为 1 张汇总卡片防刷屏。
            </div>
          </el-form>
        </div>
      </div>

      <!-- 右侧：实时效果预览 -->
      <div class="rcp-right">
        <div class="card rcp-sticky">
          <div class="rcp-preview-head">
            <h3 style="margin: 0">汇总卡片预览</h3>
            <el-button size="small" :loading="previewing" @click="doPreview">
              <el-icon><Refresh /></el-icon>按当前表单预览
            </el-button>
          </div>
          <div class="muted" style="margin: 6px 0 10px">使用左侧当前表单配置（无需先保存即可预览效果，不会真实发企微）</div>

          <div v-if="preview">
            <div class="rcp-preview-meta">
              <span>匹配差异 <b>{{ preview.matched_diffs }}</b> 条（认领 {{ preview.claim_count }} / 关闭 {{ preview.resolve_count }}）</span>
              <span>升级 <b>{{ preview.escalate_count }}</b> 条</span>
              <span>预计发卡 <b>{{ preview.recipient_count }}</b> 人</span>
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
                <el-tag size="small" effect="plain">{{ m.diff_count }} 条差异</el-tag>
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

          <div v-if="status?.updated_at" class="muted" style="margin-top: 10px; border-top: 1px solid var(--line); padding-top: 8px">
            上次保存：{{ status.updated_by || '管理员' }} · {{ status.updated_at }}
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api } from '../api'
import { hasPerm } from '../store'
import { useRefresh } from '../useRefresh'

const canEdit = computed(() => hasPerm('sys:sync_settings'))

const DEFAULT_FORM = () => ({
  enabled: false,
  mode: 'digest',
  weekdays: [1, 2, 3, 4, 5],
  window_enabled: true,
  window_start: '09:00',
  window_end: '18:00',
  outside_window_policy: 'defer',
  schedule_type: 'daily_times',
  daily_times: ['09:00'],
  interval_minutes: 60,
  skip_when_empty: true,
  only_on_change: false,
  scenes: { claim: true, resolve: true, escalate: true },
  diff_kinds: ['LL_UNBOUND', 'LL_MISMATCH', 'TL_MISMATCH', 'BF_MISMATCH', 'EVT_NO_ERP', 'ERP_UNPOSTED'],
  recipient_mode: 'default',
  claim_roles: ['RECON'],
  claim_user_ids: [],
  resolve_roles: ['FINANCE', 'ADMIN'],
  resolve_user_ids: [],
  extra_user_ids: [],
  title_prefix: '【对账差异】',
  btn_text: '查看',
  link_path: '/recon',
  digest_max_items: 5,
  realtime_max_per_run: 20
})

const status = ref(null)
const users = ref([])
const preview = ref(null)
const saving = ref(false)
const previewing = ref(false)
const sending = ref(false)
const newTime = ref('09:00')
const customTime = ref('')
const form = reactive(DEFAULT_FORM())

const weekdayOptions = computed(() => status.value?.options?.weekdays || [
  { value: 1, label: '周一' }, { value: 2, label: '周二' }, { value: 3, label: '周三' },
  { value: 4, label: '周四' }, { value: 5, label: '周五' }, { value: 6, label: '周六' }, { value: 7, label: '周日' }
])
const intervalOptions = computed(() => status.value?.options?.intervals || [15, 30, 60, 120, 240, 480, 720, 1440])
const diffKindOptions = computed(() => status.value?.options?.diff_kinds || [])
const roleOptions = computed(() => status.value?.options?.roles || [])
const linkPresets = computed(() => status.value?.options?.link_presets || [
  { value: '/recon', label: '对账与关账页（/recon）' },
  { value: '/recon?tab=diffs', label: '对账差异页签（/recon?tab=diffs）' },
  { value: '/m/todos', label: '手机端我的待办（/m/todos）' }
])

function intervalText(m) { return m % 60 ? `${m} 分钟` : `${m / 60} 小时` }
function userLabel(u) {
  return `${u.name}（${u.username}）${u.wecom_userid ? ' · 已绑企微' : ' · 未绑企微'}`
}

const savedScheduleText = computed(() => {
  const c = status.value?.config
  if (!c) return ''
  if (c.schedule_type === 'interval') {
    const iv = `每 ${intervalText(c.interval_minutes || 60)}`
    return c.window_enabled ? `${iv}（${c.window_start}~${c.window_end}）` : iv
  }
  const times = c.daily_times || []
  return times.length ? `每日 ${times.join('、')}` : '固定时间点'
})
const savedWindowText = computed(() => {
  const c = status.value?.config
  if (!c) return ''
  return c.window_enabled ? `允许时段 ${c.window_start}~${c.window_end}` : '全天实时'
})

function hydrate(cfg) {
  const base = DEFAULT_FORM()
  const src = cfg || {}
  Object.assign(form, base, src, {
    weekdays: [...(src.weekdays || base.weekdays)],
    daily_times: [...(src.daily_times || base.daily_times)],
    diff_kinds: [...(src.diff_kinds || base.diff_kinds)],
    claim_roles: [...(src.claim_roles || base.claim_roles)],
    claim_user_ids: [...(src.claim_user_ids || base.claim_user_ids)],
    resolve_roles: [...(src.resolve_roles || base.resolve_roles)],
    resolve_user_ids: [...(src.resolve_user_ids || base.resolve_user_ids)],
    extra_user_ids: [...(src.extra_user_ids || base.extra_user_ids)],
    scenes: { ...base.scenes, ...(src.scenes || {}) }
  })
}

function payload() {
  return {
    enabled: !!form.enabled,
    mode: form.mode,
    weekdays: [...form.weekdays],
    window_enabled: !!form.window_enabled,
    window_start: (form.window_start || '').trim(),
    window_end: (form.window_end || '').trim(),
    outside_window_policy: form.outside_window_policy,
    schedule_type: form.schedule_type,
    daily_times: [...form.daily_times],
    interval_minutes: Number(form.interval_minutes),
    skip_when_empty: !!form.skip_when_empty,
    only_on_change: !!form.only_on_change,
    scenes: {
      claim: !!form.scenes.claim,
      resolve: !!form.scenes.resolve,
      escalate: !!form.scenes.escalate
    },
    diff_kinds: [...form.diff_kinds],
    recipient_mode: form.recipient_mode,
    claim_roles: [...form.claim_roles],
    claim_user_ids: [...form.claim_user_ids],
    resolve_roles: [...form.resolve_roles],
    resolve_user_ids: [...form.resolve_user_ids],
    extra_user_ids: [...form.extra_user_ids],
    title_prefix: (form.title_prefix || '').trim(),
    btn_text: (form.btn_text || '').trim() || '查看',
    link_path: (form.link_path || '').trim() || '/recon',
    digest_max_items: Number(form.digest_max_items),
    realtime_max_per_run: Number(form.realtime_max_per_run)
  }
}

function addTime() {
  const val = (customTime.value || newTime.value || '').trim()
  if (!/^([01]\d|2[0-3]):[0-5]\d$/.test(val)) {
    ElMessage.warning('时间格式应为 HH:MM（如 09:00 或 14:30）')
    return
  }
  if (!form.daily_times.includes(val)) {
    if (form.daily_times.length >= 12) {
      ElMessage.warning('最多设置 12 个时间点')
      return
    }
    form.daily_times = [...form.daily_times, val].sort()
  }
  customTime.value = ''
}

function removeTime(t) {
  form.daily_times = form.daily_times.filter(x => x !== t)
}

function resetDefault() {
  hydrate(DEFAULT_FORM())
  doPreview()
}

async function doPreview() {
  previewing.value = true
  try {
    preview.value = await api.post('/api/recon/card-push/preview', payload())
  } finally {
    previewing.value = false
  }
}

async function doSendNow() {
  try {
    await ElMessageBox.confirm('确认按当前表单配置立即向企业微信发送一次对账差异汇总消息卡？', '立即发送确认', { type: 'warning' })
  } catch {
    return
  }
  sending.value = true
  try {
    const res = await api.post('/api/recon/card-push/send-now', payload())
    const r = res?.result || {}
    if (r.skipped) ElMessage.info(r.skipped)
    else if (r.failed) ElMessage.warning(`发送完成：成功 ${r.sent} 人，失败 ${r.failed} 人`)
    else ElMessage.success(`已成功向 ${r.sent} 人发送对账差异汇总卡片（涉及 ${r.matched_diffs} 条差异）`)
    if (res?.status) status.value = res.status
    doPreview()
  } finally {
    sending.value = false
  }
}

async function save() {
  saving.value = true
  try {
    status.value = await api.put('/api/recon/card-push/settings', payload())
    ElMessage.success('对账差异消息卡配置已保存')
    doPreview()
  } finally {
    saving.value = false
  }
}

async function load() {
  const [st, us] = await Promise.all([
    api.get('/api/recon/card-push/settings'),
    api.get('/api/users', { silent: true }).catch(() => [])
  ])
  status.value = st
  users.value = us || []
  hydrate(st?.config)
  if (canEdit.value) await doPreview()
}

useRefresh(load)
</script>

<style scoped>
.rcp-grid { display: grid; grid-template-columns: minmax(0, 1.35fr) minmax(320px, 0.85fr); gap: 14px; align-items: start; }
@media (max-width: 1120px) { .rcp-grid { grid-template-columns: 1fr; } }
.rcp-sticky { position: sticky; top: 12px; }
.rcp-inline { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.rcp-col { display: flex; flex-direction: column; align-items: flex-start; gap: 2px; }
.rcp-times { width: 100%; }
.rcp-tags { display: flex; gap: 6px; flex-wrap: wrap; align-items: center; }
.rcp-kind-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 4px 12px; }
.rcp-hint-box { background: #f6f8fb; border: 1px solid var(--line); border-radius: 6px; padding: 8px 12px; font-size: 12.5px; color: var(--ink2); margin: 0 0 12px; line-height: 1.6; }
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
