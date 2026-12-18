<template>
  <div v-if="r" class="req-detail" :class="{ 'is-mobile': mobile }">
    <!-- 1. 统一单据抬头卡：身份 + 分级操作栏 + 内嵌紧凑 4 步进度条 -->
    <section class="doc-header-card">
      <div class="doc-header-main">
        <div class="doc-identity">
          <div v-if="!mobile" class="doc-crumb">
            <router-link to="/reqs" class="crumb-back">
              <el-icon :size="13"><ArrowLeft /></el-icon>
              <span>领料申请</span>
            </router-link>
            <span class="crumb-sep">/</span>
            <span>申请详情</span>
          </div>

          <div class="doc-title-row">
            <h2 class="mono doc-no">{{ r.no }}</h2>
            <el-tooltip content="复制申请号">
              <el-button link class="copy-ic-btn always-copy" aria-label="复制申请号" @click="doCopy(r.no, '申请号')">
                <el-icon><CopyDocument /></el-icon>
              </el-button>
            </el-tooltip>
            <span class="status-pill" :class="`tone-${statusTone}`">
              <i class="status-dot" />
              <span>{{ REQ_STATUS[r.status]?.[0] || r.status }}</span>
            </span>
            <el-tag v-if="r.long_cycle" size="small" effect="plain">长周期 {{ r.long_cycle_months }} 个月</el-tag>
            <el-tag v-if="r.issue_claimed_by && r.status === 'APPROVED'" size="small" type="warning" effect="plain">
              开单处理中：{{ r.issue_claimed_by }}
            </el-tag>
          </div>

          <div class="doc-meta-line">
            <span>
              申请人 <b>{{ r.user }}</b>
              <template v-if="r.created_by && r.created_by !== r.user">（{{ r.created_by }} 代申请）</template>
            </span>
            <span class="meta-sep">|</span>
            <span class="num">提交于 {{ r.created_at }}</span>
            <span class="meta-sep">|</span>
            <span>物料 <b class="num">{{ r.items?.length || 0 }}</b> 项</span>
          </div>
        </div>

        <!-- 分级操作栏：主/次动作外露，低频（复制/推送企微待办/释放接单）与高危（撤回/退单/删除）归入「更多」 -->
        <div class="doc-actions">
          <el-button
            v-if="hasPerm('issue:view') && r.status === 'APPROVED' && !r.issue_done"
            type="primary"
            size="small"
            @click="goIssueWorkbench"
          >
            前往出库配单
            <el-icon class="el-icon--right"><ArrowRight /></el-icon>
          </el-button>
          <el-button
            v-else-if="r.can_edit && r.status !== 'PENDING'"
            type="primary"
            size="small"
            @click="editOpen = true"
          >
            <el-icon class="el-icon--left"><Edit /></el-icon>
            修改并重提
          </el-button>

          <el-button
            v-if="r.can_edit && r.status === 'PENDING'"
            size="small"
            @click="editOpen = true"
          >
            <el-icon class="el-icon--left"><Edit /></el-icon>
            修改申请
          </el-button>

          <el-button
            v-if="r.can_claim_issue"
            type="primary"
            plain
            size="small"
            :loading="claimBusy"
            :disabled="claimBusy"
            @click="doClaimIssue"
          >{{ r.issue_claimed_by ? '接管此单' : '接单开单' }}</el-button>

          <el-dropdown trigger="click" placement="bottom-end" @command="onMoreCommand">
            <el-button size="small" class="more-btn">
              <span>更多</span>
              <el-icon class="el-icon--right"><ArrowDown /></el-icon>
            </el-button>
            <template #dropdown>
              <el-dropdown-menu class="req-more-menu">
                <el-dropdown-item command="copy">
                  <el-icon><Files /></el-icon>
                  <span>复制再来一单</span>
                </el-dropdown-item>
                <el-dropdown-item
                  v-if="wxDrafts.length"
                  command="push_wx"
                  :disabled="pushingTodo"
                  class="menu-item-ok"
                >
                  <el-icon><Promotion /></el-icon>
                  <span>{{ pushingTodo ? '推送中…' : '推送到企微待办' }}</span>
                </el-dropdown-item>
                <el-dropdown-item
                  v-if="r.can_release_issue"
                  command="release"
                  :disabled="claimBusy"
                >
                  <el-icon><Refresh /></el-icon>
                  <span>释放接单</span>
                </el-dropdown-item>

                <el-dropdown-item
                  v-if="r.can_cancel"
                  command="cancel"
                  :divided="firstDangerKey === 'cancel'"
                  class="menu-item-warn"
                >
                  <el-icon><Refresh /></el-icon>
                  <span>撤回申请</span>
                </el-dropdown-item>
                <el-dropdown-item
                  v-if="r.can_return_req"
                  command="return_req"
                  :divided="firstDangerKey === 'return_req'"
                  class="menu-item-danger"
                >
                  <el-icon><Close /></el-icon>
                  <span>退单打回</span>
                </el-dropdown-item>
                <el-dropdown-item
                  v-if="r.can_delete"
                  command="delete"
                  :divided="firstDangerKey === 'delete'"
                  class="menu-item-danger"
                >
                  <el-icon><Delete /></el-icon>
                  <span>删除申请</span>
                </el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </div>
      </div>

      <!-- 内嵌紧凑 4 步进度条（与领用行全生命周期进度条视觉同源） -->
      <div class="doc-steps-strip">
        <div class="req-steps" :class="{ mobile }">
          <div
            v-for="(s, idx) in reqSteps"
            :key="s.no"
            class="req-step"
            :class="`st-${s.status}`"
          >
            <div class="req-step-node">
              <span class="req-step-dot">
                <el-icon v-if="s.status === 'done'" :size="12"><Check /></el-icon>
                <el-icon v-else-if="s.status === 'error'" :size="12"><Close /></el-icon>
                <span v-else>{{ s.no }}</span>
              </span>
              <span class="req-step-title">{{ s.title }}</span>
              <span v-if="idx < reqSteps.length - 1" class="req-step-line" :class="{ filled: s.status === 'done' }" />
            </div>
            <div class="req-step-desc" :title="s.desc">{{ s.desc }}</div>
          </div>
        </div>
      </div>
    </section>

    <!-- 2. 状态与异常提醒条 -->
    <el-alert
      v-if="r.status === 'RETURNED'"
      type="error"
      show-icon
      :closable="false"
      class="req-alert"
      :title="`该申请已被领料对账员（${r.returned_by || '经办人'}）退单${r.returned_at ? ' · ' + r.returned_at : ''}：${r.return_note || '请核对申请内容'}。可点击「修改并重提」重新提交审核，或在「更多」菜单中删除申请。`"
    />
    <el-alert
      v-else-if="hasPerm('issue:claim') && r.status === 'APPROVED' && !r.issue_done && r.issue_claimed_by && r.issue_claimed_by_id !== store.user?.id"
      type="warning"
      show-icon
      :closable="false"
      class="req-alert"
      :title="r.can_claim_issue
        ? `该申请已由领料对账员 ${r.issue_claimed_by} 接单锁定；您作为系统管理员可点击右上角「接管此单」，或在「更多」中「释放接单」后再处理。`
        : `该申请已由领料对账员 ${r.issue_claimed_by} 接单锁定，当前仅 ${r.issue_claimed_by}（或系统管理员）可绑单、释放接单或退单；如需由您处理，请联系 ${r.issue_claimed_by} 释放接单。`"
    />
    <el-alert
      v-else-if="r.status === 'APPROVED' && !r.has_lines"
      type="info"
      show-icon
      :closable="false"
      class="req-alert"
      :title="r.issue_claimed_by
        ? (r.issue_claimed_by_id === store.user?.id
          ? `该申请已通过审核，当前由您（${r.issue_claimed_by}）接单处理中；审核通过后不可直接修改或撤回，请点击「前往出库配单」绑定金蝶出库单，或在「更多」中「退单打回」${isAdmin() ? '（系统管理员也可直接删除申请）' : ''}。`
          : `该申请已通过审核，当前由领料对账员 ${r.issue_claimed_by} 接单处理中；普通用户不可直接修改、撤回或删除，如需调整请联系经办人释放接单并退单打回${isAdmin() ? '（系统管理员可在「更多」中删除申请）' : ''}。`)
        : `该申请已通过审核，普通用户不可直接修改、撤回或删除；如需修改或删除请联系领料对账员「退单打回」回到提交申请节点后再处理${isAdmin() ? '（系统管理员可在「更多」中删除申请）' : ''}。`"
    />
    <el-alert
      v-else-if="r.has_lines"
      type="info"
      show-icon
      :closable="false"
      class="req-alert"
      :title="isAdmin()
        ? '该申请已生成领用行（已开单），不可修改或撤回；未签收的错绑行可撤销绑定，系统管理员也可在右上角「更多」中删除申请（级联清理全部领用行、事件与分摊）。'
        : '该申请已生成领用行（已开单），不可修改、撤回或删除；未签收的错绑行可由领料对账员撤销绑定。'"
    />

    <!-- 3. 主体 7:3 左主右辅审批工作台 -->
    <div class="wb-grid">
      <!-- 左主栏：单据核对区（基本信息 + 物料明细） -->
      <div class="wb-main">
        <!-- 申请基本信息（无框高可读 3 列网格 + 悬浮复制 + 备注独立底纹块） -->
        <section class="card info-card">
          <div class="section-head">
            <h3>申请基本信息</h3>
            <span v-if="!mobile" class="muted">悬浮编码或名称可快捷复制</span>
          </div>

          <div class="kv-grid">
            <div class="kv-item">
              <div class="kv-label">使用人</div>
              <div class="kv-val kv-user">
                <span class="mini-avatar">{{ userInitial(r.user) }}</span>
                <span>{{ r.user }}</span>
                <span v-if="r.created_by && r.created_by !== r.user" class="muted">（{{ r.created_by }} 代申请）</span>
              </div>
            </div>

            <div class="kv-item">
              <div class="kv-label">预计归还日</div>
              <div class="kv-val kv-date num">
                <el-icon :size="14" class="kv-ic"><Calendar /></el-icon>
                <span>{{ r.expected_return || '—' }}</span>
              </div>
            </div>

            <div class="kv-item">
              <div class="kv-label">领料原因</div>
              <div class="kv-val">
                <span v-if="r.reason_code" class="reason-chip">{{ dictName('REASON', r.reason_code) }}</span>
                <span v-else class="val-empty">—</span>
              </div>
            </div>

            <div class="kv-item copy-host">
              <div class="kv-label">项目编码</div>
              <div class="kv-val">
                <span class="mono" :class="{ 'val-empty': !r.project }">{{ r.project || '—' }}</span>
                <el-button
                  v-if="r.project"
                  link
                  class="copy-ic-btn hover-copy"
                  title="复制项目编码"
                  @click="doCopy(r.project, '项目编码')"
                >
                  <el-icon><CopyDocument /></el-icon>
                </el-button>
              </div>
            </div>

            <div class="kv-item copy-host">
              <div class="kv-label">项目名称</div>
              <div class="kv-val">
                <span class="kv-ellipsis" :class="{ 'val-empty': !r.project_name }" :title="r.project_name || ''">
                  {{ r.project_name || '—' }}
                </span>
                <el-button
                  v-if="r.project_name"
                  link
                  class="copy-ic-btn hover-copy"
                  title="复制项目名称"
                  @click="doCopy(r.project_name, '项目名称')"
                >
                  <el-icon><CopyDocument /></el-icon>
                </el-button>
              </div>
            </div>

            <div class="kv-item copy-host">
              <div class="kv-label">客户代码</div>
              <div class="kv-val">
                <span class="mono" :class="{ 'val-empty': !r.customer_code }">{{ r.customer_code || '—' }}</span>
                <el-button
                  v-if="r.customer_code"
                  link
                  class="copy-ic-btn hover-copy"
                  title="复制客户代码"
                  @click="doCopy(r.customer_code, '客户代码')"
                >
                  <el-icon><CopyDocument /></el-icon>
                </el-button>
              </div>
            </div>
          </div>

          <div class="remark-wrap">
            <div class="remark-box copy-host">
              <div class="remark-head">
                <span class="kv-label">领料原因明细备注</span>
                <el-button
                  v-if="r.remark"
                  link
                  class="copy-ic-btn hover-copy"
                  title="复制备注"
                  @click="doCopy(r.remark, '领料备注')"
                >
                  <el-icon><CopyDocument /></el-icon>
                </el-button>
              </div>
              <div class="remark-body" :class="{ 'val-empty': !r.remark }">{{ r.remark || '—' }}</div>
            </div>
          </div>
        </section>

        <!-- 物料明细表（保留物料编码/物料名称/规格型号三列拆分，宽表支持左右平滑滚动） -->
        <section class="card items-card">
          <div class="items-head">
            <div class="items-head-left">
              <h3>
                物料明细
                <span class="count-pill">{{ r.items?.length || 0 }} 项</span>
              </h3>
            </div>
            <span v-if="r.status === 'APPROVED' || r.has_lines" class="muted num">
              已开齐 {{ r.issued_item_count ?? 0 }}/{{ r.total_item_count ?? r.items?.length ?? 0 }} 项
              <template v-if="r.bound_docs?.length"> · 已绑定 {{ r.bound_docs.length }} 张 ERP 单</template>
            </span>
            <span v-else class="muted">审核通过后进入仓库出库配单</span>
          </div>

          <div class="items-table-wrap">
            <el-table :data="r.items" size="small" class="req-items-table">
              <el-table-column label="物料编码" width="146">
                <template #default="{ row }">
                  <span class="inline-copy copy-host">
                    <span class="mono item-code">{{ row.material_code }}</span>
                    <el-button
                      v-if="row.material_code"
                      link
                      class="copy-ic-btn hover-copy"
                      title="复制物料编码"
                      @click="doCopy(row.material_code, '物料编码')"
                    >
                      <el-icon><CopyDocument /></el-icon>
                    </el-button>
                  </span>
                </template>
              </el-table-column>

              <el-table-column label="物料名称" min-width="140">
                <template #default="{ row }">
                  <span class="inline-copy copy-host">
                    <span class="item-name">{{ row.material }}</span>
                    <el-button
                      v-if="row.material"
                      link
                      class="copy-ic-btn hover-copy"
                      title="复制物料名称"
                      @click="doCopy(row.material, '物料名称')"
                    >
                      <el-icon><CopyDocument /></el-icon>
                    </el-button>
                  </span>
                </template>
              </el-table-column>

              <el-table-column label="规格型号" min-width="180">
                <template #default="{ row }">
                  <span class="inline-copy copy-host">
                    <span class="item-spec">{{ row.spec || '—' }}</span>
                    <el-button
                      v-if="row.spec"
                      link
                      class="copy-ic-btn hover-copy"
                      title="复制规格型号"
                      @click="doCopy(row.spec, '规格型号')"
                    >
                      <el-icon><CopyDocument /></el-icon>
                    </el-button>
                  </span>
                </template>
              </el-table-column>

              <el-table-column label="申请数量" width="96" align="right">
                <template #default="{ row }">
                  <span class="num qty-strong">{{ row.qty }}</span>
                  <span class="qty-unit">{{ row.unit }}</span>
                </template>
              </el-table-column>

              <el-table-column label="已开数量" width="114" align="right">
                <template #default="{ row }">
                  <div class="cell-stack" style="align-items: flex-end">
                    <span>
                      <b class="num" :class="{ 'qty-done': row.issue_done }">{{ row.issued_qty ?? 0 }}</b>
                      <span class="qty-unit">{{ row.unit }}</span>
                    </span>
                    <el-tag v-if="row.issue_done" size="small" type="success" effect="plain">已开齐</el-tag>
                    <el-tag v-else-if="+(row.issued_qty || 0) > 0" size="small" type="warning" effect="plain">
                      待开 {{ row.remaining_qty }}
                    </el-tag>
                  </div>
                </template>
              </el-table-column>

              <el-table-column label="绑定 ERP 单 / 领用行" min-width="260">
                <template #default="{ row }">
                  <div v-if="row.lines?.length" class="line-list">
                    <div v-for="l in row.lines" :key="l.id" class="line-card">
                      <span v-if="l.erp_doc_no" class="mono">
                        <b>{{ l.erp_doc_no }}</b>
                        <template v-if="l.erp_line_no"> #{{ l.erp_line_no }}</template>
                      </span>
                      <span v-if="l.qty" class="num">{{ l.qty }} {{ row.unit }}</span>
                      <router-link :to="`${mobile ? '/m' : ''}/line/${l.id}`" class="mono">{{ l.code }}</router-link>
                      <el-tag v-if="l.erp_cancel_status === 'B'" size="small" type="danger">已作废</el-tag>
                      <el-tag
                        v-else-if="l.erp_approved === false"
                        size="small"
                        type="warning"
                        effect="plain"
                      >{{ l.erp_doc_status_name || '未审核' }}</el-tag>
                      <el-tag :type="l.signed ? 'success' : 'info'" size="small" effect="plain">
                        {{ l.signed ? '已签收' : '待签收' }}
                      </el-tag>
                      <el-button
                        v-if="hasPerm('issue:unbind') && l.can_unbind && !l.signed"
                        size="small" link type="danger" :disabled="unbinding" @click="unbindLine(l)"
                      >撤销绑定</el-button>
                    </div>
                  </div>
                  <span v-else class="val-empty">未开单</span>
                </template>
              </el-table-column>
            </el-table>
          </div>

          <div class="items-foot">
            <span>共 <b class="num">{{ r.items?.length || 0 }}</b> 项物料明细</span>
            <span class="num">
              <template v-if="r.has_lines">
                已开齐 {{ r.issued_item_count ?? 0 }}/{{ r.total_item_count ?? r.items?.length ?? 0 }} 项 · 已签收 {{ signedLinesCount }}/{{ totalLinesCount }} 行
              </template>
              <template v-else-if="r.bound_docs?.length">
                关联 {{ r.bound_docs.length }} 张金蝶出库单
              </template>
              <template v-else>
                表格支持横向滚动查看完整列
              </template>
            </span>
          </div>
        </section>
      </div>

      <!-- 右辅工作轨（Sticky 跟随）：当前节点待办卡 + 审批状态与垂直流转时间线 -->
      <aside class="wb-rail">
        <!-- 场景卡 A：待审核且当前用户有审核权 -->
        <section v-if="r.can_approve" class="rail-card approve-rail">
          <div class="rail-accent brand" />
          <div class="rail-body">
            <div class="rail-head">
              <div class="rail-title-wrap">
                <el-icon class="rail-ic brand"><Stamp /></el-icon>
                <h3>节点审核</h3>
              </div>
              <span class="rail-badge brand">待您处理</span>
            </div>
            <p class="rail-hint">
              只能同意或驳回；如需调整数量请驳回后由申请人修改重提<template v-if="r.long_cycle">（同意即确认为长周期物料）</template>。
            </p>
            <el-input
              v-model="note"
              type="textarea"
              :rows="3"
              resize="none"
              placeholder="填写审核意见（驳回必填，同意选填）"
            />
            <div class="quick-phrases">
              <button
                v-for="p in QUICK_PHRASES"
                :key="p"
                type="button"
                class="phrase-chip"
                @click="note = p"
              >+ {{ p }}</button>
            </div>
            <div class="approve-btns">
              <el-button
                type="primary"
                class="btn-approve"
                :loading="deciding"
                :disabled="deciding"
                @click="decide(true)"
              >
                <el-icon class="el-icon--left"><Check /></el-icon>
                同意通过
              </el-button>
              <el-button
                type="danger"
                plain
                class="btn-reject"
                :loading="deciding"
                :disabled="deciding"
                @click="decide(false)"
              >
                <el-icon class="el-icon--left"><Close /></el-icon>
                驳回
              </el-button>
            </div>
          </div>
        </section>

        <!-- 场景卡 B：已通过（出库配单进度与金蝶单据） -->
        <section v-else-if="r.status === 'APPROVED'" class="rail-card issue-rail">
          <div class="rail-accent ok" />
          <div class="rail-body">
            <div class="rail-head">
              <div class="rail-title-wrap">
                <el-icon class="rail-ic ok"><Box /></el-icon>
                <h3>出库配单进度</h3>
              </div>
              <el-tag v-if="r.issue_claimed_by && !r.issue_done" size="small" type="warning" effect="plain">
                {{ r.issue_claimed_by }} 处理中
              </el-tag>
              <el-tag v-else-if="r.issue_done" size="small" type="success" effect="plain">已全部开齐</el-tag>
            </div>

            <div class="issue-progress">
              <div class="ip-row">
                <span class="muted">物料开齐进度</span>
                <b class="num">{{ r.issued_item_count ?? 0 }}/{{ r.total_item_count ?? r.items.length }} 项（{{ issuePct }}%）</b>
              </div>
              <div class="ip-track">
                <div class="ip-fill" :class="{ done: r.issue_done }" :style="{ width: `${issuePct}%` }" />
              </div>
            </div>

            <div v-if="r.bound_docs?.length" class="rail-docs">
              <div class="rail-sub-label ip-row">
                已绑金蝶单据（{{ r.bound_docs.length }}）
                <router-link
                  v-if="!mobile && r.unsigned_line_count"
                  :to="{ path: '/ledger', query: { scope: 'visible', status: 'S0', q: r.no } }"
                >待签收 {{ r.unsigned_line_count }} 行 ›</router-link>
              </div>
              <div class="bound-docs-wrap">
                <div v-for="doc in r.bound_docs" :key="doc.id" class="bound-doc-pill copy-host">
                  <router-link
                    v-if="!mobile && hasPerm('erp:view')"
                    :to="{ path: '/erp', query: { q: doc.no, exact: '1' } }"
                    class="mono"
                  ><b>{{ doc.no }}</b></router-link>
                  <b v-else class="mono">{{ doc.no }}</b>
                  <el-button link class="copy-ic-btn hover-copy" title="复制 ERP 单号" @click="doCopy(doc.no, 'ERP 单号')">
                    <el-icon><CopyDocument /></el-icon>
                  </el-button>
                  <el-tag v-if="doc.erp_cancel_status === 'B'" size="small" type="danger">已作废</el-tag>
                  <el-tag
                    v-else-if="doc.erp_doc_status_name"
                    size="small"
                    :type="doc.erp_doc_status === 'C' ? 'success' : 'warning'"
                    effect="plain"
                  >{{ doc.erp_doc_status_name }}</el-tag>
                  <div class="bound-doc-progress">
                    <span class="muted">已签收 {{ doc.signed_count }}/{{ doc.line_count }} 行</span>
                    <el-button
                      v-if="unbindableIds(doc).length"
                      size="small" link type="danger" :disabled="unbinding"
                      @click="unbindDoc(r, doc)"
                    >撤销未签绑定（{{ unbindableIds(doc).length }}）</el-button>
                  </div>
                </div>
              </div>
            </div>

            <div v-if="(hasPerm('issue:view') && !r.issue_done) || r.can_claim_issue" class="rail-cta-stack">
              <el-button
                v-if="hasPerm('issue:view') && !r.issue_done"
                type="primary"
                style="width: 100%"
                @click="goIssueWorkbench"
              >
                前往出库配单
                <el-icon class="el-icon--right"><ArrowRight /></el-icon>
              </el-button>
              <el-button
                v-if="r.can_claim_issue"
                type="primary"
                plain
                style="width: 100%; margin-left: 0"
                :loading="claimBusy"
                :disabled="claimBusy"
                @click="doClaimIssue"
              >{{ r.issue_claimed_by ? '接管此单' : '接单开单' }}</el-button>
            </div>
          </div>
        </section>

        <!-- 场景卡 C：已退单 / 已驳回（快捷引导修改重提） -->
        <section v-else-if="r.status === 'RETURNED' || (r.status === 'REJECTED' && r.can_edit)" class="rail-card danger-rail">
          <div class="rail-accent bad" />
          <div class="rail-body">
            <div class="rail-head">
              <div class="rail-title-wrap">
                <el-icon class="rail-ic bad"><WarningFilled /></el-icon>
                <h3>{{ r.status === 'RETURNED' ? '已退单 · 待修正' : '已驳回 · 待重提' }}</h3>
              </div>
              <span v-if="r.status === 'RETURNED' && r.returned_by" class="muted">{{ r.returned_by }} 退回</span>
            </div>
            <div v-if="r.status === 'RETURNED' ? r.return_note : r.decision_note" class="danger-quote">
              {{ r.status === 'RETURNED' ? r.return_note : r.decision_note }}
            </div>
            <el-button
              v-if="r.can_edit"
              type="primary"
              style="width: 100%"
              @click="editOpen = true"
            >
              <el-icon class="el-icon--left"><Edit /></el-icon>
              修改并重提
            </el-button>
          </div>
        </section>

        <!-- 审批与流转记录卡（状态摘要 + 垂直时间线合体，贴合窄栏无死白） -->
        <section class="rail-card timeline-rail">
          <div class="rail-body">
            <div class="rail-head" style="margin-bottom: 12px">
              <h3>审批与流转记录</h3>
              <span v-if="r.logs?.length" class="count-pill neutral">{{ r.logs.length }} 条</span>
            </div>

            <!-- 紧凑审批与开单状态摘要 -->
            <div class="status-summary">
              <div class="ss-row">
                <span class="ss-k">当前审核人</span>
                <span class="ss-v">
                  <span v-if="r.approver" class="mini-avatar warn">{{ userInitial(r.approver) }}</span>
                  <span>{{ r.approver || '—' }}</span>
                  <span v-if="r.escalated_to" class="muted">（已升级至 {{ r.escalated_to }}）</span>
                </span>
              </div>

              <div class="ss-row">
                <span class="ss-k">审核结论</span>
                <span class="ss-v">
                  <el-tag :type="decisionResult.type" size="small">{{ decisionResult.label }}</el-tag>
                </span>
              </div>

              <div v-if="r.decided_by" class="ss-row ss-sep">
                <span class="ss-k">审核人 / 时间</span>
                <span class="ss-v ss-stack">
                  <span>{{ r.decided_by }}{{ decidedAsText }}</span>
                  <span class="muted num">{{ r.decided_at }}</span>
                </span>
              </div>

              <div v-if="r.decision_note" class="ss-block ss-sep">
                <div class="ss-k">审核意见</div>
                <div class="ss-note">{{ r.decision_note }}</div>
              </div>

              <div v-if="r.issue_claimed_by" class="ss-row ss-sep">
                <span class="ss-k">开单接单人</span>
                <span class="ss-v ss-stack">
                  <span>{{ r.issue_claimed_by }}</span>
                  <span v-if="r.issue_claimed_at" class="muted num">{{ r.issue_claimed_at }}</span>
                </span>
              </div>

              <div v-if="r.returned_by" class="ss-block ss-sep">
                <div class="ss-row" style="margin-bottom: 4px">
                  <span class="ss-k">退单记录</span>
                  <span class="ss-v">
                    <span>{{ r.returned_by }}</span>
                    <span v-if="r.returned_at" class="muted num">{{ r.returned_at }}</span>
                  </span>
                </div>
                <div v-if="r.return_note" class="ss-note">{{ r.return_note }}</div>
              </div>

              <!-- 兜底：若非 APPROVED 态下仍存在历史绑单记录，在此展示 -->
              <div v-if="r.bound_docs?.length && r.status !== 'APPROVED'" class="ss-block ss-sep">
                <div class="ss-k" style="margin-bottom: 6px">已绑 ERP 单</div>
                <div class="bound-docs-wrap">
                  <span v-for="doc in r.bound_docs" :key="doc.id" class="bound-doc-pill copy-host">
                    <span class="mono"><b>{{ doc.no }}</b></span>
                    <span class="muted">{{ doc.erp_line_count }}行</span>
                    <el-tag v-if="doc.erp_cancel_status === 'B'" size="small" type="danger">已作废</el-tag>
                    <el-tag
                      v-else-if="doc.erp_doc_status_name"
                      size="small"
                      :type="doc.erp_doc_status === 'C' ? 'success' : 'warning'"
                      effect="plain"
                    >{{ doc.erp_doc_status_name }}</el-tag>
                    <el-button link class="copy-ic-btn hover-copy" title="复制 ERP 单号" @click="doCopy(doc.no, 'ERP 单号')">
                      <el-icon><CopyDocument /></el-icon>
                    </el-button>
                  </span>
                </div>
              </div>
            </div>

            <!-- 垂直流转时间线 -->
            <div v-if="r.logs?.length" class="tl-list">
              <div v-for="lg in reversedLogs" :key="lg.id" class="tl-item">
                <span class="tl-dot" :class="`dot-${logType(lg.action)}`" />
                <div class="tl-top">
                  <div class="tl-who">
                    <b class="tl-act">{{ lg.action_name }}</b>
                    <span class="tl-op">{{ lg.operator }}</span>
                  </div>
                  <span class="tl-time num">{{ formatLogTime(lg.created_at) }}</span>
                </div>
                <div v-if="lg.note" class="tl-note">{{ lg.note }}</div>
              </div>
            </div>
            <div v-else class="muted" style="text-align: center; padding: 10px 0">暂无流转记录</div>
          </div>
        </section>
      </aside>
    </div>

    <ReqEditDialog v-model="editOpen" :req="r" @saved="onEdited" />
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api } from '../api'
import {
  cancelRequisition,
  claimIssueRequisition,
  decideRequisition,
  deleteRequisition,
  formatCascadeHint,
  getRequisition,
  releaseIssueRequisition,
  returnRequisition
} from '../apis/requisitions'
import { unbindableIds, useIssueUnbind } from '../useIssueUnbind'
import ReqEditDialog from '../components/ReqEditDialog.vue'
import { hasPerm, isAdmin, store } from '../store'
import { closeTab } from '../tabs'
import { REQ_STATUS, copyText, dictName } from '../utils'
import { useRefresh } from '../useRefresh'
import { createWeComTodoDraft, inWeCom, isWeComEnabled } from '../wecom'

const QUICK_PHRASES = ['同意领用', '符合领料要求', '请核实数量后重提']
const DECIDED_AS_MAP = { DELEGATE: '（代理）', ESCALATED: '（升级审核）', ROLE: '（审核岗）', ADMIN: '（管理员）' }

const route = useRoute()
const router = useRouter()
const mobile = computed(() => route.path.startsWith('/m'))
const r = ref(null)
const note = ref('')
const wxDrafts = ref([])
const pushingTodo = ref(false)
const deciding = ref(false)
const claimBusy = ref(false)
const editOpen = ref(false)
const { unbinding, unbindLine, unbindDoc } = useIssueUnbind(load)

const statusTone = computed(() => {
  const t = REQ_STATUS[r.value?.status]?.[1]
  if (t === 'warning') return 'warn'
  if (t === 'success') return 'ok'
  if (t === 'danger') return 'bad'
  return 'neutral'
})

const decisionResult = computed(() => {
  if (!r.value?.decided_by) return { label: r.value?.status === 'CANCELLED' ? '已撤回' : '待审核', type: 'info' }
  if (r.value.status === 'REJECTED') return { label: '已驳回', type: 'danger' }
  return { label: '已通过', type: 'success' }
})

const decidedAsText = computed(() => DECIDED_AS_MAP[r.value?.decided_as] || '')

const firstDangerKey = computed(() => {
  if (!r.value) return ''
  if (r.value.can_cancel) return 'cancel'
  if (r.value.can_return_req) return 'return_req'
  if (r.value.can_delete) return 'delete'
  return ''
})

const totalLinesCount = computed(() => (r.value?.items || []).reduce((s, it) => s + (it.lines?.length || 0), 0))
const signedLinesCount = computed(() =>
  (r.value?.items || []).reduce((s, it) => s + (it.lines || []).filter(l => l.signed).length, 0)
)
const signStepDesc = computed(() => {
  if (!totalLinesCount.value) return '等待开单'
  if (signedLinesCount.value >= totalLinesCount.value && r.value?.issue_done) return `全部已签收 (${signedLinesCount.value}行)`
  return `已签收 ${signedLinesCount.value}/${totalLinesCount.value} 行`
})

const issuePct = computed(() => {
  const total = r.value?.total_item_count ?? r.value?.items?.length ?? 0
  if (!total) return 0
  const issued = r.value?.issued_item_count ?? 0
  return Math.min(100, Math.round((issued / total) * 100))
})

const reqSteps = computed(() => {
  const cur = r.value
  if (!cur) return []
  const st = cur.status
  const step2Status = st === 'REJECTED' ? 'error' : st === 'CANCELLED' ? 'wait' : st === 'PENDING' ? 'active' : 'done'
  const step3Status = st === 'RETURNED' ? 'error' : st === 'APPROVED' ? (cur.issue_done ? 'done' : 'active') : 'wait'
  const step4Status = st === 'APPROVED' && cur.issue_done
    ? (totalLinesCount.value > 0 && signedLinesCount.value >= totalLinesCount.value ? 'done' : 'active')
    : 'wait'

  return [
    {
      no: 1,
      title: '提交申请',
      desc: cur.created_at?.slice(5, 16) || '—',
      status: 'done'
    },
    {
      no: 2,
      title: '节点审核',
      desc: cur.decided_by
        ? `${cur.decided_by} · ${decisionResult.value.label}`
        : (st === 'CANCELLED' ? '已撤回' : `待 ${cur.approver || '审核人'} 审核`),
      status: step2Status
    },
    {
      no: 3,
      title: '出库配单',
      desc: st === 'RETURNED'
        ? `已退单（${cur.returned_by || '专员'}）`
        : cur.has_lines
          ? `已开齐 ${cur.issued_item_count}/${cur.total_item_count} 项`
          : (st === 'APPROVED' ? (cur.issue_claimed_by ? `${cur.issue_claimed_by} 处理中` : '待专员开单') : '等待审核'),
      status: step3Status
    },
    {
      no: 4,
      title: '使用人签收',
      desc: signStepDesc.value,
      status: step4Status
    }
  ]
})

const reversedLogs = computed(() => [...(r.value?.logs || [])].reverse())

function userInitial(name) {
  const s = String(name || '').trim()
  return s ? s.slice(0, 1) : '?'
}

function formatLogTime(ts) {
  if (!ts) return ''
  return ts.length >= 16 ? ts.slice(5, 16) : ts
}

function logType(action) {
  if (['APPROVE', 'BIND'].includes(action)) return 'success'
  if (['REJECT', 'RETURN'].includes(action)) return 'danger'
  if (['ISSUE_CLAIM', 'UNBIND', 'RESUBMIT'].includes(action)) return 'warning'
  return 'primary'
}

function onMoreCommand(cmd) {
  if (cmd === 'copy') copyReq()
  else if (cmd === 'push_wx') pushReqTodos()
  else if (cmd === 'release') doReleaseIssue()
  else if (cmd === 'cancel') cancel()
  else if (cmd === 'return_req') doReturnReq()
  else if (cmd === 'delete') remove()
}

async function load() {
  r.value = await getRequisition(route.params.id)
  wxDrafts.value = []
  if (inWeCom() && ['PENDING', 'APPROVED'].includes(r.value?.status) && await isWeComEnabled(api)) {
    try {
      const res = await api.get(`/api/wecom/todos/drafts?ref_type=req&ref_id=${r.value.id}`, {
        silent: true,
        skipWeComTodo: true
      })
      wxDrafts.value = res?.drafts || []
    } catch { /* ignore */ }
  }
}

async function pushReqTodos() {
  if (pushingTodo.value) return
  pushingTodo.value = true
  try {
    let created = 0
    for (const draft of wxDrafts.value) {
      const res = await createWeComTodoDraft(api, draft)
      if (res.status === 'created') created += 1
      else break
    }
    if (created > 0) {
      ElMessage.success(`已同步 ${created} 条待办到企业微信「待办」`)
      load()
    }
  } finally { pushingTodo.value = false }
}

async function decide(approve) {
  if (deciding.value) return
  deciding.value = true
  try {
    await decideRequisition(r.value.id, { approve, note: note.value })
    ElMessage.success(approve ? '已同意' : '已驳回')
    note.value = ''
    await load()
  } finally { deciding.value = false }
}

function copyReq() { router.push(`${mobile.value ? '/m' : ''}/apply?copy=${r.value.id}`) }
function goIssueWorkbench() {
  sessionStorage.removeItem('rmlm_mobile')
  sessionStorage.setItem('rmlm_pc', '1')
  router.push(`/issue?req=${r.value.id}`)
}
async function doClaimIssue() {
  if (claimBusy.value) return
  claimBusy.value = true
  try {
    const takingOver = !!r.value?.issue_claimed_by
    await claimIssueRequisition(r.value.id)
    ElMessage.success(takingOver ? '已接管此单，可前往出库配单绑定金蝶领料单' : '已接单锁定，可前往出库配单绑定金蝶领料单')
    await load()
  } finally { claimBusy.value = false }
}
async function doReleaseIssue() {
  if (claimBusy.value) return
  claimBusy.value = true
  try {
    await releaseIssueRequisition(r.value.id)
    ElMessage.success('已释放接单，已重新推送给全体领料对账员')
    await load()
  } finally { claimBusy.value = false }
}

async function doReturnReq() {
  let reason = ''
  try {
    const res = await ElMessageBox.prompt(
      '请填写退单原因（如仓库无库存、物料禁用、项目或数量有误），提交后将打回给申请人修改重提或删除。',
      '退单打回',
      { confirmButtonText: '确认退单', inputPlaceholder: '必填：退单原因', inputValidator: v => (v || '').trim() ? true : '请填写退单原因' }
    )
    reason = res.value
  } catch { return }
  await returnRequisition(r.value.id, reason)
  ElMessage.success('已退单并通知申请人')
  load()
}

async function cancel() {
  try {
    await ElMessageBox.confirm('确定撤回该待审核申请？', '撤回申请', { type: 'warning', confirmButtonText: '确认撤回' })
  } catch { return }
  await cancelRequisition(r.value.id)
  ElMessage.success('已撤回')
  load()
}

async function remove() {
  const row = r.value
  let msg = `确认删除申请「${row.no}」？删除后无法恢复。`
  let title = '删除申请'
  if (row.has_lines) {
    const docNos = (row.bound_docs || []).map(d => d.no).filter(Boolean)
    const docHint = docNos.length ? `（关联金蝶单据：${docNos.join('、')}）` : ''
    title = '强制删除已开单申请'
    msg = `申请「${row.no}」已开单生成领用行${docHint}。作为系统管理员强制删除将级联清理其全部领用台账行（含拆分子行）、流转事件、物料码、退库分摊与关联待办且无法恢复！金蝶只读单据镜像将保留并释放原绑定与分摊、自动刷新对账（若关联单据已逐单关账或所在月份已关账，请再次确认风险）。`
  } else if (row.status === 'APPROVED') {
    title = '删除已审核申请'
    msg = `申请「${row.no}」已通过审核${row.issue_claimed_by ? `（当前由 ${row.issue_claimed_by} 开单处理中）` : ''}。确认作为系统管理员直接删除并清理关联待开单待办？删除后无法恢复。`
  }
  try {
    await ElMessageBox.confirm(msg, title, { type: 'warning', confirmButtonText: '确认删除' })
  } catch { return }
  const res = await deleteRequisition(row.id)
  ElMessage.success(`已删除${formatCascadeHint(res)}`)
  if (!mobile.value) {
    closeTab('/req/:id', '')
    router.replace('/reqs')
  } else {
    router.replace('/m/reqs')
  }
}

function onEdited() { load() }

async function doCopy(val, label) {
  if (!val) return
  const ok = await copyText(val)
  if (ok) {
    const s = String(val)
    ElMessage.success(`已复制${label}：${s.length > 32 ? s.slice(0, 32) + '…' : s}`)
  } else {
    ElMessage.warning('复制失败，请手动选中复制')
  }
}
useRefresh(load)
</script>

<style scoped>
.req-detail {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

/* ---- 1. 统一单据抬头卡 ---- */
.doc-header-card {
  background: var(--surface);
  border: 1px solid var(--line);
  border-radius: var(--radius);
  overflow: hidden;
}
.doc-header-main {
  padding: 16px 20px 14px;
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px 16px;
  flex-wrap: wrap;
}
.doc-identity {
  display: flex;
  flex-direction: column;
  gap: 5px;
  min-width: 0;
}
.doc-crumb {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  color: var(--ink2);
}
.crumb-back {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  color: var(--ink2);
  transition: color .15s;
}
.crumb-back:hover {
  color: var(--brand);
  text-decoration: none;
}
.crumb-sep { color: #cbd5e1; }

.doc-title-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.doc-no {
  margin: 0;
  font-size: 20px;
  font-weight: 700;
  line-height: 1.25;
  letter-spacing: -0.01em;
  color: var(--ink);
}
.status-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 2px 10px;
  border-radius: 999px;
  font-size: 12px;
  font-weight: 600;
  border: 1px solid transparent;
}
.status-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  display: inline-block;
}
.status-pill.tone-warn { background: #fffbeb; color: #b45309; border-color: #fde68a; }
.status-pill.tone-warn .status-dot { background: #d97706; }
.status-pill.tone-ok { background: #ecfdf5; color: #15803d; border-color: #bbf7d0; }
.status-pill.tone-ok .status-dot { background: #16a34a; }
.status-pill.tone-bad { background: #fef2f2; color: #dc2626; border-color: #fecaca; }
.status-pill.tone-bad .status-dot { background: #dc2626; }
.status-pill.tone-neutral { background: #f1f5f9; color: #475569; border-color: #e2e8f0; }
.status-pill.tone-neutral .status-dot { background: #94a3b8; }

.doc-meta-line {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px 10px;
  font-size: 12.5px;
  color: var(--ink2);
}
.doc-meta-line b { color: var(--ink); font-weight: 600; }
.meta-sep { color: #d6e0ec; }

.doc-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  flex-shrink: 0;
}
.more-btn { color: #475569; }

/* ---- 内嵌紧凑 4 步进度条 ---- */
.doc-steps-strip {
  padding: 13px 20px;
  background: #fafcff;
  border-top: 1px solid var(--line-soft);
}
.req-steps {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 10px;
}
.req-step {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 3px;
}
.req-step-node {
  display: flex;
  align-items: center;
  gap: 7px;
  min-width: 0;
}
.req-step-dot {
  width: 22px;
  height: 22px;
  border-radius: 50%;
  flex: none;
  display: grid;
  place-items: center;
  font-size: 11.5px;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
  border: 1.5px solid #cbd5e1;
  background: #fff;
  color: #64748b;
}
.req-step-title {
  font-size: 13px;
  font-weight: 600;
  color: #475569;
  white-space: nowrap;
  flex: none;
}
.req-step-line {
  flex: 1;
  height: 2px;
  min-width: 10px;
  background: #e2e8f0;
  border-radius: 2px;
}
.req-step-line.filled { background: #86efac; }
.req-step-desc {
  padding-left: 29px;
  font-size: 12px;
  color: var(--ink2);
  line-height: 1.35;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.req-step.st-done .req-step-dot { border-color: #22c55e; background: #ecfdf5; color: #15803d; }
.req-step.st-done .req-step-title { color: #166534; }
.req-step.st-active .req-step-dot {
  border-color: var(--brand);
  background: var(--brand);
  color: #fff;
  box-shadow: 0 0 0 3px rgba(27, 101, 212, .16);
}
.req-step.st-active .req-step-title { color: var(--brand); font-weight: 700; }
.req-step.st-active .req-step-desc { color: #1e40af; font-weight: 500; }
.req-step.st-error .req-step-dot {
  border-color: #dc2626;
  background: #fef2f2;
  color: #dc2626;
  box-shadow: 0 0 0 3px rgba(220, 38, 38, .15);
}
.req-step.st-error .req-step-title { color: #b91c1c; font-weight: 700; }
.req-step.st-error .req-step-desc { color: #b91c1c; font-weight: 500; }
.req-step.st-wait .req-step-title,
.req-step.st-wait .req-step-desc { color: #94a3b8; font-weight: 400; }

.req-alert { border-radius: var(--radius); }

/* ---- 3. 7:3 非对称审批工作台 ---- */
.wb-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 340px;
  gap: 16px;
  align-items: start;
}
.wb-main {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.wb-main .card { margin-bottom: 0; }
.wb-rail {
  min-width: 0;
  position: sticky;
  top: 14px;
  display: flex;
  flex-direction: column;
  gap: 14px;
}

/* ---- 悬浮显隐复制图标 ---- */
.hover-copy {
  opacity: 0;
  pointer-events: none;
  transition: opacity .14s ease, color .14s ease;
}
.copy-host:hover .hover-copy,
.copy-host:focus-within .hover-copy {
  opacity: 1;
  pointer-events: auto;
}
@media (hover: none) {
  .hover-copy {
    opacity: .85;
    pointer-events: auto;
  }
}
.is-mobile .hover-copy {
  opacity: .85;
  pointer-events: auto;
}

/* ---- 基本信息无框高可读网格 ---- */
.info-card { padding: 18px 20px; }
.kv-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 16px 24px;
}
.kv-item {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.kv-label {
  font-size: 12px;
  color: var(--ink2);
  line-height: 1.3;
}
.kv-val {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  font-size: 13.5px;
  font-weight: 500;
  color: var(--ink);
  line-height: 1.45;
}
.kv-ellipsis {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.kv-ic { color: var(--ink3); flex-shrink: 0; }
.val-empty { color: var(--ink3); font-weight: 400; font-size: 12.5px; }

.mini-avatar {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 21px;
  height: 21px;
  border-radius: 50%;
  background: #e0edff;
  color: var(--brand);
  font-size: 11px;
  font-weight: 700;
  flex-shrink: 0;
}
.mini-avatar.warn { background: #fef3c7; color: #b45309; }

.reason-chip {
  display: inline-flex;
  align-items: center;
  padding: 2px 8px;
  border-radius: 6px;
  background: var(--surface-sub);
  border: 1px solid var(--line);
  font-size: 12.5px;
  font-weight: 500;
  color: var(--ink);
}

.remark-wrap {
  margin-top: 16px;
  padding-top: 14px;
  border-top: 1px solid var(--line-soft);
}
.remark-box {
  background: var(--surface-sub);
  border: 1px solid #edf2f8;
  border-radius: 8px;
  padding: 10px 14px;
}
.remark-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 4px;
}
.remark-body {
  font-size: 13px;
  color: var(--ink);
  line-height: 1.55;
  white-space: pre-wrap;
  word-break: break-word;
}

/* ---- 物料明细卡片（三列拆分 + 横向平滑滚动） ---- */
.items-card {
  padding: 0;
  overflow: hidden;
}
.items-head {
  padding: 14px 20px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  border-bottom: 1px solid var(--line-soft);
}
.items-head h3 {
  margin: 0;
  display: inline-flex;
  align-items: center;
  gap: 8px;
}
.items-table-wrap {
  width: 100%;
  min-width: 0;
}
.req-items-table :deep(.el-table__inner-wrapper::before) { display: none; }
.req-items-table :deep(th.el-table__cell) {
  padding: 9px 0;
  background: #f8fafd;
  border-bottom: 1px solid var(--line);
}
.req-items-table :deep(td.el-table__cell) {
  padding: 10px 0;
  border-bottom: 1px solid var(--line-soft);
  vertical-align: top;
}
.req-items-table :deep(.el-table__body tr:last-child td.el-table__cell) {
  border-bottom: none;
}
.req-items-table :deep(th.el-table__cell:first-child .cell),
.req-items-table :deep(td.el-table__cell:first-child .cell) {
  padding-left: 20px;
}
.req-items-table :deep(th.el-table__cell:last-child .cell),
.req-items-table :deep(td.el-table__cell:last-child .cell) {
  padding-right: 20px;
}
.item-code { font-weight: 500; color: var(--ink); }
.item-name { font-weight: 600; color: var(--ink); }
.item-spec { color: var(--ink2); font-size: 12.5px; }
.qty-strong { font-weight: 700; color: var(--ink); }
.qty-done { color: var(--ok); }
.qty-unit { margin-left: 3px; font-size: 12px; color: var(--ink2); font-weight: 400; }

.items-foot {
  padding: 10px 20px;
  background: #fafcff;
  border-top: 1px solid var(--line-soft);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
  font-size: 12px;
  color: var(--ink2);
}
.items-foot b { color: var(--ink); }

/* ---- 右侧工作轨卡片 ---- */
.rail-card {
  background: var(--surface);
  border: 1px solid var(--line);
  border-radius: var(--radius);
  overflow: hidden;
}
.rail-card.approve-rail {
  border-color: #c5dcfb;
  box-shadow: 0 2px 12px -4px rgba(27, 101, 212, .12);
}
.rail-card.danger-rail { border-color: #fecaca; }
.rail-accent { height: 3px; width: 100%; }
.rail-accent.brand { background: linear-gradient(90deg, #1b65d4, #5291f2); }
.rail-accent.ok { background: linear-gradient(90deg, #16a34a, #34d399); }
.rail-accent.bad { background: #dc2626; }

.rail-body { padding: 15px 16px; }
.rail-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 8px;
}
.rail-head h3 {
  margin: 0;
  font-size: 14.5px;
  font-weight: 700;
  color: var(--ink);
}
.rail-title-wrap {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}
.rail-ic { font-size: 16px; }
.rail-ic.brand { color: var(--brand); }
.rail-ic.ok { color: var(--ok); }
.rail-ic.bad { color: var(--bad); }

.rail-badge {
  display: inline-flex;
  align-items: center;
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 11.5px;
  font-weight: 600;
}
.rail-badge.brand { background: var(--brand-soft); color: var(--brand); }
.count-pill.neutral { background: #f1f5f9; color: #5b6b82; }

.rail-hint {
  margin: 0 0 10px;
  font-size: 12px;
  color: var(--ink2);
  line-height: 1.5;
}
.quick-phrases {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin: 8px 0 12px;
}
.phrase-chip {
  border: 1px solid transparent;
  background: var(--bg);
  color: #475569;
  font-size: 11.5px;
  padding: 3px 8px;
  border-radius: 6px;
  cursor: pointer;
  transition: all .14s ease;
}
.phrase-chip:hover {
  background: var(--brand-soft);
  border-color: #c5dcfb;
  color: var(--brand);
}
.approve-btns {
  display: grid;
  grid-template-columns: 3fr 2fr;
  gap: 8px;
}
.approve-btns :deep(.el-button + .el-button) { margin-left: 0; }

/* 出库配单进度卡 */
.issue-progress { margin: 4px 0 12px; }
.ip-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 12px;
  margin-bottom: 6px;
}
.ip-track {
  height: 7px;
  border-radius: 999px;
  background: #edf2f7;
  overflow: hidden;
}
.ip-fill {
  height: 100%;
  border-radius: 999px;
  background: var(--brand);
  transition: width .25s ease;
}
.ip-fill.done { background: #16a34a; }

.rail-docs { margin-bottom: 12px; }
.rail-sub-label {
  font-size: 12px;
  color: var(--ink2);
  margin-bottom: 6px;
}
.rail-cta-stack {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.danger-quote {
  padding: 9px 11px;
  margin-bottom: 12px;
  border-radius: 8px;
  background: #fef2f2;
  border: 1px solid #fee2e2;
  color: #991b1b;
  font-size: 12.5px;
  line-height: 1.5;
  word-break: break-word;
}

/* ---- 审批状态摘要盒 ---- */
.status-summary {
  background: var(--surface-sub);
  border: 1px solid var(--line-soft);
  border-radius: 8px;
  padding: 10px 12px;
  margin-bottom: 14px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  font-size: 12.5px;
}
.ss-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}
.ss-sep {
  padding-top: 8px;
  border-top: 1px solid #e9eff6;
}
.ss-k { color: var(--ink2); flex-shrink: 0; font-size: 12px; }
.ss-v {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: var(--ink);
  font-weight: 500;
  text-align: right;
  min-width: 0;
}
.ss-stack {
  flex-direction: column;
  align-items: flex-end;
  gap: 1px;
}
.ss-block {
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.ss-note {
  font-size: 12px;
  color: var(--ink);
  line-height: 1.5;
  word-break: break-word;
}

/* ---- 垂直流转时间线 ---- */
.tl-list { padding-top: 2px; }
.tl-item {
  position: relative;
  padding-left: 20px;
  padding-bottom: 14px;
}
.tl-item:last-child { padding-bottom: 0; }
.tl-item:not(:last-child)::before {
  content: '';
  position: absolute;
  left: 4.5px;
  top: 14px;
  bottom: 0;
  width: 1.5px;
  background: var(--line);
}
.tl-dot {
  position: absolute;
  left: 0;
  top: 4px;
  width: 10px;
  height: 10px;
  border-radius: 50%;
  border: 2px solid #fff;
  box-shadow: 0 0 0 1px rgba(15, 23, 42, .1);
}
.tl-dot.dot-primary { background: var(--brand); }
.tl-dot.dot-success { background: #16a34a; }
.tl-dot.dot-warning { background: #d97706; }
.tl-dot.dot-danger { background: #dc2626; }

.tl-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  flex-wrap: wrap;
}
.tl-who {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}
.tl-act { font-size: 13px; color: var(--ink); }
.tl-op {
  padding: 1px 6px;
  border-radius: 4px;
  background: #f1f5f9;
  color: #475569;
  font-size: 11.5px;
  font-weight: 500;
}
.tl-time { font-size: 11.5px; color: var(--ink3); }
.tl-note {
  margin-top: 5px;
  padding: 6px 10px;
  border-radius: 6px;
  background: var(--surface-sub);
  border: 1px solid var(--line-soft);
  font-size: 12px;
  color: #475569;
  line-height: 1.5;
  word-break: break-word;
}

/* ---- 绑定单据与领用行徽章 ---- */
.bound-docs-wrap { display: flex; flex-wrap: wrap; gap: 6px; }
.rail-docs .bound-doc-pill { width: 100%; flex-wrap: wrap; padding: 6px 8px; }
.bound-doc-progress {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  width: 100%;
}
.bound-doc-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 3px 8px;
  background: #f5f9ff;
  border: 1px solid #d7e5fb;
  border-radius: 6px;
  font-size: 12px;
}
.line-list { display: flex; flex-direction: column; gap: 6px; }
.line-card {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  padding: 4px 8px;
  background: var(--surface-sub);
  border: 1px solid var(--line-soft);
  border-radius: 6px;
  font-size: 12px;
}

/* ---- 下拉菜单语义色 ---- */
:global(.req-more-menu .el-dropdown-menu__item.menu-item-ok) { color: #15803d; }
:global(.req-more-menu .el-dropdown-menu__item.menu-item-ok:hover) { color: #15803d; background: #ecfdf5; }
:global(.req-more-menu .el-dropdown-menu__item.menu-item-warn) { color: #b45309; }
:global(.req-more-menu .el-dropdown-menu__item.menu-item-warn:hover) { color: #b45309; background: #fffbeb; }
:global(.req-more-menu .el-dropdown-menu__item.menu-item-danger) { color: #dc2626; }
:global(.req-more-menu .el-dropdown-menu__item.menu-item-danger:hover) { color: #dc2626; background: #fef2f2; }

/* ---- 响应式断点 ---- */
@media (max-width: 1180px) {
  .wb-grid {
    grid-template-columns: minmax(0, 1fr) 308px;
    gap: 14px;
  }
}
@media (max-width: 960px) {
  .wb-grid {
    grid-template-columns: 1fr;
  }
  .wb-rail {
    position: static;
  }
  .req-steps {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 10px 12px;
  }
  .req-step-line { display: none; }
}
@media (max-width: 720px) {
  .doc-header-main { padding: 14px; }
  .doc-steps-strip { padding: 12px 14px; }
  .info-card { padding: 14px; }
  .items-head, .items-foot { padding: 12px 14px; }
  .kv-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px 16px; }
  .doc-no { font-size: 17px; }
}
.is-mobile .wb-grid { grid-template-columns: 1fr; }
.is-mobile .wb-rail { position: static; }
.is-mobile .kv-grid { grid-template-columns: 1fr; gap: 12px; }
.is-mobile .req-steps {
  grid-template-columns: 1fr;
  gap: 8px;
}
.is-mobile .req-step {
  flex-direction: row;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}
.is-mobile .req-step-line { display: none; }
.is-mobile .req-step-desc {
  padding-left: 0;
  text-align: right;
  max-width: 55%;
}
</style>
