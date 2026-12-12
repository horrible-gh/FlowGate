// The TS card as the Inspector mounts it: two consumers that each keep the session they get from `useTestCard`, the
// header, the menu, the test tab and the settings tab. A test reads the one session through the same composable the
// screens use, and changes the card by changing `target`.
import type { VueWrapper } from '@vue/test-utils'
import { defineComponent, h, shallowRef, watchEffect, type PropType, type ShallowRef } from 'vue'
import SettingsTab from '@/features/designer/inspector/features/settings/SettingsTab.vue'
import type { TestCardContext } from '@/features/designer/inspector/features/testSpec/testCardSession'
import TestCardHeaderState from '@/features/designer/inspector/features/testSpec/TestCardHeaderState.vue'
import TestCardMenu from '@/features/designer/inspector/features/testSpec/TestCardMenu.vue'
import TestSpecTab from '@/features/designer/inspector/features/testSpec/TestSpecTab.vue'
import { useTestCard } from '@/features/designer/inspector/features/testSpec/useTestCard'
import type { InspectorTarget } from '@/features/designer/inspector/inspectorTarget'
import { mountApp } from '@testkit/mount/mountApp'
import { targetOf } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { TS_DOC, TS_NODE, testSelection } from '@testkit/seed/features/designer/inspector/features/testSpec/testSpecFixtures'
import { settle } from '@testkit/time/settle'

export const NO_PIN = {
  base: { docId: 'none', revisionNo: 0, ctx: { projectId: 'p', flowId: 'f', nodeKey: 'n', ownerSlot: 'scenario', openedDocId: 'none' } },
  title: null,
  cases: [] as never[],
}

/** A card of the TS Node: the scenario line holds `id` (the TS document) and the Node key is `key`. */
export function makeTarget(key = 'gn_a', id = TS_DOC): InspectorTarget {
  const base = targetOf(testSelection('graph', TS_NODE))
  return {
    ...base,
    nodeId: key,
    nodeType: 'document',
    cardDocType: 'TS',
    docId: null,
    docType: 'TS',
    cardDocuments: [{ slot: 'scenario', docType: 'TS', docId: id, title: 'Scenario', author: 'human', status: 'open', docReviewStatus: 'approved' }],
  }
}

/** A failure as a window callback throws it (no request involved). */
export const failure = (status: number, error: string) => ({ isAxiosError: true, response: { status, data: { error } } })

/** A deferred for a callback that waits in a test (no request involved). */
export function deferred(): { promise: Promise<void>; resolve: () => void } {
  let resolve!: () => void
  const promise = new Promise<void>((done) => { resolve = done })
  return { promise, resolve }
}

const Probe = defineComponent({
  props: {
    target: { type: Object as PropType<InspectorTarget>, required: true },
    name: { type: String, required: true },
    contexts: { type: Object as PropType<Record<string, TestCardContext>>, required: true },
  },
  setup(props) {
    const card = useTestCard(() => props.target)
    watchEffect(() => { if (card.value) props.contexts[props.name] = card.value })
    return () => h('span', { 'data-probe': props.name }, card.value?.presentation.value.stage)
  },
})

export interface CardUi {
  readonly target: ShallowRef<InspectorTarget>
  /** The newest session each consumer received, by consumer name (`one`, `two`). */
  readonly contexts: Record<string, TestCardContext>
  /** Mount the card (the screens' texts, Korean) and let its first reads settle. */
  render: (panel?: 'ai') => Promise<VueWrapper>
}

export function cardUi(initial: InspectorTarget = makeTarget()): CardUi {
  const contexts: Record<string, TestCardContext> = {}
  const target = shallowRef(initial)
  const render = async (panel?: 'ai'): Promise<VueWrapper> => {
    const root = defineComponent({
      setup: () => () => h('div', [
        h(Probe, { target: target.value, name: 'one', contexts }),
        h(Probe, { target: target.value, name: 'two', contexts }),
        h(TestCardHeaderState, { target: target.value }),
        h(TestCardMenu, { target: target.value, close: () => {} }),
        h(TestSpecTab, { target: target.value }),
        h(SettingsTab, { target: target.value, panel }),
      ]),
    })
    const { wrapper } = await mountApp(root, { locale: 'ko' })
    await settle(5)
    return wrapper as unknown as VueWrapper
  }
  return { target, contexts, render }
}
