<template>
  <div v-if="r" class="req-detail" :class="{ 'is-mobile': mobile }">
    <header class="card doc-header">
      <div class="doc-identity">
        <div class="doc-title">
          <h2 class="mono">{{ r.no }}</h2>
          <el-button link class="copy-ic-btn" title="复制申请号" aria-label="复制申请号" @click="doCopy(r.no, '申请号')">
            <el-icon><CopyDocument /></el-icon>
          </el-button>
          <span class="status-pill" :class="`tone-${statusTone}`">{{ REQ_STATUS[r.status]?.[0] || r.status }}</span>
          <el-tag v-if="r.long_cycle" size="small" effect="plain">长周期 {{ r.long_cycle_months }} 个月</el-tag>
        </div>
        <div class="doc-meta muted">
          <span>
            使用人 <b>{{ r.user }}</b>
            <template v-if="r.created_by && r.created_by !== r.user">（{{ r.created_by }} 代申请）</template>
          </span>
          <span class="num">提交于 {{ r.created_at }}</span>
        </div>
      </div>
      <div class="doc-actions">
        <router-link v-if="!mobile" to="/reqs" class="back-link muted">
          <el-icon><ArrowLeft /></el-icon> 领料申请
        </router-link>
        <!-- 管理员等可能同时有审核和修改权限，保留独立的修改入口。 -->
        <el-button v-if="r.can_approve && r.can_edit" @click="editOpen = true">修改申请</el-button>
        <el-dropdown trigger="click" placement="bottom-end" @command="onMoreCommand">
          <el-button class="more-btn">
            <span>更多</span>
            <el-icon class="el-icon--right"><ArrowDown /></el-icon>
          </el-button>
          <template #dropdown>
            <el-dropdown-menu class="req-more-menu">
              <el-dropdown-item v-if="hasPerm('req:create')" command="copy">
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
    </header>

    <el-alert
      v-if="r.status === 'RETURNED' || r.status === 'REJECTED'"
      type="error" show-icon :closable="false"
    >
      <template #title>
        <b>{{ r.status === 'RETURNED' ? '退单原因' : '驳回原因' }}</b>
        <span v-if="r.status === 'RETURNED'"> · {{ r.returned_by || '经办人' }} {{ r.returned_at }}</span>
        <span v-else> · {{ r.decided_by || '审核人' }} {{ r.decided_at }}</span>
        　{{ (r.status === 'RETURNED' ? r.return_note : r.decision_note) || '请核对申请内容' }}
      </template>
    </el-alert>
    <el-alert
      v-else-if="r.issue_claim_invalid"
      type="warning" show-icon :closable="false"
      :title="r.can_claim_issue
        ? '原接单人已不具备办理资格，自动配单已暂停。请核对金蝶已开单和剩余数量后接管。'
        : '此单待交接，自动配单已暂停。请联系系统管理员核对金蝶开单并接管。'"
    />
    <el-alert
      v-else-if="hasPerm('issue:claim') && r.status === 'APPROVED' && !r.issue_done && r.issue_claimed_by && r.issue_claimed_by_id !== store.user?.id"
      type="warning" show-icon :closable="false"
      :title="r.can_claim_issue
        ? `${r.issue_claimed_by} 已接单锁定。您可在办理区接管此单，或在「更多」中释放接单。`
        : `${r.issue_claimed_by} 已接单锁定。如需由您办理，请联系接单人释放接单。`"
    />

    <div class="wb-grid">
      <div class="wb-main">
        <section class="card info-card">
          <h3>申请信息</h3>
          <dl class="info-grid">
            <div v-for="field in infoFields" :key="field.label" :class="field.className">
              <dt class="muted">{{ field.label }}</dt>
              <dd>
                <button
                  v-if="field.copy && field.value" type="button" class="copy-value"
                  :title="`复制${field.label}`" :aria-label="`复制${field.label} ${field.value}`"
                  @click="doCopy(field.value, field.label)"
                >{{ field.value }}</button>
                <template v-else>{{ field.value || '—' }}</template>
              </dd>
            </div>
          </dl>
        </section>

        <section class="card items-card">
          <div class="section-head">
            <h3>物料明细 <span class="count-pill">{{ r.items?.length || 0 }} 项</span></h3>
            <el-button link type="primary" @click="progressOpen = true">
              查看进度 <el-icon><ArrowRight /></el-icon>
            </el-button>
          </div>
          <!-- 同一组单元格按可用宽度重排，避免侧栏和长规格将数量、领用行挤出可视区。 -->
          <table class="req-items-table" :class="{ 'with-issue': showIssueColumns }" aria-label="物料明细">
            <thead>
              <tr>
                <th class="material-code" scope="col">物料编码</th>
                <th class="material-name" scope="col">物料名称</th>
                <th class="material-spec" scope="col">规格型号</th>
                <th class="qty" scope="col">申请<span>数量</span></th>
                <template v-if="showIssueColumns">
                  <th class="qty" scope="col">已开</th>
                  <th class="qty" scope="col">待开</th>
                  <th class="bindings" scope="col">领用行</th>
                </template>
              </tr>
            </thead>
            <tbody v-for="row in r.items" :key="row.id">
              <tr class="item-row" :class="{ expanded: row.lines?.length && expandedItem === row.id }">
                <td v-for="field in materialFields" :key="field.key" :class="field.className">
                  <button
                    v-if="row[field.key]" class="copy-value" type="button"
                    :title="`复制${field.label}`" :aria-label="`复制${field.label} ${row[field.key]}`"
                    @click="doCopy(row[field.key], field.label)"
                  >{{ row[field.key] }}</button>
                  <span v-else class="muted">—</span>
                </td>
                <td class="qty requested">
                  <span class="qty-label">申请</span><b>{{ row.qty }}</b><small>{{ row.unit }}</small>
                </td>
                <template v-if="showIssueColumns">
                  <td class="qty issued">
                    <span class="qty-label">已开</span><b :class="{ complete: row.issue_done }">{{ row.issued_qty ?? 0 }}</b><small>{{ row.unit }}</small>
                  </td>
                  <td class="qty remaining">
                    <span class="qty-label">待开</span><b :class="row.issue_done ? 'muted' : 'outstanding'">{{ row.remaining_qty ?? '—' }}</b><small>{{ row.unit }}</small>
                  </td>
                  <td class="bindings">
                    <button
                      v-if="row.lines?.length" type="button" class="expand-link"
                      :aria-expanded="expandedItem === row.id" :aria-label="`${row.material}的领用行，共 ${row.lines.length} 行`"
                      @click="expandedItem = expandedItem === row.id ? null : row.id"
                    >
                      {{ row.lines.length }} 行 <el-icon :class="{ flipped: expandedItem === row.id }"><ArrowDown /></el-icon>
                    </button>
                    <span v-else class="muted">未开单</span>
                  </td>
                </template>
              </tr>
              <tr v-if="row.lines?.length && expandedItem === row.id" class="line-row">
                <td colspan="7">
                  <div v-for="line in row.lines" :key="line.id" class="line-detail">
                    <span v-if="line.erp_doc_no" class="mono line-doc">
                      {{ line.erp_doc_no }}<template v-if="line.erp_line_no"> #{{ line.erp_line_no }}</template>
                    </span>
                    <el-tag v-if="line.erp_cancel_status === 'B'" size="small" type="danger">已作废</el-tag>
                    <el-tag v-else-if="line.erp_approved === false" size="small" type="warning">{{ line.erp_doc_status_name || '未审核' }}</el-tag>
                    <el-tag v-else-if="line.erp_approved" size="small" type="success">{{ line.erp_doc_status_name || '已审核' }}</el-tag>
                    <b class="num">{{ line.qty }} {{ row.unit }}</b>
                    <router-link :to="`${mobile ? '/m' : ''}/line/${line.id}`" class="mono">{{ line.code }}</router-link>
                    <el-tag size="small" :type="line.signed ? 'success' : 'info'">{{ line.signed ? '已签收' : '待签收' }}</el-tag>
                    <el-button
                      v-if="hasPerm('issue:unbind') && line.can_unbind && !line.signed"
                      link type="danger" size="small" :disabled="unbinding" @click="unbindLine(line)"
                    >撤销绑定</el-button>
                  </div>
                </td>
              </tr>
            </tbody>
          </table>
          <footer class="items-foot muted">
            <span class="hint"><el-icon><InfoFilled /></el-icon>{{ itemHint }}</span>
            <router-link
              v-if="!mobile && r.status === 'APPROVED' && r.unsigned_line_count"
              :to="{ path: '/ledger', query: { scope: 'visible', status: 'S0', q: r.no } }"
            >待签收 {{ r.unsigned_line_count }} 行 <el-icon><ArrowRight /></el-icon></router-link>
          </footer>
        </section>
      </div>

      <aside class="wb-rail">
        <section v-if="r.can_approve" class="card task-card approve-rail">
          <div class="section-head">
            <h3><el-icon><Stamp /></el-icon>节点审核</h3>
            <el-tag v-if="selfApproval" size="small" type="warning">可自审</el-tag>
            <el-tag v-else size="small">待您处理</el-tag>
          </div>
          <p class="approval-summary">{{ approvalSummary }}</p>
          <p class="muted">
            <template v-if="selfApproval">这是您本人的申请，审核结果将记录为本人自审。</template>
            <template v-else>如需调整数量，请驳回后由申请人修改重提。</template>
            <template v-if="r.long_cycle">同意即确认为长周期物料。</template>
          </p>
          <el-input
            v-model="note"
            type="textarea"
            :rows="3"
            resize="none"
            aria-label="审核意见"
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
        </section>

        <section v-else-if="r.status === 'APPROVED'" class="card task-card issue-rail">
          <div class="section-head">
            <h3><el-icon><Box /></el-icon>出库配单进度</h3>
            <el-tag v-if="r.issue_done" type="success" size="small">已全部开齐</el-tag>
            <el-tag v-else-if="r.issue_claim_invalid" type="warning" size="small">待交接</el-tag>
            <span v-else-if="r.issue_claimed_by" class="muted">{{ r.issue_claimed_by }} 处理中</span>
            <span v-else class="muted">待接单</span>
          </div>
          <div v-if="showIssueColumns" class="progress-pair">
            <div v-for="metric in progressMetrics" :key="metric.label">
              <span class="muted">{{ metric.label }}</span>
              <div class="metric num"><b>{{ metric.count }}</b> / {{ metric.total }} {{ metric.unit }}</div>
              <el-progress
                :percentage="metric.percent" :show-text="false" :aria-label="metric.label"
                :color="metric.total && metric.count >= metric.total ? 'var(--ok)' : 'var(--brand)'"
              />
            </div>
          </div>
          <p v-else-if="!r.issue_claim_invalid" class="muted">{{ r.issue_claimed_by ? '已接单，等待开单绑定。' : '审核已通过，接单后可办理出库。' }}</p>

          <div v-if="r.can_claim_issue || (hasPerm('issue:view') && !r.issue_done)" class="rail-actions">
            <el-button
              v-if="r.can_claim_issue" type="primary"
              :loading="claimBusy" :disabled="claimBusy" @click="doClaimIssue"
            >{{ r.issue_claim_invalid ? '核对并接管' : r.issue_claimed_by ? '接管此单' : '接单开单' }}</el-button>
            <el-button
              v-if="hasPerm('issue:view') && !r.issue_done"
              :type="r.can_claim_issue ? 'default' : 'primary'" @click="goIssueWorkbench"
            >
              前往出库配单 <el-icon class="el-icon--right"><ArrowRight /></el-icon>
            </el-button>
          </div>

          <div v-if="r.bound_docs?.length" class="doc-summary">
            <div class="section-head">
              <b>金蝶单据 · {{ r.bound_docs.length }} 张</b>
              <el-button link type="primary" @click="docsOpen = true">
                {{ r.bound_docs.length > 3 ? '查看全部明细' : '查看明细' }} <el-icon><ArrowRight /></el-icon>
              </el-button>
            </div>
            <div class="doc-preview">
              <div v-for="doc in r.bound_docs.slice(0, 3)" :key="doc.id" class="erp-card">
                <div class="erp-row">
                  <span class="doc-number">
                    <router-link v-if="!mobile && hasPerm('erp:view')" :to="erpLocation(doc)" class="mono">{{ doc.no }}</router-link>
                    <b v-else class="mono">{{ doc.no }}</b>
                    <el-button link class="copy-ic-btn" title="复制 ERP 单号" aria-label="复制 ERP 单号" @click="doCopy(doc.no, 'ERP 单号')">
                      <el-icon><CopyDocument /></el-icon>
                    </el-button>
                  </span>
                  <el-tag v-if="doc.erp_cancel_status === 'B'" size="small" type="danger">已作废</el-tag>
                  <el-tag v-else-if="doc.erp_doc_status_name" size="small" :type="doc.erp_doc_status === 'C' ? 'success' : 'warning'">
                    {{ doc.erp_doc_status_name }}
                  </el-tag>
                </div>
                <div class="erp-row">
                  <span class="muted">已签收 {{ doc.signed_count }}/{{ doc.line_count }} 行</span>
                  <el-button
                    v-if="unbindableIds(doc).length" link type="danger" size="small"
                    :disabled="unbinding" @click="unbindDoc(r, doc)"
                  >撤销未签绑定 ({{ unbindableIds(doc).length }})</el-button>
                </div>
              </div>
            </div>
          </div>
        </section>

        <section v-else-if="r.status === 'PENDING' || r.can_edit" class="card task-card">
          <div class="section-head">
            <h3><el-icon><Clock /></el-icon>{{ r.status === 'PENDING' ? '等待审核' : '重新提交' }}</h3>
          </div>
          <p v-if="r.status === 'PENDING'" class="approval-summary">{{ approvalSummary }}</p>
          <p v-else class="muted">修改后将重新提交审核。</p>
          <el-button v-if="r.can_edit" class="edit-action" type="primary" @click="editOpen = true">
            <el-icon class="el-icon--left"><Edit /></el-icon>{{ r.status === 'PENDING' ? '修改申请' : '修改并重提' }}
          </el-button>
        </section>

        <section class="card timeline-rail">
          <div class="section-head">
            <h3>审批流转</h3>
            <el-button link type="primary" @click="historyOpen = true">
              全部 {{ r.logs?.length || 0 }} 条 <el-icon><ArrowRight /></el-icon>
            </el-button>
          </div>
          <div v-for="lg in reversedLogs.slice(0, 3)" :key="lg.id" class="tl-item">
            <span class="tl-dot" :class="`dot-${logType(lg.action)}`" />
            <div class="tl-top">
              <b>{{ lg.action_name }}</b>
              <span>{{ lg.operator }}</span>
              <time class="muted num" :title="lg.created_at">{{ formatLogTime(lg.created_at) }}</time>
            </div>
            <div v-if="lg.note" class="tl-note muted" :title="lg.note">{{ lg.note }}</div>
          </div>
          <span v-if="!r.logs?.length" class="muted">暂无流转记录</span>
        </section>
      </aside>
    </div>

    <el-dialog v-model="progressOpen" title="申请进度" width="720px" style="max-width: 94vw" destroy-on-close>
      <div class="req-steps">
        <div v-for="s in reqSteps" :key="s.no" class="req-step" :class="`st-${s.status}`">
          <span class="step-dot">
            <el-icon v-if="s.status === 'done'"><Check /></el-icon>
            <el-icon v-else-if="s.status === 'error'"><Close /></el-icon>
            <template v-else>{{ s.no }}</template>
          </span>
          <b>{{ s.title }}</b>
          <span class="muted">{{ s.desc }}</span>
        </div>
      </div>
    </el-dialog>

    <el-dialog v-model="docsOpen" title="金蝶单据明细" width="680px" style="max-width: 94vw" destroy-on-close>
      <div class="dialog-body">
        <div v-for="doc in r.bound_docs" :key="doc.id" class="erp-card">
          <div class="erp-row">
            <span class="doc-number">
              <router-link v-if="!mobile && hasPerm('erp:view')" :to="erpLocation(doc)" class="mono">{{ doc.no }}</router-link>
              <b v-else class="mono">{{ doc.no }}</b>
              <el-button link class="copy-ic-btn" title="复制 ERP 单号" aria-label="复制 ERP 单号" @click="doCopy(doc.no, 'ERP 单号')">
                <el-icon><CopyDocument /></el-icon>
              </el-button>
            </span>
            <el-tag v-if="doc.erp_cancel_status === 'B'" size="small" type="danger">已作废</el-tag>
            <el-tag v-else-if="doc.erp_doc_status_name" size="small" :type="doc.erp_doc_status === 'C' ? 'success' : 'warning'">
              {{ doc.erp_doc_status_name }}
            </el-tag>
          </div>
          <div class="erp-row">
            <span class="muted">已签收 {{ doc.signed_count }}/{{ doc.line_count }} 行</span>
            <el-button
              v-if="unbindableIds(doc).length" link type="danger" size="small"
              :disabled="unbinding" @click="unbindDoc(r, doc)"
            >撤销未签绑定 ({{ unbindableIds(doc).length }})</el-button>
          </div>
          <div v-for="item in doc.items" :key="item.line_id" class="line-detail">
            <span class="erp-material">
              <span v-if="item.erp_line_no" class="muted">#{{ item.erp_line_no }}</span>
              {{ item.material }} <span class="mono muted">{{ item.material_code }}</span>
            </span>
            <b>{{ item.qty }} {{ item.unit }}</b>
            <router-link :to="`${mobile ? '/m' : ''}/line/${item.line_id}`" class="mono">{{ item.line_code }}</router-link>
            <el-tag size="small" :type="item.signed ? 'success' : 'info'">{{ item.signed ? '已签收' : '待签收' }}</el-tag>
          </div>
        </div>
      </div>
    </el-dialog>

    <el-dialog v-model="historyOpen" title="审批与流转记录" width="580px" style="max-width: 94vw" destroy-on-close>
      <div class="dialog-body">
        <!-- 紧凑审批与开单状态摘要 -->
        <div class="status-summary">
          <div class="ss-row">
            <span class="ss-k">{{ $t('approval.primary') }}</span>
            <span class="ss-v">
              <span v-if="r.approver" class="mini-avatar warn">{{ userInitial(r.approver) }}</span>
              <span>{{ r.approver || '—' }}</span>
              <span v-if="otherApprovers" class="muted">{{ otherApprovers }}</span>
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
              <span v-for="doc in r.bound_docs" :key="doc.id" class="bound-doc-pill">
                <span class="mono"><b>{{ doc.no }}</b></span>
                <span class="muted">{{ doc.erp_line_count }}行</span>
                <el-tag v-if="doc.erp_cancel_status === 'B'" size="small" type="danger">已作废</el-tag>
                <el-tag
                  v-else-if="doc.erp_doc_status_name"
                  size="small"
                  :type="doc.erp_doc_status === 'C' ? 'success' : 'warning'"
                  effect="plain"
                >{{ doc.erp_doc_status_name }}</el-tag>
                <el-button link class="copy-ic-btn" title="复制 ERP 单号" @click="doCopy(doc.no, 'ERP 单号')">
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
                <span class="tl-op">{{ lg.operator }}{{ DECIDED_AS_MAP[lg.snapshot?.decided_as] || '' }}</span>
              </div>
              <span class="tl-time num">{{ formatLogTime(lg.created_at) }}</span>
            </div>
            <div v-if="lg.note" class="tl-note">{{ lg.note }}</div>
          </div>
        </div>
        <div v-else class="muted" style="text-align: center; padding: 10px 0">暂无流转记录</div>
      </div>
    </el-dialog>
    <ReqEditDialog v-model="editOpen" :req="r" @saved="onEdited" />
  </div>
</template>

<script setup>
import { computed, onDeactivated, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api } from '../api'
import { t } from '../i18n'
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
import { canSelfApprove } from '../reviewIdentity'
import { closeTab } from '../tabs'
import { REQ_STATUS, copyText, dictName } from '../utils'
import { useRefresh } from '../useRefresh'
import { createWeComTodoDraft, inWeCom, isWeComEnabled } from '../wecom'

const QUICK_PHRASES = ['同意领用', '符合领料要求', '请核实数量后重提']
// ROLE、ADMIN 仅用于显示已办单据留存的审核身份。
const DECIDED_AS_MAP = { SELF_REVIEW: '（本人自审）', DELEGATE: '（代理）', ESCALATED: '（升级审核）', ROLE: '（审核岗）', ADMIN: '（管理员）' }

const route = useRoute()
const router = useRouter()
const mobile = computed(() => route.path.startsWith('/m'))
const r = ref(null)
const selfApproval = computed(() => canSelfApprove(r.value, store.user?.id))
const note = ref('')
const wxDrafts = ref([])
const pushingTodo = ref(false)
const deciding = ref(false)
const claimBusy = ref(false)
const editOpen = ref(false)
const progressOpen = ref(false)
const historyOpen = ref(false)
const docsOpen = ref(false)
const expandedItem = ref(null)
const { unbinding, unbindLine, unbindDoc } = useIssueUnbind(load, () => {
  docsOpen.value = false
})

// 详情页被电脑端页签缓存时，关闭遮罩，保留已输入的审核意见。
onDeactivated(() => {
  progressOpen.value = false
  historyOpen.value = false
  docsOpen.value = false
})

const materialFields = [
  { key: 'material_code', label: '物料编码', className: 'material-code mono' },
  { key: 'material', label: '物料名称', className: 'material-name' },
  { key: 'spec', label: '规格型号', className: 'material-spec' }
]

const infoFields = computed(() => {
  const cur = r.value
  return [
    { label: '项目名称', value: cur.project_name, className: 'project-name', copy: true },
    { label: '项目编码', value: cur.project, className: 'project-code', copy: true },
    { label: '客户代码', value: cur.customer_code, className: 'customer-code', copy: true },
    { label: '预计归还日', value: cur.expected_return, className: 'num' },
    { label: '领料原因', value: dictName('REASON', cur.reason_code), className: 'reason' },
    { label: '领料备注', value: cur.remark, className: 'remark', copy: true }
  ]
})

const showIssueColumns = computed(() => r.value.has_lines || r.value.items?.some(item => item.lines?.length))
const itemHint = computed(() => {
  const cur = r.value
  if (cur.has_lines) {
    if (isAdmin()) return '已生成领用行，不可修改或撤回。管理员删除申请会级联清理领用行、事件与分摊。'
    return '已生成领用行，不能修改、撤回或删除申请。' +
      (cur.unsigned_line_count ? '未签收的错绑行可由领料对账员撤销绑定。' : '')
  }
  if (cur.status === 'APPROVED') {
    return '已通过审核，不能直接修改或撤回。需要调整时，请联系领料对账员退单。' +
      (isAdmin() ? '管理员可在「更多」中删除申请。' : '')
  }
  if (cur.status === 'PENDING') return '审核通过后由领料对账员接单并办理出库。'
  return cur.can_edit ? '修改并重提后，申请将重新进入审核。' : '暂无领用行。'
})

const erpLocation = doc => ({ path: '/erp', query: { q: doc.no, exact: '1' } })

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
const otherApprovers = computed(() => {
  const { approval_delegates: agents, escalated_to: escalated } = r.value
  return [
    agents?.length && `${t('approval.delegates')} ${agents.join('、')}`,
    escalated && `${t('approval.escalated')} ${escalated}`
  ].filter(Boolean).join(' · ')
})
const approvalSummary = computed(() => {
  if (!r.value.approver) return t('approval.unassigned')
  return [`${t('approval.primary')} ${r.value.approver}`, otherApprovers.value].filter(Boolean).join(' · ')
})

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
  if (!totalLinesCount.value) return ['RETURNED', 'REJECTED', 'CANCELLED'].includes(r.value.status) ? '未开始' : '等待开单'
  if (signedLinesCount.value >= totalLinesCount.value && r.value?.issue_done) return `全部已签收 (${signedLinesCount.value}行)`
  return `已签收 ${signedLinesCount.value}/${totalLinesCount.value} 行`
})

// 开齐按物料项、签收按领用行，不能按物料数量或金蝶单据张数合并统计。
const progressMetrics = computed(() => [
  { label: '已开齐', unit: '项', count: r.value.issued_item_count ?? 0, total: r.value.total_item_count ?? r.value.items.length },
  { label: '已签收', unit: '行', count: signedLinesCount.value, total: totalLinesCount.value }
].map(metric => ({
  ...metric,
  percent: metric.total ? Math.min(100, Math.round(100 * metric.count / metric.total)) : 0
})))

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
        ? `${cur.decided_by}${decidedAsText.value} · ${decisionResult.value.label}`
        : (st === 'CANCELLED' ? '已撤回' : approvalSummary.value),
      status: step2Status
    },
    {
      no: 3,
      title: '出库配单',
      desc: st === 'RETURNED'
        ? `已退单（${cur.returned_by || '专员'}）`
        : cur.has_lines
          ? `已开齐 ${cur.issued_item_count}/${cur.total_item_count} 项`
          : st === 'APPROVED'
            ? (cur.issue_claim_invalid ? '待交接' : cur.issue_claimed_by ? `${cur.issue_claimed_by} 处理中` : '待接单')
            : (st === 'PENDING' ? '等待审核' : '未开始'),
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
  if (cmd === 'copy' && hasPerm('req:create')) copyReq()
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
  if (deciding.value || !r.value?.can_approve) return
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
    const req = r.value
    const takingOver = !!req.issue_claimed_by_id
    if (req.issue_claim_invalid) {
      const confirmed = await ElMessageBox.confirm(
        `请核对 ${req.no} 的金蝶已开单和剩余数量，避免重复开单。接管后由您负责继续配单。`,
        '核对并接管申请', { type: 'warning', confirmButtonText: '已核对，接管此单' }
      ).then(() => true, () => false)
      if (!confirmed) return
    }
    await claimIssueRequisition(req.id, req.issue_claim_invalid ? req.issue_claimed_by_id : undefined)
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
  container: detail / inline-size;
  --subtle: #566b85;
  --rule: #e0e8f2;
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.doc-header, .wb-grid, .dialog-body {
  --el-color-primary: var(--brand);
  font-size: 13px;
  line-height: 1.5;
  overflow-wrap: anywhere;
}
.req-detail .card { padding: 14px 18px; min-width: 0; margin: 0; border-color: var(--rule); }
.req-detail .muted { color: var(--subtle); }
.req-detail .el-button { border-radius: 6px; font-size: 13px; }
.req-detail .el-button--small { font-size: 12px; }
.req-detail .el-tag { border: 0; height: auto; min-height: 21px; white-space: normal; }
.req-detail .el-tag--success { color: var(--ok); background: #e9f8f1; }
.req-detail .el-tag--warning { color: #ac5706; background: #fff4e2; }
.req-detail .el-tag--info { color: var(--subtle); background: var(--bg); }
.req-detail > .el-alert { border-radius: var(--radius); overflow-wrap: anywhere; }
.req-detail > .el-alert :deep(.el-alert__content) { min-width: 0; }
.doc-header, .doc-title, .doc-meta, .doc-actions, .back-link, .erp-row, .doc-number, .line-detail,
.items-foot, .quick-phrases, .tl-top, .tl-who, .bound-docs-wrap, .bound-doc-pill {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 8px;
}
.doc-header, .items-foot, .erp-row { justify-content: space-between; }
.doc-identity, .doc-title, .doc-title h2, .doc-number, .tl-who, .erp-row > * { min-width: 0; }
.doc-title h2 { margin: 0; font-size: 21px; letter-spacing: -.5px; line-height: 1.4; }
.doc-title { gap: 5px; }
.doc-meta { gap: 4px 14px; margin-top: 5px; }
.doc-meta b { font-size: 13px; color: var(--ink); }
.doc-actions { margin-left: auto; gap: 14px; }
.back-link { gap: 3px; }
.back-link:hover { color: var(--brand); }
.status-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 2px 10px;
  border-radius: 14px;
  font-weight: 600;
  font-size: 12px;
  background: var(--bg);
  color: var(--subtle);
}
.status-pill::before { content: ''; background: currentColor; height: 6px; width: 6px; border-radius: 50%; }
.tone-warn { background: #fff4e2; color: #ac5706; }
.tone-ok { background: #e9f8f1; color: var(--ok); }
.tone-bad { background: #fef2f2; color: var(--bad); }

.wb-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) clamp(250px, 28.5%, 340px);
  gap: 12px;
  align-items: start;
}
.wb-main, .wb-rail { min-width: 0; display: flex; flex-direction: column; gap: 12px; }
.wb-main { container: material / inline-size; }
.wb-rail { position: sticky; top: 12px; }
.info-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 10px 14px; margin: 0; }
.info-grid .project-name { grid-column: span 2; }
.info-grid dd { font-weight: 600; margin: 3px 0 0; }
.project-code dd, .customer-code dd { font-family: Consolas, Menlo, monospace; }
.info-grid .remark {
  grid-column: 1 / -1;
  display: flex;
  align-items: baseline;
  gap: 12px;
  padding-top: 10px;
  border-top: 1px dashed var(--rule);
}
.remark dt { flex: none; }
.remark dd { margin: 0; font-weight: 400; min-width: 0; white-space: pre-wrap; }
.copy-value, .expand-link {
  max-width: 100%;
  padding: 0;
  border: 0;
  background: none;
  font: inherit;
  color: inherit;
  text-align: left;
  white-space: inherit;
  overflow-wrap: anywhere;
  cursor: pointer;
}
.copy-value:hover, .copy-value:focus-visible { color: var(--brand); text-decoration: underline dotted; text-underline-offset: 3px; }

/* 物料：未开单时只展示申请字段，已开单时按明细展开对应的领用行。 */
.req-detail .items-card { padding: 0; overflow: hidden; }
.items-card .section-head { padding: 12px 18px; margin: 0; }
.req-items-table {
  width: 100%;
  table-layout: fixed;
  border-collapse: collapse;
  text-align: left;
  font-variant-numeric: tabular-nums;
}
.req-items-table th, .req-items-table td { padding: 10px 6px; border-top: 1px solid var(--rule); }
.req-items-table th { background: var(--surface-sub); font-weight: 500; font-size: 12px; color: var(--subtle); padding-block: 8px; }
.req-items-table :is(td, th):first-child { padding-left: 16px; }
.req-items-table :is(td, th):last-child { padding-right: 16px; }
@container material (width > 640px) {
  th.material-code { width: 24%; }
  th.material-name { width: 25%; }
  th.qty { width: 18%; }
  .with-issue th.material-code { width: 17%; }
  .with-issue th.material-name { width: 18%; }
  .with-issue th.qty { width: 10%; }
  .with-issue th.bindings { width: 12%; }
}
.qty, .bindings { text-align: right; }
td.material-code, td.material-spec { color: var(--subtle); font-size: 12px; }
td.material-name { font-weight: 600; }
.qty small { font-size: 12px; margin-left: 2px; color: var(--subtle); }
.qty-label { display: none; }
.complete { color: var(--ok); }
.outstanding { color: #ac5706; }
.expand-link { display: inline-flex; align-items: center; gap: 4px; color: var(--brand); white-space: nowrap; }
.expand-link .el-icon { font-size: 11px; }
.flipped { transform: rotate(180deg); }
.item-row:hover { background: #f7faff; }
.item-row.expanded { background: var(--brand-soft); }
.req-items-table .line-row td { background: var(--surface-sub); padding-block: 3px; }
.line-detail { padding: 9px 0; gap: 6px 12px; font-size: 12.5px; }
.line-detail + .line-detail, .erp-card .line-detail { border-top: 1px dashed var(--rule); }
.line-detail :deep(.el-button) { margin-left: auto; }
.line-detail .mono { font-size: 13px; }
.items-foot { border-top: 1px solid var(--rule); padding: 10px 16px; }
.items-foot .hint { display: flex; align-items: flex-start; gap: 6px; flex: 1 1 300px; }
.items-foot .hint .el-icon { margin-top: 3px; flex: none; }
.items-foot a { display: inline-flex; gap: 4px; align-items: center; }

/* 办理区与审批摘要 */
.wb-rail .card { padding: 14px; }
.wb-rail .task-card { border-top: 3px solid var(--brand); }
.task-card h3 .el-icon { color: var(--brand); font-size: 17px; }
.task-card p { margin: 0 0 10px; }
.task-card p:last-child { margin: 0; }
.approval-summary { line-height: 1.6; overflow-wrap: anywhere; }
.task-card .edit-action { width: 100%; }
.quick-phrases { margin: 8px 0 12px; gap: 5px; }
.phrase-chip {
  border: none;
  background: var(--bg);
  color: var(--subtle);
  font: inherit;
  font-size: 12px;
  padding: 4px 7px;
  border-radius: 5px;
  cursor: pointer;
}
.phrase-chip:hover { background: var(--brand-soft); color: var(--brand); }
.approve-btns, .rail-actions { display: grid; gap: 8px; }
.approve-btns { grid-template-columns: 1fr auto; }
.approve-btns :deep(.el-button), .rail-actions :deep(.el-button) { margin: 0; height: 36px; }
.progress-pair { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 15px; }
.progress-pair + .rail-actions { margin-top: 12px; }
.metric { color: var(--subtle); margin: 1px 0 6px; }
.metric b { font-size: 20px; color: var(--ink); }
.doc-summary { margin-top: 12px; padding-top: 11px; border-top: 1px solid var(--rule); }
.doc-summary .section-head { margin-bottom: 0; }
.doc-preview { display: grid; gap: 7px; margin-top: 10px; }
.erp-card {
  min-width: 0;
  padding: 9px 10px;
  font-size: 13px;
  border-radius: 7px;
  border: 1px solid var(--rule);
  background: var(--surface-sub);
}
.erp-row, .doc-number { gap: 4px; }
.doc-number { font-size: 14px; font-weight: 600; }
.doc-number .mono { min-width: 0; }
.erp-row + .erp-row { margin-top: 6px; }
.erp-row + .line-detail { margin-top: 8px; }
.erp-material { display: flex; align-items: baseline; gap: 4px 6px; flex-wrap: wrap; flex: 1 1 180px; }
.tl-item { position: relative; padding: 0 0 12px 17px; }
.tl-item:last-child { padding-bottom: 0; }
.tl-item:not(:last-child)::before { content: ''; position: absolute; left: 4px; top: 14px; bottom: 0; width: 1px; background: #d0ddeb; }
.tl-dot { position: absolute; top: 5px; left: 0; width: 9px; height: 9px; border-radius: 50%; background: var(--brand); }
.dot-success { background: var(--ok); }
.dot-danger { background: var(--bad); }
.dot-warning { background: var(--warn); }
.tl-top time, .tl-time { margin-left: auto; color: var(--subtle); font-size: 12px; }
.tl-note { margin-top: 4px; font-size: 12px; color: var(--subtle); white-space: pre-wrap; }
.timeline-rail .tl-note { display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }

/* 详情弹窗 */
.dialog-body { display: grid; grid-template-columns: minmax(0, 1fr); gap: 12px; overflow-wrap: anywhere; }
.req-steps { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 16px; }
.req-step { display: grid; grid-template-columns: 24px 1fr; gap: 4px 6px; align-content: start; align-items: center; color: var(--ink2); }
.req-step .muted { grid-column: 2; overflow-wrap: anywhere; }
.step-dot { display: grid; place-items: center; width: 22px; height: 22px; border-radius: 50%; border: 1px solid currentColor; font-size: 12px; }
.st-done { color: var(--ok); }
.st-error { color: var(--bad); }
.st-active { color: var(--brand); }
.st-active .step-dot { background: var(--brand); color: #fff; }
.bound-doc-pill { padding: 5px 8px; border: 1px solid var(--line); background: var(--brand-soft); border-radius: 6px; }
.mini-avatar { width: 21px; line-height: 21px; text-align: center; background: #fef3c7; color: #b45309; border-radius: 50%; font-size: 11px; flex: none; }
.status-summary {
  background: var(--surface-sub);
  border: 1px solid var(--line-soft);
  border-radius: 8px;
  padding: 10px 12px;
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
  flex-wrap: wrap;
  justify-content: flex-end;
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


/* ---- 下拉菜单语义色 ---- */
:global(.req-more-menu .el-dropdown-menu__item.menu-item-ok) { color: #15803d; }
:global(.req-more-menu .el-dropdown-menu__item.menu-item-ok:hover) { color: #15803d; background: #ecfdf5; }
:global(.req-more-menu .el-dropdown-menu__item.menu-item-warn) { color: #b45309; }
:global(.req-more-menu .el-dropdown-menu__item.menu-item-warn:hover) { color: #b45309; background: #fffbeb; }
:global(.req-more-menu .el-dropdown-menu__item.menu-item-danger) { color: #dc2626; }
:global(.req-more-menu .el-dropdown-menu__item.menu-item-danger:hover) { color: #dc2626; background: #fef2f2; }


/* 侧栏收起或展开会改变可用宽度，因此以内容宽度决定布局。 */
@container detail (max-width: 850px) {
  .wb-grid { grid-template-columns: minmax(0, 1fr) 235px; gap: 10px; }
  .wb-rail .card { padding: 12px; }
  .doc-number { font-size: 13px; }
}
@container detail (max-width: 700px) {
  .wb-grid { grid-template-columns: minmax(0, 1fr); }
  .wb-rail { display: contents; }
  .task-card { order: -1; }
  .doc-preview { display: none; }
}
.is-mobile .wb-grid { grid-template-columns: minmax(0, 1fr); }
.is-mobile .wb-rail { display: contents; }
.is-mobile .task-card { order: -1; }
.is-mobile .doc-preview { display: none; }
@container detail (max-width: 540px) {
  .doc-header.card { padding: 12px; flex-wrap: nowrap; align-items: flex-end; }
  .doc-title h2 { font-size: 17px; }
  .doc-meta { gap: 3px; }
  .doc-actions { gap: 6px; justify-content: flex-end; }
  .doc-actions :deep(.el-button) { padding-inline: 9px; }
  .doc-identity { flex: 1; }
}
@container detail (max-width: 335px) {
  .doc-header.card { flex-wrap: wrap; }
  .doc-identity { flex: 1 0 100%; }
}
@container material (max-width: 805px) {
  .with-issue th.qty span { display: none; }
  .req-items-table th, .req-items-table td { padding-inline: 4px; }
  .req-items-table :is(td, th):first-child { padding-left: 12px; }
  .req-items-table :is(td, th):last-child { padding-right: 12px; }
}
@container material (max-width: 640px) {
  .info-card.card { padding: 12px; }
  .info-grid { gap: 10px; }
  .items-card .section-head, .items-foot { padding: 10px 12px; }
  .req-items-table, .req-items-table thead, .req-items-table tbody, .line-row { display: block; }
  .req-items-table :is(th, td), .req-items-table :is(th, td):is(:first-child, :last-child) {
    display: block;
    width: auto;
    padding: 0;
    border: none;
    min-width: 0;
  }
  .req-items-table thead tr, .item-row {
    display: grid;
    grid-template-columns: minmax(0, 1fr) 22%;
    align-items: center;
    gap: 1px 7px;
    padding: 9px 12px;
    border-top: 1px solid var(--rule);
  }
  .with-issue thead tr, .with-issue .item-row { grid-template-columns: minmax(0, 1fr) repeat(3, 13%) 15%; }
  .req-items-table thead tr { background: var(--surface-sub); }
  .req-items-table th.material-code, .req-items-table th.material-spec { display: none; }
  .req-items-table .material-name { grid-area: 1 / 1; }
  .item-row .material-code { grid-area: 2 / 1; }
  .item-row .material-spec { grid-area: 3 / 1; }
  .item-row .qty, .item-row .bindings { grid-row: 1 / 4; }
  .req-items-table .line-row td:first-child { padding: 2px 12px; border-top: 1px solid var(--rule); }
  .line-detail { gap: 6px 9px; }
}
@container material (max-width: 450px) {
  .info-card h3 { display: none; }
  .info-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .info-grid .project-code, .info-grid .reason { grid-column: 1 / -1; display: flex; gap: 10px; align-items: baseline; }
  .info-grid .project-code dt, .info-grid .reason dt { flex: none; }
  .info-grid .project-code dd, .info-grid .reason dd { margin: 0; }
  .req-items-table thead { display: none; }
  .item-row { gap: 2px 6px; padding-block: 12px; }
  .with-issue .item-row { grid-template-columns: repeat(3, minmax(0, 1fr)); }
  .item-row .material-name { font-size: 14px; }
  .with-issue .item-row :is(.material-code, .material-name) { grid-column: 1 / 3; }
  .with-issue .item-row .material-spec { grid-column: 1 / -1; }
  .with-issue .item-row .bindings { grid-column: 3; grid-row: 1 / 3; align-self: start; }
  .with-issue .item-row .qty { grid-row: 4; margin-top: 7px; text-align: left; }
  .qty-label { display: inline; font-size: 12px; margin-right: 3px; color: var(--subtle); }
  .line-row .line-detail { display: grid; grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr); justify-items: start; }
  .line-row .line-doc { grid-area: 1 / 1; }
  .line-row b { grid-area: 1 / 3; justify-self: end; }
  .line-row a { grid-area: 2 / 1; }
  .line-row a + .el-tag { grid-area: 2 / 2; }
  .line-row :deep(.el-button) { grid-area: 2 / 3; }
}
@media (max-width: 720px) {
  .erp-card .line-detail { display: grid; grid-template-columns: minmax(0, 1fr) auto; align-items: center; }
  .erp-card .line-detail b { justify-self: end; }
  .erp-card .line-detail .el-tag { justify-self: end; }
  .req-steps { grid-template-columns: 1fr; }
  .req-step { grid-template-columns: 24px auto 1fr; }
  .req-step .muted { grid-column: 3; justify-self: end; text-align: right; }
}
@media (pointer: coarse) {
  .phrase-chip, .expand-link, .rail-actions :deep(.el-button), .approve-btns :deep(.el-button) { min-height: 40px; }
}
</style>
