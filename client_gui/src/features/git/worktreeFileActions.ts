// File and commit actions of the Group worktree session (gitWorktreeSession.ts): Stage, revert / remove, commit, AI draft.
import type {
  WorktreeCommitSnapshot,
  WorktreeNoticeArea,
  WorktreeState,
  WorktreeTicket,
  WorktreeWrite,
} from './gitWorktreeModel'
import type { WorktreeNotice, WorktreeSelection, WorktreeStatus, WorktreeStatusAfter } from './types'
import { stageTargets, unstageTargets } from './worktreeList'
import type { WorktreeButton } from './worktreeReasons'

export interface WorktreeFileDeps {
  write: WorktreeWrite
  applyAfter(result: WorktreeStatusAfter, seq: number): void
  setNotice(area: WorktreeNoticeArea, notice: WorktreeNotice): void
  ticket(): WorktreeTicket | null
  isCurrent(held: WorktreeTicket): boolean
  allowed(button: WorktreeButton): boolean
}

export function createWorktreeFileActions(state: WorktreeState, deps: WorktreeFileDeps) {
  const { write, applyAfter, setNotice, ticket, isCurrent, allowed } = deps
  const token = () => state.status?.worktreeToken ?? null

  function changeIndex(unstage: boolean, selection: WorktreeSelection, done: () => void): Promise<void> {
    return write(
      'files',
      unstage ? 'unstage' : 'stage',
      (wt, gid) => (unstage ? wt.unstage(gid, selection, token()) : wt.stage(gid, selection, token())),
      (result, seq) => {
        applyAfter(result, seq)
        done()
        if ('all' in selection && !unstage) {
          const s = result.skipped
          const skipped = s.managed + s.hidden + s.excludedNew + s.unsupported
          if (skipped > 0) setNotice('files', { code: 'skipped', params: { n: skipped } })
        }
        if ('all' in selection && unstage && result.appliedHiddenCount > 0) {
          setNotice('files', { code: 'hidden_released', params: { n: result.appliedHiddenCount } })
        }
        if (!result.status) setNotice('files', { code: 'status_reread' })
      },
    )
  }

  const rowOf = (path: string) => state.status?.files.find((f) => f.path === path) ?? null
  const deselect = (paths: readonly string[]) => {
    state.selected = state.selected.filter((p) => !paths.includes(p))
  }

  function stagePath(path: string): Promise<void> {
    if (!allowed('stage') || !rowOf(path)?.canStage) return Promise.resolve()
    return changeIndex(false, { paths: [path] }, () => deselect([path]))
  }

  function unstagePath(path: string): Promise<void> {
    const row = rowOf(path)
    if (!allowed('unstage') || !row?.staged || !row.canUnstage) return Promise.resolve()
    return changeIndex(true, { paths: [path] }, () => deselect([path]))
  }

  function stageSelected(): Promise<void> {
    const paths = stageTargets(state.selected, state.status as WorktreeStatus | null)
    if (!allowed('stage') || !paths.length) return Promise.resolve()
    return changeIndex(false, { paths }, () => (state.selected = []))
  }

  function unstageSelected(): Promise<void> {
    const paths = unstageTargets(state.selected, state.status as WorktreeStatus | null)
    if (!allowed('unstage') || !paths.length) return Promise.resolve()
    return changeIndex(true, { paths }, () => (state.selected = []))
  }

  // The whole group, whatever the search, filter or folding shows (§3-3).
  function stageAll(): Promise<void> {
    if (!allowed('stage')) return Promise.resolve()
    return changeIndex(false, { all: true }, () => undefined)
  }

  // Also releases Stage on entries the list never shows (§3-6(1)); row flags do not apply.
  function unstageAll(): Promise<void> {
    if (!allowed('unstageAll')) return Promise.resolve()
    return changeIndex(true, { all: true }, () => undefined)
  }

  function changeFiles(remove: boolean, path: string, held?: WorktreeTicket | null): Promise<void> {
    if (held && !isCurrent(held)) return Promise.resolve()
    const row = rowOf(path)
    if (!allowed('stage') || !row || !(remove ? row.canRemove : row.canRevert)) return Promise.resolve()
    return write(
      'files',
      remove ? 'remove' : 'revert',
      (wt, gid) => (remove ? wt.remove(gid, [path], token()) : wt.revert(gid, [path], token())),
      (result, seq) => {
        applyAfter(result, seq)
        deselect([path])
        const changed = result.results.some((r) => r.result !== 'not_changed')
        if (!changed) setNotice('files', { code: 'path_not_changed' })
        else if (!result.status) setNotice('files', { code: 'status_reread' })
      },
      held,
    )
  }

  function revert(path: string, held?: WorktreeTicket | null): Promise<void> {
    return changeFiles(false, path, held)
  }

  function remove(path: string, held?: WorktreeTicket | null): Promise<void> {
    return changeFiles(true, path, held)
  }

  /** What the commit confirm dialog shows and fixes (count, index token, message, context). */
  function commitSnapshot(): WorktreeCommitSnapshot | null {
    const status = state.status
    const held = ticket()
    if (!status || !held || !allowed('commit')) return null
    return {
      count: status.counts.staged ?? 0,
      indexToken: status.indexToken,
      message: state.message,
      ...(state.suggestion?.styled ? { styled: true as const } : {}),
      ticket: held,
    }
  }

  // Only in the context the dialog was opened in: never another Flow's or project's index.
  function commit(snapshot: WorktreeCommitSnapshot): Promise<void> {
    if (!isCurrent(snapshot.ticket) || !allowed('commit')) return Promise.resolve()
    return write(
      'commit',
      'commit',
      (wt, gid) => wt.commit(gid, snapshot.message, snapshot.indexToken, ...(snapshot.styled ? ([true] as const) : ([] as const))),
      (result, seq) => {
        state.message = ''
        state.suggestion = null
        state.selected = []
        applyAfter(result, seq)
        setNotice('commit', { code: 'committed', params: { commit: result.commit ?? '', n: result.committedCount } })
      },
      snapshot.ticket,
    )
  }

  // A draft only: the line is filled, nothing is committed (§3-3 AI 🤖).
  function suggest(held?: WorktreeTicket | null): Promise<void> {
    if (held && !isCurrent(held)) return Promise.resolve()
    const providerId = state.providerId
    if (!allowed('ai') || !providerId) return Promise.resolve()
    return write(
      'commit',
      'suggest',
      (wt, gid) => wt.suggestCommitMessage(gid, providerId),
      (draft) => {
        // As the server answered it: it has checked the size.
        state.message = draft.suggested
        state.suggestion = {
          indexToken: draft.indexToken,
          inputTruncated: draft.inputTruncated,
          ...(draft.styled ? { styled: true as const } : {}),
        }
      },
      held,
    )
  }

  return {
    stagePath,
    unstagePath,
    stageSelected,
    unstageSelected,
    stageAll,
    unstageAll,
    revert,
    remove,
    commitSnapshot,
    commit,
    suggest,
  }
}
