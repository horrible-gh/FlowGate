// Flow / Group archive and restore on the mobile screen. The rules are the PC's (useFlowArchive, designerMenuConnector):
// only a running or stopping Flow keeps Archive off here, everything else follows the server's `eligible`; a Flow that is
// not completed asks once; Archive Group asks once, Restore Group runs at once.
import { computed, ref, toValue, type MaybeRefOrGetter } from 'vue'
import { useI18n } from 'vue-i18n'
import type { ToastHostAction, ToastHostItem } from '@/components/ui/ToastHost.vue'
import { flowArchiveReason, useProjectStore, type FlowArchiveState, type ProjectTreeResult } from '@/features/project'
import { useMobileMessages, type MobileMessages, type MobileText } from './mobileMessages'

export interface MobileArchiveFlow {
  readonly projectId: string
  readonly flowId: string
  readonly name?: string
}

export interface MobileArchiveGroup {
  readonly projectId: string
  /** The Group's module key (`ExplorerGroup.moduleName`). */
  readonly moduleName: string
  readonly name?: string
  readonly archived: boolean
}

export interface MobileArchiveOptions {
  /** After a change the server accepted, or when a read finds the Flow archived already. */
  onChange?(change: MobileArchiveChange): void
}

export interface MobileArchiveChange {
  readonly kind: 'flow' | 'group'
  readonly projectId: string
  /** The Flow id, or the Group's module key. */
  readonly id: string
  readonly archived: boolean
}

interface MobileArchiveCheck {
  /** Asked right before the archive request: false (the target is gone or its menu item is off by now) sends nothing. */
  readonly stillValid?: () => boolean
}

export interface MobileFlowArchiveOptions extends MobileArchiveCheck {
  /** The Flow's run status (server `running` | `paused` | `stopping` | …). */
  readonly runStatus?: MaybeRefOrGetter<string | null | undefined>
  /** Buttons after 「되돌리기」 in the toast (「프로젝트로」, 「목록 열기」). */
  readonly actions?: readonly ToastHostAction[]
}

export interface MobileGroupArchiveOptions extends MobileArchiveCheck {
  readonly actions?: readonly ToastHostAction[]
}

/** What the tree menu reads of a Flow's archive. */
export interface MobileFlowArchiveView {
  readonly archived: boolean
  readonly eligible: boolean
  readonly busy: boolean
  /** Why Archive is off; '' = not known yet. */
  readonly reason: string
}

export interface MobileArchiveConfirm {
  readonly title: string
  readonly message: string
  readonly confirmLabel: string
  readonly cancelLabel: string
}

type FlowRead = { status: 'loading' } | { status: 'failed' } | { status: 'ready'; state: FlowArchiveState }

type Pending =
  | { kind: 'flow'; flow: MobileArchiveFlow; options: MobileFlowArchiveOptions }
  | { kind: 'group'; group: MobileArchiveGroup; options: MobileGroupArchiveOptions }

const UNDO_DURATION = 6000

const ARCHIVE_MESSAGES: MobileMessages = {
  ko: {
    group_archive: '그룹 아카이브',
    confirm_flow: '완료되지 않은 플로우입니다. 아카이브할까요? 「아카이브 포함」을 켜고 ⋯ → 복원으로 되돌릴 수 있습니다.',
    confirm_group: '작업 폴더와 브랜치를 지웁니다. 그룹 복원으로 되돌립니다.',
    archived: '아카이브했습니다.',
    archived_named: '「{name}」을(를) 아카이브했습니다.',
    undo: '되돌리기',
    to_project: '프로젝트로',
    open_list: '목록 열기',
  },
  en: {
    group_archive: 'Archive group',
    confirm_flow: 'This flow is not completed. Archive it? Turn on “Include archived” and use ⋯ → Restore to undo.',
    confirm_group: 'Removes worktrees and branches. Restore group brings them back.',
    archived: 'Archived.',
    archived_named: 'Archived “{name}”.',
    undo: 'Undo',
    to_project: 'To project',
    open_list: 'Open list',
  },
  ja: {
    group_archive: 'グループをアーカイブ',
    confirm_flow: '完了していないフローです。アーカイブしますか？「アーカイブを含める」をオンにして ⋯ → 復元で元に戻せます。',
    confirm_group: '作業フォルダーとブランチを削除します。グループを復元で戻せます。',
    archived: 'アーカイブしました。',
    archived_named: '「{name}」をアーカイブしました。',
    undo: '元に戻す',
    to_project: 'プロジェクトへ',
    open_list: '一覧を開く',
  },
}

function runActive(status: string | null | undefined): boolean {
  return status === 'running' || status === 'stopping'
}

export function useMobileArchive(options: MobileArchiveOptions = {}) {
  const projectStore = useProjectStore()
  const { t, te } = useI18n({ useScope: 'global' })
  const text: MobileText = useMobileMessages('archive', ARCHIVE_MESSAGES)

  // ── Flow archive state (read when its menu opens) ──
  const reads = ref<Record<string, FlowRead>>({})
  const readSeqs = new Map<string, number>()

  function setRead(flowId: string, read: FlowRead): void {
    reads.value = { ...reads.value, [flowId]: read }
  }

  /** Reads the Flow's archive state for its menu item; null when the read failed. */
  async function readFlow(flowId: string): Promise<FlowArchiveState | null> {
    const seq = (readSeqs.get(flowId) ?? 0) + 1
    readSeqs.set(flowId, seq)
    setRead(flowId, { status: 'loading' })
    try {
      const state = await projectStore.readFlowArchive(flowId)
      if (readSeqs.get(flowId) === seq) setRead(flowId, { status: 'ready', state })
      return state
    } catch {
      if (readSeqs.get(flowId) === seq) setRead(flowId, { status: 'failed' })
      return null
    }
  }

  function flowState(flowId: string): FlowArchiveState | null {
    const read = reads.value[flowId]
    return read?.status === 'ready' ? read.state : null
  }

  /**
   * The Flow's archive as its menu needs it: not eligible (with the reason) while it runs or the server says no.
   * `archived` is what the row shows until the state is read.
   */
  function flowView(flowId: string, runStatus: string | null | undefined, archived: boolean): MobileFlowArchiveView {
    const read = reads.value[flowId]
    const state = flowState(flowId)
    const running = runActive(runStatus)
    const known = read !== undefined && read.status !== 'loading'
    let reason = ''
    if (known) reason = flowArchiveReason(state, running, t, te)
    else if (running) reason = flowArchiveReason({ eligible: true }, true, t, te)
    return {
      archived: state ? state.archived : archived,
      eligible: !running && !!state?.eligible,
      busy: !!projectStore.archiveBusy[flowId],
      reason,
    }
  }

  function groupIsBusy(group: Pick<MobileArchiveGroup, 'projectId' | 'moduleName'>): boolean {
    return !!groupBusy.value[groupKey(group)]
  }

  // ── toasts ──
  const toasts = ref<ToastHostItem[]>([])
  let toastSeq = 0

  function pushToast(message: string, tone: ToastHostItem['tone'], actions?: readonly ToastHostAction[]): number {
    const id = ++toastSeq
    toasts.value = [...toasts.value, { id, message, tone, ...(actions?.length ? { actions, duration: UNDO_DURATION } : {}) }]
    return id
  }

  function dismissToast(id: string | number): void {
    toasts.value = toasts.value.filter((item) => item.id !== id)
  }

  function pushArchived(name: string | undefined, undo: () => void, extra: readonly ToastHostAction[] = []): void {
    let id = 0
    const close = (run: () => void) => () => {
      dismissToast(id)
      run()
    }
    id = pushToast(name ? text('archived_named', { name }) : text('archived'), 'success', [
      { label: text('undo'), run: close(undo) },
      ...extra.map((action) => ({ label: action.label, run: close(() => action.run()) })),
    ])
  }

  /** True, after a toast, when the change must not be sent any more. */
  function dropped(opts: MobileArchiveCheck): boolean {
    if (!opts.stillValid || opts.stillValid()) return false
    pushToast(t('gui.designer.archive.failed'), 'warning')
    return true
  }

  // ── confirmation ──
  const pending = ref<Pending | null>(null)

  const confirmDialog = computed<MobileArchiveConfirm | null>(() => {
    const now = pending.value
    if (!now) return null
    return {
      title: now.kind === 'flow' ? t('gui.designer.archive.confirm_title') : text('group_archive'),
      message: now.kind === 'flow' ? text('confirm_flow') : text('confirm_group'),
      confirmLabel: t('gui.designer.archive.action'),
      cancelLabel: t('gui.designer.archive.cancel'),
    }
  })

  function confirm(): void {
    const now = pending.value
    pending.value = null
    if (!now) return
    if (now.kind === 'flow') void confirmFlow(now.flow, now.options)
    else if (!dropped(now.options)) void changeGroup(now.group, true, now.options)
  }

  function cancel(): void {
    pending.value = null
  }

  // ── Flow ──
  async function changeFlow(flow: MobileArchiveFlow, archived: boolean, opts: MobileFlowArchiveOptions = {}): Promise<void> {
    if (projectStore.archiveBusy[flow.flowId]) return
    if (archived && runActive(toValue(opts.runStatus))) return
    if (dropped(opts)) return
    try {
      const state = await projectStore.setFlowArchived(flow.projectId, flow.flowId, archived)
      readSeqs.set(flow.flowId, (readSeqs.get(flow.flowId) ?? 0) + 1)
      setRead(flow.flowId, { status: 'ready', state })
      options.onChange?.({ kind: 'flow', projectId: flow.projectId, id: flow.flowId, archived: state.archived })
      if (archived && state.archived) pushArchived(flow.name, () => { void restoreFlow(flow) }, opts.actions)
    } catch {
      pushToast(t('gui.designer.archive.failed'), 'warning')
      void readFlow(flow.flowId)
    }
  }

  const checking = new Set<string>()

  /** Reads the Flow again; null (after a toast) when it is archived already, running, or the server says no. */
  async function archivable(flow: MobileArchiveFlow, opts: MobileFlowArchiveOptions): Promise<FlowArchiveState | null> {
    if (checking.has(flow.flowId)) return null
    checking.add(flow.flowId)
    let state: FlowArchiveState | null
    try {
      state = await readFlow(flow.flowId)
    } finally {
      checking.delete(flow.flowId)
    }
    if (!state) {
      pushToast(t('gui.designer.archive.failed'), 'warning')
      return null
    }
    if (state.archived) {
      pushToast(t('gui.designer.archive.already_archived'), 'warning')
      options.onChange?.({ kind: 'flow', projectId: flow.projectId, id: flow.flowId, archived: true })
      return null
    }
    const running = runActive(toValue(opts.runStatus))
    if (running || !state.eligible) {
      pushToast(flowArchiveReason(state, running, t, te), 'warning')
      return null
    }
    return state
  }

  /** Archives the Flow; one confirmation first when it is not completed. */
  async function archiveFlow(flow: MobileArchiveFlow, opts: MobileFlowArchiveOptions = {}): Promise<void> {
    if (runActive(toValue(opts.runStatus)) || projectStore.archiveBusy[flow.flowId]) return
    const state = await archivable(flow, opts)
    if (!state) return
    if (state.completed) await changeFlow(flow, true, opts)
    else pending.value = { kind: 'flow', flow, options: opts }
  }

  async function confirmFlow(flow: MobileArchiveFlow, opts: MobileFlowArchiveOptions): Promise<void> {
    if (projectStore.archiveBusy[flow.flowId]) return
    if (await archivable(flow, opts)) await changeFlow(flow, true, opts)
  }

  function restoreFlow(flow: MobileArchiveFlow): Promise<void> {
    return changeFlow(flow, false)
  }

  // ── Group ──
  const groupBusy = ref<Record<string, boolean>>({})
  const groupKey = (group: Pick<MobileArchiveGroup, 'projectId' | 'moduleName'>) => `${group.projectId}\u0000${group.moduleName}`

  function groupRefusal(error: unknown): string {
    const refusal = projectStore.sourceRefusal(error)
    const own = `gui.designer.project_explorer.source_refusal.group.${refusal.code}`
    if (refusal.code && te(own)) return t(own, { group: refusal.subject ?? '' })
    return t(`gui.designer.project_explorer.source_refusal.reason.${refusal.reason}`)
  }

  /** `quiet`: a refusal is only answered, not said in a toast. */
  async function changeGroup(
    group: MobileArchiveGroup, archived: boolean, opts: MobileGroupArchiveOptions = {}, quiet = false,
  ): Promise<ProjectTreeResult> {
    const key = groupKey(group)
    if (groupBusy.value[key]) return { ok: false, refusal: { reason: 'failed', status: null, code: null } }
    groupBusy.value = { ...groupBusy.value, [key]: true }
    try {
      const result = await projectStore.setGroupArchived(group.projectId, group.moduleName, archived)
      options.onChange?.({ kind: 'group', projectId: group.projectId, id: group.moduleName, archived: result.archived })
      if (archived && result.archived) {
        pushArchived(group.name, () => { void restoreGroup({ ...group, archived: true }) }, opts.actions)
      }
      return { ok: true, value: undefined }
    } catch (error) {
      if (!quiet) pushToast(archived ? groupRefusal(error) : t('gui.designer.archive.group_restore_failed'), 'warning')
      return { ok: false, refusal: projectStore.sourceRefusal(error) }
    } finally {
      const next = { ...groupBusy.value }
      delete next[key]
      groupBusy.value = next
    }
  }

  /** Archive Group asks once. */
  function archiveGroup(group: MobileArchiveGroup, opts: MobileGroupArchiveOptions = {}): void {
    if (groupBusy.value[groupKey(group)]) return
    pending.value = { kind: 'group', group, options: opts }
  }

  /** Archive instead, from the Delete Group window: no second question, and a refusal stays in that window. */
  function archiveGroupNow(group: MobileArchiveGroup): Promise<ProjectTreeResult> {
    return changeGroup(group, true, {}, true)
  }

  /** Restore Group runs at once. */
  async function restoreGroup(group: MobileArchiveGroup): Promise<void> {
    await changeGroup(group, false)
  }

  return {
    /** ko / en / ja of this part: `undo`, `to_project`, `open_list`, `group_archive`. */
    text,
    readFlow,
    flowState,
    flowView,
    groupIsBusy,
    archiveFlow,
    restoreFlow,
    archiveGroup,
    archiveGroupNow,
    restoreGroup,
    confirmDialog,
    confirm,
    cancel,
    toasts,
    dismissToast,
  }
}

export type MobileArchive = ReturnType<typeof useMobileArchive>
