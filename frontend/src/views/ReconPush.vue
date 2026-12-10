<template>
  <div>
    <div class="page-head">
      <h2>消息卡</h2>
      <span class="sub">统一管理企业微信消息卡与待办推送策略：按通道分别控制开关、定时汇总、发送时段与防刷屏（不影响站内待办流转）</span>
      <span class="grow" />
      <el-button
        v-if="canEdit && suppressedCount > 0"
        type="danger"
        plain
        :loading="clearing"
        @click="doClearQueue"
      >
        <el-icon><Delete /></el-icon>清理积压队列（{{ suppressedCount }}）
      </el-button>
      <el-button v-if="canEdit" @click="resetDefault">恢复默认</el-button>
      <el-button v-if="canEdit" type="primary" :loading="saving" @click="saveAll">
        <el-icon><Check /></el-icon>保存全部配置
      </el-button>
    </div>

    <el-alert
      v-if="bundle && !bundle.configured"
      type="warning"
      :closable="false"
      style="margin-bottom: 12px"
      title="当前未配置企业微信应用参数（.env 缺 WECOM_CORP_ID / WECOM_AGENT_ID / WECOM_SECRET），配置可先保存，配齐企微后自动生效。"
    />
    <el-alert
      v-else-if="bundle && !bundle.public_url_configured"
      type="warning"
      :closable="false"
      style="margin-bottom: 12px"
      title="当前未配置 RMLM_PUBLIC_URL，消息卡片的跳转链接可能无法在企业微信内打开。"
    />
    <el-alert
      v-if="bundle && !bundle.scheduler"
      type="info"
      :closable="false"
      style="margin-bottom: 12px"
      title="后台定时任务未启动（.env RMLM_SCHEDULER=0），定时汇总和时段外顺延补发不会自动触发。"
    />
    <el-alert
      v-if="suppressedCount > 0"
      type="warning"
      :closable="false"
      style="margin-bottom: 12px"
      :title="`检测到 ${suppressedCount} 条属于已关闭或定时汇总通道的历史待发消息卡队列，点击右上角「清理积压队列」或「保存全部配置」即可立即清空。`"
    />

    <!-- 顶部 4 通道总览卡片（点击切换对应页签） -->
    <div v-if="bundle" class="kpis rcp-kpis">
      <div class="kpi rcp-kpi-btn" :class="{ active: activeTab === 'erp_alerts', ok: savedPolicy?.erp_alerts?.enabled }" @click="switchTab('erp_alerts')">
        <div class="l">ERP 单据异常（补登 / 反审核 / 关账）</div>
        <div class="v" style="font-size: 18px">{{ digestSummary(savedPolicy?.erp_alerts) }}</div>
        <div class="s">
          站内未处理 {{ channels.erp_alerts?.open_count ?? 0 }} 条 · 队列 {{ (channels.erp_alerts?.pending_count || 0) + (channels.erp_alerts?.wait_count || 0) }} 条
        </div>
      </div>

      <div class="kpi rcp-kpi-btn" :class="{ active: activeTab === 'recon', ok: savedRecon?.enabled }" @click="switchTab('recon')">
        <div class="l">对账差异（认领 / 关闭 / 升级）</div>
        <div class="v" style="font-size: 18px">{{ digestSummary(savedRecon) }}</div>
        <div class="s">
          未平差异 {{ reconStatus?.open_diff_stats?.total ?? 0 }} 条（认领 {{ reconStatus?.open_diff_stats?.claim ?? 0 }} / 关闭 {{ reconStatus?.open_diff_stats?.resolve ?? 0 }}）
        </div>
      </div>

      <div class="kpi rcp-kpi-btn" :class="{ active: activeTab === 'ledger_alerts', ok: savedPolicy?.ledger_alerts?.enabled }" @click="switchTab('ledger_alerts')">
        <div class="l">台账周期预警（超期 / 结项 / 季审 / 离职）</div>
        <div class="v" style="font-size: 18px">{{ digestSummary(savedPolicy?.ledger_alerts) }}</div>
        <div class="s">
          站内未处理 {{ channels.ledger_alerts?.open_count ?? 0 }} 条 · {{ savedPolicy?.ledger_alerts?.enabled && channels.ledger_alerts?.next_run_at ? `下次 ${channels.ledger_alerts.next_run_at.slice(5)}` : '仅站内留存' }}
        </div>
      </div>

      <div class="kpi rcp-kpi-btn b" :class="{ active: activeTab === 'realtime_notices' || activeTab === 'ops_catalog' }" @click="switchTab('realtime_notices')">
        <div class="l">实时待办 · 即时通知 · 运维告警</div>
        <div class="v" style="font-size: 18px">
          待办 {{ enabledRealtimeCount }}/{{ realtimeOptions.length }} · 通知 {{ enabledNoticeCount }}/{{ allNoticeCount }}
        </div>
        <div class="s">
          运维告警：{{ savedPolicy?.ops_alerts?.enabled ? `已开启（≤${savedPolicy.ops_alerts.max_per_run}张/批）` : '已关闭' }} · 待发 {{ totalPendingCount }} 条
        </div>
      </div>
    </div>

    <el-tabs v-model="activeTab" class="rcp-tabs" @tab-change="onTabChange">
      <!-- ==================== Tab 1: ERP 单据异常 ==================== -->
      <el-tab-pane name="erp_alerts">
        <template #label>
          <span>ERP 单据异常</span>
          <el-tag v-if="channels.erp_alerts?.open_count" size="small" :type="savedPolicy?.erp_alerts?.enabled ? 'warning' : 'info'" style="margin-left: 6px">
            {{ channels.erp_alerts.open_count }}
          </el-tag>
        </template>
        <CardDigestPanel
          :form="erpForm"
          :saved-config="savedPolicy?.erp_alerts"
          :runtime="channels.erp_alerts"
          :preview="erpPreview"
          preview-title="ERP 异常汇总卡片预览"
          switch-hint="默认关闭，彻底避免金蝶同步历史未绑定单据刷屏；开启后推荐按工作日定时汇总发送"
          :kind-options="erpKindOptions"
          :weekday-options="weekdayOptions"
          :interval-options="intervalOptions"
          :link-presets="erpLinkPresets"
          :users="users"
          :configured="!!bundle?.configured"
          :can-edit="canEdit"
          :previewing="previewingMap.erp_alerts"
          :sending="sendingMap.erp_alerts"
          @preview="doPreviewChannel('erp_alerts')"
          @send-now="doSendNowChannel('erp_alerts')"
        />
      </el-tab-pane>

      <!-- ==================== Tab 2: 对账差异 ==================== -->
      <el-tab-pane name="recon">
        <template #label>
          <span>对账差异</span>
          <el-tag v-if="reconStatus?.open_diff_stats?.total" size="small" :type="savedRecon?.enabled ? 'danger' : 'info'" style="margin-left: 6px">
            {{ reconStatus.open_diff_stats.total }}
          </el-tag>
        </template>

        <div v-if="reconStatus" class="cdp-bar">
          <div class="cdp-stat">
            <span class="l">当前状态</span>
            <b :class="savedRecon?.enabled ? 'ok' : ''">{{ digestSummary(savedRecon) }}</b>
            <span class="muted">
              <template v-if="savedRecon?.enabled && savedRecon.mode === 'digest'">{{ savedReconScheduleText }}</template>
              <template v-else-if="savedRecon?.enabled">{{ savedReconWindowText }}（当前{{ reconStatus.in_window_now ? '在时段内' : '在时段外' }}）</template>
              <template v-else>仅保留站内待办，不发送企微消息卡</template>
            </span>
          </div>
          <div class="cdp-stat">
            <span class="l">当前未平差异</span>
            <b :class="reconStatus.open_diff_stats?.total ? 'bad' : 'ok'">{{ reconStatus.open_diff_stats?.total ?? 0 }} 条</b>
            <span class="muted">待认领 {{ reconStatus.open_diff_stats?.claim ?? 0 }} 条 · 待关闭 {{ reconStatus.open_diff_stats?.resolve ?? 0 }} 条</span>
          </div>
          <div class="cdp-stat">
            <span class="l">{{ savedRecon?.mode === 'realtime' ? '时段外待顺延' : '下次定时汇总' }}</span>
            <b>
              <template v-if="savedRecon?.mode === 'realtime'">{{ reconStatus.pending_wait_count ?? 0 }} 条</template>
              <template v-else>{{ savedRecon?.enabled && reconStatus.next_run_at ? reconStatus.next_run_at.slice(5) : '—' }}</template>
            </b>
            <span class="muted">
              <template v-if="reconStatus.last_result?.skipped">上次：{{ reconStatus.last_result.skipped }}</template>
              <template v-else-if="reconStatus.last_run_at">上次汇总：{{ reconStatus.last_run_at.slice(5, 16) }}</template>
              <template v-else>尚未执行过汇总推送</template>
            </span>
          </div>
          <div class="cdp-act">
            <el-button v-if="canEdit" type="warning" plain size="small" :disabled="!bundle?.configured" :loading="sendingMap.recon" @click="doSendNowChannel('recon')">
              <el-icon><Promotion /></el-icon>立即发送一次汇总
            </el-button>
          </div>
        </div>

        <div class="rcp-grid">
          <div class="rcp-left">
            <div class="card">
              <h3>一、开关与时间配置</h3>
              <el-form label-width="120px" size="small">
                <el-form-item label="对账消息卡开关">
                  <div class="rcp-inline">
                    <el-switch v-model="reconForm.enabled" active-text="开启" inactive-text="关闭" />
                    <span class="muted">关闭后站内待办与对账认领/关闭流程照常，仅不发企微消息卡</span>
                  </div>
                </el-form-item>

                <el-form-item label="推送模式">
                  <el-radio-group v-model="reconForm.mode">
                    <el-radio-button value="digest">定时汇总推送（推荐，防刷屏）</el-radio-button>
                    <el-radio-button value="realtime">实时逐条推送</el-radio-button>
                  </el-radio-group>
                </el-form-item>

                <el-form-item label="生效星期" required>
                  <div class="rcp-inline">
                    <el-checkbox-group v-model="reconForm.weekdays">
                      <el-checkbox-button v-for="w in weekdayOptions" :key="w.value" :value="w.value">{{ w.label }}</el-checkbox-button>
                    </el-checkbox-group>
                    <el-button link type="primary" @click="reconForm.weekdays = [1, 2, 3, 4, 5]">工作日</el-button>
                    <el-button link type="primary" @click="reconForm.weekdays = [1, 2, 3, 4, 5, 6, 7]">每天</el-button>
                  </div>
                </el-form-item>

                <template v-if="reconForm.mode === 'digest'">
                  <el-form-item label="定时方式">
                    <el-radio-group v-model="reconForm.schedule_type">
                      <el-radio-button value="daily_times">每天固定时间点</el-radio-button>
                      <el-radio-button value="interval">按固定间隔</el-radio-button>
                    </el-radio-group>
                  </el-form-item>

                  <el-form-item v-if="reconForm.schedule_type === 'daily_times'" label="发送时间点" required>
                    <div class="rcp-times">
                      <div class="rcp-tags">
                        <el-tag v-for="t in reconForm.daily_times" :key="t" closable size="default" @close="removeReconTime(t)">{{ t }}</el-tag>
                        <span v-if="!reconForm.daily_times.length" class="muted">请至少添加一个时间点</span>
                      </div>
                      <div class="rcp-inline" style="margin-top: 8px">
                        <el-time-select v-model="newReconTime" start="00:00" step="00:15" end="23:45" placeholder="选择时间" style="width: 150px" />
                        <el-input v-model="customReconTime" placeholder="或手填 HH:MM" style="width: 120px" @keyup.enter="addReconTime" />
                        <el-button @click="addReconTime">添加时间点</el-button>
                      </div>
                      <div class="muted" style="margin-top: 4px">
                        最多 12 个时间点；调度器每 15 分钟巡检一次，在到达时间点后的首次巡检发出（同一时间点当天不重发）。
                      </div>
                    </div>
                  </el-form-item>

                  <template v-else>
                    <el-form-item label="推送间隔">
                      <el-select v-model="reconForm.interval_minutes" style="width: 200px">
                        <el-option v-for="m in intervalOptions" :key="m" :value="m" :label="`每 ${intervalText(m)}`" />
                      </el-select>
                    </el-form-item>
                    <el-form-item label="限定发送时段">
                      <div class="rcp-inline">
                        <el-switch v-model="reconForm.window_enabled" />
                        <template v-if="reconForm.window_enabled">
                          <el-input v-model="reconForm.window_start" placeholder="09:00" style="width: 90px" />
                          <span>至</span>
                          <el-input v-model="reconForm.window_end" placeholder="18:00" style="width: 90px" />
                          <span class="muted">HH:MM（支持跨夜时段）</span>
                        </template>
                        <span v-else class="muted">生效星期内全天 24 小时均可触发</span>
                      </div>
                    </el-form-item>
                  </template>

                  <el-form-item label="防打扰规则">
                    <div class="rcp-col">
                      <el-checkbox v-model="reconForm.skip_when_empty">无符合条件的未平差异时跳过发送（不发空报）</el-checkbox>
                      <el-checkbox v-model="reconForm.only_on_change">仅当未平差异较上次推送有新增或变化时才发送</el-checkbox>
                    </div>
                  </el-form-item>
                </template>

                <template v-else>
                  <el-form-item label="允许发送时段">
                    <div class="rcp-inline">
                      <el-switch v-model="reconForm.window_enabled" />
                      <template v-if="reconForm.window_enabled">
                        <el-input v-model="reconForm.window_start" placeholder="09:00" style="width: 90px" />
                        <span>至</span>
                        <el-input v-model="reconForm.window_end" placeholder="18:00" style="width: 90px" />
                        <span class="muted">HH:MM（支持跨夜时段）</span>
                      </template>
                      <span v-else class="muted">生效星期内全天实时发送</span>
                    </div>
                  </el-form-item>
                  <el-form-item label="非允许时段处理">
                    <el-radio-group v-model="reconForm.outside_window_policy">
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
                    <el-checkbox v-model="reconForm.scenes.claim">待认领差异（新发现对账差异，提醒对账专员 / 领料专员认领）</el-checkbox>
                    <el-checkbox v-model="reconForm.scenes.resolve">待关闭差异（差异已认领，提醒关账复核员 / 系统管理员复核关闭）</el-checkbox>
                    <el-checkbox v-model="reconForm.scenes.escalate">超时升级与三级挂账（48 小时二级升级、3 天三级挂账督办）</el-checkbox>
                  </div>
                </el-form-item>
                <el-form-item label="差异类型" required>
                  <div style="width: 100%">
                    <div class="rcp-inline" style="margin-bottom: 6px">
                      <el-button link type="primary" @click="reconForm.diff_kinds = diffKindOptions.map(x => x.code)">全选</el-button>
                      <el-button link type="primary" @click="reconForm.diff_kinds = []">清空</el-button>
                    </div>
                    <el-checkbox-group v-model="reconForm.diff_kinds" class="rcp-kind-grid">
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
                  <el-radio-group v-model="reconForm.recipient_mode">
                    <el-radio-button value="default">按系统默认岗位</el-radio-button>
                    <el-radio-button value="custom">自定义岗位 / 指定人员</el-radio-button>
                  </el-radio-group>
                </el-form-item>

                <div v-if="reconForm.recipient_mode === 'default'" class="rcp-hint-box">
                  待认领差异 → <b>对账专员</b>（未配置时兜底领料专员）+ 经手人；待关闭差异 → <b>关账复核员 + 系统管理员</b>（自动避开认领人）；超时升级 → 对应上级 / 管理员。
                </div>

                <template v-else>
                  <el-form-item label="待认领接收岗位">
                    <el-select v-model="reconForm.claim_roles" multiple collapse-tags collapse-tags-tooltip placeholder="选择岗位" style="width: 100%">
                      <el-option v-for="r in roleOptions" :key="r.code" :value="r.code" :label="`${r.name} (${r.code})`" />
                    </el-select>
                  </el-form-item>
                  <el-form-item label="待认领指定人员">
                    <el-select v-model="reconForm.claim_user_ids" multiple filterable collapse-tags collapse-tags-tooltip placeholder="可额外或单独指定人员" style="width: 100%">
                      <el-option v-for="u in users" :key="u.id" :value="u.id" :label="userLabel(u)" />
                    </el-select>
                  </el-form-item>
                  <el-form-item label="待关闭接收岗位">
                    <el-select v-model="reconForm.resolve_roles" multiple collapse-tags collapse-tags-tooltip placeholder="选择岗位" style="width: 100%">
                      <el-option v-for="r in roleOptions" :key="r.code" :value="r.code" :label="`${r.name} (${r.code})`" />
                    </el-select>
                  </el-form-item>
                  <el-form-item label="待关闭指定人员">
                    <el-select v-model="reconForm.resolve_user_ids" multiple filterable collapse-tags collapse-tags-tooltip placeholder="可额外或单独指定人员" style="width: 100%">
                      <el-option v-for="u in users" :key="u.id" :value="u.id" :label="userLabel(u)" />
                    </el-select>
                  </el-form-item>
                </template>

                <el-form-item label="额外抄送人">
                  <el-select v-model="reconForm.extra_user_ids" multiple filterable collapse-tags collapse-tags-tooltip placeholder="可选：追加抄送给指定人员（如主管 / 关账负责人）" style="width: 100%">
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
                      <el-input v-model="reconForm.title_prefix" maxlength="20" show-word-limit placeholder="如 【对账差异】，留空不加" />
                    </el-form-item>
                  </el-col>
                  <el-col :span="10">
                    <el-form-item label="按钮文案" label-width="80px">
                      <el-input v-model="reconForm.btn_text" maxlength="8" placeholder="默认：查看" />
                    </el-form-item>
                  </el-col>
                </el-row>

                <el-form-item label="点击跳转路径">
                  <el-select v-model="reconForm.link_path" filterable allow-create default-first-option placeholder="选择或输入以 / 开头的站内路径" style="width: 100%">
                    <el-option v-for="p in reconLinkPresets" :key="p.value" :value="p.value" :label="p.label" />
                  </el-select>
                </el-form-item>

                <el-row :gutter="12">
                  <el-col :span="12">
                    <el-form-item label="汇总明细上限">
                      <el-input-number v-model="reconForm.digest_max_items" :min="1" :max="20" />
                      <span class="muted" style="margin-left: 6px">条 / 卡</span>
                    </el-form-item>
                  </el-col>
                  <el-col :span="12">
                    <el-form-item label="实时单批上限">
                      <el-input-number v-model="reconForm.realtime_max_per_run" :min="1" :max="100" />
                      <span class="muted" style="margin-left: 6px">张 / 人</span>
                    </el-form-item>
                  </el-col>
                </el-row>
                <div class="muted" style="margin-left: 120px">
                  汇总卡片超出上限时显示「另有 N 条」；实时模式单次差异过多时，超出部分自动折叠为 1 张汇总卡片防刷屏。
                </div>
              </el-form>
            </div>
          </div>

          <div class="rcp-right">
            <div class="card rcp-sticky">
              <div class="rcp-preview-head">
                <h3 style="margin: 0">对账差异汇总卡片预览</h3>
                <el-button size="small" :loading="previewingMap.recon" @click="doPreviewChannel('recon')">
                  <el-icon><Refresh /></el-icon>按当前表单预览
                </el-button>
              </div>
              <div class="muted" style="margin: 6px 0 10px">使用左侧当前表单配置（无需先保存即可预览，不会真实发企微）</div>

              <div v-if="reconPreview">
                <div class="rcp-preview-meta">
                  <span>匹配差异 <b>{{ reconPreview.matched_diffs }}</b> 条（认领 {{ reconPreview.claim_count }} / 关闭 {{ reconPreview.resolve_count }}）</span>
                  <span>升级 <b>{{ reconPreview.escalate_count }}</b> 条</span>
                  <span>预计发卡 <b>{{ reconPreview.recipient_count }}</b> 人</span>
                </div>
                <el-alert v-if="reconPreview.skip_reason" type="info" :closable="false" :title="reconPreview.skip_reason" style="margin-bottom: 10px" />
                <el-alert
                  v-if="reconPreview.unlinked_recipients?.length"
                  type="warning"
                  :closable="false"
                  style="margin-bottom: 10px"
                  :title="`以下 ${reconPreview.unlinked_recipients.length} 人符合规则但未绑企微账号，不会收卡：${reconPreview.unlinked_recipients.map(u => u.user_name).join('、')}`"
                />
                <div v-for="m in reconPreview.messages" :key="m.wecom_userid" class="rcp-wx-card">
                  <div class="rcp-wx-head">
                    <span><b>{{ m.user_name }}</b> <span class="muted">({{ m.wecom_userid }})</span></span>
                    <el-tag size="small" effect="plain">{{ m.diff_count }} 条差异</el-tag>
                  </div>
                  <div class="rcp-wx-title">{{ m.title }}</div>
                  <pre class="rcp-wx-desc">{{ m.description }}</pre>
                  <div class="rcp-wx-foot">
                    <span class="muted mono">{{ m.url || reconForm.link_path }}</span>
                    <span class="rcp-wx-btn">{{ m.btn_text }} &gt;</span>
                  </div>
                </div>
              </div>
              <el-empty v-else description="点击上方「按当前表单预览」查看效果" :image-size="56" />
            </div>
          </div>
        </div>
      </el-tab-pane>

      <!-- ==================== Tab 3: 台账周期预警 ==================== -->
      <el-tab-pane name="ledger_alerts">
        <template #label>
          <span>台账周期预警</span>
          <el-tag v-if="channels.ledger_alerts?.open_count" size="small" :type="savedPolicy?.ledger_alerts?.enabled ? 'primary' : 'info'" style="margin-left: 6px">
            {{ channels.ledger_alerts.open_count }}
          </el-tag>
        </template>
        <CardDigestPanel
          :form="ledgerForm"
          :saved-config="savedPolicy?.ledger_alerts"
          :runtime="channels.ledger_alerts"
          :preview="ledgerPreview"
          preview-title="台账预警汇总卡片预览"
          switch-hint="默认按工作日每日 09:00 每人汇总 1 张卡片，避免项目结项/季初确认时连环弹出多条消息"
          :kind-options="ledgerKindOptions"
          :weekday-options="weekdayOptions"
          :interval-options="intervalOptions"
          :link-presets="ledgerLinkPresets"
          :users="users"
          :configured="!!bundle?.configured"
          :can-edit="canEdit"
          :previewing="previewingMap.ledger_alerts"
          :sending="sendingMap.ledger_alerts"
          @preview="doPreviewChannel('ledger_alerts')"
          @send-now="doSendNowChannel('ledger_alerts')"
        />
      </el-tab-pane>

      <!-- ==================== Tab 4: 实时待办与即时通知 ==================== -->
      <el-tab-pane name="realtime_notices" label="实时待办与即时通知">
        <div class="rcp-two-col">
          <!-- 左：实时业务待办（9 类） -->
          <div class="card">
            <div class="rcp-sec-head">
              <div>
                <h3 style="margin: 0">一、实时业务待办（企微应用消息卡 / 可选原生待办）</h3>
                <div class="muted" style="margin-top: 2px">强时效单据任务：默认后台静默发可点击直达的企微应用消息卡（全程零弹窗）；如需同步写入企微原生「待办」，可勾选下方自动弹窗开关或在「我的待办」手动补推</div>
              </div>
              <el-switch v-model="realtimeForm.enabled" active-text="开启" inactive-text="关闭" />
            </div>

            <div class="rcp-sub-switches">
              <el-checkbox v-model="realtimeForm.auto_native_todo_popup" :disabled="!realtimeForm.enabled">
                在企微客户端提交/审核后，自动弹出企微原生「保存待办」确认框（默认关闭，关闭时全程零弹窗、直接静默发应用消息卡）
              </el-checkbox>
              <el-checkbox v-model="realtimeForm.send_card_after_native_todo" :disabled="!realtimeForm.enabled">
                企微原生「待办」绑定成功后，补发一条可点击直达系统页面的应用消息卡
              </el-checkbox>
              <el-checkbox v-model="realtimeForm.escalate_enabled" :disabled="!realtimeForm.enabled">
                开启超时升级发卡（24h 审核升级、48h 二级升级、3 天三级挂账）
              </el-checkbox>
            </div>

            <div class="rcp-inline" style="margin: 10px 0 8px">
              <el-button link type="primary" :disabled="!realtimeForm.enabled" @click="setAllRealtime(true)">全选</el-button>
              <el-button link type="primary" :disabled="!realtimeForm.enabled" @click="setAllRealtime(false)">清空</el-button>
            </div>

            <div class="rcp-check-list">
              <div v-for="item in realtimeOptions" :key="item.code" class="rcp-check-row" :class="{ muted: !realtimeForm.enabled }">
                <el-switch v-model="realtimeForm.kinds[item.code]" size="small" :disabled="!realtimeForm.enabled" />
                <div class="rcp-check-body">
                  <div class="rcp-check-title">
                    <b>{{ item.name }}</b>
                    <span class="mono muted">{{ item.code }}</span>
                  </div>
                  <div class="muted">{{ item.desc }} · 默认接收：{{ item.recipients }}</div>
                </div>
              </div>
            </div>
          </div>

          <!-- 右：即时业务通知（两档） -->
          <div class="card">
            <div class="rcp-sec-head">
              <div>
                <h3 style="margin: 0">二、即时业务通知（纯消息卡，不进企微原生待办）</h3>
                <div class="muted" style="margin-top: 2px">告知结果或催办，无需对方在待办列表销项；关闭某项后仍保留在站内「我的待办 → 通知」</div>
              </div>
              <el-switch v-model="noticesForm.enabled" active-text="开启" inactive-text="关闭" />
            </div>

            <div class="rcp-group-title">
              <b>重要结果与催办通知（建议保持开启）</b>
              <div class="rcp-inline">
                <el-button link type="primary" :disabled="!noticesForm.enabled" @click="setNoticeGroup(importantNoticeOptions, true)">全开</el-button>
                <el-button link type="primary" :disabled="!noticesForm.enabled" @click="setNoticeGroup(importantNoticeOptions, false)">全关</el-button>
              </div>
            </div>
            <div class="rcp-check-list">
              <div v-for="item in importantNoticeOptions" :key="item.code" class="rcp-check-row" :class="{ muted: !noticesForm.enabled }">
                <el-switch v-model="noticesForm.subtypes[item.code]" size="small" :disabled="!noticesForm.enabled" />
                <div class="rcp-check-body">
                  <div class="rcp-check-title"><b>{{ item.name }}</b></div>
                  <div class="muted">{{ item.desc }} · 接收：{{ item.recipients }}</div>
                </div>
              </div>
            </div>

            <div class="rcp-group-title" style="margin-top: 14px">
              <b>低打扰回执与代操作通知（可一键静音，仅留站内）</b>
              <div class="rcp-inline">
                <el-button link type="primary" :disabled="!noticesForm.enabled" @click="setNoticeGroup(lowNoiseNoticeOptions, true)">全开</el-button>
                <el-button link type="primary" :disabled="!noticesForm.enabled" @click="setNoticeGroup(lowNoiseNoticeOptions, false)">一键静音</el-button>
              </div>
            </div>
            <div class="rcp-check-list">
              <div v-for="item in lowNoiseNoticeOptions" :key="item.code" class="rcp-check-row" :class="{ muted: !noticesForm.enabled }">
                <el-switch v-model="noticesForm.subtypes[item.code]" size="small" :disabled="!noticesForm.enabled" />
                <div class="rcp-check-body">
                  <div class="rcp-check-title"><b>{{ item.name }}</b></div>
                  <div class="muted">{{ item.desc }} · 接收：{{ item.recipients }}</div>
                </div>
              </div>
            </div>
          </div>
        </div>
      </el-tab-pane>

      <!-- ==================== Tab 5: 运维告警与全事件总览 ==================== -->
      <el-tab-pane name="ops_catalog" label="运维告警与全事件总览">
        <div class="card">
          <div class="rcp-sec-head" style="margin-bottom: 12px">
            <div>
              <h3 style="margin: 0">一、系统运维告警（面向系统管理员，默认开启并按人折叠防刷屏）</h3>
              <div class="muted" style="margin-top: 2px">独立于对账和 ERP 业务开关，避免关闭业务刷屏时漏掉系统异常；单批超出上限自动折叠为 1 张汇总告警卡</div>
            </div>
            <el-switch v-model="opsForm.enabled" active-text="开启" inactive-text="关闭" />
          </div>

          <el-form label-width="120px" size="small" :disabled="!opsForm.enabled">
            <el-form-item label="纳入告警类型" required>
              <el-checkbox-group v-model="opsForm.kinds" class="rcp-col">
                <el-checkbox v-for="k in opsKindOptions" :key="k.code" :value="k.code">
                  <b>{{ k.name }}</b> <span class="muted">（{{ k.desc }}）</span>
                </el-checkbox>
              </el-checkbox-group>
            </el-form-item>

            <el-form-item label="超时升级">
              <el-checkbox v-model="opsForm.include_escalate">包含上述告警的 48 小时二级升级与 3 天三级挂账提醒</el-checkbox>
            </el-form-item>

            <el-form-item label="生效星期">
              <div class="rcp-inline">
                <el-checkbox-group v-model="opsForm.weekdays">
                  <el-checkbox-button v-for="w in weekdayOptions" :key="w.value" :value="w.value">{{ w.label }}</el-checkbox-button>
                </el-checkbox-group>
                <el-button link type="primary" @click="opsForm.weekdays = [1, 2, 3, 4, 5]">工作日</el-button>
                <el-button link type="primary" @click="opsForm.weekdays = [1, 2, 3, 4, 5, 6, 7]">每天</el-button>
              </div>
            </el-form-item>

            <el-form-item label="限定发送时段">
              <div class="rcp-inline">
                <el-switch v-model="opsForm.window_enabled" />
                <template v-if="opsForm.window_enabled">
                  <el-input v-model="opsForm.window_start" placeholder="08:00" style="width: 90px" />
                  <span>至</span>
                  <el-input v-model="opsForm.window_end" placeholder="22:00" style="width: 90px" />
                  <el-radio-group v-model="opsForm.outside_window_policy" style="margin-left: 8px">
                    <el-radio value="defer">时段外顺延</el-radio>
                    <el-radio value="skip">时段外跳过</el-radio>
                  </el-radio-group>
                </template>
                <span v-else class="muted">全天 24 小时实时推送告警</span>
              </div>
            </el-form-item>

            <el-row :gutter="12">
              <el-col :span="8">
                <el-form-item label="单批折叠上限">
                  <el-input-number v-model="opsForm.max_per_run" :min="1" :max="50" />
                  <span class="muted" style="margin-left: 6px">张 / 人</span>
                </el-form-item>
              </el-col>
              <el-col :span="9">
                <el-form-item label="标题前缀" label-width="80px">
                  <el-input v-model="opsForm.title_prefix" maxlength="20" placeholder="【系统告警】" />
                </el-form-item>
              </el-col>
              <el-col :span="7">
                <el-form-item label="按钮文案" label-width="80px">
                  <el-input v-model="opsForm.btn_text" maxlength="8" placeholder="查看" />
                </el-form-item>
              </el-col>
            </el-row>
          </el-form>
        </div>

        <div class="card">
          <div class="rcp-sec-head" style="margin-bottom: 10px">
            <div>
              <h3 style="margin: 0">二、全系统消息与待办通道映射总表（当前已保存策略）</h3>
              <div class="muted" style="margin-top: 2px">实时反映全系统每类待办与通知的企微推送策略、站内未处理数及企微待发队列</div>
            </div>
            <el-select v-model="catalogFilter" size="small" style="width: 170px">
              <el-option value="ALL" label="全部通道" />
              <el-option value="erp_alerts" label="ERP 单据异常" />
              <el-option value="recon" label="对账差异" />
              <el-option value="ledger_alerts" label="台账周期预警" />
              <el-option value="realtime_todos" label="实时业务待办" />
              <el-option value="instant_notices" label="即时业务通知" />
              <el-option value="ops_alerts" label="系统运维告警" />
            </el-select>
          </div>

          <el-table :data="filteredCatalog" size="small" border stripe>
            <el-table-column prop="channel_name" label="归属通道" width="135" />
            <el-table-column label="事件名称" min-width="190">
              <template #default="{ row }">
                <b>{{ row.name }}</b>
                <div class="muted mono">{{ row.code }}</div>
              </template>
            </el-table-column>
            <el-table-column prop="desc" label="触发说明" min-width="240" />
            <el-table-column prop="recipients" label="默认接收人" width="160" />
            <el-table-column label="企微策略" width="120" align="center">
              <template #default="{ row }">
                <el-tag size="small" :type="modeTagType(row.effective_mode)">{{ modeTagText(row.effective_mode) }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column prop="open_count" label="站内未处理" width="90" align="right" />
            <el-table-column label="企微队列" width="110" align="right">
              <template #default="{ row }">
                <span v-if="row.pending_count || row.wait_count">
                  待发 {{ row.pending_count }}<template v-if="row.wait_count"> / 顺延 {{ row.wait_count }}</template>
                </span>
                <span v-else class="muted">0</span>
              </template>
            </el-table-column>
          </el-table>
        </div>
      </el-tab-pane>
    </el-tabs>

    <div v-if="bundle?.updated_at" class="muted" style="margin-top: 6px; text-align: right">
      最近保存：{{ bundle.updated_by || '管理员' }} · {{ bundle.updated_at }}
    </div>
  </div>
</template>

<script setup>
import { computed, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api } from '../api'
import { hasPerm } from '../store'
import { useRefresh } from '../useRefresh'
import CardDigestPanel from '../components/CardDigestPanel.vue'

const canEdit = computed(() => hasPerm('sys:sync_settings'))

const DEFAULT_RECON = () => ({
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

const DEFAULT_ERP = () => ({
  enabled: false,
  mode: 'digest',
  weekdays: [1, 2, 3, 4, 5],
  window_enabled: true,
  window_start: '09:00',
  window_end: '18:00',
  outside_window_policy: 'defer',
  schedule_type: 'daily_times',
  daily_times: ['09:00', '14:00'],
  interval_minutes: 120,
  skip_when_empty: true,
  only_on_change: false,
  kinds: ['ERP_UNBOUND', 'ERP_UNPOSTED', 'CLOSE_REMIND'],
  include_escalate: true,
  extra_user_ids: [],
  title_prefix: '【ERP异常】',
  btn_text: '查看',
  link_path: '/erp',
  digest_max_items: 5,
  realtime_max_per_run: 10
})

const DEFAULT_LEDGER = () => ({
  enabled: true,
  mode: 'digest',
  weekdays: [1, 2, 3, 4, 5],
  window_enabled: true,
  window_start: '09:00',
  window_end: '18:00',
  outside_window_policy: 'defer',
  schedule_type: 'daily_times',
  daily_times: ['09:00'],
  interval_minutes: 240,
  skip_when_empty: true,
  only_on_change: false,
  kinds: ['OVERDUE', 'RENEW_REMIND', 'PROJECT_CLOSED', 'LAB_CONCLUSION', 'QCONFIRM', 'UNFREEZE', 'OFFBOARD'],
  include_escalate: true,
  extra_user_ids: [],
  title_prefix: '【台账预警】',
  btn_text: '查看',
  link_path: '/m/todos',
  digest_max_items: 5,
  realtime_max_per_run: 10
})

const DEFAULT_REALTIME = () => ({
  enabled: true,
  auto_native_todo_popup: false,
  send_card_after_native_todo: true,
  escalate_enabled: true,
  kinds: {
    APPROVE: true,
    ISSUE: true,
    SIGN: true,
    TRANSFER_CONFIRM: true,
    TRANSFER_ASSIGN: true,
    RETURN_DOC: true,
    LINE_APPROVE: true,
    REVERSAL_REVIEW: true,
    DICT_APPROVE: true
  }
})

const DEFAULT_NOTICES = () => ({
  enabled: true,
  subtypes: {
    APPROVE_REMIND_4H: true,
    REQ_DECIDE: true,
    REQ_RETURNED: true,
    LINE_UNBIND: true,
    TRANSFER_CHANGE: true,
    LINE_REQ_DECIDE: true,
    FREEZE_STATUS: true,
    REVERSAL_RESULT: true,
    DELEGATE_SET: true,
    PROXY_ACTION: true,
    TRANSFER_ACCEPTED: true,
    QCONFIRM_DONE: true
  }
})

const DEFAULT_OPS = () => ({
  enabled: true,
  kinds: ['LOCKED_LINE', 'SYNC_FAIL', 'JOB_FAIL'],
  include_escalate: true,
  weekdays: [1, 2, 3, 4, 5, 6, 7],
  window_enabled: false,
  window_start: '08:00',
  window_end: '22:00',
  outside_window_policy: 'defer',
  max_per_run: 5,
  title_prefix: '【系统告警】',
  btn_text: '查看'
})

const activeTab = ref('erp_alerts')
const catalogFilter = ref('ALL')
const bundle = ref(null)
const users = ref([])
const saving = ref(false)
const clearing = ref(false)
const newReconTime = ref('09:00')
const customReconTime = ref('')

const reconForm = reactive(DEFAULT_RECON())
const erpForm = reactive(DEFAULT_ERP())
const ledgerForm = reactive(DEFAULT_LEDGER())
const realtimeForm = reactive(DEFAULT_REALTIME())
const noticesForm = reactive(DEFAULT_NOTICES())
const opsForm = reactive(DEFAULT_OPS())

const reconPreview = ref(null)
const erpPreview = ref(null)
const ledgerPreview = ref(null)
const previewingMap = reactive({ recon: false, erp_alerts: false, ledger_alerts: false })
const sendingMap = reactive({ recon: false, erp_alerts: false, ledger_alerts: false })

const reconStatus = computed(() => bundle.value?.recon || null)
const savedRecon = computed(() => reconStatus.value?.config || null)
const savedPolicy = computed(() => bundle.value?.policy || null)
const channels = computed(() => bundle.value?.channels || {})
const suppressedCount = computed(() => bundle.value?.queue_summary?.suppressed_count || 0)
const totalPendingCount = computed(() => bundle.value?.queue_summary?.total_pending || 0)

const weekdayOptions = computed(() => bundle.value?.options?.weekdays || [
  { value: 1, label: '周一' }, { value: 2, label: '周二' }, { value: 3, label: '周三' },
  { value: 4, label: '周四' }, { value: 5, label: '周五' }, { value: 6, label: '周六' }, { value: 7, label: '周日' }
])
const intervalOptions = computed(() => bundle.value?.options?.intervals || [15, 30, 60, 120, 240, 480, 720, 1440])
const diffKindOptions = computed(() => reconStatus.value?.options?.diff_kinds || [])
const roleOptions = computed(() => reconStatus.value?.options?.roles || [])
const reconLinkPresets = computed(() => reconStatus.value?.options?.link_presets || [
  { value: '/recon', label: '对账与关账页（/recon）' },
  { value: '/recon?tab=diffs', label: '对账差异页签（/recon?tab=diffs）' },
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

const enabledRealtimeCount = computed(() => {
  const rt = savedPolicy.value?.realtime_todos
  if (!rt?.enabled) return 0
  return realtimeOptions.value.filter(x => rt.kinds?.[x.code] !== false).length
})
const allNoticeCount = computed(() => importantNoticeOptions.value.length + lowNoiseNoticeOptions.value.length)
const enabledNoticeCount = computed(() => {
  const nt = savedPolicy.value?.instant_notices
  if (!nt?.enabled) return 0
  return [...importantNoticeOptions.value, ...lowNoiseNoticeOptions.value].filter(x => nt.subtypes?.[x.code] !== false).length
})
const filteredCatalog = computed(() => {
  const list = bundle.value?.catalog || []
  return catalogFilter.value === 'ALL' ? list : list.filter(x => x.channel === catalogFilter.value)
})

function intervalText(m) { return m % 60 ? `${m} 分钟` : `${m / 60} 小时` }
function userLabel(u) { return `${u.name}（${u.username}）${u.wecom_userid ? ' · 已绑企微' : ' · 未绑企微'}` }

function digestSummary(cfg) {
  if (!cfg?.enabled) return '已关闭'
  return cfg.mode === 'digest' ? '已开启 · 定时汇总' : '已开启 · 实时逐条'
}

const savedReconScheduleText = computed(() => {
  const c = savedRecon.value
  if (!c) return ''
  if (c.schedule_type === 'interval') {
    const iv = `每 ${intervalText(c.interval_minutes || 60)}`
    return c.window_enabled ? `${iv}（${c.window_start}~${c.window_end}）` : iv
  }
  return c.daily_times?.length ? `每日 ${c.daily_times.join('、')}` : '固定时间点'
})
const savedReconWindowText = computed(() => {
  const c = savedRecon.value
  if (!c) return ''
  return c.window_enabled ? `允许时段 ${c.window_start}~${c.window_end}` : '全天实时'
})

function modeTagText(mode) {
  return {
    NATIVE_TODO: '企微待办+卡',
    INSTANT_CARD: '即时消息卡',
    DIGEST: '定时汇总',
    REALTIME: '实时受控',
    FOLDED_CARD: '折叠告警卡',
    OFF: '已关闭（仅站内）'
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

function hydrateAll(data) {
  const rBase = DEFAULT_RECON()
  const rSrc = data?.recon?.config || {}
  Object.assign(reconForm, rBase, rSrc, {
    weekdays: [...(rSrc.weekdays || rBase.weekdays)],
    daily_times: [...(rSrc.daily_times || rBase.daily_times)],
    diff_kinds: [...(rSrc.diff_kinds || rBase.diff_kinds)],
    claim_roles: [...(rSrc.claim_roles || rBase.claim_roles)],
    claim_user_ids: [...(rSrc.claim_user_ids || rBase.claim_user_ids)],
    resolve_roles: [...(rSrc.resolve_roles || rBase.resolve_roles)],
    resolve_user_ids: [...(rSrc.resolve_user_ids || rBase.resolve_user_ids)],
    extra_user_ids: [...(rSrc.extra_user_ids || rBase.extra_user_ids)],
    scenes: { ...rBase.scenes, ...(rSrc.scenes || {}) }
  })

  const p = data?.policy || {}
  const eBase = DEFAULT_ERP()
  const eSrc = p.erp_alerts || {}
  Object.assign(erpForm, eBase, eSrc, {
    weekdays: [...(eSrc.weekdays || eBase.weekdays)],
    daily_times: [...(eSrc.daily_times || eBase.daily_times)],
    kinds: [...(eSrc.kinds || eBase.kinds)],
    extra_user_ids: [...(eSrc.extra_user_ids || eBase.extra_user_ids)]
  })

  const lBase = DEFAULT_LEDGER()
  const lSrc = p.ledger_alerts || {}
  Object.assign(ledgerForm, lBase, lSrc, {
    weekdays: [...(lSrc.weekdays || lBase.weekdays)],
    daily_times: [...(lSrc.daily_times || lBase.daily_times)],
    kinds: [...(lSrc.kinds || lBase.kinds)],
    extra_user_ids: [...(lSrc.extra_user_ids || lBase.extra_user_ids)]
  })

  const rtBase = DEFAULT_REALTIME()
  const rtSrc = p.realtime_todos || {}
  Object.assign(realtimeForm, rtBase, rtSrc, {
    kinds: { ...rtBase.kinds, ...(rtSrc.kinds || {}) }
  })

  const nBase = DEFAULT_NOTICES()
  const nSrc = p.instant_notices || {}
  Object.assign(noticesForm, nBase, nSrc, {
    subtypes: { ...nBase.subtypes, ...(nSrc.subtypes || {}) }
  })

  const oBase = DEFAULT_OPS()
  const oSrc = p.ops_alerts || {}
  Object.assign(opsForm, oBase, oSrc, {
    kinds: [...(oSrc.kinds || oBase.kinds)],
    weekdays: [...(oSrc.weekdays || oBase.weekdays)]
  })
}

function reconPayload() {
  return {
    enabled: !!reconForm.enabled,
    mode: reconForm.mode,
    weekdays: [...reconForm.weekdays],
    window_enabled: !!reconForm.window_enabled,
    window_start: (reconForm.window_start || '').trim(),
    window_end: (reconForm.window_end || '').trim(),
    outside_window_policy: reconForm.outside_window_policy,
    schedule_type: reconForm.schedule_type,
    daily_times: [...reconForm.daily_times],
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
    weekdays: [...f.weekdays],
    window_enabled: !!f.window_enabled,
    window_start: (f.window_start || '').trim(),
    window_end: (f.window_end || '').trim(),
    outside_window_policy: f.outside_window_policy,
    schedule_type: f.schedule_type,
    daily_times: [...f.daily_times],
    interval_minutes: Number(f.interval_minutes),
    skip_when_empty: !!f.skip_when_empty,
    only_on_change: !!f.only_on_change,
    kinds: [...f.kinds],
    include_escalate: !!f.include_escalate,
    extra_user_ids: [...f.extra_user_ids],
    title_prefix: (f.title_prefix || '').trim(),
    btn_text: (f.btn_text || '').trim() || '查看',
    link_path: (f.link_path || '').trim() || fallbackPath,
    digest_max_items: Number(f.digest_max_items),
    realtime_max_per_run: Number(f.realtime_max_per_run)
  }
}

function policyPayload() {
  return {
    realtime_todos: {
      enabled: !!realtimeForm.enabled,
      auto_native_todo_popup: !!realtimeForm.auto_native_todo_popup,
      send_card_after_native_todo: !!realtimeForm.send_card_after_native_todo,
      escalate_enabled: !!realtimeForm.escalate_enabled,
      kinds: { ...realtimeForm.kinds }
    },
    instant_notices: {
      enabled: !!noticesForm.enabled,
      subtypes: { ...noticesForm.subtypes }
    },
    erp_alerts: digestChannelPayload(erpForm, '/erp'),
    ledger_alerts: digestChannelPayload(ledgerForm, '/m/todos'),
    ops_alerts: {
      enabled: !!opsForm.enabled,
      kinds: [...opsForm.kinds],
      include_escalate: !!opsForm.include_escalate,
      weekdays: [...opsForm.weekdays],
      window_enabled: !!opsForm.window_enabled,
      window_start: (opsForm.window_start || '').trim(),
      window_end: (opsForm.window_end || '').trim(),
      outside_window_policy: opsForm.outside_window_policy,
      max_per_run: Number(opsForm.max_per_run),
      title_prefix: (opsForm.title_prefix || '').trim(),
      btn_text: (opsForm.btn_text || '').trim() || '查看'
    }
  }
}

function channelConfigFor(ch) {
  if (ch === 'recon') return reconPayload()
  if (ch === 'erp_alerts') return digestChannelPayload(erpForm, '/erp')
  return digestChannelPayload(ledgerForm, '/m/todos')
}

function addReconTime() {
  const val = (customReconTime.value || newReconTime.value || '').trim()
  if (!/^([01]\d|2[0-3]):[0-5]\d$/.test(val)) {
    ElMessage.warning('时间格式应为 HH:MM（如 09:00 或 14:30）')
    return
  }
  if (!reconForm.daily_times.includes(val)) {
    if (reconForm.daily_times.length >= 12) {
      ElMessage.warning('最多设置 12 个时间点')
      return
    }
    reconForm.daily_times = [...reconForm.daily_times, val].sort()
  }
  customReconTime.value = ''
}

function removeReconTime(t) {
  reconForm.daily_times = reconForm.daily_times.filter(x => x !== t)
}

function setAllRealtime(val) {
  for (const item of realtimeOptions.value) realtimeForm.kinds[item.code] = val
}

function setNoticeGroup(list, val) {
  for (const item of list) noticesForm.subtypes[item.code] = val
}

function switchTab(name) {
  activeTab.value = name
  onTabChange(name)
}

function onTabChange(name) {
  if (!canEdit.value) return
  if (name === 'erp_alerts' && !erpPreview.value) doPreviewChannel('erp_alerts')
  else if (name === 'recon' && !reconPreview.value) doPreviewChannel('recon')
  else if (name === 'ledger_alerts' && !ledgerPreview.value) doPreviewChannel('ledger_alerts')
}

async function doPreviewChannel(ch) {
  previewingMap[ch] = true
  try {
    const res = await api.post('/api/wecom/card-policy/preview', { channel: ch, config: channelConfigFor(ch) })
    if (ch === 'recon') reconPreview.value = res
    else if (ch === 'erp_alerts') erpPreview.value = res
    else ledgerPreview.value = res
  } finally {
    previewingMap[ch] = false
  }
}

async function doSendNowChannel(ch) {
  const label = ch === 'recon' ? '对账差异' : ch === 'erp_alerts' ? 'ERP 单据异常' : '台账周期预警'
  try {
    await ElMessageBox.confirm(`确认按当前表单配置立即向企业微信发送一次「${label}」汇总消息卡？`, '立即发送确认', { type: 'warning' })
  } catch {
    return
  }
  sendingMap[ch] = true
  try {
    const res = await api.post('/api/wecom/card-policy/send-now', { channel: ch, config: channelConfigFor(ch) })
    const r = res?.result || {}
    if (r.skipped) ElMessage.info(r.skipped)
    else if (r.failed) ElMessage.warning(`发送完成：成功 ${r.sent} 人，失败 ${r.failed} 人`)
    else ElMessage.success(`已成功向 ${r.sent} 人发送「${label}」汇总卡片`)
    if (res?.status) bundle.value = res.status
    await doPreviewChannel(ch)
  } finally {
    sendingMap[ch] = false
  }
}

async function doClearQueue() {
  try {
    await ElMessageBox.confirm(
      `将清空当前已关闭或定时汇总通道在队列中积压的 ${suppressedCount.value} 条历史待发消息卡（不影响站内待办与其他正常通道），是否继续？`,
      '清理积压队列',
      { type: 'warning' }
    )
  } catch {
    return
  }
  clearing.value = true
  try {
    const res = await api.post('/api/wecom/card-policy/clear-queue')
    if (res?.status) bundle.value = res.status
    const n = res?.cleanup?.cleared || 0
    ElMessage.success(n ? `已清理 ${n} 条历史积压待发消息卡` : '当前无可清理的积压队列')
  } finally {
    clearing.value = false
  }
}

async function resetDefault() {
  try {
    await ElMessageBox.confirm('将把当前表单重置为系统推荐默认策略（需点击「保存全部配置」后生效），是否继续？', '恢复默认', { type: 'info' })
  } catch {
    return
  }
  hydrateAll({ recon: { config: DEFAULT_RECON() }, policy: {
    realtime_todos: DEFAULT_REALTIME(),
    instant_notices: DEFAULT_NOTICES(),
    erp_alerts: DEFAULT_ERP(),
    ledger_alerts: DEFAULT_LEDGER(),
    ops_alerts: DEFAULT_OPS()
  } })
  ElMessage.info('已恢复为推荐默认策略，请点击右上角「保存全部配置」生效')
  if (['erp_alerts', 'recon', 'ledger_alerts'].includes(activeTab.value)) {
    doPreviewChannel(activeTab.value)
  }
}

async function saveAll() {
  saving.value = true
  try {
    const res = await api.put('/api/wecom/card-policy', {
      recon: reconPayload(),
      policy: policyPayload()
    })
    bundle.value = res
    hydrateAll(res)
    const cleared = res?.cleanup?.cleared || 0
    ElMessage.success(cleared ? `全部消息卡策略已保存（同时清理了 ${cleared} 条历史积压待发队列）` : '全部消息卡策略已保存')
    if (['erp_alerts', 'recon', 'ledger_alerts'].includes(activeTab.value)) {
      await doPreviewChannel(activeTab.value)
    }
  } finally {
    saving.value = false
  }
}

async function load() {
  const [st, us] = await Promise.all([
    api.get('/api/wecom/card-policy'),
    api.get('/api/users', { silent: true }).catch(() => [])
  ])
  bundle.value = st
  users.value = us || []
  hydrateAll(st)
  if (canEdit.value && ['erp_alerts', 'recon', 'ledger_alerts'].includes(activeTab.value)) {
    await doPreviewChannel(activeTab.value)
  }
}

useRefresh(load)
</script>

<style scoped>
.rcp-kpis { grid-template-columns: repeat(4, minmax(0, 1fr)); }
@media (max-width: 1120px) { .rcp-kpis { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
@media (max-width: 640px) { .rcp-kpis { grid-template-columns: 1fr; } }
.rcp-kpi-btn { cursor: pointer; border: 1px solid var(--line); transition: border-color .15s, box-shadow .15s; }
.rcp-kpi-btn:hover { border-color: #9dc2eb; }
.rcp-kpi-btn.active { border-color: var(--brand); box-shadow: 0 0 0 2px rgba(11, 92, 184, 0.1); }

.cdp-bar { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)) auto; gap: 12px; align-items: center; background: #f8fafd; border: 1px solid var(--line); border-radius: 8px; padding: 12px 14px; margin-bottom: 14px; }
@media (max-width: 960px) { .cdp-bar { grid-template-columns: 1fr; } }
.cdp-stat { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.cdp-stat .l { font-size: 12px; color: var(--ink2); }
.cdp-stat b { font-size: 15px; color: var(--ink); }
.cdp-stat b.ok { color: #1c7f47; }
.cdp-stat b.bad { color: #c0392b; }
.cdp-act { display: flex; justify-content: flex-end; }

.rcp-grid { display: grid; grid-template-columns: minmax(0, 1.35fr) minmax(320px, 0.85fr); gap: 14px; align-items: start; }
@media (max-width: 1120px) { .rcp-grid { grid-template-columns: 1fr; } }
.rcp-two-col { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; align-items: start; }
@media (max-width: 1080px) { .rcp-two-col { grid-template-columns: 1fr; } }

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

.rcp-sec-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; }
.rcp-sub-switches { display: flex; flex-direction: column; gap: 4px; background: #f8fafd; border: 1px solid var(--line); border-radius: 6px; padding: 8px 12px; margin-top: 10px; }
.rcp-group-title { display: flex; align-items: center; justify-content: space-between; padding: 6px 0; border-bottom: 1px solid var(--line); margin-bottom: 8px; font-size: 13px; }
.rcp-check-list { display: flex; flex-direction: column; gap: 6px; }
.rcp-check-row { display: flex; align-items: flex-start; gap: 10px; padding: 7px 10px; border: 1px solid var(--line); border-radius: 6px; background: #fbfcfe; }
.rcp-check-body { flex: 1; min-width: 0; }
.rcp-check-title { display: flex; align-items: center; gap: 8px; font-size: 13px; color: var(--ink); }
</style>
