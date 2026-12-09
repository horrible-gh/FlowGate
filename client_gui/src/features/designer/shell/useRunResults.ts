// The run result windows of the Designer Shell.
import { computed, onBeforeUnmount, ref, watch, type ComputedRef, type Ref } from 'vue'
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
  discardConfirmOpen: ComputedRef<boolean>
  confirmDiscardCorrupt: () => void
  cancelDiscardCorrupt: () => void
} {
  const { center, toasts, tellRunWait } = deps
  const projectStore = useProjectStore()
  // flowgate.v02.0113 T#5 (0030-M §5, 7-1): the run result windows. A 다음 단계 / 전체 실행 command the server took is watched
  // each time its Flow's run is idle again; only a completed or failed command opens the 1st window, once (a step boundary,
  // a manual write wait or a branch waiting shows on the Canvas only, and a waiting command that may still go on with a
  // person's save stays watched until its real end). Another session drops the watches and the windows (F148-3: a tab of
  // another Project keeps them; a closed tab drops its own).
  // flowgate.v02.0117 T#4: a command that ended waiting for a person (T#1 TR §5: Human writing·승인 대기, also the manual write
  // wait of a role set to 사용하지 않음) is told once per run and reason in the existing toast below (`tellRunWait`).
  // F148-3: every open tab's Flow stays watched, but its result windows and its wait toast show only while its Project is
  // the active tab's (`present` / `tell` below); another Project's are kept per Project until it is active again.
  const runResult = createRunResultWatch({
    load: (runId, commandSeq) => projectStore.loadFlowCommandResult(runId, commandSeq),
    tell: (result) => tellOrKeepWait(result),
    present: (result) => presentOrKeep(result),
  })
  // every run observation of a watched Flow goes to its watch (running too: the watch keeps the
  // latest), and a Flow whose tab closed drops its watch (`forget`).
  const isOpenTab = (flowId: string) => center.state.tabs.some((tab) => tab.flowId === flowId)
  // F148-3: the Project of an open tab's Flow (null: no open tab — the result follows the windows as before).
  const projectOfFlow = (flowId: string) => center.state.tabs.find((tab) => tab.flowId === flowId)?.projectId ?? null
  const isActiveProject = (pid: string | null) => pid === null || pid === deps.projectId.value
  type CommandResult = Parameters<typeof runWaitText>[0]
  interface KeptWindows { result: CommandResult; resultOpen: boolean; detailOpen: boolean; name: string | null }
  // F148-3: per Project, the result windows of a Project that is not the active one (opened while it was in the
  // background, or open when its tab was left) and the waits told meanwhile (the latest per Flow).
  const keptWindows = new Map<string, KeptWindows>()
  const keptWaits = new Map<string, Map<string, CommandResult>>()
  function presentOrKeep(result: CommandResult) {
    const pid = projectOfFlow(result.flowId)
    if (pid === null || isActiveProject(pid)) {
      runResult.show(result)
      return
    }
    const name = center.state.tabs.find((tab) => tab.flowId === result.flowId)?.name ?? null
    keptWindows.set(pid, { result, resultOpen: true, detailOpen: false, name })
  }
  function tellOrKeepWait(result: CommandResult) {
    const pid = projectOfFlow(result.flowId)
    if (pid === null || isActiveProject(pid)) {
      tellRunWait(result)
      return
    }
    const waits = keptWaits.get(pid) ?? new Map<string, CommandResult>()
    waits.set(result.flowId, result)
    keptWaits.set(pid, waits)
  }
  function showKept(pid: string) {
    const kept = keptWindows.get(pid)
    keptWindows.delete(pid)
    if (kept) {
      runResult.state.result = kept.result
      runResult.state.resultOpen = kept.resultOpen
      runResult.state.detailOpen = kept.detailOpen
      runResult.state.seq += 1
      if (!runResultFlowSnapshot.value && kept.name) runResultFlowSnapshot.value = { flowId: kept.result.flowId, name: kept.name }
    }
    const waits = keptWaits.get(pid)
    keptWaits.delete(pid)
    for (const [flowId, result] of waits ?? []) {
      // A wait the run went on from while its Project was in the background is not told any more.
      const run = center.runStatus(flowId).run
      if (isOpenTab(flowId) && run?.runId === result.runId && run.status === 'idle') tellRunWait(result)
    }
  }
  // F148-3: leaving a Project keeps its open windows for it; coming back shows them and the waits told meanwhile.
  watch(deps.projectId, (pid, previous) => {
    const state = runResult.state
    if (previous && state.result && (state.resultOpen || state.detailOpen)) {
      keptWindows.set(previous, { result: state.result, resultOpen: state.resultOpen, detailOpen: state.detailOpen, name: runResultFlowName.value })
    }
    if (previous) {
      state.result = null
      state.resultOpen = false
      state.detailOpen = false
    }
    if (pid) showKept(pid)
  }, { flush: 'sync' })
  // A Project with no open tab any more drops what it kept; a closed tab drops its kept wait.
  watch(() => center.state.tabs.map((tab) => `${tab.projectId}\n${tab.flowId}`).join('\n'), () => {
    const open = new Set(center.state.tabs.map((tab) => tab.projectId))
    for (const pid of [...keptWindows.keys()]) if (!open.has(pid)) keptWindows.delete(pid)
    for (const [pid, waits] of [...keptWaits]) {
      for (const flowId of [...waits.keys()]) if (!isOpenTab(flowId)) waits.delete(flowId)
      if (!open.has(pid) || waits.size === 0) keptWaits.delete(pid)
    }
  })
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
  const discardTarget = ref<string | null>(null)
  const discardConfirmOpen = computed(() => discardTarget.value !== null)
  function discardCorruptRunCommand() {
    const flowId = center.state.activeFlowId
    if (flowId && center.state.runs[flowId]?.commandRecovery?.discardCorrupt) discardTarget.value = flowId
  }
  function confirmDiscardCorrupt() {
    const flowId = discardTarget.value
    discardTarget.value = null
    const discard = flowId ? center.state.runs[flowId]?.commandRecovery?.discardCorrupt : null
    if (discard) void discard()
  }
  function cancelDiscardCorrupt() {
    discardTarget.value = null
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
  watch(() => projectStore.designerSessionOwner, () => {
    keptWindows.clear()
    keptWaits.clear()
    runResult.clear()
    discardTarget.value = null
  })

  return { runResult, runResultFlowName, discardCorruptRunCommand, discardConfirmOpen, confirmDiscardCorrupt, cancelDiscardCorrupt }
}
