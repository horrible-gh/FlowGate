// Flow / Group archive and restore on the mobile screen. The rules are the PC's (useFlowArchive, designerMenuConnector):
// only a running or stopping Flow keeps Archive off here, everything else follows the server's `eligible`; a Flow that is
// not completed asks once; Archive Group asks once, Restore Group runs at once.
import { computed, ref, toValue, type MaybeRefOrGetter } from 'vue'
import { useI18n } from 'vue-i18n'
import type { ToastHostAction, ToastHostItem } from '@/components/ui/ToastHost.vue'
import { flowArchiveReason } from '@/features/designer/archive/flowArchiveReason'
import { menuActionMessages } from '@/features/designer/contextMenu/attach/actionMessages'
import { GROUP_ARCHIVE_REFUSAL_TEXT } from '@/features/designer/contextMenu/attach/menuActionRefusalText'
import { useProjectStore, type FlowArchiveState } from '@/features/project'
import type { MobileActionItem } from './MobileActionSheet.vue'
import { useMobileMessages, type MobileMessages, type MobileText } from './mobileMessages'

export type MobileArchiveCommand = 'flow.archive' | 'flow.restore' | 'group.archive' | 'group.restore'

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

export interface MobileFlowArchiveOptions {
  /** The Flow's run status (server `running` | `paused` | `stopping` | …). */
  readonly runStatus?: MaybeRefOrGetter<string | null | undefined>
  /** Buttons after 「되돌리기」 in the toast (「프로젝트로」, 「목록 열기」). */
  readonly actions?: readonly ToastHostAction[]
}

export interface MobileGroupArchiveOptions {
  readonly actions?: readonly ToastHostAction[]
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
    group_restore: '그룹 복원',
    confirm_flow: '완료되지 않은 플로우입니다. 아카이브할까요? 「아카이브 포함」을 켜고 ⋯ → 복원으로 되돌릴 수 있습니다.',
    confirm_group: '안의 플로우·문서·실행 기록·Git은 그대로 남습니다. 「아카이브 포함」을 켜고 ⋯ → 그룹 복원으로 되돌릴 수 있습니다.',
    archived: '아카이브했습니다.',
    archived_named: '「{name}」을(를) 아카이브했습니다.',
    undo: '되돌리기',
    to_project: '프로젝트로',
    open_list: '목록 열기',
  },
  en: {
    group_archive: 'Archive group',
    group_restore: 'Restore group',
    confirm_flow: 'This flow is not completed. Archive it? Turn on “Include archived” and use ⋯ → Restore to undo.',
    confirm_group: 'Its flows, documents, run history and Git stay as they are. Turn on “Include archived” and use ⋯ → Restore group to undo.',
    archived: 'Archived.',
    archived_named: 'Archived “{name}”.',
    undo: 'Undo',
    to_project: 'To project',
    open_list: 'Open list',
  },
  ja: {
    group_archive: 'グループをアーカイブ',
    group_restore: 'グループを復元',
    confirm_flow: '完了していないフローです。アーカイブしますか？「アーカイブを含める」をオンにして ⋯ → 復元で元に戻せます。',
    confirm_group: '中のフロー・文書・実行記録・Gitはそのまま残ります。「アーカイブを含める」をオンにして ⋯ → グループを復元で元に戻せます。',
    archived: 'アーカイブしました。',
    archived_named: '「{name}」をアーカイブしました。',
    undo: '元に戻す',
    to_project: 'プロジェクトへ',
    open_list: '一覧を開く',
  },
}

/** The PC Group archive window's refusal sentences (GROUP_ARCHIVE_REFUSAL_TEXT keys and `refusal.<reason>`). */
const REFUSAL_MESSAGES: MobileMessages = {
  ko: { archive: menuActionMessages.ko.archive, rename: menuActionMessages.ko.rename, refusal: menuActionMessages.ko.refusal },
  en: { archive: menuActionMessages.en.archive, rename: menuActionMessages.en.rename, refusal: menuActionMessages.en.refusal },
  ja: { archive: menuActionMessages.ja.archive, rename: menuActionMessages.ja.rename, refusal: menuActionMessages.ja.refusal },
}

function runActive(status: string | null | undefined): boolean {
  return status === 'running' || status === 'stopping'
}

export function useMobileArchive(options: MobileArchiveOptions = {}) {
  const projectStore = useProjectStore()
  const { t, te } = useI18n({ useScope: 'global' })
  const text: MobileText = useMobileMessages('archive', ARCHIVE_MESSAGES)
  const refusalText: MobileText = useMobileMessages('archive_refusal', REFUSAL_MESSAGES)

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
   * The Flow's menu item: 「복원」 for an archived Flow, else 「아카이브」, off (with its reason) while it runs or the
   * server says no. `archived` is what the row shows until the state is read.
   */
  function flowItem(flowId: string, runStatus?: MaybeRefOrGetter<string | null | undefined>, archived?: boolean): MobileActionItem {
    const read = reads.value[flowId]
    const state = read?.status === 'ready' ? read.state : null
    const busy = !!projectStore.archiveBusy[flowId]
    if (state ? state.archived : archived === true) {
      return { key: 'flow.restore', label: t('gui.designer.archive.restore'), disabled: busy }
    }
    const running = runActive(toValue(runStatus))
    const known = read !== undefined && read.status !== 'loading'
    let reason = ''
    if (known) reason = flowArchiveReason(state, running, t, te)
    else if (running) reason = flowArchiveReason({ eligible: true }, true, t, te)
    return {
      key: 'flow.archive',
      label: t('gui.designer.archive.action'),
      disabled: busy || running || !state?.eligible,
      reason,
    }
  }

  function groupItem(group: MobileArchiveGroup): MobileActionItem {
    const busy = !!groupBusy.value[groupKey(group)]
    return group.archived
      ? { key: 'group.restore', label: text('group_restore'), disabled: busy }
      : { key: 'group.archive', label: text('group_archive'), disabled: busy }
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
    else void changeGroup(now.group, true, now.options)
  }

  function cancel(): void {
    pending.value = null
  }

  // ── Flow ──
  async function changeFlow(flow: MobileArchiveFlow, archived: boolean, opts: MobileFlowArchiveOptions = {}): Promise<void> {
    if (projectStore.archiveBusy[flow.flowId]) return
    if (archived && runActive(toValue(opts.runStatus))) return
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
  const groupKey = (group: MobileArchiveGroup) => `${group.projectId}\u0000${group.moduleName}`

  function groupRefusal(error: unknown): string {
    const refusal = projectStore.sourceRefusal(error)
    const own = refusal.code ? GROUP_ARCHIVE_REFUSAL_TEXT[refusal.code] : undefined
    if (own && te(`gui.mobile.archive_refusal.${own}`)) return refusalText(own, { group: refusal.subject ?? '' })
    return refusalText(`refusal.${refusal.reason}`)
  }

  async function changeGroup(group: MobileArchiveGroup, archived: boolean, opts: MobileGroupArchiveOptions = {}): Promise<void> {
    const key = groupKey(group)
    if (groupBusy.value[key]) return
    groupBusy.value = { ...groupBusy.value, [key]: true }
    try {
      const result = await projectStore.setGroupArchived(group.projectId, group.moduleName, archived)
      options.onChange?.({ kind: 'group', projectId: group.projectId, id: group.moduleName, archived: result.archived })
      if (archived && result.archived) {
        pushArchived(group.name, () => { void restoreGroup({ ...group, archived: true }) }, opts.actions)
      }
    } catch (error) {
      pushToast(archived ? groupRefusal(error) : t('gui.designer.archive.group_restore_failed'), 'warning')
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

  /** Restore Group runs at once. */
  function restoreGroup(group: MobileArchiveGroup): Promise<void> {
    return changeGroup(group, false)
  }

  return {
    /** ko / en / ja of this part: `undo`, `to_project`, `open_list`, `group_archive`, `group_restore`. */
    text,
    readFlow,
    flowState,
    flowItem,
    groupItem,
    archiveFlow,
    restoreFlow,
    archiveGroup,
    restoreGroup,
    confirmDialog,
    confirm,
    cancel,
    toasts,
    dismissToast,
  }
}

export type MobileArchive = ReturnType<typeof useMobileArchive>
