<template>
  <el-result v-if="targetUnavailable" icon="warning" title="当前账号无法查看该待办">
    <template #extra>
      <el-button type="primary" @click="router.push('/todos')">返回我的待办</el-button>
    </template>
  </el-result>
  <Reversals v-else-if="!canViewRecon && canViewReversals" />
  <div v-else-if="canViewRecon" ref="pageEl" class="recon-page">
    <!-- 顶栏：角色感知标题 + 流程速查 + 立即对账 -->
    <header class="page-head">
      <div class="head-title">
        <div class="head-row">
          <h2>对账关账</h2>
          <el-tag v-if="canViewAll" size="small" type="primary" effect="plain">全量复核与关账视图</el-tag>
          <el-tag v-else size="small" type="success" effect="plain">我的经手单据对账</el-tag>
          <el-popover placement="bottom-start" :width="620" trigger="click" popper-class="recon-guide-pop">
            <template #reference>
              <button type="button" class="guide-trigger">
                <el-icon :size="14"><QuestionFilled /></el-icon>
                <span>对账与关账流程速查</span>
              </button>
            </template>
            <div class="rg-wrap">
              <div class="rg-head">
                <b>单据对账、逐单关账与月末总关账三步闭环</b>
                <span class="muted">{{ $t('recon.scopeGuide') }}</span>
              </div>
              <div class="rg-list">
                <div v-for="step in RECON_STEPS" :key="step.step" class="rg-item">
                  <div class="rg-top">
                    <span class="rg-badge" :class="`tone-${step.tone}`">{{ step.step }}</span>
                    <span class="rg-title">{{ step.title }}</span>
                  </div>
                  <div class="rg-desc">{{ step.desc }}</div>
                </div>
              </div>
            </div>
          </el-popover>
        </div>
        <span class="sub scope-info">
          <span>{{ $t('recon.scope') }}</span>
          <template v-if="hasPerm('erp:view')">
            <router-link :to="{ path: '/erp', query: { biz_state: 'UNBOUND' } }">{{ $t('recon.findUnbound') }}</router-link>
            <router-link :to="{ path: '/erp', query: { doc_type: 'TL' } }">{{ $t('recon.findReturns') }}</router-link>
          </template>
        </span>
      </div>
      <div class="head-actions">
        <el-button v-if="hasPerm('recon:run')" size="small" type="primary" :loading="running" @click="run">
          <el-icon v-if="!running"><Refresh /></el-icon>立即对账
        </el-button>
        <el-button v-if="hasPerm('erp:view')" size="small" @click="router.push('/erp')">
          <el-icon><Files /></el-icon>金蝶单据
        </el-button>
      </div>
    </header>

    <!-- 态势总览条（方案 A：5 格聚焦对账进度与月结门禁） -->
    <div v-if="statItems.length" class="stat-bar">
      <template v-for="(item, idx) in statItems" :key="item.key">
        <div v-if="idx > 0" class="stat-divider" :class="{ strong: item.strongDividerBefore }" />
        <div
          role="button"
          tabindex="0"
          class="stat-item"
          :class="[item.tone, { active: item.active }]"
          @click="onStatClick(item.action)"
          @keydown.enter.prevent="onStatClick(item.action)"
          @keydown.space.prevent="onStatClick(item.action)"
        >
          <div class="st-head">
            <span class="st-label">{{ item.label }}</span>
            <span v-if="item.tag" class="st-tag" :class="item.tag.cls">{{ item.tag.text }}</span>
          </div>
          <span class="st-val num" :class="item.valClass">
            {{ item.value }}<small>{{ item.unit }}</small>
          </span>
          <span class="st-note" :title="item.noteTitle || item.note">
            <span class="st-note-txt">{{ item.note }}</span>
            <template v-if="item.subLink">
              <span class="st-sep">·</span>
              <button
                type="button"
                class="st-sublink"
                :class="item.subLink.tone"
                :title="item.subLink.title"
                @click.stop="onStatClick(item.subLink.action)"
              >{{ item.subLink.label }} ›</button>
            </template>
          </span>
        </div>
      </template>
    </div>

    <!-- 3 个聚焦页签 -->
    <el-tabs v-model="tab" class="page-tabs">
      <!-- 1. 对账 -->
      <el-tab-pane name="docs">
        <template #label>
          <span class="tab-lbl">
            对账
            <span v-if="docsTabBadge" class="tab-badge" :class="canClose ? 'warn' : 'bad'">{{ docsTabBadge }}</span>
          </span>
        </template>

        <div v-if="recordId !== null" class="filter-bar">
          <el-tag size="small">待办定位</el-tag>
          <b v-if="docs.length">{{ docs[0].erp_doc_no }}</b>
          <span v-if="docs.length">{{ docs[0].state_name }}</span>
          <span class="grow" />
          <el-button size="small" @click="router.replace({ path: '/recon', query: { tab: 'docs', scope } })">查看列表</el-button>
          <el-button size="small" link type="primary" @click="router.push('/todos')">返回我的待办</el-button>
        </div>
        <div v-else class="filter-bar doc-filters">
          <el-radio-group v-model="scope" size="small" @change="onScopeChange">
            <el-radio-button v-if="canViewAll" value="all">全部单据</el-radio-button>
            <el-radio-button value="mine">我经手的单据</el-radio-button>
            <el-radio-button value="unclaimed">
              公共待认领池<template v-if="sum?.unclaimed_docs"> ({{ sum.unclaimed_docs }})</template>
            </el-radio-button>
          </el-radio-group>

          <div class="flow-filters">
            <el-dropdown size="small" trigger="click" @command="onFlowCommand">
              <button type="button" class="flow-select" :class="{ active: !stateFilter || stateFilter === 'UNCLOSED' }"
                aria-label="全部流转或未关账">
                {{ stateFilter === 'UNCLOSED' ? '未关账' : '全部流转' }}
                <el-icon :size="10"><ArrowDown /></el-icon>
              </button>
              <template #dropdown>
                <el-dropdown-menu>
                  <el-dropdown-item command="ALL">全部流转</el-dropdown-item>
                  <el-dropdown-item command="UNCLOSED">未关账</el-dropdown-item>
                </el-dropdown-menu>
              </template>
            </el-dropdown>
            <el-radio-group v-model="stateFilter" size="small" @change="onFilterChange">
              <el-radio-button value="PENDING">待对账</el-radio-button>
              <el-radio-button value="CONFIRMED">待关账复核</el-radio-button>
              <el-radio-button value="CLOSED">已关账</el-radio-button>
            </el-radio-group>
          </div>

          <el-select
            v-model="checkStatusFilter"
            clearable
            size="small"
            placeholder="核对结论"
            style="width: 146px"
            @change="onFilterChange"
          >
            <el-option v-for="(lbl, code) in CHECK_STATUS_LABELS" :key="code" :value="code" :label="lbl" />
          </el-select>

          <RemoteSelect
            v-if="canViewAll && scope === 'all'"
            v-model="ownerIdFilter"
            kind="user"
            purpose="staff"
            placeholder="按经手人筛选"
            size="small"
            style="width: 148px"
            @update:model-value="onFilterChange"
          />

          <div class="filter-tail">
            <el-checkbox v-model="onlyIssues" size="small" @change="onFilterChange">仅看异常</el-checkbox>

            <el-input
              v-model="searchQ"
              size="small"
              clearable
              placeholder="搜单号 / 申请人 / 物料 / 项目"
              class="doc-search"
              @keyup.enter="onFilterChange"
              @clear="onFilterChange"
            >
              <template #prefix><el-icon><Search /></el-icon></template>
            </el-input>

            <el-button v-if="hasFilters" size="small" link type="primary" @click="resetFilters">重置</el-button>
            <div class="list-actions">
              <span class="count-hint">共 <b>{{ pager.total }}</b> 张单据</span>
            </div>
          </div>
        </div>

        <!-- 公共待认领池提示 -->
        <el-alert
          v-if="scope === 'unclaimed'"
          type="info"
          :closable="false"
          show-icon
          style="margin-bottom: 10px"
          :title="$t('recon.unclaimedHelp')"
        />

        <!-- 按对账记录分组。勾选只针对本页可关账的主单，不随明细收起而清除。 -->
        <div v-loading="loading" class="docs-table">
          <div v-if="canClose && selectedDocs.length" class="batch-bar" aria-live="polite">
            <span>已勾选 <b>{{ selectedDocs.length }}</b> 张可关账单据</span>
            <span v-if="selectedIssueCount" class="muted" style="color: var(--bad)">
              （其中 {{ selectedIssueCount }} 张存在核对异常，可由关账复核员自主决定是否关账）
            </span>
            <span class="grow" />
            <el-button size="small" @click="clearSelection">取消勾选</el-button>
            <el-button size="small" type="primary" @click="openBatchClose">
              批量关账（{{ selectedDocs.length }} 张）
            </el-button>
          </div>

          <div v-if="docs.length || recordId === null" class="matrix-panel">
            <div class="matrix-tools">
              <strong>本页核对</strong>
              <span v-for="check in checks" :key="check.key">
                {{ check.label }}异常 <b :class="{ bad: check.count }">{{ check.count }}</b>
              </span>
              <span class="dbl-hint">
                {{ hasPerm('disposal:view') ? '双击行：待核退库直达退库核销对应申请，其余打开核对抽屉' : '双击行打开右侧物料核对抽屉' }}
              </span>
              <el-button link size="small" type="primary" :disabled="loading || !issueRows.length" @click="nextIssue">
                下一张异常单 <el-icon><ArrowRight /></el-icon>
              </el-button>
              <el-switch v-if="recordId === null" v-model="groupByPeriod" size="small"
                active-text="按账期分组" @change="foldedPeriods.clear()" />
            </div>
            <div ref="matrixEl" class="matrix-scroll" tabindex="0" role="region" aria-label="对账单据列表">
              <table class="ledger" aria-label="对账">
                <colgroup>
                  <col v-if="canClose" class="sel">
                  <col class="per">
                  <col class="req-time">
                  <col class="req-number">
                  <col class="applicant">
                  <col class="out">
                  <col class="ret">
                  <col class="qty">
                  <col class="dates">
                  <col class="keeper">
                  <col class="check">
                  <col class="state">
                  <col>
                </colgroup>
                <thead>
                  <tr>
                    <th v-if="canClose" scope="col" class="center">
                      <input type="checkbox" aria-label="全选本页可关账单据" title="全选本页可关账单据"
                        :disabled="loading || !selectableDocs.length" :checked="allSelected"
                        :indeterminate="!!selectedDocs.length && !allSelected" @change="selectAll($event.target.checked)">
                    </th>
                    <th scope="col" class="period-heading">
                      <el-select v-if="recordId === null" v-model="periodFilter" class="period-select" :class="{ chosen: periodFilter }"
                        aria-label="账期筛选" placeholder="全部账期" size="small" :loading="loadingPeriods" @change="onPeriodChange">
                        <el-option value="" label="全部账期" />
                        <el-option v-for="period in periodChoices" :key="period" :value="period" :label="period" />
                      </el-select>
                      <span v-else>账期</span>
                    </th>
                    <th scope="col">申请时间</th>
                    <th scope="col">申请号</th>
                    <th scope="col">申请人</th>
                    <th scope="col">出库单</th>
                    <th scope="col">退库单</th>
                    <th scope="col">物料与数量汇总</th>
                    <th scope="col">时间信息</th>
                    <th scope="col">领料对账员</th>
                    <th scope="col">核对结论</th>
                    <th scope="col">状态</th>
                    <th scope="col" class="action-column">操作</th>
                  </tr>
                </thead>
                <tbody v-for="group in periodGroups" :key="group.period">
                  <tr v-if="groupByPeriod">
                    <td class="group-td" :colspan="columnCount">
                      <div class="period-bar">
                        <button type="button" class="period-toggle" :aria-expanded="!foldedPeriods.has(group.period)"
                          @click="togglePeriod(group.period)">
                          <el-icon><ArrowRight v-if="foldedPeriods.has(group.period)" /><ArrowDown v-else /></el-icon>
                          账期 <b>{{ group.period }}</b>
                        </button>
                        <span>本页 {{ group.rows.length }} 张</span>
                        <progress :value="group.closed" :max="group.rows.length" aria-label="本页已关账进度" />
                        <span>已关账 {{ group.closed }} / {{ group.rows.length }}</span>
                        <span v-if="group.issues" class="bad">核对异常 {{ group.issues }} 张</span>
                        <span v-if="group.locked" class="lock-mark">月度已锁</span>
                        <span v-if="group.selected" class="selected-count">已选 {{ group.selected }} 张</span>
                        <el-button v-if="canClose && group.eligible.length" link size="small" type="primary"
                          :disabled="loading" @click="selectPeriod(group)">
                          {{ group.selected === group.eligible.length ? '取消本组勾选' : '勾选本组可关账单据' }}（{{ group.eligible.length }}）
                        </el-button>
                      </div>
                    </td>
                  </tr>
                  <template v-for="row in group.rows" :key="row.id">
                    <tr v-show="!foldedPeriods.has(group.period)" class="entry" :data-record="row.id"
                      :class="{
                        clickable: canOpenDoc(row) || isRouteDblClick(row),
                        inspecting: detailDrawerOpen && detailDrawerRow?.id === row.id,
                        selected: selectedIds.has(row.id),
                        focused: row.id === recordId || row.id === activeIssueId
                      }" :title="rowDblClickHint(row)" @dblclick="onDocDblClick(row, $event)">
                      <td v-if="canClose" class="center" @click.stop>
                        <input v-model="selectedIds" type="checkbox" :value="row.id"
                          :aria-label="'选择 ' + row.erp_doc_no" :disabled="loading || !row.can_close">
                      </td>
                      <td class="month">{{ row.period }}</td>
                      <td>
                        <button v-if="row.times.req_created_at" type="button" class="plain req-stamp"
                          title="查看完整时间记录" @click.stop="openTimes(row)">
                          {{ row.times.req_created_at.slice(0, 10) }}
                          <span class="subline">
                            <span v-if="row.req_nos?.length > 1" class="earliest">最早 </span>{{ row.times.req_created_at.slice(11, 16) }}
                          </span>
                        </button>
                        <span v-else class="subtle">—</span>
                      </td>
                      <td>
                        <template v-if="row.req_nos?.length">
                          <div class="ref-no">
                            <router-link v-if="row.req_ids?.[0]" :to="'/req/' + row.req_ids[0]" @click.stop>{{ row.req_nos[0] }}</router-link>
                            <span v-else>{{ row.req_nos[0] }}</span>
                          </div>
                          <el-popover v-if="row.req_nos.length > 1" placement="bottom-start" trigger="click" :width="290">
                            <template #reference>
                              <button type="button" class="plain req-reveal" @click.stop>
                                共 {{ row.req_nos.length }} 张申请 <el-icon><ArrowDown /></el-icon>
                              </button>
                            </template>
                            <div class="refs-list" @click.stop>
                              <b>关联申请 · {{ row.req_nos.length }} 张</b>
                              <p>最早申请时间　{{ shortTime(row.times.req_created_at) || '—' }}</p>
                              <div v-for="(no, i) in row.req_nos" :key="no" class="ref-line">
                                <router-link v-if="row.req_ids?.[i]" :to="'/req/' + row.req_ids[i]"><code>{{ no }}</code> ↗</router-link>
                                <code v-else>{{ no }}</code>
                              </div>
                            </div>
                          </el-popover>
                        </template>
                        <span v-else class="subtle">—</span>
                      </td>
                      <!-- 申请人按主单去重汇总，与申请号的数组下标无对应关系。 -->
                      <td class="applicant-cell">
                        <template v-if="row.applicants?.length">
                          <span v-for="name in row.applicants" :key="name">{{ name }}</span>
                        </template>
                        <span v-else class="subtle">—</span>
                      </td>
                      <td class="out-cell">
                        <span v-if="row.doc_type === 'TL'" class="subtle">—</span>
                        <button v-else-if="canOpenDoc(row)" type="button" class="plain ref-no doc-no"
                          title="查看物料核对抽屉" @click.stop="openDetailDrawer(row)">{{ row.erp_doc_no }}</button>
                        <b v-else class="ref-no">{{ row.erp_doc_no }}</b>
                      </td>
                      <td class="return-cell">
                        <router-link v-if="row.doc_type === 'TL'" class="ret-no ref-no" @click.stop
                          :to="materialLocation(row.id, row.erp_doc_id)">{{ row.erp_doc_no }}</router-link>
                        <template v-else-if="row.in_docs?.length">
                          <router-link v-for="ind in row.in_docs" :key="ind.doc_id" class="ret-no ref-no" @click.stop
                            :to="materialLocation(row.id, ind.doc_id)" :title="'查看 ' + ind.doc_no + ' 的退库分录'">{{ ind.doc_no }}</router-link>
                        </template>
                        <span v-else class="subtle">—</span>
                      </td>
                      <td>
                        <div class="qrow">
                          <router-link class="material-count" title="查看全部物料" @click.stop
                            :to="materialLocation(row.id, row.doc_type === 'TL' ? row.erp_doc_id : 'all')">
                            {{ row.material_count }} {{ row.doc_type === 'TL' ? '行' : '种' }}
                          </router-link>
                          <template v-if="!mixedUnitIds.has(row.id)">
                            <i /> 出 <b>{{ row.totals.out_qty }}</b> <span class="slash">/</span> 退 <b>{{ row.totals.in_qty }}</b>
                          </template>
                        </div>
                        <div v-if="mixedUnitIds.has(row.id)" class="subline">单位不同，逐料核对</div>
                        <div v-else class="subline qrow" title="耗用、登记退库、中台结存">
                          耗 <b>{{ row.totals.consumed_qty }}</b><i /> 登退 <b>{{ row.totals.reg_return_qty }}</b><i />
                          结存 <b :class="{ positive: +row.totals.balance_qty > 0 }">{{ row.totals.balance_qty }}</b>
                        </div>
                      </td>
                      <td>
                        <button type="button" class="plain time-link" title="查看时间记录与备注"
                          :aria-label="row.erp_doc_no + ' 时间记录与备注'" @click.stop="openTimes(row)">
                          <span v-if="row.doc_type !== 'TL'"><em>出库</em>{{ row.times.out_doc_date || '—' }}</span>
                          <span :title="row.in_docs?.length > 1 ? '最近退库日期' : '退库日期'">
                            <em>退库</em>{{ row.times.latest_in_doc_date || (row.doc_type === 'TL' && row.doc_date) || '—' }}
                          </span>
                          <span v-if="row.closed_at" class="done"><em>关账</em>{{ row.closed_at.slice(0, 10) }}</span>
                          <span v-else-if="row.confirmed_at" class="confirmed"><em>确认</em>{{ row.confirmed_at.slice(0, 10) }}</span>
                        </button>
                      </td>
                      <td>
                        <el-tag v-if="row.needs_handover" size="small" type="warning">待交接</el-tag>
                        <template v-else>{{ row.handlers?.join('、') || (row.is_unclaimed ? '待认领' : '—') }}</template>
                        <div v-if="row.historical_handlers?.length" class="subline" :title="row.historical_handlers.join('、')">
                          历史经手 {{ row.historical_handlers.join('、') }}
                        </div>
                      </td>
                      <td>
                        <div class="conclusion" :class="checkTagType(row.check_status)" :title="'异常 ' + row.issue_count + ' 项'">
                          {{ row.check_status_name }}
                        </div>
                        <div class="verdicts">
                          <span v-for="check in checkFields" :key="check.key" :class="{ failed: !row[check.key] }">
                            {{ check.label }}{{ row[check.key] ? '✓' : '×' }}
                          </span>
                        </div>
                      </td>
                      <td>
                        <div class="state-tag" :class="row.state">{{ row.state_name }}</div>
                        <div v-if="row.period_closed" class="subline"><el-icon><Lock /></el-icon> 月度已锁</div>
                      </td>
                      <td class="action-column" @click.stop>
                        <div class="op-row">
                          <el-button
                            v-if="canOpenDoc(row)"
                            size="small"
                            link
                            class="detail-op"
                            @click="openDetailDrawer(row)"
                          >明细</el-button>
                          <!-- 领料对账员动作 -->
                          <el-button
                            v-if="row.can_claim"
                            size="small"
                            type="primary"
                            plain
                            @click="claimDoc(row)"
                          >认领</el-button>
                          <el-button
                            v-if="row.can_confirm"
                            size="small"
                            :type="canClose ? 'default' : 'primary'"
                            plain
                            @click="openConfirm(row)"
                          >确认对账</el-button>
                          <el-button
                            v-if="row.can_unconfirm && !canClose"
                            size="small"
                            link
                            type="warning"
                            @click="unconfirmDoc(row)"
                          >撤回</el-button>

                          <!-- 关账复核员决定是否关账 -->
                          <el-button
                            v-if="row.can_close"
                            size="small"
                            type="primary"
                            @click="openCloseSingle(row)"
                          >关账</el-button>
                          <el-button
                            v-if="row.can_reopen"
                            size="small"
                            link
                            type="warning"
                            @click="openReopen(row)"
                          >{{ row.state === 'CLOSED' ? '撤销关账' : '退回重对' }}</el-button>
                        </div>
                      </td>
                    </tr>
                  </template>
                </tbody>
              </table>
            </div>
          </div>
          <el-empty v-if="!loading && !docs.length" :description="emptyDocsText" :image-size="60" />
          <div v-if="pager.total > pager.pageSize" class="pager-bar">
            <el-pagination
              v-model:current-page="pager.page"
              v-model:page-size="pager.pageSize"
              :total="pager.total"
              :page-sizes="[30, 50, 100, 200]"
              layout="total, sizes, prev, pager, next"
              size="small"
              @current-change="onPageChange"
              @size-change="onPageSizeChange"
            />
          </div>
        </div>
      </el-tab-pane>

      <!-- 2. 冲销复核 -->
      <el-tab-pane v-if="canViewReversals" name="reversals">
        <template #label>
          <span class="tab-lbl">
            冲销复核
            <span v-if="sum?.pending_reversals" class="tab-badge warn">{{ sum.pending_reversals }}</span>
          </span>
        </template>
        <Reversals embedded :refresh-key="refreshKey" @changed="afterChange" />
      </el-tab-pane>

      <!-- 3. 月末总关账 -->
      <el-tab-pane label="月末总关账" name="close">
        <div v-if="focusPeriod !== null" class="filter-bar">
          <el-tag size="small">待办定位</el-tag>
          <b>{{ focusPeriod }}</b>
          <span class="grow" />
          <el-button size="small" @click="router.replace('/recon?tab=close')">查看全部月份</el-button>
          <el-button size="small" link type="primary" @click="router.push('/todos')">返回我的待办</el-button>
        </div>
        <div class="hint-foot" style="margin: 0 2px 10px">
          {{ $t('recon.monthCloseHelp') }}
        </div>
        <div class="table-card">
          <el-table
            v-loading="loadingPeriods"
            :data="visiblePeriods"
            :row-class-name="({ row }) => row.period === focusPeriod ? 'todo-focus' : ''"
            size="small"
            :empty-text="focusPeriod !== null ? '未找到待办对应的会计月份，请返回我的待办刷新' : '暂无会计月份记录'"
          >
            <el-table-column prop="period" label="会计月份" width="115">
              <template #default="{ row }">
                <b class="mono">{{ row.period }}</b>
                <el-tag v-if="row.is_current_or_future" size="small" type="info" effect="plain" style="margin-left: 6px">当月</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="单据总数" width="110" align="right">
              <template #default="{ row }">
                <span class="num">{{ row.total_docs }} 张</span>
              </template>
            </el-table-column>
            <el-table-column label="含异常单" width="95" align="right">
              <template #default="{ row }">
                <span class="num" :style="{ color: row.issue_docs ? '#c0392b' : '#1c7f47', fontWeight: 600 }">{{ row.issue_docs }}</span>
              </template>
            </el-table-column>
            <el-table-column label="待对账 / 待关账" width="135" align="right">
              <template #default="{ row }">
                <span class="num">{{ row.pending_confirm_docs }} / {{ row.pending_close_docs }}</span>
              </template>
            </el-table-column>
            <el-table-column label="门禁① 未关账单据" width="150" align="right">
              <template #default="{ row }">
                <el-button
                  v-if="row.unclosed_docs"
                  size="small"
                  link
                  type="danger"
                  @click="jumpDocsByPeriod(row.period)"
                ><b>{{ row.unclosed_docs }}</b> 张（去关账）</el-button>
                <b v-else class="num" style="color: #1c7f47">0</b>
              </template>
            </el-table-column>
            <el-table-column label="门禁② 待复核冲销" width="145" align="right">
              <template #default="{ row }">
                <el-button
                  v-if="row.pending_reversals && canViewReversals"
                  size="small"
                  link
                  type="warning"
                  @click="tab = 'reversals'"
                ><b>{{ row.pending_reversals }}</b> 笔（{{ canClose ? '去复核' : '查看' }}）</el-button>
                <b v-else-if="row.pending_reversals" class="num">{{ row.pending_reversals }}</b>
                <b v-else class="num" style="color: #1c7f47">0</b>
              </template>
            </el-table-column>
            <el-table-column label="月结状态" width="105">
              <template #default="{ row }">
                <el-tag v-if="row.closed" type="success" size="small">已月结</el-tag>
                <el-tag v-else-if="row.is_current_or_future" type="info" size="small" effect="plain">进行中</el-tag>
                <el-tag v-else-if="periodReady(row)" type="primary" size="small" effect="plain">可月结</el-tag>
                <el-tag v-else type="warning" size="small" effect="plain">待清障</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="月结时间" min-width="155">
              <template #default="{ row }"><span class="muted num">{{ row.closed_at || '—' }}</span></template>
            </el-table-column>
            <el-table-column label="操作" width="115" fixed="right" align="center">
              <template #default="{ row }">
                <el-tooltip
                  v-if="!row.closed && canClose"
                  :disabled="periodReady(row)"
                  :content="closeBlockedTip(row)"
                  placement="left"
                >
                  <span>
                    <el-button
                      size="small"
                      type="primary"
                      :disabled="!periodReady(row)"
                      @click="closePeriod(row.period)"
                    >月度关账</el-button>
                  </span>
                </el-tooltip>
                <span v-else class="muted">—</span>
              </template>
            </el-table-column>
          </el-table>
        </div>
      </el-tab-pane>
    </el-tabs>

    <el-drawer
      v-model="detailDrawerOpen"
      direction="rtl"
      size="min(1040px, 94vw)"
      class="recon-detail-drawer"
      :append-to-body="true"
      @opened="drawerReady = true"
      @closed="onDetailDrawerClosed"
    >
      <template #header>
        <div v-if="detailDrawerRow" class="rd-head">
          <div class="rd-head-top">
            <span class="rd-kind">{{ detailDrawerRow.doc_type === 'TL' ? '退库单' : '出库单' }}</span>
            <router-link
              v-if="hasPerm('erp:view')"
              class="rd-doc-no mono"
              :to="{ path: '/erp', query: { q: detailDrawerRow.erp_doc_no } }"
              @click="closeDetailDrawer"
            >{{ detailDrawerRow.erp_doc_no }} ↗</router-link>
            <strong v-else class="rd-doc-no mono">{{ detailDrawerRow.erp_doc_no }}</strong>
            <el-tag size="small" :type="checkTagType(detailDrawerRow.check_status)">
              {{ detailDrawerRow.check_status_name }}
            </el-tag>
            <span class="state-tag rd-state" :class="detailDrawerRow.state">{{ detailDrawerRow.state_name }}</span>
            <span v-if="detailDrawerRow.period_closed" class="rd-lock"><el-icon><Lock /></el-icon> 月度已锁</span>
            <div class="rd-nav">
              <el-button-group v-if="docs.length > 1" size="small">
                <el-button :disabled="drawerIndex <= 0" @click="stepDetailDrawer(-1)">上一张</el-button>
                <el-button :disabled="drawerIndex < 0 || drawerIndex >= docs.length - 1" @click="stepDetailDrawer(1)">下一张</el-button>
              </el-button-group>
              <span v-if="docs.length > 1 && drawerIndex >= 0" class="rd-pos num">{{ drawerIndex + 1 }} / {{ docs.length }}</span>
              <router-link
                class="rd-full-link"
                :to="materialLocation(detailDrawerRow.id, detailDrawerRow.doc_type === 'TL' ? detailDrawerRow.erp_doc_id : 'all')"
                @click="closeDetailDrawer"
              >独立整页 ↗</router-link>
            </div>
          </div>
          <div class="rd-meta">
            <span>账期 <b class="mono">{{ detailDrawerRow.period }}</b></span>
            <span v-if="detailDrawerRow.req_nos?.length">
              申请
              <template v-for="(no, i) in detailDrawerRow.req_nos" :key="no">
                <template v-if="i > 0">、</template>
                <router-link v-if="detailDrawerRow.req_ids?.[i]" :to="'/req/' + detailDrawerRow.req_ids[i]" @click="closeDetailDrawer">{{ no }}</router-link>
                <span v-else class="mono">{{ no }}</span>
              </template>
            </span>
            <span v-if="detailDrawerRow.applicants?.length">申请人 <b>{{ detailDrawerRow.applicants.join('、') }}</b></span>
            <span>经手 <b>{{ detailDrawerRow.handlers?.join('、') || (detailDrawerRow.needs_handover ? '待交接' : detailDrawerRow.is_unclaimed ? '待认领' : '—') }}</b></span>
            <span v-if="detailDrawerRow.historical_handlers?.length">历史经手 <b>{{ detailDrawerRow.historical_handlers.join('、') }}</b></span>
            <span v-if="detailDrawerRow.projects?.length">项目 <b>{{ detailDrawerRow.projects.join('、') }}</b></span>
          </div>
        </div>
      </template>

      <div v-if="detailDrawerRow" class="rd-body">
        <ReconComparison
          v-if="hasComparison(detailDrawerRow)"
          :key="detailDrawerRow.id"
          :row="detailDrawerRow"
          :open="drawerReady"
        />
        <ReconDocExpansion
          v-else
          :key="detailDrawerRow.id"
          :row="detailDrawerRow"
          @open-material="materialDetail = $event"
        />
      </div>

      <template #footer>
        <div v-if="detailDrawerRow" class="rd-foot">
          <div class="rd-foot-left">
            <el-button
              v-if="drawerDblTarget.kind === 'route'"
              size="small"
              type="primary"
              plain
              @click="goDrawerRoute"
            >
              {{ drawerDblTarget.target === 'returns' ? '前往退库核销（定位申请）→' : '前往出库配单补绑 →' }}
            </el-button>
            <el-button size="small" @click="openTimes(detailDrawerRow)">时间记录与备注</el-button>
          </div>
          <div class="rd-foot-right">
            <el-button v-if="detailDrawerRow.can_claim" size="small" type="primary" plain @click="claimDoc(detailDrawerRow)">认领</el-button>
            <el-button
              v-if="detailDrawerRow.can_confirm"
              size="small"
              :type="canClose ? 'default' : 'primary'"
              plain
              @click="openConfirm(detailDrawerRow)"
            >确认对账</el-button>
            <el-button
              v-if="detailDrawerRow.can_unconfirm && !canClose"
              size="small"
              type="warning"
              plain
              @click="unconfirmDoc(detailDrawerRow)"
            >撤回确认</el-button>
            <el-button v-if="detailDrawerRow.can_close" size="small" type="primary" @click="openCloseSingle(detailDrawerRow)">关账</el-button>
            <el-button
              v-if="detailDrawerRow.can_reopen"
              size="small"
              type="warning"
              plain
              @click="openReopen(detailDrawerRow)"
            >{{ detailDrawerRow.state === 'CLOSED' ? '撤销关账' : '退回重对' }}</el-button>
            <el-button size="small" @click="closeDetailDrawer">关闭</el-button>
          </div>
        </div>
      </template>
    </el-drawer>

    <ReconMaterialDialog v-if="materialDetail" :row="materialDetail.row" :doc="materialDetail.doc"
      :line="materialDetail.line" @closed="closeMaterialDetail" />

    <el-dialog v-model="timeDlg.open" title="时间记录与备注" width="540px" class="recon-time-dialog"
      destroy-on-close @closed="timeDlg.row = null">
      <template v-if="timeDlg.row">
        <router-link v-if="hasPerm('erp:view')" class="mono" :to="{ path: '/erp', query: { q: timeDlg.row.erp_doc_no } }"
          @click="timeDlg.open = false">{{ timeDlg.row.erp_doc_no }} ↗</router-link>
        <b v-else class="mono">{{ timeDlg.row.erp_doc_no }}</b>
        <dl class="time-records">
          <template v-for="[label, value, allocations] in timeNodes" :key="label">
            <dt>{{ label }}</dt>
            <dd v-if="allocations?.length">
              <div v-for="doc in allocations" :key="doc.doc_id" class="allocation">
                <span class="mono">{{ doc.doc_no }}</span>
                <span>{{ erpStatus(doc) }}</span>
                <span>{{ doc.allocated_at ? [doc.allocated_by, shortTime(doc.allocated_at)].filter(Boolean).join(' · ') : '尚未核销' }}</span>
              </div>
            </dd>
            <dd v-else>{{ value || '—' }}</dd>
          </template>
          <template v-if="timeDlg.row.holders?.length">
            <dt>当前持有人</dt><dd>{{ timeDlg.row.holders.join('、') }}</dd>
          </template>
          <template v-if="timeDlg.row.remark">
            <dt>单据备注</dt><dd>{{ timeDlg.row.remark }}</dd>
          </template>
          <template v-if="timeDlg.row.confirm_note">
            <dt>对账说明</dt><dd>{{ timeDlg.row.confirmed_by || '领料对账员' }}　{{ timeDlg.row.confirm_note }}</dd>
          </template>
          <template v-if="timeDlg.row.close_note">
            <dt>关账 / 退回备注</dt><dd>{{ timeDlg.row.closed_by || '关账复核员' }}　{{ timeDlg.row.close_note }}</dd>
          </template>
        </dl>
      </template>
      <template #footer><el-button type="primary" @click="timeDlg.open = false">返回对账</el-button></template>
    </el-dialog>

    <!-- 对话框 1：领料对账员「确认对账」 -->
    <el-dialog v-model="confirmDlg.open" title="确认单据对账" width="520px" destroy-on-close>
      <template v-if="confirmDlg.row">
        <el-alert
          v-if="confirmDlg.row.issue_count > 0"
          type="warning"
          show-icon
          :closable="false"
          style="margin-bottom: 12px"
          :title="`单据 ${confirmDlg.row.erp_doc_no} 当前核对结论为「${confirmDlg.row.check_status_name}」`"
          description="如属合理业务情况（如在制未退完、跨月退库等）可在下方写明原因并提交关账复核；如属误绑或漏核销，建议先处理后再确认。"
        />
        <el-alert
          v-else
          type="success"
          show-icon
          :closable="false"
          style="margin-bottom: 12px"
          :title="`单据 ${confirmDlg.row.erp_doc_no} 核对结论：${confirmDlg.row.check_status_name}`"
          description="确认后单据将推送给关账复核员审阅并决定是否关账。"
        />
        <p v-if="confirmDlg.row.needs_handover">您将同时认领这张待交接单据，原经手记录将保留。</p>
        <el-form label-width="88px">
          <el-form-item label="对账说明">
            <el-input
              v-model="confirmDlg.note"
              type="textarea"
              :rows="3"
              maxlength="255"
              show-word-limit
              placeholder="选填：如存在源单/数量差异说明，方便关账复核员决策"
            />
          </el-form-item>
        </el-form>
      </template>
      <template #footer>
        <el-button @click="confirmDlg.open = false">取消</el-button>
        <el-button type="primary" :loading="confirmDlg.saving" @click="submitConfirm">确认对账并提交复核</el-button>
      </template>
    </el-dialog>

    <!-- 对话框 2：关账复核员「单据关账」（支持单张与批量） -->
    <el-dialog v-model="closeDlg.open" :title="closeDlg.rows.length > 1 ? `批量单据关账（${closeDlg.rows.length} 张）` : '单据关账确认'" width="540px" destroy-on-close>
      <div class="dlg-doc-list">
        <el-tag v-for="r in closeDlg.rows.slice(0, 8)" :key="r.id" size="small" :type="r.issue_count ? 'warning' : 'success'" effect="plain">
          <span class="mono">{{ r.erp_doc_no }}</span> · {{ r.check_status_name }}
        </el-tag>
        <span v-if="closeDlg.rows.length > 8" class="muted">等共 {{ closeDlg.rows.length }} 张单据</span>
      </div>

      <el-alert
        v-if="closeDlgHasWarn"
        type="warning"
        show-icon
        :closable="false"
        style="margin: 12px 0"
        title="提示：所选单据中包含核对异常或领料对账员尚未确认对账的单据"
        description="系统不作硬拦截，关账复核员可在核实时间、单对单及物料数量明细后自主决定是否关账，并建议在下方留存复核备注。"
      />
      <el-alert
        v-else
        type="info"
        show-icon
        :closable="false"
        style="margin: 12px 0"
        title="确认关账后，单据状态置为「已关账」（月末总关账前仍可撤销关账并退回重对）。"
      />

      <el-form label-width="88px">
        <el-form-item label="关账备注">
          <el-input
            v-model="closeDlg.note"
            type="textarea"
            :rows="3"
            maxlength="255"
            show-word-limit
            placeholder="选填：关账复核意见或合理差异说明"
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="closeDlg.open = false">取消</el-button>
        <el-button type="primary" :loading="closeDlg.saving" @click="submitClose">确认关账</el-button>
      </template>
    </el-dialog>

    <!-- 对话框 3：关账复核员「退回重对 / 撤销关账」 -->
    <el-dialog
      v-model="reopenDlg.open"
      :title="reopenDlg.row?.state === 'CLOSED' ? '撤销单据关账并退回重对' : '退回领料对账员重新对账'"
      width="480px"
      destroy-on-close
    >
      <div v-if="reopenDlg.row" class="muted" style="margin-bottom: 12px">
        单据 <b class="mono" style="color: var(--ink)">{{ reopenDlg.row.erp_doc_no }}</b> 将退回至「待对账」状态，并站内通知经手领料对账员重新核对。
      </div>
      <el-form label-width="82px">
        <el-form-item label="退回原因">
          <el-input
            v-model="reopenDlg.note"
            type="textarea"
            :rows="3"
            maxlength="255"
            show-word-limit
            placeholder="请写明需要核查的源单、物料编码或数量问题（选填）"
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="reopenDlg.open = false">取消</el-button>
        <el-button type="warning" :loading="reopenDlg.saving" @click="submitReopen">确认退回</el-button>
      </template>
    </el-dialog>
  </div>
  <el-empty v-else description="当前账号没有查看对账或冲销记录的权限" />
</template>

<script setup>
import { computed, inject, nextTick, reactive, ref, shallowRef } from 'vue'
import { onBeforeRouteLeave, useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api } from '../api'
import RemoteSelect from '../components/RemoteSelect.vue'
import { hasPerm } from '../store'
import { businessId } from '../todoLink'
import { useRefresh } from '../useRefresh'
import ReconDocExpansion from '../components/recon/ReconDocExpansion.vue'
import ReconMaterialDialog from '../components/recon/ReconMaterialDialog.vue'
import ReconComparison from '../components/recon/ReconComparison.vue'
import { canOpenDoc, hasComparison } from '../utils/reconCompare'
import { checkTagType, materialLocation, reconRowDoubleClickTarget } from '../utils/reconMaterials'
import { reconStatItems } from '../utils/reconStats'
import Reversals from './Reversals.vue'

const route = useRoute()
const router = useRouter()
const refreshCounts = inject('refreshTodoCounts', () => {})

const canViewRecon = computed(() => hasPerm('recon:view'))
const canViewReversals = computed(() => hasPerm('reversal:view', 'recon:close'))
const canViewAll = computed(() => hasPerm('recon:view_all'))
const canClose = computed(() => hasPerm('recon:close'))

const RECON_STEPS = [
  {
    step: '步骤 ①',
    tone: 'primary',
    title: '领料对账员核对本人经手单据并确认',
    desc: '领料对账员查看本人经手的出库单，也可从公共待认领池认领。核对退库单源单号、物料编码、出库量、耗用量、退库量及结存后，点击「确认对账」。'
  },
  {
    step: '步骤 ②',
    tone: 'warn',
    title: '关账复核员审阅全量对账明细并决定关账',
    desc: '关账复核员查看全部在管出库单的时间记录、关联退库单和物料明细，核实差异后可逐单或批量「关账」，也可「退回重对」。兼任领料对账员时可关账本人已确认对账的单据。'
  },
  {
    step: '步骤 ③',
    tone: 'ok',
    title: '冲销复核与月末总关账',
    desc: '如有误登，可在物料详情的「单据溯源」中打开对应领用台账，在「事件流水」发起冲销。具有关账复核权限的人员可在「冲销复核」中通过或驳回，包括本人发起的冲销。当月及之前全部在管出库单已逐单关账且没有待复核冲销时，方可执行「月末总关账」。'
  }
]

const CHECK_STATUS_LABELS = {
  MATCHED: '已对平',
  IN_USE: '在制使用中',
  SRC_MISMATCH: '源单不符',
  MAT_MISMATCH: '物料编码不符',
  OVER_RETURN: '退库超量',
  QTY_MISMATCH: '数量未平',
  UNBOUND: '出库未绑定',
  RETURN_NO_DOC: '退库未核销单据',
  UNALLOCATED: '退库单待核销',
  ERP_INVALID: '金蝶未审/已作废'
}

function pickTab(raw) {
  if (raw === 'reversals' && canViewReversals.value) return 'reversals'
  if (raw === 'close') return 'close'
  return 'docs'
}

// 同一页签切回时重用组件，保留该页签的入口参数，避免其他页面的 query 干扰定位。
const entry = route.query
const targetUnavailable = computed(() => entry.tab === 'reversals'
  ? entry.event !== undefined && !canViewReversals.value
  : (entry.record !== undefined || entry.period !== undefined || entry.issues === '1') && !canViewRecon.value)
const tab = ref(pickTab(entry.tab))
const recordId = ref(null)
const focusPeriod = ref(null)
const scope = ref('mine')
const stateFilter = ref('')
const periodFilter = ref('')
const checkStatusFilter = ref('')
const ownerIdFilter = ref(null)
const onlyIssues = ref(false)
const searchQ = ref('')

const loading = ref(false)
const running = ref(false)
const sum = ref(null)
const docs = ref([])
const periods = ref([])
const loadingPeriods = ref(false)
// 账期选项使用完整月份列表，当前筛选无结果时仍能切换到其他月份。
const periodChoices = computed(() => {
  const months = new Set(periods.value.map(item => item.period))
  for (const row of docs.value) months.add(row.period)
  if (periodFilter.value) months.add(periodFilter.value)
  return [...months].sort().reverse()
})
// 月结门禁仍需校验全部历史月份，筛选仅应用于表格。
const visiblePeriods = computed(() => focusPeriod.value === null
  ? periods.value
  : periods.value.filter(p => p.period === focusPeriod.value))
const statItems = computed(() => reconStatItems({
  sum: sum.value,
  canViewReversals: canViewReversals.value,
  canClose: canClose.value,
  tab: tab.value,
  recordId: recordId.value,
  scope: scope.value,
  stateFilter: stateFilter.value,
  onlyIssues: onlyIssues.value,
  checkStatusFilter: checkStatusFilter.value
}))
const refreshKey = ref(0)
const pager = reactive({ page: 1, pageSize: 50, total: 0 })
let docsSeq = 0

const detailDrawerId = ref(null)
const detailDrawerOpen = ref(false)
const drawerReady = ref(false)
const selectedIds = ref(new Set())

// 接口按账期和单据 ID 倒序分页。切换分组时保留勾选状态。
const matrixEl = ref(null)
const columnCount = computed(() => canClose.value ? 13 : 12)
const groupByPeriod = ref(false)
const foldedPeriods = reactive(new Set())
const activeIssueId = ref(null)
const checkFields = [
  { key: 'src_ok', label: '源单' },
  { key: 'mat_ok', label: '物料' },
  { key: 'qty_ok', label: '数量' }
]
const checks = computed(() => checkFields.map(field => ({
  ...field, count: docs.value.filter(row => !row[field.key]).length
})))
// 单据异常还可能来自金蝶审核等原因，不能只看三个核对标记。
const issueRows = computed(() => docs.value.filter(row => row.issue_count > 0))
const periodGroups = computed(() => {
  const periods = new Map()
  for (const row of docs.value) {
    if (!periods.has(row.period)) periods.set(row.period, [])
    periods.get(row.period).push(row)
  }
  return Array.from(periods, ([period, rows]) => {
    const eligible = canClose.value ? rows.filter(row => row.can_close) : []
    return {
      period, rows, eligible,
      closed: rows.filter(row => row.state === 'CLOSED').length,
      issues: rows.filter(row => row.issue_count > 0).length,
      locked: rows.every(row => row.period_closed),
      selected: eligible.filter(row => selectedIds.value.has(row.id)).length
    }
  })
})

function togglePeriod(period) {
  if (foldedPeriods.has(period)) foldedPeriods.delete(period)
  else foldedPeriods.add(period)
}

function selectPeriod(group) {
  const deselect = group.selected === group.eligible.length
  for (const row of group.eligible) {
    if (deselect) selectedIds.value.delete(row.id)
    else selectedIds.value.add(row.id)
  }
  foldedPeriods.delete(group.period)
}

async function nextIssue() {
  const rows = issueRows.value
  if (!rows.length) return
  const index = rows.findIndex(row => row.id === activeIssueId.value)
  const next = rows[(index + 1) % rows.length]
  foldedPeriods.delete(next.period)
  activeIssueId.value = next.id
  if (detailDrawerOpen.value && canOpenDoc(next)) detailDrawerId.value = next.id
  await nextTick()
  matrixEl.value?.querySelector(`[data-record="${next.id}"]`)?.scrollIntoView({ block: 'start', inline: 'nearest' })
}

function onFlowCommand(value) {
  stateFilter.value = value === 'ALL' ? '' : value
  onFilterChange()
}

const materialDetail = shallowRef(null)
const timeDlg = reactive({ open: false, row: null })
const confirmDlg = reactive({ open: false, row: null, note: '', saving: false })
const closeDlg = reactive({ open: false, rows: [], note: '', saving: false })
const reopenDlg = reactive({ open: false, row: null, note: '', saving: false })

const hasFilters = computed(() =>
  Boolean(stateFilter.value || periodFilter.value || checkStatusFilter.value || ownerIdFilter.value || onlyIssues.value || searchQ.value.trim())
)
const detailDrawerRow = computed(() => docs.value.find(row => row.id === detailDrawerId.value) || null)
const drawerIndex = computed(() => docs.value.findIndex(row => row.id === detailDrawerId.value))
const drawerDblTarget = computed(() => reconRowDoubleClickTarget(detailDrawerRow.value, hasPerm))
const mixedUnitIds = computed(() => new Set(docs.value.filter(row =>
  new Set(row.materials?.map(m => m.unit?.trim())).size > 1
).map(row => row.id)))
const selectableDocs = computed(() => canClose.value ? docs.value.filter(row => row.can_close) : [])
const selectedDocs = computed(() => selectableDocs.value.filter(row => selectedIds.value.has(row.id)))
const allSelected = computed(() => selectableDocs.value.length > 0 && selectedDocs.value.length === selectableDocs.value.length)
const selectedIssueCount = computed(() => selectedDocs.value.filter(r => r.issue_count > 0).length)
const closeDlgHasWarn = computed(() => closeDlg.rows.some(r => r.issue_count > 0 || r.state !== 'CONFIRMED'))
const docsTabBadge = computed(() => {
  if (!sum.value) return 0
  return canClose.value ? (sum.value.pending_close || 0) : (sum.value.pending_confirm || 0)
})
const emptyDocsText = computed(() => {
  if (recordId.value !== null) return '未找到待办对应的单据或当前账号无权查看，请返回我的待办刷新'
  if (scope.value === 'unclaimed') return '当前没有待认领或待交接的单据'
  if (scope.value === 'mine') return '当前筛选条件下暂无您经手的对账单据'
  return '当前筛选条件下暂无对账单据'
})

function closeMaterialDetail() {
  const trigger = materialDetail.value?.trigger
  materialDetail.value = null
  if (trigger?.isConnected) trigger.focus({ preventScroll: true })
}

function openTimes(row) {
  timeDlg.row = row
  timeDlg.open = true
}

function erpStatus(doc) {
  if (doc.erp_cancel_status === 'B') return '已作废'
  return doc.erp_approved ? '已审核' : doc.erp_doc_status_name || '未审核'
}

const shortTime = time => time?.slice(0, 16)
const timeNodes = computed(() => {
  const t = timeDlg.row?.times || {}
  return [
    [timeDlg.row?.req_nos?.length > 1 ? '最早提交申请' : '提交申请', shortTime(t.req_created_at)],
    ['审核通过', shortTime(t.req_approved_at)],
    ['出库单日期', t.out_doc_date], ['出库绑定', shortTime(t.bound_at)],
    ['使用人签收', shortTime(t.signed_at)], ['退库登记', shortTime(t.return_event_at)],
    ['退库单日期', t.in_doc_dates?.join(' / ')], ['退库核销', shortTime(t.allocated_at), timeDlg.row?.in_docs],
    ['确认对账', shortTime(t.confirmed_at)], ['单据关账', shortTime(t.closed_at)]
  ]
})

function isRouteDblClick(row) {
  return reconRowDoubleClickTarget(row, hasPerm).kind === 'route'
}

function rowDblClickHint(row) {
  const dest = reconRowDoubleClickTarget(row, hasPerm)
  if (dest.kind === 'route') {
    if (dest.target === 'returns') {
      return row.req_nos?.length
        ? `双击跳转退库核销（定位 ${row.req_nos.join(' + ')}）`
        : '双击跳转退库核销'
    }
    return `双击跳转出库配单补绑（${row.erp_doc_no}）`
  }
  return canOpenDoc(row) ? '双击打开右侧物料核对抽屉' : ''
}

function openDetailDrawer(row) {
  if (!row || !canOpenDoc(row)) return
  detailDrawerId.value = row.id
  if (!detailDrawerOpen.value) {
    drawerReady.value = false
    detailDrawerOpen.value = true
  } else {
    drawerReady.value = true
  }
}

function closeDetailDrawer() {
  detailDrawerOpen.value = false
}

function onDetailDrawerClosed() {
  detailDrawerId.value = null
  drawerReady.value = false
}

function stepDetailDrawer(delta) {
  const next = docs.value[drawerIndex.value + delta]
  if (!next) return
  if (canOpenDoc(next)) detailDrawerId.value = next.id
  else {
    const idx = drawerIndex.value + delta
    for (let i = idx; i >= 0 && i < docs.value.length; i += delta) {
      if (canOpenDoc(docs.value[i])) {
        detailDrawerId.value = docs.value[i].id
        return
      }
    }
  }
}

function goDrawerRoute() {
  const dest = drawerDblTarget.value
  if (dest.kind !== 'route') return
  closeDetailDrawer()
  router.push(dest.to)
}

function onDocDblClick(row, event) {
  if (event.target.closest('button, a, input, label, .el-popover, .action-column')) return
  window.getSelection()?.removeAllRanges?.()
  const dest = reconRowDoubleClickTarget(row, hasPerm)
  if (dest.kind === 'route') {
    router.push(dest.to)
    return
  }
  openDetailDrawer(row)
}

function selectAll(checked) {
  selectedIds.value = new Set(checked ? selectableDocs.value.map(row => row.id) : [])
}

function clearSelection() {
  selectedIds.value.clear()
}

function focusDocs({ state, onlyIssues: oi }) {
  tab.value = 'docs'
  recordId.value = null
  stateFilter.value = state
  checkStatusFilter.value = ''
  ownerIdFilter.value = null
  onlyIssues.value = oi
  searchQ.value = ''
  pager.page = 1
  loadDocs({ skipSync: true })
}

function focusUnclaimed() {
  tab.value = 'docs'
  recordId.value = null
  scope.value = 'unclaimed'
  stateFilter.value = ''
  checkStatusFilter.value = ''
  ownerIdFilter.value = null
  onlyIssues.value = false
  searchQ.value = ''
  pager.page = 1
  loadSummaryAndDocs()
}

function onStatClick(action) {
  if (!action) return
  if (action.type === 'tab') {
    tab.value = action.tab
    return
  }
  if (action.type === 'unclaimed') {
    focusUnclaimed()
    return
  }
  focusDocs({ state: action.state, onlyIssues: action.onlyIssues })
}

function jumpDocsByPeriod(period) {
  tab.value = 'docs'
  if (canViewAll.value) scope.value = 'all'
  clearFilters()
  periodFilter.value = period
  stateFilter.value = 'UNCLOSED'
  loadSummaryAndDocs()
}

function onScopeChange() {
  if (scope.value !== 'all') ownerIdFilter.value = null
  pager.page = 1
  loadSummaryAndDocs()
}

function onPeriodChange() {
  pager.page = 1
  loadSummaryAndDocs()
}

function onFilterChange() {
  pager.page = 1
  loadDocs({ skipSync: true })
}

function onPageChange() {
  loadDocs({ skipSync: true })
}

function onPageSizeChange() {
  pager.page = 1
  loadDocs({ skipSync: true })
}

function clearFilters() {
  recordId.value = null
  stateFilter.value = ''
  periodFilter.value = ''
  checkStatusFilter.value = ''
  ownerIdFilter.value = null
  onlyIssues.value = false
  searchQ.value = ''
  pager.page = 1
}

function resetFilters() {
  clearFilters()
  loadSummaryAndDocs()
}

async function loadDocs({ skipSync = false, includeSummary = false } = {}) {
  const seq = ++docsSeq
  loading.value = true
  try {
    const params = new URLSearchParams()
    if (recordId.value !== null) params.set('record_id', String(recordId.value))
    else if (scope.value) params.set('scope', scope.value)
    if (periodFilter.value) params.set('period', periodFilter.value)
    if (stateFilter.value === 'UNCLOSED') params.set('unclosed', 'true')
    else if (stateFilter.value) params.set('state', stateFilter.value)
    if (checkStatusFilter.value) params.set('check_status', checkStatusFilter.value)
    if (canViewAll.value && scope.value === 'all' && ownerIdFilter.value) params.set('owner_id', String(ownerIdFilter.value))
    if (onlyIssues.value) params.set('only_issues', 'true')
    if (searchQ.value.trim()) params.set('q', searchQ.value.trim())
    if (skipSync) params.set('skip_sync', 'true')
    if (includeSummary) params.set('include_summary', 'true')
    params.set('page', String(pager.page))
    params.set('page_size', String(pager.pageSize))

    const res = await api.get(`/api/recon/docs?${params.toString()}`)
    if (seq !== docsSeq) return
    const items = Array.isArray(res) ? res : (res.items || [])
    if (res.summary) sum.value = res.summary
    if (recordId.value !== null) {
      groupByPeriod.value = false
      foldedPeriods.clear()
      activeIssueId.value = null
      const target = items.find(r => r.id === recordId.value)
      scope.value = canViewAll.value ? 'all' : (target?.is_unclaimed ? 'unclaimed' : 'mine')
      docs.value = target ? [target] : []
      pager.total = docs.value.length
      if (target && canOpenDoc(target)) openDetailDrawer(target)
      else closeDetailDrawer()
      clearSelection()
      return
    }
    const total = Array.isArray(res) ? items.length : Number(res.total || 0)
    pager.total = total
    if (!items.length && total > 0 && pager.page > 1) {
      pager.page = Math.max(1, Math.ceil(total / pager.pageSize))
      return await loadDocs({ skipSync: true, includeSummary })
    }
    // 过滤、翻页或刷新导致当前页记录变化时，定位和折叠状态不能影响新结果。
    const changed = items.length !== docs.value.length ||
      items.some((row, i) => row.id !== docs.value[i].id || row.period !== docs.value[i].period)
    if (changed) {
      foldedPeriods.clear()
      matrixEl.value?.scrollTo({ top: 0, left: 0 })
    }
    docs.value = items
    if (!issueRows.value.some(row => row.id === activeIssueId.value)) activeIssueId.value = null
    if (detailDrawerId.value !== null && !items.some(row => row.id === detailDrawerId.value)) {
      closeDetailDrawer()
    }
    clearSelection()
  } finally {
    if (seq === docsSeq) loading.value = false
  }
}

async function loadSummaryAndDocs({ skipSync = true } = {}) {
  await loadDocs({ skipSync, includeSummary: true })
}

async function load() {
  if (!canViewRecon.value || targetUnavailable.value) return
  // 先由 docs 触发一次同步并同时带回 summary，随后 skip_sync 读取月度关账状态，避免 3 次并发全量对账
  loadingPeriods.value = true
  try {
    await loadDocs({ skipSync: false, includeSummary: true })
    periods.value = await api.get('/api/recon/periods?skip_sync=true')
    refreshKey.value += 1
  } finally {
    loadingPeriods.value = false
  }
}

function afterChange() {
  refreshCounts()
  return load()
}

async function run() {
  running.value = true
  try {
    const r = await api.post('/api/recon/run')
    ElMessage.success(`已刷新 ${r.checked} 张单据对账结果，其中 ${r.issues} 张存在异常`)
    await afterChange()
  } finally {
    running.value = false
  }
}

async function claimDoc(row) {
  if (row.needs_handover) {
    try {
      await ElMessageBox.confirm(
        `单据 ${row.erp_doc_no} 当前无在岗经办人。认领后由您继续核对，原经手记录保留。`,
        '认领待交接单据', { confirmButtonText: '确认认领', cancelButtonText: '取消' }
      )
    } catch { return }
  }
  try {
    await api.post(`/api/recon/docs/${row.id}/claim`)
  } catch {
    await afterChange()
    return
  }
  ElMessage.success(`已认领单据 ${row.erp_doc_no}，归入「我经手的单据」`)
  if (!canViewAll.value) scope.value = 'mine'
  await afterChange()
}

function openConfirm(row) {
  confirmDlg.row = row
  confirmDlg.note = row.confirm_note || ''
  confirmDlg.open = true
}

async function submitConfirm() {
  if (!confirmDlg.row) return
  confirmDlg.saving = true
  try {
    await api.post(`/api/recon/docs/${confirmDlg.row.id}/confirm`, { note: confirmDlg.note || null })
    ElMessage.success(`单据 ${confirmDlg.row.erp_doc_no} 已确认对账，进入待关账复核`)
    confirmDlg.open = false
    await afterChange()
  } catch (err) {
    if (err.status === 409 || err.status === 403) {
      confirmDlg.open = false
      await afterChange()
    }
  } finally {
    confirmDlg.saving = false
  }
}

async function unconfirmDoc(row) {
  await ElMessageBox.confirm(`确认撤回单据 ${row.erp_doc_no} 的对账确认？`, '撤回对账确认', { type: 'warning' })
  await api.post(`/api/recon/docs/${row.id}/unconfirm`)
  ElMessage.success('已撤回对账确认')
  await afterChange()
}

function openCloseSingle(row) {
  closeDlg.rows = [row]
  closeDlg.note = ''
  closeDlg.open = true
}

function openBatchClose() {
  if (!selectedDocs.value.length) return
  closeDlg.rows = [...selectedDocs.value]
  closeDlg.note = ''
  closeDlg.open = true
}

async function submitClose() {
  if (!closeDlg.rows.length) return
  closeDlg.saving = true
  try {
    if (closeDlg.rows.length === 1) {
      await api.post(`/api/recon/docs/${closeDlg.rows[0].id}/close`, { note: closeDlg.note || null })
      ElMessage.success(`单据 ${closeDlg.rows[0].erp_doc_no} 已关账`)
    } else {
      const r = await api.post('/api/recon/docs/close-batch', {
        ids: closeDlg.rows.map(x => x.id),
        note: closeDlg.note || null
      })
      ElMessage.success(`已批量关账 ${r.count} 张单据`)
    }
    closeDlg.open = false
    clearSelection()
    await afterChange()
  } finally {
    closeDlg.saving = false
  }
}

function openReopen(row) {
  reopenDlg.row = row
  reopenDlg.note = ''
  reopenDlg.open = true
}

async function submitReopen() {
  if (!reopenDlg.row) return
  reopenDlg.saving = true
  try {
    await api.post(`/api/recon/docs/${reopenDlg.row.id}/reopen`, { note: reopenDlg.note || null })
    ElMessage.success(`单据 ${reopenDlg.row.erp_doc_no} 已退回重对`)
    reopenDlg.open = false
    await afterChange()
  } finally {
    reopenDlg.saving = false
  }
}

function periodReady(row) {
  if (row.closed || row.is_current_or_future) return false
  const upto = periods.value.filter(p => p.period <= row.period)
  return upto.every(p => !p.unclosed_docs && !p.pending_reversals)
}

function closeBlockedTip(row) {
  if (row.is_current_or_future) return '只能关闭已结束的会计月份'
  const upto = periods.value.filter(p => p.period <= row.period)
  const unclosed = upto.reduce((a, p) => a + (p.unclosed_docs || 0), 0)
  const revs = upto.reduce((a, p) => a + (p.pending_reversals || 0), 0)
  const parts = []
  if (unclosed) parts.push(`${unclosed} 张单据未逐单关账`)
  if (revs) parts.push(`${revs} 笔待复核冲销`)
  return parts.length ? `${row.period} 及之前尚有 ${parts.join('、')}，请先完成再执行月度关账` : ''
}

async function closePeriod(p) {
  await ElMessageBox.confirm(`确认对 ${p} 执行月末总关账？关账后该月单据、核销与冲销将全面锁定。`, '月末总关账', { type: 'warning' })
  await api.post(`/api/recon/close/${p}`)
  ElMessage.success(`${p} 已完成月末总关账`)
  await afterChange()
}

function openEntry() {
  tab.value = pickTab(entry.tab)
  scope.value = ['mine', 'unclaimed'].includes(entry.scope) ? entry.scope : (canViewAll.value ? 'all' : 'mine')
  clearFilters()
  clearSelection()
  closeDetailDrawer()
  docs.value = []
  pager.total = 0
  if (tab.value === 'docs' && entry.record !== undefined) {
    // 参数缺失与参数无效分开处理，损坏的链接不能回退到列表中的其他单据。
    recordId.value = businessId(entry.record) ?? 0
  } else if (tab.value === 'close' && entry.period !== undefined) {
    focusPeriod.value = typeof entry.period === 'string' && /^\d{4}-(0[1-9]|1[0-2])$/.test(entry.period) ? entry.period : ''
    periods.value = []
  } else {
    stateFilter.value = entry.unclosed === '1' ? 'UNCLOSED' : (typeof entry.state === 'string' ? entry.state : '')
    periodFilter.value = typeof entry.period === 'string' ? entry.period : ''
    onlyIssues.value = entry.issues === '1'
    searchQ.value = typeof entry.q === 'string' ? entry.q : ''
  }
  return load()
}

// 返回主表时恢复外层页面和表内滚动位置，仍按原规则刷新单据及可操作状态。
const pageEl = ref(null)
let returnScroll = null
onBeforeRouteLeave(to => {
  materialDetail.value = null
  timeDlg.open = false
  closeDetailDrawer()
  if (to.name === 'recon-materials' || to.path.startsWith('/req/') || to.path === '/returns' || to.path === '/issue') {
    returnScroll = {
      pageTop: pageEl.value?.parentElement?.scrollTop ?? 0,
      top: matrixEl.value?.scrollTop ?? 0,
      left: matrixEl.value?.scrollLeft ?? 0
    }
  }
})

useRefresh(() => {
  if (returnScroll !== null) {
    const { pageTop, top, left } = returnScroll
    returnScroll = null
    nextTick(() => matrixEl.value?.scrollTo({ top, left }))
    // 页签切换时旧页面会在下一帧移出布局，过早恢复外层滚动会被浏览器重新定位。
    requestAnimationFrame(() => requestAnimationFrame(() => {
      if (pageEl.value?.isConnected) pageEl.value.parentElement?.scrollTo({ top: pageTop })
    }))
    return load()
  }
  if (entry.record !== undefined || entry.event !== undefined || entry.issues === '1' ||
      (entry.tab === 'close' && entry.period !== undefined)) return openEntry()
  return load()
}, openEntry)
</script>

<style scoped>
:deep(.el-table .todo-focus > .el-table__cell) {
  background: var(--brand-soft);
}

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
}
.guide-trigger:hover { background: #e1eeff; }
.scope-info { display: flex; flex-wrap: wrap; gap: 3px 12px; }
.scope-info a { color: var(--brand); }
.scope-info a:hover { text-decoration: underline; }

.rg-wrap { display: flex; flex-direction: column; gap: 10px; }
.rg-head { display: flex; flex-direction: column; gap: 3px; padding-bottom: 8px; border-bottom: 1px solid var(--line-soft); }
.rg-head b { font-size: 14px; color: var(--ink); }
.rg-list { display: flex; flex-direction: column; gap: 8px; }
.rg-item { padding: 8px 10px; border-radius: 8px; background: var(--surface-sub); border: 1px solid var(--line-soft); }
.rg-top { display: flex; align-items: center; gap: 8px; }
.rg-badge { font-size: 11.5px; font-weight: 700; padding: 1px 7px; border-radius: 5px; }
.rg-badge.tone-warn { background: #fef3c7; color: var(--warn); }
.rg-badge.tone-primary { background: #e8f1ff; color: var(--brand); }
.rg-badge.tone-ok { background: #e7f6ee; color: var(--ok); }
.rg-title { font-size: 13px; font-weight: 700; color: var(--ink); }
.rg-desc { font-size: 12px; color: var(--ink2); margin-top: 4px; line-height: 1.5; }

.stat-bar {
  display: flex;
  align-items: stretch;
  background: var(--surface);
  border: 1px solid var(--line);
  border-radius: var(--radius);
  margin-bottom: 12px;
  overflow: hidden;
}
.stat-item {
  flex: 1 1 0;
  min-width: 0;
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 3px;
  padding: 10px 14px;
  background: transparent;
  border: none;
  cursor: pointer;
  text-align: left;
  transition: background 0.14s, box-shadow 0.14s;
}
.stat-item:hover { background: var(--surface-sub); }
.stat-item:focus-visible { outline: 2px solid var(--brand); outline-offset: -2px; }
.stat-item.active { background: #f4f8ff; box-shadow: inset 0 -2px 0 var(--brand); }
.stat-item.danger { background: #fff9f8; }
.stat-item.danger.active { background: #fff2f0; box-shadow: inset 0 -2px 0 var(--bad); }
.stat-item.warn { background: #fffcf5; }
.stat-item.warn.active { background: #fff7e6; box-shadow: inset 0 -2px 0 var(--warn); }
.stat-divider { width: 1px; background: var(--line-soft); margin: 10px 0; flex: none; }
.stat-divider.strong { background: #d6e0ed; margin: 6px 0; }
.st-head { width: 100%; display: flex; align-items: center; justify-content: space-between; gap: 6px; }
.st-label { font-size: 12px; color: var(--ink2); font-weight: 500; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.st-tag {
  flex: none;
  font-size: 11px;
  line-height: 17px;
  padding: 0 6px;
  border-radius: 999px;
  font-weight: 600;
}
.st-tag.gate { background: #fef3c7; color: var(--warn); }
.st-val { font-size: 21px; font-weight: 700; line-height: 1.25; display: inline-flex; align-items: baseline; gap: 3px; }
.st-val small { font-size: 12px; font-weight: 400; color: var(--ink2); }
.st-val.ink { color: var(--ink); }
.st-val.b { color: var(--brand); }
.st-val.a { color: var(--warn); }
.st-val.g { color: var(--ok); }
.st-val.bad { color: var(--bad); }
.st-val.muted-v { color: var(--ink3); }
.st-note {
  width: 100%;
  display: flex;
  align-items: center;
  gap: 5px;
  font-size: 11.5px;
  color: var(--ink2);
  white-space: nowrap;
  overflow: hidden;
}
.st-note-txt { min-width: 0; overflow: hidden; text-overflow: ellipsis; }
.st-sep { flex: none; color: var(--ink3); }
.st-sublink {
  flex: none;
  padding: 0;
  border: 0;
  background: transparent;
  font: inherit;
  font-weight: 600;
  color: var(--brand);
  cursor: pointer;
}
.st-sublink.warn { color: var(--warn); }
.st-sublink:hover { text-decoration: underline; }

.tab-lbl { display: inline-flex; align-items: center; gap: 6px; }
.tab-badge {
  display: inline-flex; align-items: center; justify-content: center;
  min-width: 18px; height: 18px; padding: 0 5px; border-radius: 9px;
  font-size: 11px; font-weight: 700;
}
.tab-badge.bad { background: #fee2e2; color: #c0392b; }
.tab-badge.warn { background: #fef3c7; color: #b46a00; }

.batch-bar {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 8px 14px;
  margin-bottom: 10px;
  border-radius: 8px;
  background: #edf4ff;
  border: 1px solid #c6dcfb;
  font-size: 13px;
}

.doc-filters { container-type: inline-size; gap: 8px; }
.flow-filters, .list-actions { display: inline-flex; align-items: center; }
.flow-filters :deep(.el-radio-button:first-child .el-radio-button__inner) { border-radius: 0; }
.flow-select {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  cursor: pointer;
  height: 24px;
  padding: 0 8px;
  border: 1px solid var(--el-border-color);
  border-right: 0;
  border-radius: 4px 0 0 4px;
  font-size: 12px;
  background: var(--surface);
  color: var(--el-text-color-regular);
}
.flow-select.active { color: white; background: var(--el-color-primary); border-color: var(--el-color-primary); }
.flow-select:hover:not(.active) { color: var(--el-color-primary); }
.list-actions { gap: 10px; margin-left: auto; }
.doc-search { width: 245px; }
.filter-tail { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; flex: 1 1 auto; }
@container (min-width: 1340px) and (max-width: 1550px) {
  .doc-search { width: clamp(155px, 100cqw - 1280px, 245px); }
  .doc-filters :deep(.el-select) { max-width: 122px; }
  .doc-filters :deep(.el-radio-button__inner) { padding-inline: 8px; }
}

.docs-table {
  container-type: inline-size;
  min-height: 120px;
  font-size: 12px;
  line-height: 1.45;
  font-variant-numeric: tabular-nums;
  color: #344760;
}
.matrix-panel {
  background: var(--surface);
  border: 1px solid #dbe4ef;
  border-radius: 9px;
  overflow: hidden;
}
.matrix-tools, .period-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 5px 18px;
  padding: 7px 14px;
  color: #526985;
}
.matrix-tools strong { color: var(--ink); font-size: 13px; }
.matrix-tools b { margin-left: 4px; }
.matrix-tools .dbl-hint {
  padding: 2px 9px;
  border-radius: 999px;
  background: #edf5ff;
  border: 1px solid #cce0fc;
  color: #1c58b3;
  font-size: 11.5px;
}
.matrix-tools .el-button, .period-bar .el-button { margin-left: auto; }
.bad { color: var(--bad); }
.selected-count { color: var(--brand); }
.matrix-scroll {
  container-type: inline-size;
  overflow: auto;
  max-height: max(540px, calc(100dvh - 112px));
  scroll-padding: 40px 120px 0 0;
}
.period-bar { background: #eff4fb; }
.period-bar progress { width: 78px; height: 6px; accent-color: var(--ok); }
.period-toggle, .ledger .plain {
  padding: 0;
  font: inherit;
  text-align: left;
  cursor: pointer;
  color: inherit;
  border: none;
  background: transparent;
}
.period-toggle { display: inline-flex; align-items: center; gap: 8px; color: #224c80; }
.period-toggle b { font-size: 14px; }
.lock-mark { color: #5e6b7a; background: #edf1f5; padding: 0 4px; border-radius: 3px; }

/* 统一表头与主单列宽。主表保持扁平不展开，明细通过右侧抽屉或独立页核对。 */
.ledger {
  width: 100%;
  min-width: 1290px;
  table-layout: fixed;
  border-spacing: 0;
  font-size: 12.5px;
  text-align: left;
}
.ledger .sel { width: 26px; }
.ledger .per { width: 98px; }
.ledger .req-time { width: 6.4%; }
.ledger .req-number { width: 9.75%; }
.ledger .applicant { width: 4.8%; }
.ledger .out { width: 9.9%; }
.ledger .ret { width: 8.35%; }
.ledger .qty { width: 11.75%; }
.ledger .dates { width: 8.5%; }
.ledger .keeper { width: 5.9%; }
.ledger .check { width: 9.15%; }
.ledger .state { width: 6.4%; }
.ledger thead { position: sticky; top: 0; z-index: 4; }
.ledger th {
  background: #f4f7fb;
  border-block: 1px solid #dfe7f1;
  font-weight: 600;
  color: #374c69;
  height: 38px;
  white-space: nowrap;
  padding: 0 7px;
}
.ledger td { padding: 7px; overflow-wrap: anywhere; border-bottom: 1px solid #e6ecf3; vertical-align: middle; }
.ledger .center { padding-inline: 0; text-align: center; }
.ledger .entry { --row-bg: var(--surface); background: var(--row-bg); }
.entry.clickable { cursor: pointer; }
.ledger .entry:hover { --row-bg: #f7faff; }
.ledger .entry.inspecting, .ledger .entry.focused, .ledger .entry.selected { --row-bg: #eff6ff; }
.entry.inspecting td:first-child, .entry.focused td:first-child { box-shadow: inset 3px 0 0 var(--brand); }
.ledger .group-td { padding: 0; }
.period-bar {
  width: min(calc(100cqw - 2px), 100%);
  position: sticky;
  left: 0;
}
.ledger input[type="checkbox"] {
  width: 14px;
  height: 14px;
  margin: 0;
  vertical-align: middle;
  accent-color: var(--brand);
  cursor: pointer;
}
.ledger input:disabled { cursor: not-allowed; }
.ledger .plain:hover { color: var(--brand); }
.ledger .period-heading { padding: 4px 6px 4px 4px; }
.ledger .month { padding-left: 11px; white-space: nowrap; }
.period-select { width: 88px; vertical-align: middle; }
.period-select :deep(.el-select__wrapper) {
  padding-inline: 7px;
  gap: 2px;
  min-height: 26px;
  box-shadow: 0 0 0 1px #c6d5e9 inset;
  background: var(--surface);
}
.period-select :deep(.el-select__placeholder) { color: #355072; font-weight: 600; }
.period-select :deep(.el-select__caret) { font-size: 12px; color: #627897; }
.period-select.chosen :deep(.el-select__wrapper), .period-select :deep(.el-select__wrapper.is-focused) {
  box-shadow: 0 0 0 1px #6396ee inset;
}
.period-select.chosen :deep(.el-select__placeholder) { color: #165bc2; }

.ledger .subline { display: block; color: #5e728c; margin-top: 2px; font-size: 12px; }
.ledger .subline .el-icon { vertical-align: middle; }
.ledger .subtle { font-size: 12px; color: #748496; }
.ledger .earliest { color: #6e527f; }
.ledger .ref-no { font: 600 12.5px/1.5 Consolas, Menlo, monospace; letter-spacing: -0.15px; }
.ledger .ref-no a, .ledger .doc-no, .ledger .ret-no, .material-count { color: #1a5dc2; }
.ledger .ref-no a { font-weight: 400; }
.ledger button.ref-no:hover, .time-link:hover, .req-stamp:hover { text-decoration: underline; }
.ledger .req-reveal {
  display: inline-flex;
  gap: 4px;
  align-items: center;
  color: #4c6686;
  font-size: 12px;
  margin-top: 3px;
}
.ledger .ret-no { display: block; width: fit-content; line-height: 1.65; font-weight: 500; }
.ledger .ret-no + .ret-no { margin-top: 1px; }
.applicant-cell { color: #263953; }
.applicant-cell span { display: block; line-height: 1.65; }
.refs-list { font-size: 13px; color: #203956; line-height: 1.5; max-height: 330px; overflow: auto; padding-inline: 3px; }
.refs-list b { font-size: 14px; }
.refs-list p { font-size: 12px; margin: 3px 0 9px; color: #60718a; }
.ref-line { border-top: 1px solid #e4ebf4; padding: 9px 0; }
.ref-line:last-child { padding-bottom: 1px; }
.ref-line a { font-size: 12px; }
.ref-line code { font: 13px Consolas, monospace; }
.ledger .qrow { display: flex; align-items: baseline; flex-wrap: wrap; gap: 0 4px; }
.qrow i::before { content: '·'; color: #99a9b8; }
.qrow b { color: #1a3451; font-weight: 600; }
.qrow .positive, .ledger .time-link .confirmed { color: var(--brand); }
.qrow .slash { color: #8495aa; }
.ledger .time-link { display: grid; font-size: 12px; line-height: 1.4; color: #304867; }
.time-link em { font-style: normal; margin-right: 6px; color: #64778d; }
.time-link .done, .time-link .done em { color: #167452; }

.conclusion, .state-tag {
  width: 100%;
  text-align: center;
  padding: 2px 3px;
  color: #426183;
  font-weight: 500;
  border-radius: 4px;
  line-height: 1.5;
  font-size: 12px;
  background: #edf2f8;
}
.conclusion.success, .state-tag.CLOSED { color: #147550; background: #e5f6ec; }
.conclusion.warning, .state-tag.CONFIRMED { color: #ab5109; background: #fff2db; }
.conclusion.primary, .state-tag.PENDING { color: #1759b6; background: #e5f0ff; }
.conclusion.danger { color: #b4382a; background: #ffedea; }
.verdicts { display: flex; align-items: center; gap: 3px; font-size: 11px; margin-top: 4px; }
.verdicts span {
  color: #1d7652;
  background: #eff8f4;
  text-align: center;
  flex: 1;
  border-radius: 3px;
  line-height: 1.55;
  white-space: nowrap;
}
.verdicts span.failed { color: #be3528; background: #ffede8; font-weight: 600; }
.state-tag + .subline { text-align: center; }
.ledger .action-column { position: sticky; right: 0; z-index: 2; border-left: 1px solid #e7ecf2; padding-left: 12px; }
.ledger td.action-column { background: var(--row-bg); cursor: default; }
.op-row { display: flex; align-items: center; flex-wrap: wrap; gap: 3px 8px; }
.op-row :deep(.el-button) {
  margin: 0;
  padding: 4px 0;
  color: #1d65cc;
  background: none;
  border: 0;
  height: auto;
  line-height: 1.4;
}
.op-row :deep(.el-button--primary) { color: #1557bb; font-weight: 600; }
.op-row :deep(.el-button--warning) { color: #b15b06; }
.op-row :deep(.detail-op) { color: #4f647f; font-weight: 500; }
.op-row :deep(.el-button:hover) { text-decoration: underline; }

@container (max-width: 1450px) {
  .ledger .ref-no { font-size: 12px; }
  .ledger td, .ledger th { padding-inline: 5px; }
  .ledger .action-column { padding-inline: 6px; }
  .op-row { gap: 1px 6px; }
  .ledger .qrow { column-gap: 3px; }
  .verdicts { font-size: 10.8px; gap: 2px; }
}
@container (max-width: 1410px) {
  .ledger .sel { width: 24px; }
  .ledger .per { width: 95px; }
  .op-row { gap: 2px 5px; }
  .ledger .action-column { padding-inline: 4px; }
  .op-row :deep(.el-button) { font-size: 11.5px; }
}
@container (max-width: 1360px) {
  .ledger .qrow { gap: 2px; }
  .ledger .entry .subline.qrow { font-size: 11.5px; }
  .verdicts { font-size: 10.5px; }
}
@container (max-width: 1316px) {
  .ledger .action-column { box-shadow: -3px 0 8px -5px #8699b8; }
}
@container (max-width: 920px) {
  .matrix-tools, .period-bar { gap: 5px 9px; }
}
@container (max-width: 660px) {
  .batch-bar { flex-wrap: wrap; }
  .matrix-tools { padding-inline: 8px; }
  .matrix-tools .el-button { margin-left: 0; }
}

:deep(.recon-time-dialog) { max-width: calc(100vw - 28px); }
.rd-head { display: flex; flex-direction: column; gap: 6px; width: 100%; padding-right: 8px; }
.rd-head-top { display: flex; align-items: center; flex-wrap: wrap; gap: 6px 10px; }
.rd-kind { font-size: 12px; color: var(--ink2); font-weight: 500; }
.rd-doc-no { font-size: 15px; font-weight: 700; color: var(--brand); }
.rd-state { width: auto; padding: 2px 8px; }
.rd-lock { font-size: 12px; color: #5e6b7a; display: inline-flex; align-items: center; gap: 3px; }
.rd-nav { margin-left: auto; display: inline-flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.rd-pos { font-size: 12px; color: var(--ink2); }
.rd-full-link { font-size: 12.5px; color: var(--brand); font-weight: 500; }
.rd-full-link:hover { text-decoration: underline; }
.rd-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 14px;
  font-size: 12px;
  color: var(--ink2);
}
.rd-meta b { color: var(--ink); font-weight: 600; }
.rd-meta a { color: var(--brand); font-family: Consolas, Menlo, monospace; }
.rd-meta a:hover { text-decoration: underline; }
.rd-body { min-height: 220px; }
.rd-foot { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 8px; width: 100%; }
.rd-foot-left, .rd-foot-right { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; }
.time-records {
  display: grid;
  grid-template-columns: max-content minmax(0, 1fr);
  gap: 10px 20px;
  padding-top: 16px;
  border-top: 1px solid var(--line);
  line-height: 1.5;
  font-variant-numeric: tabular-nums;
}
.allocation { display: flex; flex-wrap: wrap; gap: 2px 12px; align-items: baseline; }
.allocation + .allocation { margin-top: 6px; }
.time-records dt { color: var(--ink2); }
.time-records dd { margin: 0; white-space: pre-wrap; overflow-wrap: anywhere; color: var(--ink); }

.dlg-doc-list { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
.pager-bar { display: flex; justify-content: flex-end; padding: 10px 0; }
.pager-bar :deep(.el-pagination) { flex-wrap: wrap; row-gap: 6px; }

@media (max-width: 960px) {
  .stat-bar { flex-wrap: wrap; }
  .stat-item { flex: 1 1 180px; border-bottom: 1px solid var(--line-soft); }
  .stat-divider { display: none; }
}
</style>

<style>
.recon-detail-drawer .el-drawer__header {
  margin-bottom: 0;
  padding: 14px 20px 12px;
  border-bottom: 1px solid var(--line);
}
.recon-detail-drawer .el-drawer__body {
  padding: 10px 16px 16px;
}
.recon-detail-drawer .el-drawer__footer {
  padding: 12px 20px;
  border-top: 1px solid var(--line);
}
</style>
