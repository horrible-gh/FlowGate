// The Flow's test case window on its own: the host the Designer mounts, with one open Flow (F27) and the card it was asked
// to show. A test opens it by the toolbar's path or for a card, and reads it from the DOM. The windows are teleported to the
// body as in the app: a stubbed teleport is a new component on every render, so a window inside another would start over.
import { DOMWrapper } from '@vue/test-utils'
import FlowTestCaseHost from '@/features/designer/testCases/FlowTestCaseHost.vue'
import { testCaseWindowOpener, type TestCasePutCard } from '@/features/designer/inspector/features/testSpec/testCardSession'
import { exposed } from '@testkit/mount/exposed'
import { mountApp } from '@testkit/mount/mountApp'
import { FLOW } from '@testkit/seed/features/designer/testCases/flowTestCaseServer'
import { settle } from '@testkit/time/settle'

export interface TestCaseScreen {
  /** The page, with the windows on it. */
  wrapper: DOMWrapper<HTMLElement>
  /** The cards the window asked the Designer to show. */
  shownCards: string[]
  /** The toolbar's [테스트]. */
  toggle: () => Promise<void>
  /** A scenario window's [테스트]. */
  openForCard: (card?: Partial<TestCasePutCard>) => Promise<void>
  click: (name: string, more?: string) => Promise<void>
  /** The titles of the cases shown now. */
  titles: () => string[]
  /** The groups on the left with their counts. */
  views: () => string[]
}

export async function testCaseScreen(options: { readOnly?: boolean; tabs?: { flowId: string; projectId: string }[] } = {}): Promise<TestCaseScreen> {
  const shownCards: string[] = []
  const mounted = await mountApp(FlowTestCaseHost, {
    props: {
      flowId: FLOW, tabs: options.tabs ?? [{ flowId: FLOW, projectId: 'demo' }], flowLabel: () => 'F27', isReadOnly: () => options.readOnly ?? false,
      showCard: async (_flowId: string, nodeKey: string) => { shownCards.push(nodeKey); return true },
    },
  })
  const host = exposed<{ toggle: () => void }>(mounted.wrapper)
  const wrapper = new DOMWrapper(document.body)
  return {
    wrapper, shownCards,
    toggle: async () => { host.toggle(); await settle(4) },
    openForCard: async (card = {}) => {
      testCaseWindowOpener.value?.({ projectId: 'demo', flowId: FLOW, nodeKey: 'gn_6', label: '#6', open: () => true, addable: () => true, ended: () => false, ...card })
      await settle(4)
    },
    click: async (name, more = '') => { await wrapper.get(`[data-test="${name}"]${more}`).trigger('click'); await settle(6) },
    titles: () => wrapper.findAll('[data-test="test-case-title"]').map((cell) => cell.text()),
    views: () => wrapper.findAll('[data-test="test-case-view"]').map((view) => view.text()),
  }
}
