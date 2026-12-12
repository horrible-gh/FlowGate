// Flow Tabs strip: the marks a tab shows before its name — archived, an ended run / chat, a merge conflict (Merge conflict /
// AI resolving · n/m) and the Flow's Git run — and their names.
import { useI18n } from 'vue-i18n'
import type { FlowTabChatEnd, FlowTabRunEnd, FlowTabRunEndTone } from './flowTabMarks'
import type { FlowTabConflict } from './flowTabConflicts'
import { gitTabActivityLabel, type GitTabActivity } from './gitTabActivity'

export interface FlowTabMarkProps {
  readonly activeFlowId: string | null
  readonly conflicts?: Readonly<Record<string, boolean | FlowTabConflict | undefined>>
  readonly chatStates?: Readonly<Record<string, boolean>>
  readonly archived: Readonly<Record<string, boolean | undefined>>
  readonly runEnds: Readonly<Record<string, FlowTabRunEnd | undefined>>
  readonly chatEnds: Readonly<Record<string, FlowTabChatEnd | undefined>>
  readonly gitActivity?: Readonly<Record<string, GitTabActivity | undefined>>
}

export function useFlowTabMarks(props: FlowTabMarkProps) {
  const { t, te, locale } = useI18n()

  /** the tab's conflict mark (a plain `true` reads as merge conflict), or null. */
  function conflictOf(flowId: string): FlowTabConflict | null {
    const mark = props.conflicts?.[flowId]
    if (!mark) return null
    return mark === true ? { state: 'conflict' } : mark
  }

  /** Merge conflict, or AI resolving with the counted progress when the server gave one (AI resolving · 1/46). */
  function conflictLabel(flowId: string): string {
    const mark = conflictOf(flowId)
    if (mark?.state !== 'resolving') return t('gui.designer.center.integration.conflict')
    return mark.done !== null && mark.total !== null && mark.total > 0
      ? t('gui.designer.center.tab_conflict.resolving_progress', { done: mark.done, total: mark.total })
      : t('gui.designer.center.tab_conflict.resolving')
  }

  /* ───────────── the earlier change: archived tabs, ended run / chat marks ───────────── */

  function isArchived(flowId: string): boolean {
    return props.archived[flowId] === true
  }

  function runEndOf(flowId: string): FlowTabRunEnd | null {
    return props.runEnds[flowId] ?? null
  }

  /** the Flow's Git run (running / done / skipped / remaining / failed), or null. */
  function gitOf(flowId: string): GitTabActivity | null {
    return props.gitActivity?.[flowId] ?? null
  }

  function gitLabel(flowId: string): string {
    const activity = gitOf(flowId)
    return activity ? gitTabActivityLabel(activity, locale.value) : ''
  }

  function chatEndOf(flowId: string): FlowTabChatEnd | null {
    return props.chatStates?.[flowId] ? null : props.chatEnds[flowId] ?? null
  }

  /** ✓ for a completed / neutral end, ! for one that needs a look (warning / danger). */
  function isCheckTone(tone: FlowTabRunEndTone): boolean {
    return tone === 'success' || tone === 'neutral'
  }

  /** The result's name: Execution complete, else the run band's idle reason words (Intervention required, Stopped on error …), else Execution ended. */
  function runEndLabel(flowId: string): string {
    const reason = runEndOf(flowId)?.reason ?? ''
    if (reason === 'completed') return t('gui.designer.center.tab_run_end.completed')
    const key = `gui.designer.top.run_idle_reasons.${reason}`
    return reason && te(key) ? t(key) : t('gui.designer.center.tab_run_end.ended')
  }

  /** A tab with an ended run / chat mark to look at (the active tab never keeps one). */
  function hasEndMark(flowId: string): boolean {
    return flowId !== props.activeFlowId && (runEndOf(flowId) !== null || chatEndOf(flowId) !== null)
  }

  return { conflictOf, conflictLabel, isArchived, runEndOf, gitOf, gitLabel, chatEndOf, isCheckTone, runEndLabel, hasEndMark }
}
