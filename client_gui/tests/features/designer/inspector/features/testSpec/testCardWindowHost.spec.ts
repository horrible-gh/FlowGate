// The test card windows are the Frame's windows host (TestCardWindowHost), not the header's: a window opened on a card stays
// open, with its card's live session, when the card is unselected or another card is selected. Esc does not close it, and
// only its own close removes it (and the card from the host).
import { defineComponent, h, shallowRef, watchEffect } from 'vue'
import { createPinia } from 'pinia'
import { afterEach, describe, expect, it } from 'vitest'
import TestCardWindowHost from '@/features/designer/inspector/features/testSpec/TestCardWindowHost.vue'
import { testCardSessionKey, testCardWindowCards } from '@/features/designer/inspector/features/testSpec/testCardSession'
import { useTestCard, type TestCardContext } from '@/features/designer/inspector/features/testSpec/useTestCard'
import type { InspectorTarget } from '@/features/designer/inspector/inspectorTarget'
import { mountApp } from '@testkit/mount/mountApp'
import { docTestCardServer } from '@testkit/seed/features/designer/inspector/features/testSpec/docTestCardServer'
import { decisionProviderTarget } from '@testkit/seed/features/designer/inspector/parts/decisionProviders'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

const TS_DOC = 'doc_instruction'
const base = decisionProviderTarget('TS', ['instruction'])
const makeTarget = (fields: Partial<InspectorTarget> = {}): InspectorTarget => ({ ...base, nodeId: 'gn_a', nodeType: 'document', cardDocType: 'TS', docId: null, docType: 'TS',
  cardDocuments: [{ slot: 'scenario', docType: 'TS', docId: TS_DOC, title: 'Scenario', author: 'human', status: 'open', docReviewStatus: 'approved' }], ...fields } as InspectorTarget)

let wrapper: { unmount: () => void } | null = null
let context: TestCardContext | null = null
const selected = shallowRef<InspectorTarget | null>(null)
/** The selected card's parts (the header, the tabs): they live only while the card is selected. */
const Selected = defineComponent({
  props: { target: { type: Object, required: true } },
  setup(props) {
    const card = useTestCard(() => props.target as InspectorTarget)
    watchEffect(() => { if (card.value) context = card.value })
    return () => h('span', { 'data-test': 'selected-card' })
  },
})
async function render() {
  const host = defineComponent({ setup: () => () => h('div', [
    selected.value ? h(Selected, { target: selected.value }) : null,
    h(TestCardWindowHost, { target: selected.value }),
  ]) })
  const { wrapper: mounted } = await mountApp(host)
  wrapper = mounted
  await settle(2)
  return mounted
}
const scenarioWindow = () => document.body.querySelector('[data-test="scenario-window"]')?.closest('.ui-modeless-panel') ?? null

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  context = null
  testCardWindowCards.clear()
})

describe('test card windows stay open whatever is selected', () => {
  it('a window opened on a card stays when the card is unselected or another card is selected; Esc keeps it; its close removes it', async () => {
    docTestCardServer(['instruction'], ['TC-1'])
    selected.value = makeTarget()
    await render()
    expect(context!.openWindow('scenario')).toBe(true)
    await waitUntil(() => scenarioWindow() !== null)
    expect([...testCardWindowCards.keys()]).toEqual([testCardSessionKey(makeTarget())])
    const card = context!

    selected.value = null
    await settle(2)
    expect(document.body.querySelector('[data-test="selected-card"]')).toBeNull()
    expect(scenarioWindow()).not.toBeNull()
    // The card's session stays live for its window: its commands still see the card it was opened for.
    expect(card.target.value?.nodeId).toBe('gn_a')
    expect(card.canOpen('scenario')).toBe(true)

    selected.value = makeTarget({ nodeId: 'gn_b', cardDocuments: [] })
    await settle(2)
    expect(scenarioWindow()).not.toBeNull()

    scenarioWindow()!.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    await settle(2)
    expect(scenarioWindow()).not.toBeNull()

    scenarioWindow()!.querySelector<HTMLButtonElement>('[data-modeless-action="close"]')!.click()
    await settle(2)
    expect(scenarioWindow()).toBeNull()
    expect(card.windows.scenario.open).toBe(false)
    expect(testCardWindowCards.size).toBe(0)
  })

  it('the card selected again gives its open windows its latest target', async () => {
    docTestCardServer(['instruction'], ['TC-1'])
    selected.value = makeTarget()
    await render()
    context!.openWindow('scenario')
    await waitUntil(() => scenarioWindow() !== null)
    const again = makeTarget({ title: '다시 고른 카드' })
    selected.value = again
    await settle(2)
    expect(testCardWindowCards.get(testCardSessionKey(again))).toBe(again)
    expect(scenarioWindow()).not.toBeNull()
    expect(context!.target.value?.title).toBe('다시 고른 카드')
  })
})
