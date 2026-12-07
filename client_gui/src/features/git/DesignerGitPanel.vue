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
        @station="openStation"
      />
    </div>
    <GitStatusErrorCard v-if="statusReadFailed" :reason="statusReadReason" @retry="session.refresh()" />
    <GitUnlinkedCard v-else-if="unlinked" :disabled="readOnlyNow" @connect="openConnect" />
    <GitExceptionList :execution-active="worktree.state.execution?.status === 'running' || worktree.state.execution?.status === 'stopped'" v-if="!statusReadFailed && (!unlinked || gateOperations.operations.value.length)" />
    <GitAbortFailures v-if="!statusReadFailed && !unlinked" />
    <GitWorktreePanel v-if="worktree.gateOpen.value" @settings="openConnect" @station="openStation" />
    <template v-for="win in session.state.windows" :key="win.id">
      <GitConflictWindow v-if="win.kind === 'conflict'" :win="win" />
      <GitPushErrorWindow v-else :win="win" :operation="win.id.startsWith('gate-job:') ? gateOperations.selected.value : null" />
    </template>
    <GitStationWindow ref="stationRef" :open="stationOpen" :project-id="projectId" :read-only="readOnlyNow" @close="stationOpen = false" @changed="refreshAll()" />
    <GitConnectWindow
      v-model:minimized="connectMinimized"
      :open="connectOpen"
      :initial="connectInitial"
      :busy="connectBusy"
      :test-state="connectTestState"
      :message="connectMessage"
      :has-stored-secret="connectHasStoredSecret"
      :retry-provision="connectRetryProvision"
      :read-only="readOnlyNow"
      @test="onConnectTest"
      @connect="onConnectSubmit"
      @retry-provision="onRetryProvision"
      @cancel="closeConnect"
      @close="closeConnect"
      @input-change="clearConnectFeedback"
    />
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
// session and its intents open it as the detail of the Git modeless `Diff` tab (0067-R §6); the
// session's `git-center-diff-refresh` goes straight to it. Only the 0033 intents (conflict / AI /
// review / uncommitted Base file) still raise `open-diff`, as before.
import { computed, onBeforeUnmount, provide, reactive, ref, shallowRef, watch } from 'vue'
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
import GitStationWindow from './GitStationWindow.vue'
import GitPushErrorWindow from './GitPushErrorWindow.vue'
import GitStatusErrorCard from './GitStatusErrorCard.vue'
import GitUnlinkedCard from './GitUnlinkedCard.vue'
import GitWorktreePanel from './GitWorktreePanel.vue'
import { useGateOperations, GATE_OPERATIONS_CONTEXT } from './gateOperations'
import { gitErrorOf } from './api'
import { createGitCenterDiff } from './gitCenterDiff'
import { createHttpGitSource, type GitSource } from './gitSource'
import { createGitSession, GIT_PANEL_CONTEXT, type GitConfirmRequest } from './gitSession'
import { createGitWorktreeSession, GIT_WORKTREE_CONTEXT, WORKTREE_REFRESH_EVENTS, type WorktreeTicket } from './gitWorktreeSession'
import { useInspectorEvents } from '@/features/project/useInspectorResource'
import type { GitExecutionStep, GitTabActivity } from './gitExecution'
import type {
  GitBadge,
  GitConfigSave,
  GitConfirmSettingsIntent,
  GitConnectBusy,
  GitConnectForm,
  GitConnectInitial,
  GitConnectMessage,
  GitConnectProvider,
  GitConnectTestState,
  GitConnectionTest,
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
    /** Raised by one each time the Designer asks for the Git station window (the taskbar's [Git]). */
    stationRequest?: number
  }>(),
  { active: true, readOnly: false, source: undefined, isAdmin: undefined, stationRequest: 0 },
)

const emit = defineEmits<{
  'badge-change': [badge: GitBadge | null]
  'open-diff': [intent: GitDiffIntent]
  'open-confirm-settings': [intent: GitConfirmSettingsIntent]
  'windows-change': [windows: GitWindowDescriptor[]]
  /** flowgate.v02test.0068: the shown Flow's Git run for its Flow tab (null = no mark). */
  'git-activity': [flowId: string, activity: GitTabActivity | null]
  /** flowgate.v02test.0068: the shown Flow's conflict appeared, changed or went (its Flow tab reads its mark again). */
  'git-conflict-change': [flowId: string]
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
      // flowgate.v02test.0068: an open session worktree status names may have just ended (resolved, aborted, swept):
      // read it again too, or its line / card would stay until the next worktree read.
      if (worktree.state.status?.blockers.some((b) => b.code === 'session_open')) worktree.refresh()
    },
  },
)
// flowgate.v02test.0068: the open session worktree status names for the shown Flow goes to the Git session, which shows
// a 받아오기 conflict in the conflict card even when git/status has no conflict row for it.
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
// flowgate.v02test.0068: the shown Flow's conflict appeared, changed or went as the panel reads it (a resolve, an abort,
// 세션 중단): its Flow tab reads its conflict mark again now instead of waiting for a server event that may not come.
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

// flowgate.v02test.0068: the shown Flow's Git run (실행) or individual 받아오기 / 병합 / 푸시, for its Flow tab — a turning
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

// F99-4 (mockup 4): the Time Machine dialog's [충돌 창 보기] — open this Flow's parked conflict session window as soon as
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

// flowgate.v02.0065 — "Git 미연동" / read failure / "Git 연결" (0065-R §3.1, §3.2). One branch shows
// either the read-failure card, the "미연동" card (a status the server answered with Git off) or
// the 0033 exception area — a failed re-read never leaves an earlier exception card (and its
// actions) up beside it. "미연동" also hides the header, as v12 does; it stays in the DOM.
// The connect window's state is the panel's own, not the session's window list:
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
const stationOpen = ref(false)
const stationRef = ref<InstanceType<typeof GitStationWindow> | null>(null)
function openStation(): void { stationOpen.value = true; stationRef.value?.restore() }
watch(() => props.projectId, () => { stationOpen.value = false })
// The taskbar's [Git]: open (or bring back) the station window once per request, also the one that mounted the panel.
watch(() => props.stationRequest, (count, old) => { if (count > 0 && count !== old) openStation() }, { immediate: true })
const connectOpen = ref(false)
const connectMinimized = ref(false)
const connectInitial = shallowRef<GitConnectInitial | null>(null)
const connectHasStoredSecret = ref(false)
const connectTestState = shallowRef<GitConnectTestState | null>(null)
const connectMessage = shallowRef<GitConnectMessage | null>(null)
// Settings saved but the Base checkout not prepared: the window offers `저장소 준비 다시 시도`.
const connectRetryProvision = ref(false)

// `Git 연결` runs the existing project Git settings contracts (v0.1 GitSettingsView) through the
// same GitSource as the session — a test hands in its own. Order: test-connection → settings save
// with Git on → provision → session refresh (0065-R §3.3). The token typed in the window goes
// only into those request bodies: it is never kept in this state, an emit or a message.
let connectSource: GitSource | null = props.source ?? null
const connectSrc = (): GitSource => (connectSource ??= createHttpGitSource())

// One request at a time. Opening / closing the window, another project or unmount starts a new
// generation: a late answer of an older one changes nothing in the window.
let connectGen = 0
let connectDisposed = false
const connectCurrent = (gen: number) => gen === connectGen && !connectDisposed

// The generation cannot take back a save or provision already sent, so the request itself is
// held per project until it has run its course — past closing and reopening the window. Until
// then that project's window shows it running and starts nothing beside it.
const connectRunning = reactive(new Map<string, GitConnectBusy>())
const connectSettled = new Map<string, Promise<void>>()
const connectBusy = computed<GitConnectBusy>(() => (props.projectId && connectRunning.get(props.projectId)) || 'idle')

function holdConnect(projectId: string, busy: GitConnectBusy, task: () => Promise<void>): void {
  connectRunning.set(projectId, busy)
  const settled = task()
    .catch(() => undefined)
    .finally(() => {
      connectRunning.delete(projectId)
      connectSettled.delete(projectId)
    })
  connectSettled.set(projectId, settled)
}

const CONNECT_PROVIDERS: readonly GitConnectProvider[] = ['generic', 'github', 'gitlab', 'gitea', 'gitbucket']
const asProvider = (value: string): GitConnectProvider => CONNECT_PROVIDERS.find((p) => p === value) ?? 'generic'

const toSave = (form: GitConnectForm): GitConfigSave => ({
  repoUrl: form.repoUrl,
  provider: form.provider,
  username: form.username || null,
  // Blank = keep the stored token (never "", which would clear it).
  secret: form.secret || null,
  baseBranch: form.baseBranch,
})

// test-connection answered: both reachable and authenticated, or which of them failed.
function testFailureKey(result: GitConnectionTest): string | null {
  if (result.reachable === true && result.authenticated === true) return null
  if (result.failureCode === 'auth_failed' || result.authenticated === false) return 'gui.git.connect.result.auth_failed'
  if (result.failureCode === 'unreachable' || result.reachable === false) return 'gui.git.connect.result.unreachable'
  return 'gui.git.connect.result.test_failed'
}

// A request that failed outright. Permission, input check and network have their own words;
// the server's text is never shown (it can carry the URL with credentials).
function requestFailureKey(error: unknown, fallback: string): string {
  const err = gitErrorOf(error)
  if (err.status === 403 || err.code === 'forbidden') return 'gui.git.connect.result.forbidden'
  if (err.status === 422 || err.code === 'invalid_request') return 'gui.git.connect.result.invalid_request'
  if (err.network) return 'gui.git.connect.result.network'
  return fallback
}

function clearConnectFeedback(): void {
  connectTestState.value = null
  connectMessage.value = null
  connectRetryProvision.value = false
}

function openConnect(): void {
  const projectId = props.projectId
  if (readOnlyNow.value || !projectId) return
  // Already open: brought back as it is — what was typed, a request running, its outcome.
  if (connectOpen.value) {
    connectMinimized.value = false
    return
  }
  const gen = ++connectGen
  clearConnectFeedback()
  connectInitial.value = null
  connectHasStoredSecret.value = false
  connectMinimized.value = false
  connectOpen.value = true
  void loadConnectConfig(projectId, gen)
}

// Settings that exist with Git off open the window filled in (never the token: only whether
// one is stored). A failed read leaves the form empty with a note; Disconnected stays as it is.
// A request of a closed window still running is waited for, so the form shows what it left.
async function loadConnectConfig(projectId: string, gen: number): Promise<void> {
  await connectSettled.get(projectId)
  if (!connectCurrent(gen)) return
  try {
    const config = await connectSrc().fetchGitConfig(projectId)
    if (!connectCurrent(gen) || !config.configured) return
    connectInitial.value = {
      repoUrl: config.repoUrl,
      provider: asProvider(config.provider),
      username: config.username ?? '',
      baseBranch: config.baseBranch,
    }
    connectHasStoredSecret.value = config.hasSecret
  } catch {
    if (!connectCurrent(gen)) return
    connectMessage.value = { tone: 'error', messageKey: 'gui.git.connect.result.config_failed' }
  }
}

function closeConnect(): void {
  connectGen += 1
  connectOpen.value = false
  connectMinimized.value = false
  clearConnectFeedback()
}

// The window let go of a request that may already have changed the settings on the server:
// the tab still reads them again (same project only).
function refreshAfterDrop(projectId: string): void {
  if (!connectDisposed && props.projectId === projectId) void session.refresh()
}

function stopConnect(message: GitConnectMessage): void {
  connectMessage.value = message
}

function onConnectTest(form: GitConnectForm): void {
  const projectId = props.projectId
  if (!projectId || readOnlyNow.value || connectRunning.has(projectId)) return
  const gen = ++connectGen
  clearConnectFeedback()
  holdConnect(projectId, 'testing', () => runTest(projectId, gen, form))
}

async function runTest(projectId: string, gen: number, form: GitConnectForm): Promise<void> {
  let state: GitConnectTestState
  try {
    const key = testFailureKey(await connectSrc().testGitConnection(projectId, toSave(form)))
    state = key ? { ok: false, messageKey: key } : { ok: true, messageKey: 'gui.git.connect.result.test_ok' }
  } catch (error) {
    state = { ok: false, messageKey: requestFailureKey(error, 'gui.git.connect.result.test_failed') }
  }
  if (!connectCurrent(gen)) return
  connectTestState.value = state
}

function onConnectSubmit(form: GitConnectForm): void {
  const projectId = props.projectId
  if (!projectId || readOnlyNow.value || connectRunning.has(projectId)) return
  const gen = ++connectGen
  clearConnectFeedback()
  holdConnect(projectId, 'connecting', () => runConnect(projectId, gen, toSave(form)))
}

async function runConnect(projectId: string, gen: number, input: GitConfigSave): Promise<void> {

  // 1. The same test as `연결 테스트`: nothing is saved unless the remote answers and accepts.
  try {
    const key = testFailureKey(await connectSrc().testGitConnection(projectId, input))
    if (!connectCurrent(gen)) return
    if (key) return stopConnect({ tone: 'error', messageKey: key })
  } catch (error) {
    if (!connectCurrent(gen)) return
    return stopConnect({ tone: 'error', messageKey: requestFailureKey(error, 'gui.git.connect.result.test_failed') })
  }

  // 2. Save with Git on — `연결` is the Git use switch (0065-R §3.3).
  try {
    await connectSrc().saveGitConfig(projectId, input)
  } catch (error) {
    if (!connectCurrent(gen)) return refreshAfterDrop(projectId)
    return stopConnect({ tone: 'error', messageKey: requestFailureKey(error, 'gui.git.connect.result.save_failed') })
  }
  if (!connectCurrent(gen)) return refreshAfterDrop(projectId)

  // 3. Prepare the Base checkout.
  await prepareBase(projectId, gen)
}

function onRetryProvision(): void {
  const projectId = props.projectId
  if (!projectId || readOnlyNow.value || connectRunning.has(projectId) || !connectRetryProvision.value) return
  const gen = ++connectGen
  clearConnectFeedback()
  holdConnect(projectId, 'provisioning', () => prepareBase(projectId, gen))
}

// POST git/provision is decided on `result.status`: only `ok` (mode none = already there
// included) is done. `failed` (an HTTP 200), git_busy and a failed request leave the settings
// saved but the connection not complete: the window says so and offers the preparation again,
// and the provision state and the tab are read again so the screen follows the server.
async function prepareBase(projectId: string, gen: number): Promise<void> {
  let outcome: 'ok' | 'busy' | 'failed'
  let failureKey = 'gui.git.connect.result.provision_failed'
  try {
    const result = await connectSrc().provisionGit(projectId)
    outcome = result.status === 'ok' ? 'ok' : result.busy ? 'busy' : 'failed'
  } catch (error) {
    const err = gitErrorOf(error)
    outcome = err.code === 'git_busy' ? 'busy' : 'failed'
    if (err.status === 403 || err.code === 'forbidden') failureKey = 'gui.git.connect.result.provision_forbidden'
  }
  if (!connectCurrent(gen)) return refreshAfterDrop(projectId)

  if (outcome === 'ok') {
    // Done: the window closes (dropping the token) and the tab shows what the server now says.
    closeConnect()
    await session.refresh()
    return
  }

  const [provision] = await Promise.all([
    connectSrc()
      .fetchGitProvision(projectId)
      .catch(() => null),
    session.refresh(),
  ])
  if (!connectCurrent(gen)) return
  stopConnect({ tone: 'error', messageKey: outcome === 'busy' ? 'gui.git.connect.result.provision_busy' : failureKey })
  // Preparing again needs the saved settings with Git on; an unknown state still offers it.
  connectRetryProvision.value = provision?.enabled !== false
}

watch(
  () => props.projectId,
  () => {
    closeConnect()
    connectInitial.value = null
    connectHasStoredSecret.value = false
  },
)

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
  connectDisposed = true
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

