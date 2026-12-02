// The run result windows of the Designer Shell.
import { computed, onBeforeUnmount, ref, watch, type ComputedRef, type Ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { createRunResultWatch, type RunResultWatch, type runWaitText } from '@/features/ai'
import { useProjectStore } from '@/features/project'
import type { DesignerCenterSession } from '../center/designerCenterSession'
import type { ShellToast } from './useShellToasts'

export interface RunResultDeps {
  readonly center: DesignerCenterSession
  readonly projectId: Ref<string | null>
  readonly toasts: Ref<ShellToast[]>
  tellRunWait(result: Parameters<typeof runWaitText>[0]): void
}

export function useRunResults(deps: RunResultDeps): {
  runResult: RunResultWatch
  runResultFlowName: ComputedRef<string | null>
  discardCorruptRunCommand: () => void
} {
  const { center, projectId, toasts, tellRunWait } = deps
  const projectStore = useProjectStore()
  const { t } = useI18n()
  // flowgate.v02.0113 T#5 (0030-M §5, 7-1): the run result windows. A 다음 단계 / 전체 실행 command the server took is watched
  // each time its Flow's run is idle again; only a completed or failed command opens the 1st window, once (a step boundary,
  // a manual write wait or a branch waiting shows on the Canvas only, and a waiting command that may still go on with a
  // person's save stays watched until its real end). Another Project or session drops the watches and the windows.
  // flowgate.v02.0117 T#4: a command that ended waiting for a person (T#1 TR §5: Human writing·승인 대기, also the manual write
  // wait of a role set to 사용하지 않음) is told once per run and reason in the existing toast below (`tellRunWait`).
  const runResult = createRunResultWatch({
    load: (runId, commandSeq) => projectStore.loadFlowCommandResult(runId, commandSeq),
    tell: (result) => tellRunWait(result),
  })
  // every run observation of a watched Flow goes to its watch (running too: the watch keeps the
  // latest), and a Flow whose tab closed drops its watch (`forget`).
  const isOpenTab = (flowId: string) => center.state.tabs.some((tab) => tab.flowId === flowId)
  // the name of the Flow the shown result is of, for the windows' titles. A result is only watched
  // while its Flow's tab is open, so the name is taken from that tab when the result shows (seq) and kept: the window
  // still names it after the tab is closed. While the tab stays open its current name (a rename) wins; the flow id is
  // the last resort.
  const runResultFlowSnapshot = ref<{ flowId: string; name: string } | null>(null)
  watch(() => runResult.state.seq, () => {
    const flowId = runResult.state.result?.flowId
    const name = flowId ? center.state.tabs.find((tab) => tab.flowId === flowId)?.name : undefined
    runResultFlowSnapshot.value = flowId && name ? { flowId, name } : null
  }, { flush: 'sync', immediate: true })
  const runResultFlowName = computed(() => {
    const flowId = runResult.state.result?.flowId
    if (!flowId) return null
    const live = center.state.tabs.find((tab) => tab.flowId === flowId)?.name
    const kept = runResultFlowSnapshot.value?.flowId === flowId ? runResultFlowSnapshot.value.name : null
    return live || kept || flowId
  })
  // The recovery signal has a server-provided sequence; observations never create it.
  watch(() => center.state.tabs.map(tab => [tab.flowId, center.state.runs[tab.flowId]?.confirmedCommand] as const), (entries, previous) => {
    for (const [flowId, command] of entries) {
      if (command && previous?.find(([id]) => id === flowId)?.[1] !== command) {
        runResult.armCommand(flowId, command)
        toasts.value = toasts.value.filter(item => item.commandRequestId !== command.commandRequestId)
      }
    }
  }, { flush: 'sync' })
  function discardCorruptRunCommand() {
    const recovery = center.activeRun.value?.commandRecovery
    if (recovery?.discardCorrupt && window.confirm(t('gui.designer.top.run_command_recovery.discard_warning'))) void recovery.discardCorrupt()
  }
  watch(
    () => Object.keys(runResult.pending).map((flowId) => {
      const run = center.runStatus(flowId).run
      // F57-3 (Q-8): an AI's question hold ending (a person's turn) is a change too, even with the same sequence.
      return [flowId, isOpenTab(flowId), run?.runId ?? '', run?.status ?? '', run?.lastEventSeq ?? '', run?.qaResponding === true ? 'qa' : ''].join('|')
    }).join('\n'),
    () => {
      for (const flowId of Object.keys(runResult.pending)) {
        if (isOpenTab(flowId)) runResult.observe(flowId, center.runStatus(flowId).run)
        else runResult.forget(flowId)
      }
    },
  )
  // a watch whose reads ran out of retries (`stalled`) reads again when its run is read again — a
  // reconnect's resync reads every open Canvas and run (projectEvents → flowCanvasEvents), even when nothing changed — and
  // when this browser tab is shown again.
  function recheckRunResults() {
    for (const flowId of Object.keys(runResult.pending)) {
      if (runResult.pending[flowId]?.stalled) runResult.recheck(flowId, center.runStatus(flowId).run)
    }
  }
  watch(() => Object.keys(runResult.pending).map((flowId) => center.runStatus(flowId).run), recheckRunResults)
  function onVisibilityRecheck() {
    if (document.visibilityState === 'visible') recheckRunResults()
  }
  document.addEventListener('visibilitychange', onVisibilityRecheck)
  onBeforeUnmount(() => {
    document.removeEventListener('visibilitychange', onVisibilityRecheck)
    runResult.dispose()
  })
  watch([projectId, () => projectStore.designerSessionOwner], () => runResult.clear())

  return { runResult, runResultFlowName, discardCorruptRunCommand }
}
