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

    <!-- 态势总览条 -->
    <div v-if="sum" class="stat-bar">
      <button
        type="button"
        class="stat-item"
        :class="{ active: tab === 'docs' && recordId === null && !onlyIssues && !stateFilter }"
        @click="focusDocs({ state: '', onlyIssues: false })"
      >
        <span class="st-label">在管对账单据</span>
        <span class="st-val num b">{{ sum.docs ?? 0 }}</span>
        <span class="st-note">已对平 {{ sum.matched_docs ?? 0 }} · 在制 {{ sum.in_use_docs ?? 0 }}</span>
      </button>

      <div class="stat-divider" />

      <button
        type="button"
        class="stat-item"
        :class="{ active: tab === 'docs' && onlyIssues, danger: issueCount > 0 }"
        @click="focusDocs({ state: showUnclosedIssues ? 'UNCLOSED' : '', onlyIssues: true })"
      >
        <span class="st-label">{{ showUnclosedIssues ? '未关账异常单据' : '核对异常单据' }}</span>
        <span class="st-val num" :class="issueCount ? 'bad' : 'g'">{{ issueCount }}</span>
        <span v-if="showUnclosedIssues" class="st-note">待对账或待财务关账</span>
        <span v-else class="st-note">
          {{ sum.diff_rate != null ? `异常率 ${sum.diff_rate}%（目标 < ${sum.target}%）` : '源单 / 物料 / 数量核对' }}
        </span>
      </button>

      <div class="stat-divider" />

      <button
        type="button"
        class="stat-item"
        :class="{ active: tab === 'docs' && stateFilter === 'PENDING', warn: (sum.pending_confirm ?? 0) > 0 }"
        @click="focusDocs({ state: 'PENDING', onlyIssues: false })"
      >
        <span class="st-label">① 待对账确认</span>
        <span class="st-val num" :class="sum.pending_confirm ? 'a' : 'g'">{{ sum.pending_confirm ?? 0 }}</span>
        <span class="st-note">
          领料对账员核对确认<template v-if="sum.unclaimed_docs"> · 待认领 {{ sum.unclaimed_docs }}</template>
        </span>
      </button>

      <div class="stat-divider" />

      <button
        type="button"
        class="stat-item"
        :class="{ active: tab === 'docs' && stateFilter === 'CONFIRMED', warn: (sum.pending_close ?? 0) > 0 }"
        @click="focusDocs({ state: 'CONFIRMED', onlyIssues: false })"
      >
        <span class="st-label">② 待财务关账</span>
        <span class="st-val num" :class="sum.pending_close ? 'b' : 'muted-v'">{{ sum.pending_close ?? 0 }}</span>
        <span class="st-note">关账复核员审阅并决定关账</span>
      </button>

      <div class="stat-divider" />

      <button
        type="button"
        class="stat-item"
        :class="{ active: tab === 'docs' && stateFilter === 'CLOSED' }"
        @click="focusDocs({ state: 'CLOSED', onlyIssues: false })"
      >
        <span class="st-label">已关账单据</span>
        <span class="st-val num g">{{ sum.closed_docs ?? 0 }}</span>
        <span class="st-note">单据已由财务确认关账</span>
      </button>

      <template v-if="canViewReversals">
        <div class="stat-divider" />
        <button
          type="button"
          class="stat-item"
          :class="{ active: tab === 'reversals', warn: (sum.pending_reversals ?? 0) > 0 }"
          @click="tab = 'reversals'"
        >
          <span class="st-label">待复核冲销</span>
          <span class="st-val num" :class="sum.pending_reversals ? 'a' : 'g'">{{ sum.pending_reversals ?? 0 }}</span>
          <span class="st-note" title="月结前须由其他具有关账复核权限的人员处理">需关账复核权限</span>
        </button>
      </template>
    </div>

    <!-- 3 个聚焦页签 -->
    <el-tabs v-model="tab" class="page-tabs">
      <!-- 1. 单据对账与关账 -->
      <el-tab-pane name="docs">
        <template #label>
          <span class="tab-lbl">
            单据对账与关账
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
              <el-radio-button value="CONFIRMED">待财务关账</el-radio-button>
              <el-radio-button value="CLOSED">已关账</el-radio-button>
            </el-radio-group>
          </div>

          <el-date-picker
            v-model="periodFilter"
            type="month"
            value-format="YYYY-MM"
            clearable
            size="small"
            placeholder="全部账期"
            style="width: 126px"
            @change="onPeriodChange"
          />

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
              placeholder="搜单号 / 源单 / 物料编码 / 名称 / 项目 / 领用人"
              class="doc-search"
              @keyup.enter="onFilterChange"
              @clear="onFilterChange"
            >
              <template #prefix><el-icon><Search /></el-icon></template>
            </el-input>

            <el-button v-if="hasFilters" size="small" link type="primary" @click="resetFilters">重置</el-button>
            <div class="list-actions">
              <el-button v-if="expandableIds.size" size="small" link @click="toggleExpandAll">
                {{ allExpanded ? '收起全部明细' : '展开全部明细' }}
              </el-button>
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
        <div v-loading="loading" class="docs-table" :class="{ selectable: canClose }">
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

          <div v-if="docs.length" class="matrix-panel">
            <div class="matrix-tools">
              <strong>本页核对</strong>
              <span v-for="check in checks" :key="check.key">
                {{ check.label }}异常 <b :class="{ bad: check.count }">{{ check.count }}</b>
              </span>
              <el-button link size="small" type="primary" :disabled="loading || !issueRows.length" @click="nextIssue">
                下一张异常单 <el-icon><ArrowRight /></el-icon>
              </el-button>
              <el-switch v-if="recordId === null" v-model="groupByPeriod" size="small"
                active-text="按账期分组" @change="foldedPeriods.clear()" />
            </div>
            <div ref="matrixEl" class="matrix-scroll" tabindex="0" role="region" aria-label="对账单据列表">
              <table class="doc-matrix" :class="{ grouped: groupByPeriod }">
                <colgroup>
                  <col v-if="canClose" class="select-col">
                  <col class="toggle-col">
                  <col v-if="!groupByPeriod" class="period-col">
                  <col class="out-col">
                  <col class="in-col">
                  <col class="totals-col">
                  <col class="time-col">
                  <col v-for="check in checks" :key="check.key" class="check-col">
                  <col class="result-col">
                  <col>
                </colgroup>
                <thead>
                  <tr>
                    <th v-if="canClose" scope="col" class="center" title="全选本页可关账单据">
                      <input type="checkbox" aria-label="全选本页可关账单据"
                        :disabled="loading || !selectableDocs.length" :checked="allSelected"
                        :indeterminate="!!selectedDocs.length && !allSelected" @change="selectAll($event.target.checked)">
                    </th>
                    <th scope="col" aria-label="展开明细"></th>
                    <th v-if="!groupByPeriod" scope="col">账期</th>
                    <th scope="col">其他出库单</th>
                    <th scope="col">其他入库单</th>
                    <th scope="col">物料与数量汇总</th>
                    <th scope="col">时间信息</th>
                    <th v-for="check in checks" :key="check.key" scope="col" class="center">{{ check.label }}</th>
                    <th scope="col">核对结论</th>
                    <th scope="col">流转与操作</th>
                  </tr>
                </thead>
                <tbody v-for="group in periodGroups" :key="group.period">
                  <tr v-if="groupByPeriod" class="period-row">
                    <th scope="rowgroup" :colspan="columnCount">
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
                    </th>
                  </tr>
                  <template v-for="row in group.rows" :key="row.id">
                    <tr v-show="!foldedPeriods.has(group.period)" class="doc-row" :data-record="row.id"
                      :class="{
                        'can-expand': expandableIds.has(row.id), issue: row.issue_count > 0,
                        focused: row.id === recordId || row.id === activeIssueId,
                        open: expandedIds.has(row.id), selected: selectedIds.has(row.id)
                      }" @click="onDocClick(row, $event)">
                      <td v-if="canClose" class="center" @click.stop>
                        <input v-model="selectedIds" type="checkbox" :value="row.id"
                          :aria-label="'选择 ' + row.erp_doc_no" :disabled="loading || !row.can_close">
                      </td>
                      <td class="center">
                        <button
                          v-if="expandableIds.has(row.id)" type="button" class="doc-toggle"
                          :aria-expanded="expandedIds.has(row.id)"
                          :aria-label="(expandedIds.has(row.id) ? '收起 ' : '展开 ') + row.erp_doc_no"
                          @click.stop="toggleRowExpand(row)"
                        >
                          <el-icon :size="14"><ArrowDown v-if="expandedIds.has(row.id)" /><ArrowRight v-else /></el-icon>
                        </button>
                      </td>
                      <td v-if="!groupByPeriod" class="mono">{{ row.period }}</td>
                      <td>
                        <div class="doc-identity">
                          <button
                            v-if="expandableIds.has(row.id)" type="button" class="mono doc-no"
                            :aria-expanded="expandedIds.has(row.id)" @click.stop="toggleRowExpand(row)"
                          >{{ row.erp_doc_no }}</button>
                          <b v-else class="mono doc-no">{{ row.erp_doc_no }}</b>
                          <el-tag size="small" effect="plain" :type="row.doc_type === 'TL' ? 'danger' : row.doc_type === 'AB' ? 'info' : 'primary'">
                            {{ row.doc_type === 'TL' ? '孤立退库单' : (DOC_TYPES[row.doc_type] || row.doc_type) }}
                          </el-tag>
                          <el-tag v-if="!row.erp_approved" size="small" type="danger" effect="dark">未审/作废</el-tag>
                        </div>
                        <div class="cell-sub">
                          <span v-if="row.projects?.length" class="mono">{{ row.projects.join('、') }}</span>
                          <template v-if="row.projects?.length && row.applicants?.length"> · </template>
                          {{ row.applicants?.join('、') }}
                          <template v-if="!row.projects?.length && !row.applicants?.length">{{ row.erp_bill_type || '—' }}</template>
                        </div>
                      </td>
                      <td>
                        <span v-if="!row.in_docs?.length" class="muted">无关联退库单</span>
                        <span v-else-if="expandedIds.has(row.id) && row.doc_type !== 'TL'" class="muted">
                          {{ row.in_docs.length }} 张退库单 · 见下方明细
                        </span>
                        <div v-else class="indoc-list">
                          <span v-for="ind in row.in_docs" :key="ind.doc_id" class="indoc-item">
                            <router-link v-if="hasPerm('erp:view')" class="mono" title="查看退库原单"
                              :to="erpLink(ind.doc_no)" @click.stop>{{ ind.doc_no }}</router-link>
                            <span v-else class="mono">{{ ind.doc_no }}</span>
                            <el-tag size="small" :type="linkTagType(ind.link_status)" effect="plain">{{ ind.link_status_name }}</el-tag>
                          </span>
                        </div>
                      </td>
                      <td>
                        <div class="cell-stack">
                          <span>
                            <router-link class="material-count" title="查看全部物料" @click.stop
                              :to="materialLocation(row.id, row.doc_type === 'TL' ? row.erp_doc_id : 'all')">
                              <b>{{ row.material_count }}</b> {{ row.doc_type === 'TL' ? '行' : '种' }}
                            </router-link> · 出 <b>{{ row.totals.out_qty }}</b> / 退 <b>{{ row.totals.in_qty }}</b>
                          </span>
                          <span class="cell-sub" title="耗用 · 登记退库 · 结存">
                            耗 {{ row.totals.consumed_qty }} · 登退 {{ row.totals.reg_return_qty }} · 结存
                            <b :style="{ color: +row.totals.balance_qty > 0 ? 'var(--brand)' : 'var(--ok)' }">{{ row.totals.balance_qty }}</b>
                          </span>
                        </div>
                      </td>
                      <td>
                        <button type="button" class="cell-stack time-link" title="查看时间记录与备注"
                          :aria-label="row.erp_doc_no + ' 时间记录与备注'" @click.stop="openTimes(row)">
                          <span v-if="row.doc_type !== 'TL'">出库：{{ row.times.out_doc_date || '—' }}</span>
                          <span v-if="row.times.latest_in_doc_date || row.doc_type === 'TL'" class="cell-sub">退库：{{ row.times.latest_in_doc_date || row.doc_date || '—' }}</span>
                          <span v-else-if="row.times.bound_at" class="cell-sub">绑定：{{ row.times.bound_at.slice(0, 10) }}</span>
                          <span v-if="row.closed_at" class="closed-date">关账：{{ row.closed_at.slice(0, 10) }}</span>
                          <span v-else-if="row.confirmed_at" class="confirmed-date">确认：{{ row.confirmed_at.slice(0, 10) }}</span>
                        </button>
                      </td>
                      <td v-for="check in checks" :key="check.key" class="center">
                        <span class="check-mark" :class="{ failed: !row[check.key] }" role="img"
                          :aria-label="check.label + (row[check.key] ? '通过' : '异常')">{{ row[check.key] ? '✓' : '×' }}</span>
                      </td>
                      <td>
                        <el-tag :type="checkTagType(row.check_status)" size="small" :effect="row.check_status === 'MATCHED' ? 'light' : 'plain'">
                          {{ row.check_status_name }}
                        </el-tag>
                        <div class="cell-sub">{{ row.handlers?.length ? '经手 ' + row.handlers.join('、') : '待认领' }}</div>
                      </td>
                      <td>
                        <div class="flow-state">
                          <i :class="row.state"></i>{{ row.state_name }}
                          <span v-if="row.state === 'CLOSED'" class="cell-sub">{{ row.closed_by }}</span>
                          <span v-else-if="row.state === 'CONFIRMED'" class="cell-sub">{{ row.confirmed_by }}</span>
                          <span v-if="row.period_closed" class="lock-mark">月度已锁</span>
                        </div>
                        <div class="op-row" @click.stop>
                          <el-button v-if="expandableIds.has(row.id)" size="small" link type="primary"
                            :aria-expanded="expandedIds.has(row.id)" @click="toggleRowExpand(row)">
                            {{ expandedIds.has(row.id) ? '收起' : '明细' }}
                          </el-button>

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
                    <tr v-if="expandedIds.has(row.id)" v-show="!foldedPeriods.has(group.period)" class="detail-row">
                      <td :colspan="columnCount">
                        <ReconDocExpansion :row="row" @open-material="materialDetail = $event" />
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
          description="如属合理业务情况（如在制未退完、跨月退库等）可在下方写明原因并提交财务关账复核；如属误绑或漏核销，建议先处理后再确认。"
        />
        <el-alert
          v-else
          type="success"
          show-icon
          :closable="false"
          style="margin-bottom: 12px"
          :title="`单据 ${confirmDlg.row.erp_doc_no} 核对结论：${confirmDlg.row.check_status_name}`"
          description="确认后单据将推送给关账复核员（财务）审阅并决定是否关账。"
        />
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
        <el-button type="primary" :loading="confirmDlg.saving" @click="submitConfirm">确认对账并流转财务</el-button>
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
            placeholder="选填：财务复核意见或合理差异说明"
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
import { DOC_TYPES } from '../utils'
import { useRefresh } from '../useRefresh'
import ReconDocExpansion from '../components/recon/ReconDocExpansion.vue'
import ReconMaterialDialog from '../components/recon/ReconMaterialDialog.vue'
import { canExpandDoc, checkTagType, erpLink, linkTagType, materialLocation } from '../utils/reconMaterials'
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
    desc: '关账复核员查看全部在管出库单的时间记录、关联退库单和物料明细，核实差异后可逐单或批量「关账」，也可「退回重对」。'
  },
  {
    step: '步骤 ③',
    tone: 'ok',
    title: '冲销复核与月末总关账',
    desc: '如有误登，可在物料详情的「单据溯源」中打开对应领用台账，在「事件流水」发起冲销。其他具有关账复核权限的人员可在「冲销复核」中通过或驳回。当月及之前全部在管出库单已逐单关账且没有待复核冲销时，方可执行「月末总关账」。'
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
// 月结门禁仍需校验全部历史月份，筛选仅应用于表格。
const visiblePeriods = computed(() => focusPeriod.value === null
  ? periods.value
  : periods.value.filter(p => p.period === focusPeriod.value))
const showUnclosedIssues = computed(() => onlyIssues.value && stateFilter.value === 'UNCLOSED')
const issueCount = computed(() => (showUnclosedIssues.value ? sum.value?.unclosed_issue_docs : sum.value?.issue_docs) ?? 0)
const refreshKey = ref(0)
const pager = reactive({ page: 1, pageSize: 50, total: 0 })
let docsSeq = 0

const expandedIds = ref(new Set())
const selectedIds = ref(new Set())

// 接口按账期和单据 ID 倒序分页。两种布局共用同一组行，切换时保留退库单的展开状态。
const matrixEl = ref(null)
const groupByPeriod = ref(false)
const foldedPeriods = reactive(new Set())
const activeIssueId = ref(null)
const columnCount = computed(() => 10 + Number(canClose.value) + Number(!groupByPeriod.value))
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
  await nextTick()
  matrixEl.value?.querySelector(`[data-record="${next.id}"]`)?.scrollIntoView({ block: 'nearest', inline: 'nearest' })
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
const expandableIds = computed(() => new Set(docs.value.filter(canExpandDoc).map(row => row.id)))
const allExpanded = computed(() => expandableIds.value.size > 0 && expandedIds.value.size === expandableIds.value.size)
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
  if (scope.value === 'unclaimed') return '公共待认领池当前为空，所有单据均已有明确经手人'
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
    ['提交申请', shortTime(t.req_created_at)], ['审核通过', shortTime(t.req_approved_at)],
    ['出库单日期', t.out_doc_date], ['出库绑定', shortTime(t.bound_at)],
    ['使用人签收', shortTime(t.signed_at)], ['退库登记', shortTime(t.return_event_at)],
    ['退库单日期', t.in_doc_dates?.join(' / ')], ['退库核销', shortTime(t.allocated_at), timeDlg.row?.in_docs],
    ['确认对账', shortTime(t.confirmed_at)], ['财务关账', shortTime(t.closed_at)]
  ]
})

function onDocClick(row, event) {
  if (event.target.closest('button, a, input, label') || window.getSelection()?.toString()) return
  toggleRowExpand(row)
}

function toggleRowExpand(row) {
  if (!expandableIds.value.has(row.id)) return
  if (expandedIds.value.has(row.id)) expandedIds.value.delete(row.id)
  else expandedIds.value.add(row.id)
}

function toggleExpandAll() {
  foldedPeriods.clear()
  expandedIds.value = allExpanded.value ? new Set() : new Set(expandableIds.value)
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
  onlyIssues.value = oi
  pager.page = 1
  loadDocs({ skipSync: true })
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
      expandedIds.value = new Set(expandableIds.value)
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
    if (items.length !== docs.value.length || items.some((row, i) => row.id !== docs.value[i].id || row.period !== docs.value[i].period)) {
      foldedPeriods.clear()
      matrixEl.value?.scrollTo({ top: 0, left: 0 })
    }
    docs.value = items
    if (!issueRows.value.some(row => row.id === activeIssueId.value)) activeIssueId.value = null
    expandedIds.value = new Set([...expandedIds.value].filter(id => expandableIds.value.has(id)))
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
  await api.post(`/api/recon/docs/${row.id}/claim`)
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
    ElMessage.success(`单据 ${confirmDlg.row.erp_doc_no} 已确认对账，流转财务关账`)
    confirmDlg.open = false
    await afterChange()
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
  expandedIds.value.clear()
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

// 从整单物料页返回时沿用当前筛选、展开行与滚动位置，仍按原规则刷新单据及可操作状态。
const pageEl = ref(null)
let returnScroll = null
onBeforeRouteLeave(to => {
  materialDetail.value = null
  timeDlg.open = false
  if (to.name === 'recon-materials') returnScroll = pageEl.value?.parentElement?.scrollTop ?? 0
})

useRefresh(() => {
  if (returnScroll !== null) {
    const top = returnScroll
    returnScroll = null
    nextTick(() => pageEl.value?.parentElement?.scrollTo({ top }))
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
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 2px;
  padding: 10px 14px;
  background: transparent;
  border: none;
  cursor: pointer;
  text-align: left;
  transition: background 0.14s;
}
.stat-item:hover { background: var(--surface-sub); }
.stat-item.active { background: #f4f8ff; box-shadow: inset 0 -2px 0 var(--brand); }
.stat-item.danger { background: #fff9f8; }
.stat-item.warn { background: #fffcf5; }
.stat-divider { width: 1px; background: var(--line-soft); margin: 10px 0; }
.st-label { font-size: 12px; color: var(--ink2); font-weight: 500; }
.st-val { font-size: 21px; font-weight: 700; line-height: 1.25; }
.st-val.b { color: var(--brand); }
.st-val.a { color: var(--warn); }
.st-val.g { color: var(--ok); }
.st-val.bad { color: var(--bad); }
.st-val.muted-v { color: var(--ink3); }
.st-note { font-size: 11.5px; color: var(--ink2); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 100%; }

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
  .doc-filters :deep(.el-date-editor) { max-width: 112px; }
  .doc-filters :deep(.el-select) { max-width: 122px; }
  .doc-filters :deep(.el-radio-button__inner) { padding-inline: 8px; }
}

.docs-table {
  container-type: inline-size;
  min-height: 120px;
  font-size: 12px;
  line-height: 1.45;
  font-variant-numeric: tabular-nums;
  color: #42546a;
}
.matrix-panel {
  background: var(--surface);
  border: 1px solid var(--line);
  border-radius: var(--radius);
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
.matrix-tools { border-bottom: 1px solid var(--line); }
.matrix-tools strong { color: var(--ink); font-size: 13px; }
.matrix-tools b { margin-left: 4px; }
.matrix-tools .el-button, .period-bar .el-button { margin-left: auto; }
.bad { color: var(--bad); }
.selected-count, .confirmed-date { color: var(--brand); }
.closed-date { color: var(--ok); }
.matrix-scroll {
  overflow: auto;
  max-height: max(380px, calc(100dvh - 335px));
  scroll-padding-top: 40px;
}
.doc-matrix {
  width: 100%;
  min-width: 1080px;
  border-spacing: 0;
  table-layout: fixed;
  --select-width: 2.42%;
  --toggle-width: 2.3%;
  --period-width: 4.72%;
  --doc-indent: calc(var(--select-width) + var(--toggle-width) + var(--period-width));
}
.docs-table:not(.selectable) .doc-matrix { --select-width: 0px; }
.doc-matrix.grouped { --period-width: 0px; }
.select-col { width: var(--select-width); }
.toggle-col { width: var(--toggle-width); }
.period-col { width: var(--period-width); }
.out-col { width: calc(24.18% - var(--doc-indent)); }
.in-col { width: 17.04%; }
.totals-col { width: 16.67%; }
.time-col { width: 9.37%; }
.check-col { width: 3.27%; }
.result-col { width: 9.5%; }
.doc-matrix th, .doc-matrix td { text-align: left; padding: 5px 8px; overflow-wrap: anywhere; }
.doc-matrix .center { text-align: center; padding-inline: 0; }
.doc-matrix thead { position: sticky; top: 0; z-index: 2; background: var(--surface-sub); }
.doc-matrix thead th { height: 37px; color: #43536b; font-weight: 600; font-size: 12.5px; }
.doc-matrix tr > * { border-bottom: 1px solid var(--line-soft); }
.doc-matrix tbody:last-child tr:last-child > * { border-bottom: none; }
.doc-matrix .period-row th { padding: 0; background: #eff4fb; font-weight: 400; }
.period-bar { border-block: 1px solid #dfebf9; }
.period-bar progress { width: 78px; height: 6px; accent-color: var(--ok); }
.doc-row { height: 65px; }
.doc-row.issue { background: #fffbf7; box-shadow: inset 3px 0 #e69a72; }
.doc-row.can-expand { cursor: pointer; }
.doc-row:hover, .doc-row.open { background: #f6faff; }
.doc-row.selected, .doc-row.focused { background: var(--brand-soft); }
.doc-row.focused { box-shadow: inset 3px 0 var(--brand); }
.doc-matrix .detail-row td { padding: 0; background: #fcfdff; }
.detail-row :deep(.child-row) { background: transparent; }
.detail-row :deep(.child-row:first-child) { border-top: none; }
.detail-row :deep(.child-row:hover) { background: var(--brand-soft); }
.doc-matrix input {
  width: 14px;
  height: 14px;
  margin: 0;
  vertical-align: middle;
  accent-color: var(--brand);
  cursor: pointer;
}
.doc-matrix input:disabled { cursor: not-allowed; }
.doc-toggle, button.doc-no, .time-link, .period-toggle {
  padding: 0;
  font: inherit;
  text-align: left;
  cursor: pointer;
  color: inherit;
  border: none;
  background: transparent;
}
.doc-toggle { display: grid; place-items: center; width: 100%; height: 30px; }
.period-toggle { display: inline-flex; align-items: center; gap: 8px; color: #224c80; }
.period-toggle b { font-size: 14px; }
.doc-identity, .indoc-item, .flow-state, .op-row { display: flex; flex-wrap: wrap; align-items: center; gap: 3px 6px; }
.doc-identity .doc-no { font: 700 12.5px Consolas, Menlo, monospace; overflow-wrap: anywhere; }
.doc-identity button.doc-no, .doc-toggle:hover, .material-count:hover, .time-link:hover { color: var(--brand); }
button.doc-no:hover, .time-link:hover { text-decoration: underline; }
.doc-matrix .cell-sub { overflow: visible; white-space: normal; }
.indoc-list { display: flex; flex-direction: column; gap: 4px; }
.indoc-item a, .material-count { color: inherit; }
.doc-row :deep(.el-tag--success) { color: var(--ok); }
.doc-row :deep(.el-tag--warning) { color: var(--warn); }
.doc-row :deep(.el-tag--danger:not(.el-tag--dark)) { color: var(--bad); }
.doc-row :deep(.el-tag) { max-width: 100%; height: auto; min-height: 20px; line-height: 1.4; white-space: normal; }
.doc-row :deep(.el-tag__content) { white-space: normal; }
.check-mark {
  display: inline-grid;
  place-items: center;
  width: 25px;
  height: 23px;
  font-size: 14px;
  font-weight: 600;
  border-radius: 5px;
  background: #edf8f1;
  color: var(--ok);
}
.check-mark.failed { background: #ffe4df; color: var(--bad); }
.flow-state { color: #33475e; margin-bottom: 3px; }
.flow-state i { width: 6px; height: 6px; border-radius: 50%; background: #8697ad; }
.flow-state .CLOSED { background: #2e9d68; }
.flow-state .CONFIRMED { background: #e59c2e; }
.lock-mark { color: #5e6b7a; background: #edf1f5; padding: 0 4px; border-radius: 3px; }
.op-row { gap: 4px 10px; }
.op-row :deep(.el-button + .el-button) { margin-left: 0; }
.op-row :deep(.el-button.is-link) { padding: 2px 0; }
.op-row :deep(.el-button--primary.is-link) { color: var(--brand); }
.op-row :deep(.el-button--warning.is-link) { color: var(--warn); }
@container (max-width: 1490px) {
  .doc-row td, .doc-matrix thead th { padding-inline: 5px; }
  .doc-identity, .indoc-item { gap: 2px 4px; }
  .op-row { gap: 3px 6px; }
}
@container (max-width: 1399px) {
  .doc-matrix {
    --select-width: 26px;
    --toggle-width: 26px;
    --period-width: 60px;
    --data-width: calc((max(1080px, 100cqw - 2px) - 622px) / 3);
  }
  .out-col { width: calc(112px + var(--data-width) - var(--doc-indent)); }
  .in-col, .totals-col { width: var(--data-width); }
  .time-col { width: 114px; }
  .check-col { width: 37px; }
  .result-col { width: 110px; }
  .op-row :deep(.el-button:not(.is-link)) { padding-inline: 7px; }
  .doc-row :deep(.el-tag) { padding-inline: 4px; }
  .doc-matrix thead th.center { font-size: 11.5px; }
  .period-bar { gap: 6px 12px; }
}

:deep(.recon-time-dialog) { max-width: calc(100vw - 28px); }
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
  .stat-item { flex: 1 1 48%; border-bottom: 1px solid var(--line-soft); }
  .stat-divider { display: none; }
}
</style>
