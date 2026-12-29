<template>
  <div class="push-page">
    <!-- 极简顶栏 + 推送机制速查 + 保存操作 -->
    <header class="page-head">
      <div class="head-title">
        <div class="head-row">
          <h2>企微推送</h2>
          <el-popover placement="bottom-start" width="min(520px, 92vw)" trigger="click" popper-class="push-guide-pop">
            <template #reference>
              <button type="button" class="guide-trigger">
                <el-icon :size="14"><QuestionFilled /></el-icon>
                <span>推送机制说明</span>
              </button>
            </template>
            <div class="pg-wrap">
              <div class="pg-head">
                <b>企业微信推送机制速查</b>
                <span class="muted">事件开关控制应用消息卡，原生待办和手动汇总另行管理</span>
              </div>
              <div class="pg-list">
                <div class="pg-item">
                  <div class="pg-top">
                    <span class="pg-badge tone-primary">实时待办</span>
                    <b>应用消息卡 vs 企微原生「待办」</b>
                  </div>
                  <div class="pg-desc">
                    默认使用「应用消息卡」后台静默发送，点击卡片直达处理页、零弹窗；如希望写入企微原生「待办」列表并支持办结自动销项，在「业务待办」里切换为「同步企微原生待办」即可。
                  </div>
                </div>
                <div class="pg-item">
                  <div class="pg-top">
                    <span class="pg-badge tone-warn">批量预警</span>
                    <b>定时汇总 vs 实时逐条</b>
                  </div>
                  <div class="pg-desc">
                    台账预警、对账差异、ERP 异常往往一次产生多条待办，推荐使用「定时汇总」按时间点每人合并 1 张卡片，避免消息刷屏。
                  </div>
                </div>
                <div class="pg-item">
                  <div class="pg-top">
                    <span class="pg-badge tone-ok">接收条件</span>
                    <b>仅向已绑定企微的启用账号发送</b>
                  </div>
                  <div class="pg-desc">
                    未绑定企微账号（如默认 admin）或已停用账号会自动跳过；站内待办仍照常保留。
                  </div>
                </div>
              </div>
            </div>
          </el-popover>
          <span v-if="isDirty" class="head-dirty">有未保存修改</span>
        </div>
        <span class="sub">先核对收件人，再调整企微提醒。保存配置不会群发消息，也不改变站内派单。</span>
      </div>

      <div class="head-actions">
        <el-button v-if="canEdit && isDirty" size="small" link @click="discardChanges">放弃修改</el-button>
        <el-button
          v-if="canEdit && suppressedCount > 0"
          size="small"
          type="danger"
          plain
          :loading="clearing"
          @click="doClearQueue"
        >
          <el-icon><Delete /></el-icon><span>清理积压（{{ suppressedCount }}）</span>
        </el-button>
        <el-button v-if="canEdit && bundle?.defaults" size="small" @click="resetDefault">恢复默认</el-button>
        <el-button v-if="canEdit" size="small" type="primary" :loading="checking || saving" :disabled="!isDirty || staleDraft" @click="reviewSave">
          <el-icon><Check /></el-icon><span>查看保存影响</span>
        </el-button>
      </div>
    </header>

    <!-- 环境 / 积压异常提示（仅异常时出现，单行紧凑展示） -->
    <div v-if="envNotices.length" class="env-strip">
      <div v-for="n in envNotices" :key="n.key" class="env-row" :class="n.tone">
        <el-icon :size="15"><WarningFilled /></el-icon>
        <span>{{ n.text }}</span>
      </div>
    </div>

    <!-- 主体：左侧通道导航 + 右侧聚焦配置画布 -->
    <div v-if="bundle" class="push-shell">
      <aside class="push-nav">
        <button type="button" class="pnav-item pnav-overview" :class="{ active: activeSection === 'flow' }" @click="activeSection = 'flow'">
          <div class="pnav-top"><el-icon :size="14"><View /></el-icon><span class="pnav-name">领料流程预览</span></div>
          <div class="pnav-meta">试算收件人和卡数</div>
        </button>
        <button
          type="button"
          class="pnav-item pnav-overview"
          :class="{ active: activeSection === 'catalog' }"
          @click="activeSection = 'catalog'"
        >
          <div class="pnav-top">
            <el-icon :size="14" class="pnav-ic"><List /></el-icon>
            <span class="pnav-name">全事件策略总览</span>
          </div>
          <div class="pnav-meta">已保存 · {{ catalogEnabledCount }}/{{ catalogTotal }} 项启用</div>
        </button>

        <div class="pnav-divider" />
        <div v-for="grp in navGroups" :key="grp.label" class="pnav-group">
          <div class="pnav-group-label">{{ grp.label }}</div>
          <button
            v-for="item in grp.items"
            :key="item.key"
            type="button"
            class="pnav-item"
            :class="{ active: activeSection === item.key }"
            @click="activeSection = item.key"
          >
            <div class="pnav-top">
              <span class="pnav-dot" :class="item.dot" />
              <span class="pnav-name">{{ item.name }}</span>
              <span v-if="item.dirty" class="pnav-dirty" title="有未保存修改" />
              <span v-if="item.badge" class="pnav-badge" :class="item.badgeTone">{{ item.key === 'recon' ? '单据' : '待办' }} {{ item.badge }}</span>
            </div>
            <div class="pnav-meta">{{ item.meta }}</div>
          </button>
        </div>

        <div class="pnav-divider" />

        <div class="pnav-foot">
          <template v-if="bundle.updated_at">
            上次保存：{{ bundle.updated_by || '管理员' }} · {{ bundle.updated_at.slice(5, 16) }}
          </template>
          <template v-else>当前使用系统默认策略</template>
        </div>
      </aside>

      <div class="push-main">
        <PushFlowPreview
          v-show="activeSection === 'flow'"
          :saved="savedPolicy"
          :draft="policyPayload()"
          :configured="bundle.configured"
          :dirty="dirtyMap.realtime_todos || dirtyMap.instant_notices"
          @jump="activeSection = $event"
        />
        <div v-if="activeSection === 'realtime_todos'" class="sec-stack">
          <section class="card head-card">
            <div class="hc-row">
              <div class="hc-info">
                <div class="hc-title-line">
                  <h3>业务待办</h3>
                  <span class="state-pill" :class="realtimeForm.enabled ? 'on' : 'off'">
                    {{ realtimeForm.enabled ? (realtimeForm.auto_native_todo_popup ? '企微原生待办' : '应用消息卡') : '已关闭' }}
                  </span>
                  <span v-if="dirtyMap.realtime_todos" class="dirty-pill">待保存</span>
                </div>
                <p class="hc-sub">开关控制应用消息卡。首轮按业务岗位派发，关闭卡片不会取消站内待办。</p>
              </div>
              <el-switch
                v-model="realtimeForm.enabled"
                :disabled="!canEdit"
                inline-prompt
                active-text="开"
                inactive-text="关"
                aria-label="业务待办开关"
              />
            </div>
          </section>

          <section v-if="!realtimeForm.enabled" class="card off-card">
            <div class="off-body">
              <div class="off-ic"><el-icon :size="20"><MuteNotification /></el-icon></div>
              <div class="off-text">
                <div class="off-title">业务待办企微推送已关闭</div>
                <div class="off-desc">9 类实时待办停发自动应用卡和自动原生弹窗。手动补推、结果通知仍由各自入口管理。</div>
              </div>
              <el-button v-if="canEdit" size="small" type="primary" plain @click="realtimeForm.enabled = true">开启推送</el-button>
            </div>
          </section>

          <section v-else class="card list-card">
            <div class="lc-head">
              <div>
                <h4>事件与收件人</h4>
                <span class="muted">已开启 {{ draftRealtimeCount }} / {{ realtimeOptions.length }} 项</span>
              </div>
              <div v-if="canEdit" class="lc-ops">
                <el-button link type="primary" size="small" @click="setAllRealtime(true)">全选</el-button>
                <el-button link type="primary" size="small" @click="setAllRealtime(false)">清空</el-button>
              </div>
            </div>

            <div class="switch-grid">
              <div
                v-for="item in realtimeOptions"
                :key="item.code"
                class="sw-row"
                :class="{ off: !realtimeForm.kinds[item.code] }"
              >
                <div class="sw-body">
                  <div class="sw-top">
                    <b>{{ item.name }}</b>
                    <span class="rec-tag">{{ item.recipients }}</span>
                    <span v-if="openCountOf('realtime_todos', item.code)" class="open-tag">
                      待办 {{ openCountOf('realtime_todos', item.code) }}
                    </span>
                  </div>
                  <div class="sw-desc">{{ item.desc }}</div>
                </div>
                <el-switch v-model="realtimeForm.kinds[item.code]" size="small" :disabled="!canEdit" />
              </div>
            </div>
          </section>
          <section v-if="realtimeForm.enabled" class="card head-card">
            <div class="delivery-block">
              <div class="block-label">企微客户端推送方式</div>
              <div class="delivery-cards">
                <button
                  type="button"
                  class="delivery-card"
                  :class="{ active: !realtimeForm.auto_native_todo_popup }"
                  :disabled="!canEdit"
                  @click="canEdit && (realtimeForm.auto_native_todo_popup = false)"
                >
                  <div class="dc-top">
                    <span class="dc-radio" />
                    <b>仅发应用消息卡</b>
                    <span class="dc-tag rec">默认 · 零弹窗</span>
                  </div>
                  <div class="dc-desc">
                    后台直接发送至「{{ wecomAppName }}」应用会话，点击卡片直达处理页面。消息不会弹窗，也不写入企微原生「待办」列表。
                  </div>
                </button>

                <button
                  type="button"
                  class="delivery-card"
                  :class="{ active: realtimeForm.auto_native_todo_popup }"
                  :disabled="!canEdit"
                  @click="canEdit && (realtimeForm.auto_native_todo_popup = true)"
                >
                  <div class="dc-top">
                    <span class="dc-radio" />
                    <b>同步企微原生「待办」</b>
                    <span class="dc-tag">自动销项</span>
                  </div>
                  <div class="dc-desc">
                    在企微内提交或审核后弹出原生「保存待办」确认框，写入企微「待办」列表，站内办结后自动标记完成（电脑浏览器仍发消息卡兜底）。
                  </div>
                </button>
              </div>

              <!-- 仅在选择原生待办时展示联动选项 -->
              <div v-if="realtimeForm.auto_native_todo_popup" class="sub-opt-box">
                <div class="native-note">企微内自动创建草稿独立于事件卡片开关。关闭单项或其他通道的消息卡后，仍可能提示创建原生待办，确认后才会创建。</div>
                <el-checkbox v-model="realtimeForm.send_card_after_native_todo" :disabled="!canEdit">
                  写入企微原生「待办」后，同时补发一条可点击直达的应用消息卡（企微原生待办不支持超链接跳转，建议开启）
                </el-checkbox>
              </div>
            </div>

            <div class="inline-switch-row">
              <div>
                <div class="isr-title">超时升级推送</div>
                <div class="isr-desc">领料审批 24 小时升上一级。其他待办 48 小时升上级，3 天通知全部审核岗，无审核岗时由管理员接收。同批同事项同级升级每人合并一张卡。</div>
              </div>
              <el-switch v-model="realtimeForm.escalate_enabled" size="small" :disabled="!canEdit" />
            </div>
          </section>
        </div>

        <!-- ==================== 2. 结果与提醒通知 ==================== -->
        <div v-else-if="activeSection === 'instant_notices'" class="sec-stack">
          <section class="card head-card">
            <div class="hc-row">
              <div class="hc-info">
                <div class="hc-title-line">
                  <h3>结果与提醒通知</h3>
                  <span class="state-pill" :class="noticesForm.enabled ? 'on' : 'off'">
                    {{ noticesForm.enabled ? `已开启 ${draftNoticeCount}/${allNoticeCount}` : '已关闭' }}
                  </span>
                  <span v-if="dirtyMap.instant_notices" class="dirty-pill">待保存</span>
                </div>
                <p class="hc-sub">审核结果、退单、4 小时催办、转交变动等告知类消息；仅发应用消息卡，不写入企微待办</p>
              </div>
              <el-switch
                v-model="noticesForm.enabled"
                :disabled="!canEdit"
                inline-prompt
                active-text="开"
                inactive-text="关"
                aria-label="通知推送开关"
              />
            </div>
          </section>

          <section v-if="!noticesForm.enabled" class="card off-card">
            <div class="off-body">
              <div class="off-ic"><el-icon :size="20"><MuteNotification /></el-icon></div>
              <div class="off-text">
                <div class="off-title">即时通知企微推送已关闭</div>
                <div class="off-desc">审核结果、催办与回执等 12 类通知仍会保留在站内「我的待办」，不再发送到企业微信。</div>
              </div>
              <el-button v-if="canEdit" size="small" type="primary" plain @click="noticesForm.enabled = true">开启通知</el-button>
            </div>
          </section>

          <template v-else>
            <section class="card list-card">
              <div class="lc-head">
                <div>
                  <h4>重要结果与催办</h4>
                  <span class="muted">建议保持开启，及时告知审批结果、退单与冻结变动</span>
                </div>
                <div v-if="canEdit" class="lc-ops">
                  <el-button link type="primary" size="small" @click="setNoticeGroup(importantNoticeOptions, true)">全开</el-button>
                  <el-button link type="primary" size="small" @click="setNoticeGroup(importantNoticeOptions, false)">全关</el-button>
                </div>
              </div>

              <div class="switch-grid">
                <div
                  v-for="item in importantNoticeOptions"
                  :key="item.code"
                  class="sw-row"
                  :class="{ off: !noticesForm.subtypes[item.code] }"
                >
                  <div class="sw-body">
                    <div class="sw-top">
                      <b>{{ item.name }}</b>
                      <span class="rec-tag">{{ item.recipients }}</span>
                    </div>
                    <div class="sw-desc">{{ item.desc }}</div>
                  </div>
                  <el-switch v-model="noticesForm.subtypes[item.code]" size="small" :disabled="!canEdit" />
                </div>
              </div>
            </section>

            <section class="card list-card">
              <div class="lc-head">
                <div>
                  <h4>低打扰回执与代操作</h4>
                  <span class="muted">知情类回执，可按需一键静音（仅留站内通知）</span>
                </div>
                <div v-if="canEdit" class="lc-ops">
                  <el-button link type="primary" size="small" @click="setNoticeGroup(lowNoiseNoticeOptions, true)">全开</el-button>
                  <el-button link type="primary" size="small" @click="setNoticeGroup(lowNoiseNoticeOptions, false)">一键静音</el-button>
                </div>
              </div>

              <div class="switch-grid">
                <div
                  v-for="item in lowNoiseNoticeOptions"
                  :key="item.code"
                  class="sw-row"
                  :class="{ off: !noticesForm.subtypes[item.code] }"
                >
                  <div class="sw-body">
                    <div class="sw-top">
                      <b>{{ item.name }}</b>
                      <span class="rec-tag">{{ item.recipients }}</span>
                    </div>
                    <div class="sw-desc">{{ item.desc }}</div>
                  </div>
                  <el-switch v-model="noticesForm.subtypes[item.code]" size="small" :disabled="!canEdit" />
                </div>
              </div>
            </section>
          </template>
        </div>

        <!-- ==================== 3. 台账周期预警 ==================== -->
        <CardDigestPanel
          v-else-if="activeSection === 'ledger_alerts'"
          channel="ledger_alerts"
          title="台账周期预警"
          subtitle="超期未归还、长周期到期续期、项目结项清零、实验结论预警、季度确认、冻结与离职清零"
          disabled-hint="关闭后停止自动发送预警卡，站内巡检与待办照常运行。"
          :form="ledgerForm"
          :saved-config="savedPolicy?.ledger_alerts"
          :runtime="channels.ledger_alerts"
          :dirty="dirtyMap.ledger_alerts"
          :kind-options="ledgerKindOptions"
          :weekday-options="weekdayOptions"
          :interval-options="intervalOptions"
          :link-presets="ledgerLinkPresets"
          :users="users"
          :can-edit="canEdit"
          :previewing="previewingMap.ledger_alerts"
          @preview="openPreview('ledger_alerts')"
        />

        <!-- ==================== 4. 对账差异 ==================== -->
        <CardDigestPanel
          v-else-if="activeSection === 'recon'"
          channel="recon"
          title="对账差异"
          subtitle="按待确认对账、待关账、升级与挂账分别提醒，按单据查看权限筛选收件人"
          disabled-hint="默认关闭自动推送，站内对账待办照常运行。历史差异较多时建议开启工作日定时汇总。"
          :form="reconForm"
          :saved-config="savedRecon"
          :runtime="reconStatus"
          :recon-stats="reconStatus?.open_diff_stats"
          :dirty="dirtyMap.recon"
          :diff-kind-options="diffKindOptions"
          :role-options="roleOptions"
          :weekday-options="weekdayOptions"
          :interval-options="intervalOptions"
          :link-presets="reconLinkPresets"
          :users="users"
          :can-edit="canEdit"
          :previewing="previewingMap.recon"
          @preview="openPreview('recon')"
        />

        <!-- ==================== 5. ERP 单据异常 ==================== -->
        <CardDigestPanel
          v-else-if="activeSection === 'erp_alerts'"
          channel="erp_alerts"
          title="ERP 单据异常"
          subtitle="金蝶已审核领料单超 24 小时未补登、单据反审核/作废及月末关账提醒"
          disabled-hint="默认关闭自动推送，站内待办照常运行。历史单据较多时建议使用定时汇总。"
          :form="erpForm"
          :saved-config="savedPolicy?.erp_alerts"
          :runtime="channels.erp_alerts"
          :dirty="dirtyMap.erp_alerts"
          :kind-options="erpKindOptions"
          :weekday-options="weekdayOptions"
          :interval-options="intervalOptions"
          :link-presets="erpLinkPresets"
          :users="users"
          :can-edit="canEdit"
          :previewing="previewingMap.erp_alerts"
          @preview="openPreview('erp_alerts')"
        />

        <!-- ==================== 6. 系统运维告警 ==================== -->
        <div v-else-if="activeSection === 'ops_alerts'" class="sec-stack">
          <section class="card head-card">
            <div class="hc-row">
              <div class="hc-info">
                <div class="hc-title-line">
                  <h3>系统运维告警</h3>
                  <span class="state-pill" :class="opsForm.enabled ? 'on' : 'off'">
                    {{ opsForm.enabled ? `折叠告警 · ≤${opsForm.max_per_run}张/批` : '已关闭' }}
                  </span>
                  <span v-if="dirtyMap.ops_alerts" class="dirty-pill">待保存</span>
                </div>
                <p class="hc-sub">主要通知系统管理员，金蝶单据同步跳过也通知领料对账员。每人每批超限自动折叠。</p>
              </div>
              <el-switch
                v-model="opsForm.enabled"
                :disabled="!canEdit"
                inline-prompt
                active-text="开"
                inactive-text="关"
                aria-label="运维告警开关"
              />
            </div>

            <div v-if="channels.ops_alerts" class="ops-metrics">
              <div class="om-cell">
                <span class="mk">站内未处理</span>
                <b class="mv num" :class="channels.ops_alerts.open_count ? 'bad' : 'ok'">
                  {{ channels.ops_alerts.open_count ?? 0 }} 条
                </b>
              </div>
              <div class="om-sep" />
              <div class="om-cell">
                <span class="mk">待发 / 顺延队列</span>
                <b class="mv num">
                  待发 {{ channels.ops_alerts.pending_count ?? 0 }} · 顺延 {{ channels.ops_alerts.wait_count ?? 0 }}
                </b>
              </div>
              <div class="om-sep" />
              <div class="om-cell">
                <span class="mk">当前发送窗口</span>
                <b class="mv">{{ opsForm.window_enabled ? `${opsForm.window_start}~${opsForm.window_end}` : '全天 24 小时' }}</b>
              </div>
            </div>
          </section>

          <section v-if="!opsForm.enabled" class="card off-card">
            <div class="off-body">
              <div class="off-ic"><el-icon :size="20"><MuteNotification /></el-icon></div>
              <div class="off-text">
                <div class="off-title">系统运维告警已关闭</div>
                <div class="off-desc">同步失败、锁行异常等告警将仅保留在站内待办，建议保持开启以便管理员及时排查故障。</div>
              </div>
              <el-button v-if="canEdit" size="small" type="primary" plain @click="opsForm.enabled = true">开启告警</el-button>
            </div>
          </section>

          <template v-else>
            <section class="card list-card">
              <div class="lc-head">
                <div>
                  <h4>告警范围与时段</h4>
                  <span class="muted">独立于业务通道开关，关闭对账/ERP 提醒时不会影响系统告警</span>
                </div>
              </div>

              <el-form label-width="96px" size="small" :disabled="!canEdit" class="ops-form">
                <el-form-item label="告警类型" required>
                  <div class="ops-kind-list">
                    <div
                      v-for="k in opsKindOptions"
                      :key="k.code"
                      class="ops-kind-item"
                      :class="{ checked: opsForm.kinds.includes(k.code), disabled: !canEdit }"
                      @click="toggleOpsKind(k.code)"
                    >
                      <div class="ok-top">
                        <el-checkbox
                          :model-value="opsForm.kinds.includes(k.code)"
                          :disabled="!canEdit"
                          @click.stop
                          @change="toggleOpsKind(k.code)"
                        >
                          {{ k.name }}
                        </el-checkbox>
                        <span class="rec-tag">{{ k.recipients }}</span>
                      </div>
                      <div class="ok-desc">{{ k.desc }}</div>
                    </div>
                  </div>
                </el-form-item>

                <el-form-item label="超时升级">
                  <el-checkbox v-model="opsForm.include_escalate">包含 48 小时二级升级与 3 天三级挂账提醒</el-checkbox>
                </el-form-item>

                <el-form-item label="生效日期" required>
                  <div class="inline-row">
                    <div class="week-pills">
                      <button
                        v-for="w in weekdayOptions"
                        :key="w.value"
                        type="button"
                        class="week-pill"
                        :class="{ on: opsForm.weekdays.includes(w.value) }"
                        :disabled="!canEdit"
                        @click="toggleOpsWeekday(w.value)"
                      >
                        {{ shortWeekLabel(w.label) }}
                      </button>
                    </div>
                    <el-button link type="primary" @click="opsForm.weekdays = [1, 2, 3, 4, 5]">工作日</el-button>
                    <el-button link type="primary" @click="opsForm.weekdays = [1, 2, 3, 4, 5, 6, 7]">每天</el-button>
                  </div>
                </el-form-item>

                <el-form-item label="发送时段">
                  <div class="inline-row">
                    <el-switch v-model="opsForm.window_enabled" />
                    <template v-if="opsForm.window_enabled">
                      <el-input v-model="opsForm.window_start" placeholder="08:00" style="width: 80px" />
                      <span class="muted">至</span>
                      <el-input v-model="opsForm.window_end" placeholder="22:00" style="width: 80px" />
                      <el-radio-group v-model="opsForm.outside_window_policy" style="margin-left: 6px">
                        <el-radio value="defer">时段外顺延</el-radio>
                        <el-radio value="skip">时段外跳过</el-radio>
                      </el-radio-group>
                    </template>
                    <span v-else class="muted">全天 24 小时实时推送</span>
                  </div>
                </el-form-item>
              </el-form>
            </section>

            <section class="card adv-card">
              <button type="button" class="adv-toggle" @click="opsAdvOpen = !opsAdvOpen">
                <div class="adv-left">
                  <el-icon class="adv-arrow" :class="{ open: opsAdvOpen }"><ArrowRight /></el-icon>
                  <b>高级设置</b>
                  <span class="adv-summary">
                    单批上限 {{ opsForm.max_per_run }} 张/人 · 前缀「{{ opsForm.title_prefix || '无' }}」· 按钮「{{ opsForm.btn_text || '查看' }}」
                  </span>
                </div>
                <span class="adv-action">{{ opsAdvOpen ? '收起' : '展开修改' }}</span>
              </button>
              <div v-show="opsAdvOpen" class="adv-body">
                <el-form label-width="96px" size="small" :disabled="!canEdit" class="ops-form">
                  <div class="ops-adv-grid">
                    <el-form-item label="单批折叠上限">
                      <el-input-number v-model="opsForm.max_per_run" :min="1" :max="50" controls-position="right" />
                      <span class="muted" style="margin-left: 8px">张 / 人（超出折叠为 1 张）</span>
                    </el-form-item>
                    <el-form-item label="标题前缀">
                      <el-input v-model="opsForm.title_prefix" maxlength="20" placeholder="【系统告警】" />
                    </el-form-item>
                    <el-form-item label="按钮文案">
                      <el-input v-model="opsForm.btn_text" maxlength="8" placeholder="查看" />
                    </el-form-item>
                  </div>
                </el-form>
              </div>
            </section>
          </template>
        </div>

        <!-- ==================== 7. 全事件策略总览 ==================== -->
        <div v-else-if="activeSection === 'catalog'" class="sec-stack">
          <div class="card catalog-guide">
            <b>全事件策略总览 · 已保存</b>
            <span class="muted">统计为站内记录数和队列条数。实际人数请按申请或汇总预览核对。</span>
            <span v-if="savedPolicy.realtime_todos.enabled && savedPolicy.realtime_todos.auto_native_todo_popup" class="native-note">
              已开启原生待办弹窗。关闭单项消息卡仍可能生成待确认的原生草稿。
            </span>
            <span v-if="isDirty" class="dirty-pill">不含未保存修改</span>
          </div>
          <div class="filter-bar">
            <el-select v-model="catalogChannel" size="small" style="width: 148px">
              <el-option value="ALL" label="全部通道" />
              <el-option value="realtime_todos" label="业务待办" />
              <el-option value="instant_notices" label="结果与提醒通知" />
              <el-option value="ledger_alerts" label="台账周期预警" />
              <el-option value="recon" label="对账差异" />
              <el-option value="erp_alerts" label="ERP 单据异常" />
              <el-option value="ops_alerts" label="系统运维告警" />
            </el-select>
            <el-radio-group v-model="catalogState" size="small">
              <el-radio-button value="ALL">全部</el-radio-button>
              <el-radio-button value="ON">已启用企微</el-radio-button>
              <el-radio-button value="OFF">自动卡关闭</el-radio-button>
            </el-radio-group>
            <el-input
              v-model="catalogQ"
              size="small"
              clearable
              placeholder="搜事件名称、说明、接收人"
              style="width: 220px"
            >
              <template #prefix><el-icon><Search /></el-icon></template>
            </el-input>
            <span class="grow" />
            <span class="count-hint">共 <b>{{ filteredCatalog.length }}</b> 项（点击行可前往配置）</span>
          </div>

          <div class="table-card">
            <el-table
              key="push-catalog-table"
              :data="filteredCatalog"
              size="small"
              stripe
              style="width: 100%; cursor: pointer"
              empty-text="无匹配的事件规则"
              @row-click="jumpToRowChannel"
            >
              <el-table-column label="所属通道" width="96" show-overflow-tooltip>
                <template #default="{ row }">
                  <span class="ch-tag">{{ displayChannelName(row.channel) }}</span>
                </template>
              </el-table-column>
              <el-table-column label="事件与说明" min-width="160">
                <template #default="{ row }">
                  <div class="cell-stack">
                    <span class="cell-main">{{ cleanEventName(row.name) }}</span>
                    <span class="cell-sub">{{ row.desc }}</span>
                  </div>
                </template>
              </el-table-column>
              <el-table-column prop="recipients" label="收件规则" min-width="175" />
              <el-table-column label="已保存策略" width="108" align="center">
                <template #default="{ row }">
                  <el-tag size="small" :type="modeTagType(row.effective_mode)" effect="light" class="nowrap-tag">
                    {{ modeTagText(row.effective_mode) }}
                  </el-tag>
                </template>
              </el-table-column>
              <el-table-column label="待处理" width="76" align="right">
                <template #default="{ row }">
                  <span class="num" :style="{ fontWeight: row.open_count ? 600 : 400, color: row.open_count ? 'var(--ink)' : 'var(--ink3)' }">
                    {{ (row.open_count || 0).toLocaleString() }}
                  </span>
                </template>
              </el-table-column>
              <el-table-column label="队列" width="68" align="right">
                <template #default="{ row }">
                  <span v-if="row.pending_count || row.wait_count" class="num">
                    发 {{ row.pending_count }}<template v-if="row.wait_count"> / 延 {{ row.wait_count }}</template>
                  </span>
                  <span v-else class="muted">0</span>
                </template>
              </el-table-column>
            </el-table>
          </div>
        </div>
      </div>
    </div>

    <el-dialog v-model="impactOpen" title="核对保存影响" width="min(650px, 94vw)" :close-on-click-modal="false">
      <template v-if="saveImpact">
        <div class="impact-intro">仅更新推送策略，不主动群发。下次汇总可能包含已有未办事项。</div>
        <div v-for="item in changes" :key="item.key" class="impact-item">
          <b>{{ item.label }}</b>
          <div v-for="part in item.parts" :key="part.field" class="impact-row">
            <span>{{ part.field }}</span><span>{{ part.before }}</span><strong>→ {{ part.after }}</strong>
          </div>
        </div>
        <div class="impact-note">
          预计清理 {{ saveImpact.cleared }} 条待发记录，顺延 {{ saveImpact.deferred }} 条。以保存时队列为准，不删除站内待办。
          <div v-for="(n, key) in saveImpact.by_channel" :key="key">{{ displayChannelName(key) }} · 清理 {{ n }} 条</div>
        </div>
      </template>
      <template #footer>
        <el-button @click="impactOpen = false">继续编辑</el-button>
        <el-button type="primary" :loading="saving" :disabled="!saveImpact || staleDraft" @click="saveAll">确认保存</el-button>
      </template>
    </el-dialog>

    <!-- 只预览手动全量汇总。正式发送前后台重新校验配置和名单。 -->
    <el-drawer
      v-model="previewDrawerOpen"
      :title="previewDrawerTitle"
      size="min(510px, 100vw)"
      destroy-on-close
      class="push-preview-drawer"
    >
      <div v-loading="previewLoading" class="pv-wrap">
        <div class="pv-sub-bar">
          <span class="muted">以下为本次手动汇总，预览不会发消息</span>
          <el-button size="small" link type="primary" :loading="previewLoading" @click="refreshDrawerPreview">
            <el-icon><Refresh /></el-icon><span>刷新</span>
          </el-button>
        </div>

        <template v-if="activePreview">
          <div class="impact-note">
            <b>{{ dirtyMap[previewChannel] ? '未保存草稿' : '已保存配置' }} · {{ activePreview.auto_enabled ? (activePreview.mode === 'digest' ? '自动汇总已开' : '自动模式为实时逐条') : '自动推送已关闭' }}</b>
            <div>手动发送会跳过自动开关、排期和仅变化限制，不改变定时计划。预览 10 分钟内有效，实时逐条的名单可能不同。</div>
          </div>
          <div class="pv-stats">
            <div class="pv-st">
              <span class="k">{{ previewChannel === 'recon' ? '匹配差异' : '匹配事项' }}</span>
              <b class="v num">{{ previewMatchedCount.toLocaleString() }}</b>
            </div>
            <div class="pv-st">
              <span class="k">其中升级</span>
              <b class="v num">{{ activePreview.escalate_count ?? 0 }}</b>
            </div>
            <div class="pv-st">
              <span class="k">预计发卡人数</span>
              <b class="v num" :class="activePreview.recipient_count ? 'b' : ''">{{ activePreview.recipient_count ?? 0 }}</b>
            </div>
          </div>

          <div class="cc-summary">
            抄送 {{ activePreview.cc_names?.length || 0 }} 人（已计入收件人数）
            <span v-if="activePreview.cc_names?.length">{{ activePreview.cc_names.join('、') }}</span>
          </div>
          <el-alert v-if="activePreview.excluded_recipient_count" type="warning" :closable="false"
            :title="`已对 ${activePreview.excluded_recipient_count} 人过滤无查看权限的单据，同一人仍可能收到其他有权单据。`" />
          <el-alert v-for="msg in activePreview.recipient_warnings" :key="msg" type="warning" :closable="false" :title="msg" />
          <el-alert
            v-if="activePreview.skip_reason"
            type="info"
            :closable="false"
            show-icon
            :title="activePreview.skip_reason"
            style="margin-bottom: 12px"
          />

          <el-alert
            v-if="activePreview.unlinked_recipients?.length"
            type="warning"
            :closable="false"
            show-icon
            style="margin-bottom: 12px"
            :title="`${activePreview.unlinked_recipients.length} 人无有效企微绑定，将跳过：${activePreview.unlinked_recipients.map(u => u.user_name).join('、')}`"
          />

          <div v-if="activePreview.messages?.length" class="wx-list">
            <div v-for="m in activePreview.messages" :key="m.wecom_userid" class="wx-item">
              <div class="wx-recip">
                <span>接收人：<b>{{ m.user_name }}</b> <span class="muted mono">{{ m.wecom_userid }}</span></span>
                <el-tag size="small" effect="plain">
                  {{ previewChannel === 'recon' ? `${m.diff_count} 条差异` : `${m.item_count} 条` }}
                </el-tag>
              </div>
              <div class="wx-bubble">
                <div class="wx-title">{{ m.title }}</div>
                <div class="wx-desc">{{ m.description }}</div>
                <div class="wx-foot">
                  <span class="wx-url mono">{{ m.url }}</span>
                  <span class="wx-btn">{{ m.btn_text || '查看' }} &gt;</span>
                </div>
              </div>
            </div>
          </div>
          <el-empty v-else-if="!previewLoading && !activePreview.skip_reason" description="暂无可发送的预览卡片" :image-size="60" />
        </template>
      </div>

      <template #footer>
        <div v-if="activePreview?.confirm_token && !activePreview.skip_reason" class="pv-check">
          <el-checkbox v-model="reviewed">已核对 {{ activePreview.recipient_count }} 人及抄送范围，确认本次手动发送</el-checkbox>
        </div>
        <div class="pv-footer">
          <el-button @click="previewDrawerOpen = false">关闭</el-button>
          <el-button
            v-if="canEdit && previewChannel"
            type="warning"
            :disabled="!bundle?.configured || staleDraft || !reviewed || !activePreview?.confirm_token || !!activePreview?.skip_reason || previewLoading"
            :loading="sendingMap[previewChannel]"
            @click="doSendNowChannel(previewChannel)"
          >
            <el-icon><Promotion /></el-icon><span>发送本次汇总</span>
          </el-button>
        </div>
      </template>
    </el-drawer>
  </div>
</template>

<script setup>
import { computed, onDeactivated, reactive, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api } from '../api'
import { wecomAppName } from '../i18n'
import { hasPerm } from '../store'
import { describeChanges } from '../components/pushPolicy.js'
import { useRefresh } from '../useRefresh'
import CardDigestPanel from '../components/CardDigestPanel.vue'
import PushFlowPreview from '../components/PushFlowPreview.vue'

const canEdit = computed(() => hasPerm('sys:sync_settings'))

const activeSection = ref('flow')
const opsAdvOpen = ref(false)
const catalogChannel = ref('ALL')
const catalogState = ref('ALL')
const catalogQ = ref('')

const bundle = ref(null)
const users = ref([])
const saving = ref(false)
const clearing = ref(false)

// 后端提供完整且已规范化的六通道策略，恢复默认也使用同一来源。
const reconForm = reactive({})
const erpForm = reactive({})
const ledgerForm = reactive({})
const realtimeForm = reactive({})
const noticesForm = reactive({})
const opsForm = reactive({})
const checking = ref(false)
const saveImpact = ref(null)
const impactOpen = ref(false)
const impactDraft = ref(null)
const reviewed = ref(false)
const draftRevision = ref('')
const staleDraft = computed(() => isDirty.value && draftRevision.value !== bundle.value?.revision)

const savedSnapshots = reactive({
  realtime_todos: '',
  instant_notices: '',
  ledger_alerts: '',
  recon: '',
  erp_alerts: '',
  ops_alerts: ''
})

// 预览抽屉状态
const previewDrawerOpen = ref(false)
const previewChannel = ref('')
const previewCache = reactive({ recon: null, erp_alerts: null, ledger_alerts: null })
const previewingMap = reactive({ recon: false, erp_alerts: false, ledger_alerts: false })
const sendingMap = reactive({ recon: false, erp_alerts: false, ledger_alerts: false })

const reconStatus = computed(() => bundle.value?.recon || null)
const savedRecon = computed(() => reconStatus.value?.config || null)
const savedPolicy = computed(() => bundle.value?.policy || null)
const channels = computed(() => bundle.value?.channels || {})
const suppressedCount = computed(() => bundle.value?.queue_summary?.suppressed_count || 0)

const weekdayOptions = computed(() => bundle.value?.options?.weekdays || [
  { value: 1, label: '周一' }, { value: 2, label: '周二' }, { value: 3, label: '周三' },
  { value: 4, label: '周四' }, { value: 5, label: '周五' }, { value: 6, label: '周六' }, { value: 7, label: '周日' }
])
const intervalOptions = computed(() => bundle.value?.options?.intervals || [15, 30, 60, 120, 240, 480, 720, 1440])
const diffKindOptions = computed(() => reconStatus.value?.options?.diff_kinds || [])
const roleOptions = computed(() => reconStatus.value?.options?.roles || [])
const reconLinkPresets = computed(() => reconStatus.value?.options?.link_presets || [
  { value: '/recon', label: '对账关账页（/recon）' },
  { value: '/recon?tab=docs', label: '对账页签（/recon?tab=docs）' },
  { value: '/m/todos', label: '手机端我的待办（/m/todos）' }
])
const erpKindOptions = computed(() => bundle.value?.options?.erp_kinds || [])
const ledgerKindOptions = computed(() => bundle.value?.options?.ledger_kinds || [])
const opsKindOptions = computed(() => bundle.value?.options?.ops_kinds || [])
const realtimeOptions = computed(() => bundle.value?.options?.realtime_kinds || [])
const importantNoticeOptions = computed(() => bundle.value?.options?.important_notices || [])
const lowNoiseNoticeOptions = computed(() => bundle.value?.options?.low_noise_notices || [])
const erpLinkPresets = computed(() => bundle.value?.options?.erp_link_presets || [])
const ledgerLinkPresets = computed(() => bundle.value?.options?.ledger_link_presets || [])

const draftRealtimeCount = computed(() => {
  if (!realtimeForm.enabled) return 0
  return realtimeOptions.value.filter(x => realtimeForm.kinds[x.code] !== false).length
})
const allNoticeCount = computed(() => importantNoticeOptions.value.length + lowNoiseNoticeOptions.value.length)
const draftNoticeCount = computed(() => {
  if (!noticesForm.enabled) return 0
  return [...importantNoticeOptions.value, ...lowNoiseNoticeOptions.value].filter(x => noticesForm.subtypes[x.code] !== false).length
})

const envNotices = computed(() => {
  const b = bundle.value
  if (!b) return []
  const list = []
  if (staleDraft.value) list.push({ key: 'stale', tone: 'warn', text: '已保存策略在其他页面发生变化。已保留当前草稿，请记录改动后放弃草稿，重新核对最新配置。' })
  for (const msg of b.recon?.recipient_warnings || []) list.push({ key: msg, tone: 'warn', text: msg })
  if (!b.configured) {
    list.push({ key: 'wecom', tone: 'warn', text: '未配置企业微信应用参数（.env 缺 WECOM_CORP_ID / WECOM_AGENT_ID / WECOM_SECRET），配置可先保存，配齐后自动生效。' })
  } else if (!b.public_url_configured) {
    list.push({ key: 'url', tone: 'warn', text: '未配置 RMLM_PUBLIC_URL，企微消息卡片中的跳转链接可能无法打开。' })
  }
  if (!b.scheduler) {
    list.push({ key: 'sched', tone: 'info', text: '后台定时任务未启动（RMLM_SCHEDULER=0），定时汇总和时段外顺延不会自动触发。' })
  }
  if (suppressedCount.value > 0) {
    list.push({ key: 'sup', tone: 'warn', text: `有 ${suppressedCount.value} 条待发记录已不符合生效策略。清理积压按已保存策略执行，不读取草稿。` })
  }
  return list
})

function intervalText(m) { return m % 60 ? `${m} 分钟` : `${m / 60} 小时` }
function shortWeekLabel(lbl) { return String(lbl || '').replace(/^周/, '') }
function compactCount(n) {
  const v = Number(n || 0)
  if (!v) return ''
  return v >= 10000 ? `${(v / 10000).toFixed(1)}万` : String(v)
}

function digestNavMeta(cfg) {
  if (!cfg?.enabled) return '自动卡关闭'
  if (cfg.mode === 'realtime') return '已开启 · 实时逐条'
  if (cfg.schedule_type === 'interval') return `每 ${intervalText(cfg.interval_minutes || 60)} 汇总`
  const days = cfg.weekdays?.slice().sort().join('')
  const when = days === '12345' ? '周一至周五' : days === '1234567' ? '每天' : '指定日期'
  return cfg.daily_times?.length ? `${when} ${cfg.daily_times.slice(0, 2).join(' / ')}${cfg.daily_times.length > 2 ? '…' : ''}` : '定时汇总'
}

// ------------------------------------------------------------------ 序列化与脏状态对比
function reconPayload() {
  return {
    enabled: !!reconForm.enabled,
    mode: reconForm.mode,
    weekdays: [...reconForm.weekdays].sort((a, b) => a - b),
    window_enabled: !!reconForm.window_enabled,
    window_start: (reconForm.window_start || '').trim(),
    window_end: (reconForm.window_end || '').trim(),
    outside_window_policy: reconForm.outside_window_policy,
    schedule_type: reconForm.schedule_type,
    daily_times: [...reconForm.daily_times].sort(),
    interval_minutes: Number(reconForm.interval_minutes),
    skip_when_empty: !!reconForm.skip_when_empty,
    only_on_change: !!reconForm.only_on_change,
    scenes: {
      claim: !!reconForm.scenes.claim,
      resolve: !!reconForm.scenes.resolve,
      escalate: !!reconForm.scenes.escalate
    },
    diff_kinds: [...reconForm.diff_kinds],
    recipient_mode: reconForm.recipient_mode,
    claim_roles: [...reconForm.claim_roles],
    claim_user_ids: [...reconForm.claim_user_ids],
    resolve_roles: [...reconForm.resolve_roles],
    resolve_user_ids: [...reconForm.resolve_user_ids],
    extra_user_ids: [...reconForm.extra_user_ids],
    personal_until: reconForm.personal_until || '',
    personal_reason: (reconForm.personal_reason || '').trim(),
    title_prefix: (reconForm.title_prefix || '').trim(),
    btn_text: (reconForm.btn_text || '').trim() || '查看',
    link_path: (reconForm.link_path || '').trim() || '/recon',
    digest_max_items: Number(reconForm.digest_max_items),
    realtime_max_per_run: Number(reconForm.realtime_max_per_run)
  }
}

function digestChannelPayload(f, fallbackPath) {
  return {
    enabled: !!f.enabled,
    mode: f.mode,
    weekdays: [...f.weekdays].sort((a, b) => a - b),
    window_enabled: !!f.window_enabled,
    window_start: (f.window_start || '').trim(),
    window_end: (f.window_end || '').trim(),
    outside_window_policy: f.outside_window_policy,
    schedule_type: f.schedule_type,
    daily_times: [...f.daily_times].sort(),
    interval_minutes: Number(f.interval_minutes),
    skip_when_empty: !!f.skip_when_empty,
    only_on_change: !!f.only_on_change,
    kinds: [...f.kinds],
    include_escalate: !!f.include_escalate,
    extra_user_ids: [...f.extra_user_ids],
    personal_until: f.personal_until || '',
    personal_reason: (f.personal_reason || '').trim(),
    title_prefix: (f.title_prefix || '').trim(),
    btn_text: (f.btn_text || '').trim() || '查看',
    link_path: (f.link_path || '').trim() || fallbackPath,
    digest_max_items: Number(f.digest_max_items),
    realtime_max_per_run: Number(f.realtime_max_per_run)
  }
}

function realtimePayload() {
  return {
    enabled: !!realtimeForm.enabled,
    auto_native_todo_popup: !!realtimeForm.auto_native_todo_popup,
    send_card_after_native_todo: !!realtimeForm.send_card_after_native_todo,
    escalate_enabled: !!realtimeForm.escalate_enabled,
    kinds: { ...realtimeForm.kinds }
  }
}

function noticesPayload() {
  return {
    enabled: !!noticesForm.enabled,
    subtypes: { ...noticesForm.subtypes }
  }
}

function opsPayload() {
  return {
    enabled: !!opsForm.enabled,
    kinds: [...opsForm.kinds],
    include_escalate: !!opsForm.include_escalate,
    weekdays: [...opsForm.weekdays].sort((a, b) => a - b),
    window_enabled: !!opsForm.window_enabled,
    window_start: (opsForm.window_start || '').trim(),
    window_end: (opsForm.window_end || '').trim(),
    outside_window_policy: opsForm.outside_window_policy,
    max_per_run: Number(opsForm.max_per_run),
    title_prefix: (opsForm.title_prefix || '').trim(),
    btn_text: (opsForm.btn_text || '').trim() || '查看'
  }
}

function policyPayload() {
  return {
    realtime_todos: realtimePayload(),
    instant_notices: noticesPayload(),
    erp_alerts: digestChannelPayload(erpForm, '/erp'),
    ledger_alerts: digestChannelPayload(ledgerForm, '/m/todos'),
    ops_alerts: opsPayload()
  }
}

function snapshotCurrent() {
  savedSnapshots.realtime_todos = JSON.stringify(realtimePayload())
  savedSnapshots.instant_notices = JSON.stringify(noticesPayload())
  savedSnapshots.ledger_alerts = JSON.stringify(digestChannelPayload(ledgerForm, '/m/todos'))
  savedSnapshots.recon = JSON.stringify(reconPayload())
  savedSnapshots.erp_alerts = JSON.stringify(digestChannelPayload(erpForm, '/erp'))
  savedSnapshots.ops_alerts = JSON.stringify(opsPayload())
}

const dirtyMap = computed(() => {
  if (!bundle.value) return {}
  return {
    realtime_todos: savedSnapshots.realtime_todos !== JSON.stringify(realtimePayload()),
    instant_notices: savedSnapshots.instant_notices !== JSON.stringify(noticesPayload()),
    ledger_alerts: savedSnapshots.ledger_alerts !== JSON.stringify(digestChannelPayload(ledgerForm, '/m/todos')),
    recon: savedSnapshots.recon !== JSON.stringify(reconPayload()),
    erp_alerts: savedSnapshots.erp_alerts !== JSON.stringify(digestChannelPayload(erpForm, '/erp')),
    ops_alerts: savedSnapshots.ops_alerts !== JSON.stringify(opsPayload())
  }
})
const isDirty = computed(() => Object.values(dirtyMap.value).some(Boolean))

// ------------------------------------------------------------------ 左侧通道导航
const navGroups = computed(() => [
  {
    label: '日常即时推送',
    items: [
      {
        key: 'realtime_todos',
        name: '业务待办',
        dot: realtimeForm.enabled ? 'on' : 'off',
        dirty: dirtyMap.value.realtime_todos,
        meta: !realtimeForm.enabled
          ? '自动卡关闭'
          : `${realtimeForm.auto_native_todo_popup ? '企微原生待办' : '应用消息卡'} · ${draftRealtimeCount.value}/${realtimeOptions.value.length || 9}`,
        badge: compactCount(channels.value.realtime_todos?.open_count),
        badgeTone: 'primary'
      },
      {
        key: 'instant_notices',
        name: '结果与提醒通知',
        dot: noticesForm.enabled ? 'on' : 'off',
        dirty: dirtyMap.value.instant_notices,
        meta: !noticesForm.enabled ? '自动卡关闭' : `应用消息卡 · ${draftNoticeCount.value}/${allNoticeCount.value || 12}`,
        badge: '',
        badgeTone: 'info'
      }
    ]
  },
  {
    label: '批量预警与汇总',
    items: [
      {
        key: 'ledger_alerts',
        name: '台账周期预警',
        dot: ledgerForm.enabled ? 'on' : 'off',
        dirty: dirtyMap.value.ledger_alerts,
        meta: digestNavMeta(ledgerForm),
        badge: compactCount(channels.value.ledger_alerts?.open_count),
        badgeTone: ledgerForm.enabled ? 'primary' : 'info'
      },
      {
        key: 'recon',
        name: '对账差异',
        dot: reconForm.enabled ? 'on' : 'off',
        dirty: dirtyMap.value.recon,
        meta: digestNavMeta(reconForm),
        badge: compactCount(reconStatus.value?.open_diff_stats?.total),
        badgeTone: reconForm.enabled ? 'danger' : 'info'
      },
      {
        key: 'erp_alerts',
        name: 'ERP 单据异常',
        dot: erpForm.enabled ? 'on' : 'off',
        dirty: dirtyMap.value.erp_alerts,
        meta: digestNavMeta(erpForm),
        badge: compactCount(channels.value.erp_alerts?.open_count),
        badgeTone: erpForm.enabled ? 'warn' : 'info'
      }
    ]
  },
  {
    label: '系统运维',
    items: [
      {
        key: 'ops_alerts',
        name: '系统运维告警',
        dot: opsForm.enabled ? 'on' : 'off',
        dirty: dirtyMap.value.ops_alerts,
        meta: opsForm.enabled ? `折叠告警 · ≤${opsForm.max_per_run}张/批` : '自动卡关闭',
        badge: compactCount(channels.value.ops_alerts?.open_count),
        badgeTone: opsForm.enabled ? 'danger' : 'info'
      }
    ]
  }
])

// ------------------------------------------------------------------ 全事件总览
const catalogList = computed(() => (bundle.value?.catalog || []).map(row => {
  const cfg = row.channel === 'recon' ? savedRecon.value : savedPolicy.value[row.channel]
  const count = cfg?.extra_user_ids?.length
  if (!count || (row.channel === 'recon' && reconStatus.value.blocked_scenes?.includes(row.code))) return row
  return { ...row, recipients: row.recipients + '。另配置抄送 ' + count + ' 人' }
}))
const catalogTotal = computed(() => catalogList.value.length)
const catalogEnabledCount = computed(() => catalogList.value.filter(x => x.effective_mode !== 'OFF').length)

const openCountIndex = computed(() => {
  const m = {}
  for (const row of catalogList.value) m[`${row.channel}:${row.code}`] = row.open_count || 0
  return m
})
function openCountOf(ch, code) {
  return openCountIndex.value[`${ch}:${code}`] || 0
}

const filteredCatalog = computed(() => {
  const q = catalogQ.value.trim().toLowerCase()
  return catalogList.value.filter(row => {
    if (catalogChannel.value !== 'ALL' && row.channel !== catalogChannel.value) return false
    if (catalogState.value === 'ON' && row.effective_mode === 'OFF') return false
    if (catalogState.value === 'OFF' && row.effective_mode !== 'OFF') return false
    if (q) {
      const hay = `${row.name} ${row.desc} ${row.recipients} ${row.channel_name}`.toLowerCase()
      if (!hay.includes(q)) return false
    }
    return true
  })
})

function displayChannelName(ch) {
  return {
    realtime_todos: '业务待办',
    instant_notices: '结果与提醒通知',
    ledger_alerts: '台账周期预警',
    recon: '对账差异',
    erp_alerts: 'ERP 单据异常',
    ops_alerts: '系统运维告警'
  }[ch] || ch
}

function cleanEventName(name) {
  return String(name || '').replace(/（[A-Z_]+）$/, '')
}

function modeTagText(mode) {
  return {
    NATIVE_TODO: savedPolicy.value?.realtime_todos?.send_card_after_native_todo ? '原生待办+卡' : '原生待办',
    INSTANT_CARD: '应用消息卡',
    DIGEST: '定时汇总',
    REALTIME: '实时逐条',
    FOLDED_CARD: '折叠告警',
    OFF: '自动卡关闭'
  }[mode] || mode
}

function modeTagType(mode) {
  return {
    NATIVE_TODO: 'primary',
    INSTANT_CARD: 'success',
    DIGEST: 'warning',
    REALTIME: 'warning',
    FOLDED_CARD: 'danger',
    OFF: 'info'
  }[mode] || 'info'
}

function jumpToRowChannel(row) {
  if (row?.channel) activeSection.value = row.channel
}

// ------------------------------------------------------------------ 表单填充与操作
function hydrateAll(data, { takeSnapshot = false } = {}) {
  const policy = JSON.parse(JSON.stringify(data.policy))
  Object.assign(reconForm, JSON.parse(JSON.stringify(data.recon.config)))
  Object.assign(erpForm, policy.erp_alerts)
  Object.assign(ledgerForm, policy.ledger_alerts)
  Object.assign(realtimeForm, policy.realtime_todos)
  Object.assign(noticesForm, policy.instant_notices)
  Object.assign(opsForm, policy.ops_alerts)
  if (takeSnapshot) {
    draftRevision.value = data.revision
    snapshotCurrent()
  }
}

function setAllRealtime(val) {
  for (const item of realtimeOptions.value) realtimeForm.kinds[item.code] = val
}

function setNoticeGroup(list, val) {
  for (const item of list) noticesForm.subtypes[item.code] = val
}

function toggleOpsKind(code) {
  if (!canEdit.value) return
  const cur = opsForm.kinds || []
  opsForm.kinds = cur.includes(code) ? cur.filter(x => x !== code) : [...cur, code]
}

function toggleOpsWeekday(val) {
  if (!canEdit.value) return
  const cur = opsForm.weekdays || []
  opsForm.weekdays = cur.includes(val) ? cur.filter(x => x !== val) : [...cur, val].sort((a, b) => a - b)
}

function discardChanges() {
  if (!bundle.value) return
  hydrateAll(bundle.value, { takeSnapshot: true })
  ElMessage.info('已恢复为上次保存的配置')
}

// ------------------------------------------------------------------ 预览抽屉与发送
function channelConfigFor(ch) {
  // 未编辑时让后端读取当时生效的配置。若核对后其他管理员改动，发送时凭据会失效。
  if (!dirtyMap.value[ch]) return undefined
  if (ch === 'recon') return reconPayload()
  if (ch === 'erp_alerts') return digestChannelPayload(erpForm, '/erp')
  return digestChannelPayload(ledgerForm, '/m/todos')
}

const previewDrawerTitle = computed(() => {
  const lbl = displayChannelName(previewChannel.value)
  return lbl ? `${lbl} · 推送效果预览` : '推送效果预览'
})
const activePreview = computed(() => (previewChannel.value ? previewCache[previewChannel.value] : null))
const previewLoading = computed(() => (previewChannel.value ? !!previewingMap[previewChannel.value] : false))
const previewMatchedCount = computed(() => {
  const pv = activePreview.value
  if (!pv) return 0
  return previewChannel.value === 'recon' ? (pv.matched_diffs ?? 0) : (pv.matched_items ?? 0)
})

async function fetchPreview(ch) {
  previewingMap[ch] = true
  try {
    reviewed.value = false
    previewCache[ch] = null
    previewCache[ch] = await api.post('/api/wecom/card-policy/preview', { channel: ch, config: channelConfigFor(ch) })
  } catch (err) {
    if (!err.status) ElMessage.error('暂时无法生成预览，请检查网络后重试')
    previewCache[ch] = null
  } finally {
    previewingMap[ch] = false
  }
}

async function openPreview(ch) {
  previewChannel.value = ch
  previewDrawerOpen.value = true
  await fetchPreview(ch)
}

async function refreshDrawerPreview() {
  if (previewChannel.value) await fetchPreview(previewChannel.value)
}

async function doSendNowChannel(ch) {
  const label = displayChannelName(ch)
  const pv = activePreview.value
  if (staleDraft.value || !reviewed.value || !pv?.confirm_token || previewLoading.value || sendingMap[ch]) return
  const source = dirtyMap.value[ch] ? '未保存草稿' : '已保存配置'
  const bypass = pv.auto_enabled ? '将跳过排期和仅变化限制。' : '自动推送已关闭，本次仍将真实发送。'
  try {
    await ElMessageBox.confirm(`${bypass}按${source}向 ${pv.recipient_count} 人发送「${label}」汇总，含抄送 ${pv.cc_names.length} 人。发送后无法撤回。`,
      '确认手动发送', { type: 'warning', confirmButtonText: '确认发送', cancelButtonText: '取消' })
  } catch {
    return
  }
  if (!reviewed.value || !previewDrawerOpen.value || activePreview.value !== pv || staleDraft.value || sendingMap[ch]) return
  sendingMap[ch] = true
  try {
    const res = await api.post('/api/wecom/card-policy/send-now', {
      channel: ch, config: channelConfigFor(ch), confirm_manual: true, confirm_token: pv.confirm_token
    })
    const r = res?.result || {}
    if (r.skipped) ElMessage.info(r.skipped)
    else if (r.failed) ElMessage.warning(`发送完成：成功 ${r.sent} 人，失败 ${r.failed} 人`)
    else ElMessage.success(`已向 ${r.sent} 人发送「${label}」汇总卡片`)
    if (res?.status) updateStatus(res.status)
    previewDrawerOpen.value = false
  } catch (err) {
    if (err.status === 409) await fetchPreview(ch)
    if (!err.status) ElMessage.error('未收到发送结果，请核实是否送达后再决定是否重试')
  } finally {
    reviewed.value = false
    sendingMap[ch] = false
  }
}

async function doClearQueue() {
  try {
    await ElMessageBox.confirm(
      `将按已保存策略清理不再符合发送条件的 ${suppressedCount.value} 条待发队列（不影响站内待办与正常推送），是否继续？`,
      '清理积压队列',
      { type: 'warning' }
    )
  } catch {
    return
  }
  clearing.value = true
  try {
    const res = await api.post('/api/wecom/card-policy/clear-queue')
    if (res?.status) updateStatus(res.status)
    const n = res?.cleanup?.cleared || 0
    ElMessage.success(n ? `已清理 ${n} 条历史积压队列` : '当前无待清理的积压队列')
  } catch (err) {
    if (!err.status) ElMessage.error('未收到队列清理结果，请刷新后核对')
  } finally {
    clearing.value = false
  }
}

async function resetDefault() {
  try {
    await ElMessageBox.confirm('将所有通道重置为系统默认策略，核对影响并确认保存后生效。是否继续？', '恢复默认', { type: 'info' })
  } catch {
    return
  }
  const d = bundle.value.defaults
  hydrateAll({ recon: { config: d.recon }, policy: d.policy })
  ElMessage.info(isDirty.value ? '已填入系统默认值，请核对保存影响' : '已是系统默认策略')
}

function draftBody() {
  return { revision: draftRevision.value, recon: reconPayload(), policy: policyPayload() }
}

const changes = computed(() => {
  if (!impactDraft.value) return []
  const current = impactDraft.value
  const channels = { ...current.policy, recon: current.recon }
  return Object.entries(channels).filter(([key]) => dirtyMap.value[key]).map(([key, cfg]) => ({
    key, label: displayChannelName(key),
    parts: describeChanges(JSON.parse(savedSnapshots[key]), cfg, bundle.value, users.value)
  }))
})

async function reviewSave() {
  if (!isDirty.value || staleDraft.value) return
  checking.value = true
  try {
    const draft = draftBody()
    const result = await api.post('/api/wecom/card-policy/save-impact', draft)
    if (JSON.stringify(draft) !== JSON.stringify(draftBody())) {
      ElMessage.warning('表单已有变化，请重新核对保存影响')
      return
    }
    impactDraft.value = draft
    saveImpact.value = result
    impactOpen.value = true
  } catch (err) {
    if (err.status === 409) await load()
    if (!err.status) ElMessage.error('暂时无法核对保存影响，请检查网络后重试')
  } finally {
    checking.value = false
  }
}

async function saveAll() {
  if (staleDraft.value || saving.value || !impactDraft.value) return
  if (JSON.stringify(impactDraft.value) !== JSON.stringify(draftBody())) {
    impactOpen.value = false
    ElMessage.warning('表单已有变化，请重新核对保存影响')
    return
  }
  saving.value = true
  try {
    const res = await api.put('/api/wecom/card-policy', impactDraft.value)
    impactOpen.value = false
    bundle.value = res
    hydrateAll(res, { takeSnapshot: true })
    const cleared = res?.cleanup?.cleared || 0
    ElMessage.success(cleared ? `配置已保存（同时清理了 ${cleared} 条历史积压队列）` : '配置已保存并生效')
  } catch (err) {
    if (err.status === 409) {
      impactOpen.value = false
      await load()
    }
    if (!err.status) ElMessage.error('未收到保存结果，请刷新后核对生效策略')
  } finally {
    saving.value = false
  }
}

async function load() {
  const [st, us] = await Promise.all([
    api.get('/api/wecom/card-policy'),
    api.get('/api/users', { silent: true }).catch(() => [])
  ])
  users.value = us || []
  updateStatus(st)
}

function updateStatus(st) {
  const keep = isDirty.value
  bundle.value = st
  if (!keep) hydrateAll(st, { takeSnapshot: true })
}

// 其他管理员改过策略时，当前草稿退回原值后应直接显示新的已保存配置。
watch(isDirty, dirty => {
  if (!dirty && bundle.value && draftRevision.value !== bundle.value.revision) {
    hydrateAll(bundle.value, { takeSnapshot: true })
  }
})
onDeactivated(() => {
  impactOpen.value = false
  previewDrawerOpen.value = false
  reviewed.value = false
})
useRefresh(load)
</script>

<style scoped>
.push-page { min-width: 0; }
.catalog-guide { padding: 12px 16px; display: flex; align-items: center; gap: 8px 14px; flex-wrap: wrap; font-size: 13px; }
.impact-intro, .cc-summary { margin-bottom: 12px; overflow-wrap: anywhere; }
.impact-item { margin-top: 14px; }
.impact-row { display: grid; grid-template-columns: 1fr 1fr 1.1fr; gap: 10px; padding: 8px 0; border-bottom: 1px solid var(--line); overflow-wrap: anywhere; }
.impact-row strong { color: var(--brand); }
.impact-note, .native-note { color: #854d0e; background: #fffbeb; padding: 10px; border-radius: 8px; margin: 10px 0 14px; font-size: 13px; line-height: 1.6; }
.pv-check { text-align: left; margin-bottom: 10px; }
.pv-check :deep(.el-checkbox) { height: auto; }
.pv-check :deep(.el-checkbox__label) { white-space: normal; }
.pv-wrap :deep(.el-alert) { margin-bottom: 10px; }

/* ---- 顶栏速查按钮与弹窗 ---- */
.guide-trigger {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 3px 10px;
  border-radius: 999px;
  border: 1px solid #d5e4fa;
  background: var(--brand-soft);
  color: var(--brand);
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
  outline: none;
  transition: background 0.14s, border-color 0.14s;
}
.guide-trigger:hover { background: #e1eeff; border-color: #b4d0fa; }
.guide-trigger:focus-visible,
.pnav-item:focus-visible,
.delivery-card:focus-visible,
.week-pill:focus-visible,
.adv-toggle:focus-visible { outline: 2px solid var(--brand); outline-offset: 1px; }

.head-dirty {
  display: inline-flex; align-items: center; height: 22px; padding: 0 8px;
  border-radius: 999px; font-size: 11.5px; font-weight: 600;
  background: #fef3c7; color: var(--warn);
}

.pg-wrap { display: flex; flex-direction: column; gap: 10px; }
.pg-head { display: flex; flex-direction: column; gap: 3px; padding-bottom: 8px; border-bottom: 1px solid var(--line-soft); }
.pg-head b { font-size: 14px; color: var(--ink); }
.pg-list { display: flex; flex-direction: column; gap: 8px; }
.pg-item { padding: 9px 11px; border-radius: 8px; background: var(--surface-sub); border: 1px solid var(--line-soft); }
.pg-top { display: flex; align-items: center; gap: 8px; font-size: 13px; color: var(--ink); }
.pg-badge { font-size: 11px; font-weight: 700; padding: 1px 7px; border-radius: 5px; flex-shrink: 0; }
.pg-badge.tone-primary { background: #e8f1ff; color: var(--brand); }
.pg-badge.tone-warn { background: #fef3c7; color: var(--warn); }
.pg-badge.tone-ok { background: #e7f6ee; color: var(--ok); }
.pg-desc { font-size: 12px; color: var(--ink2); margin-top: 5px; line-height: 1.5; }

/* ---- 环境提示条 ---- */
.env-strip {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin-bottom: 12px;
}
.env-row {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 12px;
  border-radius: 8px;
  font-size: 12.5px;
  line-height: 1.45;
}
.env-row.warn { background: #fffbeb; border: 1px solid #fde68a; color: #92400e; }
.env-row.info { background: #f0f6ff; border: 1px solid #cfe2fc; color: #1e40af; }

/* ---- 主从双栏骨架 ---- */
.push-shell {
  display: grid;
  grid-template-columns: 232px minmax(0, 1fr);
  gap: 14px;
  align-items: start;
}

.push-nav {
  background: var(--surface);
  border: 1px solid var(--line);
  border-radius: var(--radius);
  padding: 10px 8px;
  position: sticky;
  top: 0;
}
.pnav-group { margin-bottom: 10px; }
.pnav-group:last-of-type { margin-bottom: 4px; }
.pnav-group-label {
  font-size: 11px;
  font-weight: 600;
  color: var(--ink3);
  padding: 4px 10px 5px;
  letter-spacing: 0.2px;
}
.pnav-item {
  width: 100%;
  display: flex;
  flex-direction: column;
  gap: 3px;
  padding: 9px 10px;
  border: 0;
  border-radius: 8px;
  background: transparent;
  text-align: left;
  cursor: pointer;
  outline: none;
  transition: background 0.14s, color 0.14s;
}
.pnav-item:hover { background: var(--surface-sub); }
.pnav-item.active {
  background: var(--brand-soft);
  box-shadow: inset 3px 0 0 var(--brand);
}
.pnav-top { display: flex; align-items: center; gap: 7px; min-width: 0; }
.pnav-dot { width: 7px; height: 7px; border-radius: 50%; flex-shrink: 0; }
.pnav-dot.on { background: var(--ok); }
.pnav-dot.off { background: #cbd5e1; }
.pnav-ic { color: var(--ink2); flex-shrink: 0; }
.pnav-item.active .pnav-ic { color: var(--brand); }
.pnav-name {
  font-size: 13.5px;
  font-weight: 600;
  color: var(--ink);
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.pnav-item.active .pnav-name { color: var(--brand); }
.pnav-dirty { width: 6px; height: 6px; border-radius: 50%; background: #f59e0b; flex-shrink: 0; }
.pnav-badge {
  font-size: 11px;
  font-weight: 600;
  padding: 0 6px;
  height: 18px;
  line-height: 18px;
  border-radius: 9px;
  font-variant-numeric: tabular-nums;
  flex-shrink: 0;
}
.pnav-badge.primary { background: #e8f1ff; color: var(--brand); }
.pnav-badge.warn { background: #fef3c7; color: var(--warn); }
.pnav-badge.danger { background: #fee2e2; color: var(--bad); }
.pnav-badge.info { background: #f1f5f9; color: var(--ink2); }
.pnav-meta {
  font-size: 11.5px;
  color: var(--ink2);
  padding-left: 14px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.pnav-overview .pnav-meta { padding-left: 21px; }
.pnav-divider { height: 1px; background: var(--line-soft); margin: 8px 6px; }
.pnav-foot {
  margin-top: 8px;
  padding: 8px 10px 2px;
  border-top: 1px solid var(--line-soft);
  font-size: 11px;
  color: var(--ink3);
  line-height: 1.45;
}

.push-main { min-width: 0; }
.sec-stack { display: flex; flex-direction: column; gap: 12px; }
.sec-stack > .card,
.sec-stack > .filter-bar,
.sec-stack > .table-card { margin-bottom: 0; }

/* ---- 通用卡片头与开关 ---- */
.head-card { padding: 16px 18px; }
.hc-row { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px 16px; }
.hc-info { min-width: 0; flex: 1; }
.hc-title-line { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.hc-title-line h3 { margin: 0; font-size: 16px; font-weight: 700; color: var(--ink); }
.hc-sub { margin: 4px 0 0; font-size: 12.5px; color: var(--ink2); line-height: 1.45; }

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

/* ---- 业务待办：推送方式二选一 ---- */
.block-label { font-size: 12.5px; font-weight: 600; color: #475569; margin-bottom: 8px; }
.delivery-cards {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}
.delivery-card {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 5px;
  padding: 12px 14px;
  border-radius: 9px;
  border: 1px solid var(--line);
  background: var(--surface);
  text-align: left;
  cursor: pointer;
  outline: none;
  transition: border-color 0.14s, background 0.14s, box-shadow 0.14s;
}
.delivery-card:hover:not(:disabled) { border-color: #aac7ef; background: #fafcff; }
.delivery-card.active {
  border-color: var(--brand);
  background: var(--brand-soft);
  box-shadow: 0 0 0 1px rgba(27, 101, 212, 0.12);
}
.delivery-card:disabled { opacity: 0.65; cursor: not-allowed; }
.dc-top { display: flex; align-items: center; gap: 7px; font-size: 13.5px; color: var(--ink); flex-wrap: wrap; }
.dc-radio {
  width: 14px; height: 14px; border-radius: 50%; flex-shrink: 0;
  border: 1.5px solid #cbd5e1; background: #fff; position: relative;
}
.delivery-card.active .dc-radio { border-color: var(--brand); }
.delivery-card.active .dc-radio::after {
  content: ''; position: absolute; inset: 3px; border-radius: 50%; background: var(--brand);
}
.dc-tag {
  font-size: 11px; font-weight: 600; padding: 1px 6px; border-radius: 4px;
  background: #f1f5f9; color: var(--ink2);
}
.dc-tag.rec { background: #dbeafe; color: var(--brand); }
.dc-desc { font-size: 12px; color: var(--ink2); line-height: 1.5; padding-left: 21px; }

.sub-opt-box {
  margin-top: 10px;
  padding: 9px 12px;
  border-radius: 8px;
  background: var(--surface-sub);
  border: 1px solid var(--line-soft);
}
.sub-opt-box :deep(.el-checkbox) { height: auto; align-items: flex-start; }
.sub-opt-box :deep(.el-checkbox__label) { white-space: normal; line-height: 1.45; font-size: 12.5px; color: var(--ink); }

.inline-switch-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-top: 12px;
  padding-top: 12px;
  border-top: 1px solid var(--line-soft);
}
.isr-title { font-size: 13px; font-weight: 600; color: var(--ink); }
.isr-desc { font-size: 12px; color: var(--ink2); margin-top: 2px; }

/* ---- 关闭状态卡 ---- */
.off-card { padding: 20px 18px; }
.off-body { display: flex; align-items: center; gap: 14px; flex-wrap: wrap; }
.off-ic {
  width: 40px; height: 40px; border-radius: 10px; flex-shrink: 0;
  background: #f1f5f9; color: var(--ink2); display: grid; place-items: center;
}
.off-text { flex: 1; min-width: 200px; }
.off-title { font-size: 14px; font-weight: 600; color: var(--ink); }
.off-desc { font-size: 12.5px; color: var(--ink2); margin-top: 3px; line-height: 1.5; }

/* ---- 开关网格列表 ---- */
.list-card { padding: 16px 18px; }
.lc-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
  padding-bottom: 10px;
  margin-bottom: 12px;
  border-bottom: 1px solid var(--line-soft);
}
.lc-head h4 { margin: 0 0 2px; font-size: 14px; font-weight: 700; color: var(--ink); }
.lc-ops { display: flex; align-items: center; gap: 6px; flex-shrink: 0; }

.switch-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}
.sw-row {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 12px;
  border-radius: 8px;
  border: 1px solid var(--line);
  background: var(--surface);
  transition: border-color 0.14s, background 0.14s;
}
.sw-row:hover { border-color: #c2d7f5; }
.sw-row.off { background: var(--surface-sub); opacity: 0.72; }
.sw-body { min-width: 0; flex: 1; }
.sw-top { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.sw-top b { font-size: 13px; color: var(--ink); line-height: 1.35; }
.rec-tag {
  font-size: 11px; color: var(--ink2); background: #f1f5f9;
  padding: 1px 6px; border-radius: 4px; white-space: normal; overflow-wrap: anywhere;
}
.open-tag {
  font-size: 11px; font-weight: 600; color: var(--brand); background: #e8f1ff;
  padding: 1px 6px; border-radius: 4px; font-variant-numeric: tabular-nums;
}
.sw-desc { font-size: 12px; color: var(--ink2); margin-top: 3px; line-height: 1.45; }

/* ---- 系统运维告警 ---- */
.ops-metrics {
  display: flex;
  align-items: stretch;
  margin-top: 14px;
  padding: 10px 14px;
  background: var(--surface-sub);
  border: 1px solid var(--line-soft);
  border-radius: 8px;
}
.om-cell { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 2px; padding: 0 12px; }
.om-cell:first-child { padding-left: 0; }
.om-cell:last-child { padding-right: 0; }
.om-sep { width: 1px; background: var(--line); }
.om-cell .mk { font-size: 11.5px; color: var(--ink2); }
.om-cell .mv { font-size: 14.5px; font-weight: 700; color: var(--ink); }
.om-cell .mv.ok { color: var(--ok); }
.om-cell .mv.bad { color: var(--bad); }

.ops-form > :deep(.el-form-item:last-child) { margin-bottom: 0; }
.ops-form :deep(.el-form-item__label) { color: #475569; font-weight: 500; }
.ops-kind-list { display: flex; flex-direction: column; gap: 8px; width: 100%; font-size: 13px; line-height: 1.45; }
.ops-kind-item {
  display: flex; flex-direction: column; gap: 4px;
  padding: 9px 12px; border-radius: 8px; border: 1px solid var(--line); background: var(--surface);
  cursor: pointer; user-select: none; transition: border-color 0.14s, background 0.14s;
}
.ops-kind-item.disabled { opacity: 0.7; cursor: not-allowed; }
.ops-kind-item:hover:not(.disabled) { border-color: #b7d2fa; }
.ops-kind-item.checked { background: #f8fbff; border-color: #c5dbf8; }
.ok-top { display: flex; align-items: center; justify-content: space-between; gap: 8px; line-height: 1.4; }
.ok-top :deep(.el-checkbox) { height: auto; margin-right: 0; align-items: center; }
.ok-top :deep(.el-checkbox__label) { font-weight: 600; font-size: 13px; color: var(--ink); line-height: 1.35; }
.ok-desc { font-size: 12px; color: var(--ink2); padding-left: 22px; line-height: 1.45; }

.inline-row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.week-pills { display: inline-flex; gap: 4px; flex-wrap: wrap; }
.week-pill {
  width: 30px; height: 26px; border-radius: 6px; border: 1px solid var(--line);
  background: var(--surface); color: var(--ink2); font-size: 12px; font-weight: 600; cursor: pointer; outline: none;
}
.week-pill.on { background: var(--brand); border-color: var(--brand); color: #fff; }
.week-pill:disabled { opacity: 0.6; cursor: not-allowed; }

.adv-card { padding: 0; overflow: hidden; }
.adv-toggle {
  width: 100%; display: flex; align-items: center; justify-content: space-between; gap: 12px;
  padding: 12px 18px; border: 0; background: transparent; cursor: pointer; outline: none; text-align: left;
}
.adv-toggle:hover { background: var(--surface-sub); }
.adv-left { display: flex; align-items: center; gap: 8px; min-width: 0; flex: 1; }
.adv-left b { font-size: 13.5px; color: var(--ink); flex-shrink: 0; }
.adv-arrow { color: var(--ink2); transition: transform 0.16s; flex-shrink: 0; }
.adv-arrow.open { transform: rotate(90deg); color: var(--brand); }
.adv-summary { font-size: 12px; color: var(--ink2); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.adv-action { font-size: 12px; color: var(--brand); font-weight: 500; flex-shrink: 0; }
.adv-body { padding: 14px 18px 16px; border-top: 1px solid var(--line-soft); background: #fcfdff; }
.ops-adv-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px 18px; align-items: start; }
.ops-adv-grid :deep(.el-form-item) { margin-top: 0 !important; margin-bottom: 0 !important; }

.ch-tag { font-size: 12px; color: #475569; font-weight: 500; }
.nowrap-tag { white-space: nowrap; }

/* ---- 预览抽屉 ---- */
.pv-wrap { min-height: 200px; }
.pv-sub-bar {
  display: flex; align-items: center; justify-content: space-between; gap: 8px;
  margin-bottom: 12px;
}
.pv-stats {
  display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px;
  margin-bottom: 12px;
}
.pv-st {
  background: var(--surface-sub); border: 1px solid var(--line-soft); border-radius: 8px;
  padding: 8px 10px; display: flex; flex-direction: column; gap: 2px;
}
.pv-st .k { font-size: 11.5px; color: var(--ink2); }
.pv-st .v { font-size: 18px; font-weight: 700; color: var(--ink); }
.pv-st .v.b { color: var(--brand); }

.wx-list { display: flex; flex-direction: column; gap: 12px; }
.wx-item { display: flex; flex-direction: column; gap: 5px; }
.wx-recip { display: flex; align-items: center; justify-content: space-between; font-size: 12px; color: var(--ink2); }
.wx-recip b { color: var(--ink); }
.wx-bubble {
  border: 1px solid #dbe4f0;
  border-radius: 10px;
  padding: 13px 14px;
  background: #ffffff;
  box-shadow: 0 1px 3px rgba(15, 23, 42, 0.04);
}
.wx-title { font-size: 14px; font-weight: 700; color: var(--ink); line-height: 1.4; margin-bottom: 6px; }
.wx-desc {
  font-size: 12.5px; color: #475569; white-space: pre-wrap; word-break: break-word; line-height: 1.6;
}
.wx-foot {
  display: flex; align-items: center; justify-content: space-between; gap: 8px;
  margin-top: 10px; padding-top: 8px; border-top: 1px solid var(--line-soft); font-size: 12px;
}
.wx-url { color: var(--ink3); font-size: 11px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.wx-btn { color: var(--brand); font-weight: 600; flex-shrink: 0; }
.pv-footer { display: flex; justify-content: flex-end; gap: 8px; }

/* ---- 响应式适配 ---- */
@media (max-width: 900px) {
  .push-shell { grid-template-columns: 1fr; }
  .push-nav {
    position: static;
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(156px, 1fr));
    gap: 6px;
    padding: 8px;
  }
  .pnav-group { display: contents; }
  .pnav-group-label, .pnav-divider, .pnav-foot { display: none; }
  .pnav-item { width: auto; padding: 8px 10px; border: 1px solid var(--line-soft); }
  .pnav-item.active { box-shadow: none; border-color: var(--brand); }
}

@media (max-width: 780px) {
  .pnav-top, .ok-top { flex-wrap: wrap; }
  .pnav-name { flex-basis: auto; font-size: 12px; }
  .pnav-meta { white-space: normal; }
  .ops-form :deep(.el-form-item) { flex-direction: column; align-items: stretch; }
  .ops-form :deep(.el-form-item__label) { width: auto !important; justify-content: flex-start; }
  .ops-form :deep(.el-checkbox) { height: auto; white-space: normal; }
  .ops-form :deep(.el-checkbox__label) { white-space: normal; }
  .wx-recip { gap: 6px; overflow-wrap: anywhere; flex-wrap: wrap; }
  .delivery-cards, .switch-grid, .ops-adv-grid { grid-template-columns: 1fr; }
  .ops-metrics { flex-direction: column; gap: 8px; }
  .om-cell { padding: 0; }
  .om-sep { width: 100%; height: 1px; }
}
</style>

<style>
.push-guide-pop.el-popover.el-popper {
  background: #ffffff !important;
  border: 1px solid #dbe4f0 !important;
  border-radius: 10px !important;
  padding: 14px 16px !important;
  box-shadow: 0 12px 32px rgba(15, 23, 42, 0.14) !important;
}
</style>
