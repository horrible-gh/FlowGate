// The Designer's centre column (its bottom Dock and the real Inspector Frame) over a session double that tells the selection and the run
// of every Flow, next to the work plan windows host: a plan window follows the run of its own Flow whatever is selected.
import type { VueWrapper } from '@vue/test-utils'
import { computed, defineComponent, h, reactive, shallowRef, type ShallowRef } from 'vue'
import type { DesignerCenterSession } from '@/features/designer/center/designerCenterSession'
import type { FlowGraphSelection } from '@/features/designer/center/graph/flowGraph'
import { editLockOf, NO_RUN_MARKS } from '@/features/designer/center/run/flowRunLock'
import DesignerCenterColumn from '@/features/designer/shell/DesignerCenterColumn.vue'
import { WorkPlanEditWindows } from '@/features/workPlanWindow'
import { mountApp } from '@testkit/mount/mountApp'
import { PLAN_FLOW } from '@testkit/seed/features/workPlanWindow/workPlanWindowData'
import { projectEventFrames } from '@testkit/seed/features/project/projectEventFrames'
import { settle } from '@testkit/time/settle'

/** What the session knows of a Flow's run: `undefined` = not confirmed (not read, or its tab closed), `null` = no run. */
export type RunState = string | null | undefined

export interface ConnectDesigner {
  column: VueWrapper
  host: VueWrapper
  /** Tell the session the run of a Flow (a status, `null` for no run, `undefined` for not confirmed) and let the screen follow. */
  run: (flowId: string, status: RunState) => Promise<void>
  /** Select a card (the active Flow's selected card) or nothing, and let the screen follow. */
  select: (next: FlowGraphSelection | null) => Promise<void>
  /** Take the column down (the Designer is left); the windows host stays. */
  leave: () => Promise<void>
}

const Empty = defineComponent({ render: () => h('section') })

/**
 * Mount the windows host and the real centre column on a selection. The session double gives the selected card the lock of its Flow's
 * run by the run lock rule itself (`editLockOf`: running, paused or stopping, or a status not confirmed).
 */
export async function mountConnectDesigner(selected: FlowGraphSelection | null, runs: Record<string, { status: string } | null>): Promise<ConnectDesigner> {
  const frames = projectEventFrames()
  const known = reactive(runs)
  const shown: ShallowRef<FlowGraphSelection | null> = shallowRef(selected)
  const lock = (flowId: string) => editLockOf(known[flowId], flowId in known)
  const center = {
    canEditNodeTitles: false,
    saveNodeTitle: () => undefined,
    // As the session's: the selected card carries its Flow's run lock (the Inspector's card settings follow it).
    activeSelection: computed(() => (shown.value ? { ...shown.value, editLock: lock(shown.value.graph.flowId) } : null)),
    activeSelectedNode: computed(() => shown.value?.node ?? null),
    activeGraphLoad: { value: null },
    activeView: { value: null },
    activeNodeSizes: { value: null },
    canvasSize: { value: null },
    state: reactive({ activeFlowId: PLAN_FLOW as string | null }),
    runMarks: (flowId: string) => ({ ...NO_RUN_MARKS, lock: lock(flowId) }),
    refreshFlow: () => undefined,
    selectNode: () => undefined,
    // This session only presents the work-plan run lock, with no discard actions.
    cardMenu: () => [],
    chooseCardMenu: () => undefined,
  }
  const { wrapper: host } = await mountApp(WorkPlanEditWindows)
  const { wrapper: column } = await mountApp(DesignerCenterColumn, {
    props: { center: center as unknown as DesignerCenterSession, bottomHeight: 300 },
    stubs: { DesignerWorkspace: Empty, DesignerMiniMap: Empty },
  })
  frames.open()
  await settle(3)
  return {
    column,
    host,
    run: async (flowId, status) => {
      if (status === undefined) delete known[flowId]
      else known[flowId] = status === null ? null : { status }
      await settle(3)
    },
    select: async (next) => {
      shown.value = next
      await settle(3)
    },
    leave: async () => {
      column.unmount()
      await settle(3)
    },
  }
}
