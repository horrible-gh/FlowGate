<template>
  <section class="gx-panel" data-test="designer-git-panel">
    <div v-show="!unlinked" class="gx-head" data-test="git-head">
      <GitHeader
        :work-branch="session.workBranch.value"
        :base-branch="session.state.status?.baseBranch ?? null"
        :has-flow="!!session.state.flow?.groupId"
        :flow-id="session.state.flow?.groupId ?? null"
        :flow-base="worktree.state.workBase"
        :status-known="session.state.statusLoad === 'ready'"
        :enabled="session.state.status?.enabled === true"
        :status-error="session.state.statusError"
        :loading="session.state.statusLoad === 'loading'"
        :refreshing="session.state.statusLoad === 'loading'"
        :notice="headerNotice"
        @refresh="refreshAll()"
        @station="emit('station')"
      />
    </div>
    <GitStatusErrorCard v-if="statusReadFailed" :reason="statusReadReason" @retry="session.refresh()" />
    <GitUnlinkedCard v-else-if="unlinked" :disabled="readOnlyNow" @connect="openConnect" />
    <GitExceptionList :execution-active="worktree.state.execution?.status === 'running' || worktree.state.execution?.status === 'stopped'" v-if="!statusReadFailed && (!unlinked || gateOperations.operations.value.length)" />
    <GitAbortFailures v-if="!statusReadFailed && !unlinked" />
    <GitWorktreePanel v-if="worktree.gateOpen.value" @settings="openConnect" @station="emit('station')" />
    <template v-for="win in session.state.windows" :key="win.id">
      <GitConflictWindow v-if="win.kind === 'conflict'" :win="win" />
      <GitPushErrorWindow v-else :win="win" :operation="win.id.startsWith('gate-job:') ? gateOperations.selected.value : null" />
    </template>
    <GitConnectWindow v-bind="connectWindow" />
    <ConfirmDialog
      :open="!!pendingConfirm"
      :title="pendingConfirm?.title ?? ''"
      :message="pendingConfirm?.message ?? ''"
      :confirm-label="pendingConfirm?.confirmLabel ?? t('gui.git.confirm.ok')"
      :cancel-label="t('gui.git.confirm.cancel')"
      :danger="pendingConfirm?.danger ?? false"
      touch-targets
      @confirm="onConfirm"
      @cancel="closeConfirm"
    />
  </section>
</template>

<script setup lang="ts">
// the Designer right Tool Panel `Git` tab content. Public
// part of features/git: a Tool Panel Container mounts
// `<DesignerGitPanel :project-id :flow :active :read-only @badge-change @open-diff
//   @open-confirm-settings @windows-change />` and may call refresh / restoreWindow /
// closeWindow. Server requests and the part's own windows are handled inside; only intents a
// screen outside the part must act on go up (diff tab, confirm settings, taskbar, badge).
//
// The panel owns one Git session for its lifetime; the container keeps it mounted after the
// first show so the badge stays live while the tab is hidden (§3.8).
//
// beside it the panel owns the Group worktree session: the
// worktree area below the exception cards once git/status confirmed Git on (§3-1), refresh and
// tab activation reading both sessions, the worktree count added to a count badge (§3-8), the
// worktree `open-diff` intent (origin worktree, diffSource group) and `git-center-diff-refresh`.
// A worktree confirm dialog is bound to the project / Flow / generation it was opened in: it
// closes when that context goes and its action runs only while the context is still current.
// the `Diff` pane rows raise the same intent with the target as compareBase, and a merge
// dialog also closes when the merge target changes (0066 D#2 §3-2-2 ⑤ ⑦).
//
// the worktree diff no longer goes up: the panel owns the Center Diff
// session and its intents open it as the detail of the Git modeless `Diff` tab; the
// session's `git-center-diff-refresh` goes straight to it. Only the 0033 intents (conflict / AI /
// review / uncommitted Base file) still raise `open-diff`, as before.
import { computed, onBeforeUnmount, provide, ref, shallowRef, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { systemCan, useCapabilities } from '@shared/permissions/capabilities'
import { denialLines } from '@shared/permissions/denial'
import ConfirmDialog from '../../components/ui/ConfirmDialog.vue'
import './gitPanel.css'
import './gitPanelConnect.css'
import './gitPanelWorktree.css'
import './gitPanelApply.css'
import './gitPanelDiff.css'
import type { FlowRef } from '@/features/project'
import GitAbortFailures from './GitAbortFailures.vue'
import GitConflictWindow from './GitConflictWindow.vue'
import GitConnectWindow from './GitConnectWindow.vue'
import GitExceptionList from './GitExceptionList.vue'
import GitHeader from './GitHeader.vue'
import GitPushErrorWindow from './GitPushErrorWindow.vue'
import GitStatusErrorCard from './GitStatusErrorCard.vue'
import GitUnlinkedCard from './GitUnlinkedCard.vue'
import GitWorktreePanel from './GitWorktreePanel.vue'
import { useGateOperations, GATE_OPERATIONS_CONTEXT } from './gateOperations'
import { createGitCenterDiff } from './gitCenterDiff'
import { useGitConnect } from './gitConnect'
import { createHttpGitSource, type GitSource } from './gitSource'
import { createGitSession, GIT_PANEL_CONTEXT, type GitConfirmRequest } from './gitSession'
import { createGitWorktreeSession, GIT_WORKTREE_CONTEXT, WORKTREE_REFRESH_EVENTS, type WorktreeTicket } from './gitWorktreeSession'
import { useInspectorEvents } from '@/features/project/useInspectorResource'
import type { GitExecutionStep, GitTabActivity } from './gitExecution'
import type {
  GitBadge,
  GitConfirmSettingsIntent,
  GitDiffIntent,
  GitFileLetter,
  GitFileOrigin,
  GitWindowDescriptor,
} from './types'

const props = withDefaults(
  defineProps<{
    projectId: string | null
    flow: FlowRef | null
    active?: boolean
    readOnly?: boolean
    source?: GitSource
    /**
     * a system administrator — the forced cleanup of a merge git refuses to abort is theirs only.
     * Absent = the signed-in person's own `system.settings.manage` answer (`shared/permissions`, from /auth/me); the server checks it again.
     */
    isAdmin?: boolean
    /** Raised by one after the Git station has changed the repository: everything is read again. */
    refreshToken?: number
  }>(),
  { active: true, readOnly: false, source: undefined, isAdmin: undefined, refreshToken: 0 },
)

const emit = defineEmits<{
  'badge-change': [badge: GitBadge | null]
  'open-diff': [intent: GitDiffIntent]
  'open-confirm-settings': [intent: GitConfirmSettingsIntent]
  'windows-change': [windows: GitWindowDescriptor[]]
  /** the shown Flow's Git run for its Flow tab (null = no mark). */
  'git-activity': [flowId: string, activity: GitTabActivity | null]
  /** the shown Flow's conflict appeared, changed or went (its Flow tab reads its mark again). */
  'git-conflict-change': [flowId: string]
  /** the Git station is asked for; it is outside this panel. */
  station: []
}>()

const { t } = useI18n()
// Two server permissions, each with its own answer (no answer yet changes nothing — the server still checks every Git call):
// `project.git.write` (work-branch commit, work-base changes, update-from-base, fetch) turns the write controls off, and
// `project.git.merge` (merging into a base branch, Push, conflict handling and review) turns the merge controls off. A
// developer (write, no merge) and a reviewer (merge, no write) are each read-only only where their own permission says
// so; a read-only Flow turns both off. The reason line is the Designer's PermissionNote.
const projectCaps = useCapabilities(() => props.projectId)
const readOnlyNow = computed(() => props.readOnly || projectCaps.refusal('project.git.write') !== null)
const mergeRefusal = computed(() => projectCaps.refusal('project.git.merge'))
const mergeReadOnlyNow = computed(() => props.readOnly || mergeRefusal.value !== null)
// The server's own sentence for the refused merge permission (shown where a merge / conflict control is off).
const mergeRefusalText = computed(() => mergeRefusal.value
  ? denialLines([{ action: 'project.git.merge', decision: mergeRefusal.value }], projectCaps.role.value, (key, params) => t(key, params ?? {}))[0] ?? null
  : null)
const session = createGitSession({ source: props.source })
const gateOperations = useGateOperations(() => props.projectId, () => props.flow?.groupId ?? null, () => mergeReadOnlyNow.value)
provide(GATE_OPERATIONS_CONTEXT, gateOperations)
// The `Diff` tab's one file diff, read through the same kind of GitSource the worktree session uses.
let diffSource: GitSource | null = props.source ?? null
const diff = createGitCenterDiff({
  loadFileDiff: (projectId, groupId, path, compareBase) => {
    const wt = (diffSource ??= createHttpGitSource()).worktree
    return wt ? wt.loadFileDiff(projectId, groupId, path, compareBase) : Promise.reject(new Error('no Group worktree source'))
  },
})
const worktree = createGitWorktreeSession({
  git: session,
  source: props.source,
  onCenterDiffRefresh: (request) => diff.refresh(request),
})
// an AI run of the shown Flow changes working files with no Git action of
// the panel: when it ends (or the event stream reconnects after a drop) the worktree area reads
// again, also while the tab is hidden so the count badge stays right (§3-8). Only frames of the
// shown Flow count; matching events within the coalesce window are one read, and requestReads
// joins them with any other read of the same turn or holds them behind a running write (③).
// refresh() reads nothing while the gate is closed; a project / Flow switch drops a pending signal
// and any late answer of the old context (the session's generation, ①).
useInspectorEvents(
  () => {
    const projectId = session.state.projectId
    const groupId = session.state.flow?.groupId ?? null
    return projectId && groupId ? { projectId, flowId: groupId, docId: null } : null
  },
  {
    events: WORKTREE_REFRESH_EVENTS,
    matches: (frame, scope) => frame.groupId === scope.flowId,
    changed: () => worktree.refresh(),
  },
)
// (B §A-1, observation 2): a conflict (or its end) is shown as it happens — the Git ledger frames of
// the shown Flow read git/status and the conflict again, also while the tab is hidden (badge), with no F5. The
// inspector event hook coalesces a burst of frames into one read.
const GIT_LEDGER_EVENTS = [
  'git_pending_changed',
  'git_merge_conflict',
  'git_finalize_done',
  'git_approval_job_changed',
  'gate_publish_job_changed',
  'git_status_changed',
  'ai_invoke_finished',
] as const
useInspectorEvents(
  () => {
    const projectId = session.state.projectId
    const groupId = session.state.flow?.groupId ?? null
    return projectId && groupId ? { projectId, flowId: groupId, docId: null } : null
  },
  {
    events: GIT_LEDGER_EVENTS,
    matches: (frame, scope) => frame.groupId === scope.flowId,
    changed: () => {
      void session.refresh()
      // an open session worktree status names may have just ended (resolved, aborted, swept):
      // read it again too, or its line / card would stay until the next worktree read.
      if (worktree.state.status?.blockers.some((b) => b.code === 'session_open')) worktree.refresh()
    },
  },
)
// the open session worktree status names for the shown Flow goes to the Git session, which shows
// a Fetch conflict in the conflict card even when git/status has no conflict row for it.
watch(
  () => {
    const groupId = session.state.flow?.groupId ?? null
    const status = worktree.state.status
    const open = status?.groupId === groupId ? status?.blockers.find((b) => b.code === 'session_open' && b.mergeId != null && !!b.sessionKind) : undefined
    return groupId && open ? JSON.stringify([groupId, open.mergeId, open.sessionKind]) : ''
  },
  (key) => {
    if (!key) return session.adoptOpenSession(null)
    const [groupId, mergeId, kind] = JSON.parse(key) as [string, number, string]
    session.adoptOpenSession({ groupId, mergeId, kind })
  },
  { immediate: true },
)
// the shown Flow's conflict appeared, changed or went as the panel reads it (a resolve, an abort,
// Abort session): its Flow tab reads its conflict mark again now instead of waiting for a server event that may not come.
watch(
  () => {
    const row = session.pendingRow.value
    return [session.state.flow?.groupId ?? null, row?.status === 'conflict' ? `${row.mergeId ?? ''}|${row.reviewState ?? ''}` : null] as const
  },
  ([groupId, conflict], [prevGroup, prevConflict]) => {
    if (groupId && groupId === prevGroup && conflict !== prevConflict) emit('git-conflict-change', groupId)
  },
)
const pendingConfirm = shallowRef<GitConfirmRequest | null>(null)
// The worktree context of the open dialog; null for a 0033 dialog.
const confirmTicket = shallowRef<WorktreeTicket | null>(null)
// What else must hold for the open worktree dialog (e.g. the merge target it was opened for).
const confirmValid = shallowRef<(() => boolean) | null>(null)

function askConfirm(request: GitConfirmRequest, ticket: WorktreeTicket | null, stillValid?: () => boolean): void {
  pendingConfirm.value = request
  confirmTicket.value = ticket
  confirmValid.value = ticket && stillValid ? stillValid : null
}

function closeConfirm(): void {
  pendingConfirm.value = null
  confirmTicket.value = null
  confirmValid.value = null
}

// A worktree dialog lives only while its context (and its own condition) still holds.
const confirmStale = (): boolean => {
  const ticket = confirmTicket.value
  if (!ticket) return false
  return !worktree.isCurrent(ticket) || (!!confirmValid.value && !confirmValid.value())
}

function openDiff(origin: GitFileOrigin, path: string, status: GitFileLetter | null): void {
  const projectId = session.state.projectId
  if (!projectId) return
  const row = session.pendingRow.value
  const review = origin === 'review'
  emit('open-diff', {
    projectId,
    groupId: origin === 'dirty' ? null : session.state.flow?.groupId ?? null,
    mergeId: review ? row?.mergeId ?? null : null,
    path,
    status,
    origin,
    diffSource: review ? 'review' : 'base',
  })
}

function openSettings(): void {
  const projectId = session.state.projectId
  const hold = session.holdView.value
  if (!projectId || !hold || session.state.mergeReadOnly || session.state.forbidden) return
  emit('open-confirm-settings', { projectId, groupId: hold.groupId, acDocId: hold.acDocId })
}

const WORKTREE_LETTERS: readonly GitFileLetter[] = ['A', 'D', 'M', '?']

// A worktree row: the group work base floor against the working file (0066 D#2 §5-2). The
// letters T / U have no diff letter and open with none.
function openFileDiff(path: string, letter: string): void {
  const projectId = session.state.projectId
  const groupId = session.state.flow?.groupId ?? null
  if (!projectId || !groupId) return
  diff.open({
    projectId,
    groupId,
    mergeId: null,
    path,
    status: WORKTREE_LETTERS.find((l) => l === letter) ?? null,
    origin: 'worktree',
    diffSource: 'group',
    compareBase: null,
  })
}

// A row of the `Diff` list: the merge-base with the target its list was read for (§5-2, ⑦).
// `/changes` letters other than M / A / D / ? open with none.
function openTargetDiff(path: string, letter: string, target: string): void {
  const projectId = session.state.projectId
  const groupId = session.state.flow?.groupId ?? null
  if (!projectId || !groupId || !target) return
  diff.open({
    projectId,
    groupId,
    mergeId: null,
    path,
    status: WORKTREE_LETTERS.find((l) => l === letter) ?? null,
    origin: 'worktree',
    diffSource: 'group',
    compareBase: target,
  })
}

provide(GIT_WORKTREE_CONTEXT, { worktree, diff, openFileDiff, openTargetDiff, confirm: askConfirm })

// the shown Flow's Git run (Run) or individual Fetch / merge / Push, for its Flow tab — a turning
// mark while it goes on, then done / update skipped / stopped with the step and code (`git-activity`). A Flow switch
// stops the old Flow's run on this side, so its running mark goes without a result.
const TAB_BUSY: readonly string[] = ['execution', 'update', 'merge', 'push']
function tabResultOf(kind: string): GitTabActivity | null {
  if (kind === 'execution') {
    const plan = worktree.state.execution
    if (!plan) return null
    if (plan.status === 'stopped') return { state: 'failed', step: plan.steps[plan.cursor] ?? null, code: plan.error }
    const skipped = plan.skipped?.update ?? null
    // Work left after the run reads as the run box says it (yellow), not as done.
    if (plan.status === 'remaining') return { state: 'remaining', step: null, code: skipped }
    return { state: skipped ? 'skipped' : 'done', step: skipped ? 'update' : null, code: skipped }
  }
  const step = kind as GitExecutionStep
  const notice = worktree.state.notices[kind === 'push' ? 'push' : 'apply']
  if (notice?.tone === 'error' || notice?.code === 'merge_conflict') {
    return { state: 'failed', step, code: notice.code === 'failed' ? String(notice.params?.code ?? 'failed') : notice.code }
  }
  return { state: 'done', step, code: null }
}
watch(
  () => [session.state.flow?.groupId ?? null, worktree.state.busy, worktree.state.execution?.cursor ?? null] as const,
  ([groupId, busy], previous) => {
    const [prevGroup, prevBusy] = previous ?? [null, null, null]
    const wasRunning = !!prevBusy && TAB_BUSY.includes(prevBusy)
    if (prevGroup && prevGroup !== groupId && wasRunning) tabActivity(prevGroup, null)
    if (!groupId) return
    if (busy && TAB_BUSY.includes(busy)) {
      const plan = worktree.state.execution
      const step = busy === 'execution' ? plan?.steps[plan.cursor] ?? null : (busy as GitExecutionStep)
      tabActivity(groupId, { state: 'running', step, code: null })
      return
    }
    if (prevGroup === groupId && wasRunning) tabActivity(groupId, tabResultOf(prevBusy as string))
  },
)
let runningTab: string | null = null
function tabActivity(flowId: string, activity: GitTabActivity | null): void {
  runningTab = activity?.state === 'running' ? flowId : runningTab === flowId ? null : runningTab
  emit('git-activity', flowId, activity)
}
onBeforeUnmount(() => { if (runningTab) emit('git-activity', runningTab, null) })

// the Time Machine dialog's [충돌 창 보기] — open this Flow's parked conflict session window as soon as
// the panel's status names it (the panel may just have been shown).
const conflictRequest = ref<{ groupId: string; mergeId: number } | null>(null)
function onOpenGitConflict(event: Event): void {
  const detail = (event as CustomEvent<{ groupId?: unknown; mergeId?: unknown }>).detail ?? {}
  if (typeof detail.groupId !== 'string' || typeof detail.mergeId !== 'number') return
  conflictRequest.value = { groupId: detail.groupId, mergeId: detail.mergeId }
  void session.refresh()
}
watch(
  () => [conflictRequest.value, props.flow?.groupId ?? null, session.pendingRow.value?.status, session.pendingRow.value?.mergeId] as const,
  ([request, groupId, status, mergeId]) => {
    if (!request || request.groupId !== groupId || status !== 'conflict' || mergeId !== request.mergeId) return
    conflictRequest.value = null
    session.openConflictWindow(t('gui.git.window.conflict_title'))
  },
)
window.addEventListener('fg:open_git_conflict', onOpenGitConflict)
onBeforeUnmount(() => window.removeEventListener('fg:open_git_conflict', onOpenGitConflict))

// Another project or Flow group closes the open diff (it opens only intents of the current one).
watch(
  () => [session.state.projectId, session.state.flow?.groupId ?? null] as const,
  ([projectId, groupId]) => diff.setContext(projectId, groupId),
  { immediate: true },
)
// A closed gate takes the worktree area and its window away: the open diff closes with them and
// any answer still on its way is dropped, so the same context opened again starts on the list.
watch(
  () => worktree.gateOpen.value,
  (open) => {
    if (!open) diff.close()
  },
)

// Header refresh, tab activation and the exposed refresh read both sessions (§3-2-1); the
// worktree reads nothing while its gate is closed.
function refreshAll(): Promise<void> {
  void gateOperations.reload()
  worktree.refresh()
  return Promise.all([worktree.refreshWorkBase(), session.refresh()]).then(() => undefined)
}

provide(GIT_PANEL_CONTEXT, {
  session,
  // The forced cleanup is system-scope: the server's `system.settings.manage` (absent prop = the signed-in person's own answer).
  isAdmin: () => props.isAdmin ?? systemCan('system.settings.manage'),
  openDiff,
  openSettings,
  confirm: (request) => askConfirm(request, null),
})

function onConfirm(): void {
  const request = pendingConfirm.value
  const stale = confirmStale()
  closeConfirm()
  // A worktree dialog never acts on a context other than the one it was opened in.
  if (stale) return
  request?.run()
}

// Flow / project switch, gate closed, dispose or its own condition gone (a merge dialog after a
// target change): the worktree dialog closes and sends nothing.
watch(confirmStale, (stale) => {
  if (stale) closeConfirm()
})

const headerNotice = computed(() => {
  const notice = session.state.notices.header
  if (notice) return t(`gui.git.notice.${notice.code}`, { ...(notice.params ?? {}) })
  return worktree.state.workBaseLoad === 'error' ? t('gui.git.apply.info_failed') : null
})

watch(
  () => [props.projectId, props.flow?.groupId ?? null, props.flow?.name ?? null, props.flow?.branch ?? null] as const,
  () => session.setContext(props.projectId, props.flow),
  { immediate: true },
)
watch(
  () => [readOnlyNow.value, mergeReadOnlyNow.value, mergeRefusalText.value] as const,
  ([write, merge, reason]) => session.setReadOnly(write, merge, reason),
  { immediate: true },
)
// Coming into view reads again (§4.3); hidden, the part stays mounted and keeps its badge.
watch(
  () => props.active,
  (value, previous) => {
    if (value && previous === false) void refreshAll()
  },
)

// "Git 미연동" / read failure / "Git 연결". One branch shows
// either the read-failure card, the "Not linked" card (a status the server answered with Git off) or
// the 0033 exception area — a failed re-read never leaves an earlier exception card (and its
// actions) up beside it. "Not linked" also hides the header, as v12 does; it stays in the DOM.
// The connect window's state is gitConnect.ts's, not the session's window list:
// `windows-change` keeps reporting the 0033 windows only.
//
// A re-read the network failed keeps the last answer and only notes it on the header (0033
// §4.5). Over a connected project that is right; over "Git off" it would leave Disconnected up with
// the header (and its note) hidden — even after a connect turned Git on. There it is a read
// failure: the error card with retry, until a read answers.
const staleUnlinked = computed(
  () =>
    session.state.statusLoad === 'ready' &&
    session.state.status?.enabled === false &&
    session.state.notices.header?.code === 'network',
)
const statusReadFailed = computed(() => session.state.statusLoad === 'error' || staleUnlinked.value)
const statusReadReason = computed(() => (staleUnlinked.value ? 'network' : session.state.statusError))
const unlinked = computed(
  () => !staleUnlinked.value && session.state.statusLoad === 'ready' && session.state.status?.enabled === false,
)
watch(() => props.refreshToken, () => { void refreshAll() })
const { connectWindow, openConnect } = useGitConnect({
  projectId: () => props.projectId,
  readOnly: () => readOnlyNow.value,
  source: props.source,
  changed: () => session.refresh(),
})

// 0033 rule (danger > progress > count, one only); the worktree's changed paths join a count
// badge only, and only while the worktree area is shown (0066 D#2 §3-8).
const badge = computed<GitBadge | null>(() => {
  const base = session.badge.value
  const changed = worktree.changedCount.value ?? 0
  if (!changed || (base && base.tone !== 'count')) return base
  if (!base) return { tone: 'count', text: String(changed) }
  const lowerBound = base.text.endsWith('+')
  return { tone: 'count', text: `${(Number.parseInt(base.text, 10) || 0) + changed}${lowerBound ? '+' : ''}` }
})
const badgeKey = (value: GitBadge | null) => (value ? `${value.tone}:${value.text}` : '')
watch(
  () => badgeKey(badge.value),
  () => emit('badge-change', badge.value ? { ...badge.value } : null),
)
watch(
  () => session.state.windows,
  (windows) => emit('windows-change', windows.map((w) => ({ ...w }))),
)

onBeforeUnmount(() => {
  if (confirmTicket.value) closeConfirm()
  worktree.dispose()
  diff.dispose()
  session.dispose()
})

defineExpose({
  refresh: () => refreshAll(),
  restoreWindow: (id: string) => session.restoreWindow(id),
  closeWindow: (id: string) => session.closeWindow(id),
})
</script>
