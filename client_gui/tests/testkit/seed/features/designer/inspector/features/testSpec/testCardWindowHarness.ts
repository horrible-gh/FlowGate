// The test card's windows as the Inspector shows them: one session from `useTestCard` (the same composable the screens
// use) and the window component of each kind, mounted while the session has it open. A test opens a window through the
// session, the way a button does, and reads the windows from the DOM.
import type { VueWrapper } from '@vue/test-utils'
import { defineComponent, h, shallowRef, watchEffect, type Component, type ShallowRef } from 'vue'
import BriefWindow from '@/features/designer/inspector/features/testSpec/windows/BriefWindow.vue'
import ScenarioWindow from '@/features/designer/inspector/features/testSpec/windows/ScenarioWindow.vue'
import CaseWindow from '@/features/designer/inspector/features/testSpec/windows/CaseWindow.vue'
import RemarkWindow from '@/features/designer/inspector/features/testSpec/windows/RemarkWindow.vue'
import ReportWindow from '@/features/designer/inspector/features/testSpec/windows/ReportWindow.vue'
import FollowWindow from '@/features/designer/inspector/features/testSpec/windows/FollowWindow.vue'
import { useTestCard, type TestCardContext, type TestCardWindowKind } from '@/features/designer/inspector/features/testSpec/useTestCard'
import type { InspectorTarget } from '@/features/designer/inspector/inspectorTarget'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'
import { makeTarget } from '@testkit/seed/features/designer/inspector/features/testSpec/testCardSessionHarness'

const WINDOWS: Record<TestCardWindowKind, Component> = {
  brief: BriefWindow, scenario: ScenarioWindow, case: CaseWindow, remark: RemarkWindow, report: ReportWindow, follow: FollowWindow,
}
/** The kinds that take a case id when opened; the others take none. */
const TAKES_CASE: readonly TestCardWindowKind[] = ['case', 'remark', 'report']

export interface WindowsUi {
  /** The target the windows show; a test changes the card by changing it. */
  readonly target: ShallowRef<InspectorTarget>
  /** The session of the card, once mounted. */
  readonly session: () => TestCardContext
  /** Mount the card's windows, then open each kind (a case id for the case, remark and report windows). */
  render: (kinds: readonly TestCardWindowKind[], caseId?: string | null) => Promise<VueWrapper>
  /** Unmount the last render (also run by each spec's afterEach). */
  dispose: () => void
}

export function windowsUi(initial: InspectorTarget = makeTarget()): WindowsUi {
  const target = shallowRef(initial)
  const session = shallowRef<TestCardContext | null>(null)
  let wrapper: VueWrapper | null = null
  const Host = defineComponent({
    setup() {
      const card = useTestCard(() => target.value)
      watchEffect(() => { session.value = card.value ?? null })
      return () => h('div', (Object.keys(WINDOWS) as TestCardWindowKind[]).map((kind) =>
        session.value?.windows[kind].open ? h(WINDOWS[kind], { key: kind, target: target.value }) : null))
    },
  })
  return {
    target,
    session: () => {
      if (session.value === null) throw new Error('the card session is not mounted yet')
      return session.value
    },
    render: async (kinds, caseId = 'TC-1') => {
      const mounted = await mountApp(Host, { locale: 'ko', stubs: { teleport: true } })
      wrapper = mounted.wrapper as unknown as VueWrapper
      await settle(3)
      for (const kind of kinds) session.value?.openWindow(kind, TAKES_CASE.includes(kind) ? caseId : null)
      await settle(3)
      return wrapper
    },
    dispose: () => { wrapper?.unmount(); wrapper = null },
  }
}
