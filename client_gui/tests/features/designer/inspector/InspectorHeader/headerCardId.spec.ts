import { describe, expect, it } from 'vitest'
import InspectorHeader from '@/features/designer/inspector/InspectorHeader.vue'
import { clipboardFake } from '@testkit/browser/clipboardFake'
import { mountApp } from '@testkit/mount/mountApp'
import { SELECTIONS, targetOf } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

const CARD_REF = { cardNo: 1, local: '#1', short: 'F74-1', moduleRef: 'v02test.F74-1', full: 'flowgate.v02test.F74-1' }

type Mounted = Awaited<ReturnType<typeof mountApp>>['wrapper']

const mountWithRef = (selection: (typeof SELECTIONS)[keyof typeof SELECTIONS]) =>
  mountApp(InspectorHeader, { props: { target: { ...targetOf(selection), cardRef: CARD_REF } } })

async function openCopyItem(wrapper: Mounted) {
  await wrapper.get('[data-test="designer-inspector-more"]').trigger('click')
  await settle()
  const item = document.body.querySelector<HTMLButtonElement>('[data-test="designer-inspector-copy-id"]')
  if (!item) throw new Error('menu not opened')
  return item
}

describe('the card id in the header', () => {
  it('shows the short id between the kind chip and the title; a press copies the full id and says it for a moment', async () => {
    const clock = fakeClock()
    const clipboard = clipboardFake()
    const { wrapper } = await mountWithRef(SELECTIONS.sequence)
    const chip = wrapper.get('[data-test="designer-inspector-card-id"]')
    expect(chip.text()).toContain('F74-1')
    expect(chip.attributes('title')).toBe('누르면 flowgate.v02test.F74-1 복사')
    const order = [...wrapper.get('[data-test="designer-inspector-header"]').element.children].map((el) => el.getAttribute('data-test') ?? '')
    expect(order.indexOf('designer-inspector-kind')).toBeLessThan(order.indexOf('designer-inspector-card-id'))
    expect(order.indexOf('designer-inspector-card-id')).toBeLessThan(order.indexOf('designer-inspector-title-area'))
    expect(wrapper.find('[data-test="designer-inspector-card-id-copied"]').exists()).toBe(false)
    await chip.trigger('click')
    await settle()
    expect(clipboard.writes).toEqual(['flowgate.v02test.F74-1'])
    expect(wrapper.get('[data-test="designer-inspector-card-id-copied"]').text()).toBe('복사됨')
    await clock.advance(1600)
    await settle()
    expect(wrapper.find('[data-test="designer-inspector-card-id-copied"]').exists()).toBe(false)
  })

  it('copies the full card id from the more menu and keeps the document id as its own item', async () => {
    const clipboard = clipboardFake()
    const { wrapper } = await mountWithRef(SELECTIONS.sequence)
    const item = await openCopyItem(wrapper)
    expect(item.disabled).toBe(false)
    item.click()
    await settle()
    expect(clipboard.writes.at(-1)).toBe('flowgate.v02test.F74-1')
    const docItem = document.body.querySelector<HTMLButtonElement>('[data-test="designer-inspector-copy-doc-id"]')
    expect(docItem?.textContent).toBe('문서 ID 복사')
    docItem!.click()
    await settle()
    expect(clipboard.writes.at(-1)).toBe('flowgate.v02.0048.0011-TR')
    expect(docItem!.textContent).toBe('문서 ID 복사됨')
  })

  it('enables the copy item of a numbered card without a document, with no document id item', async () => {
    const clipboard = clipboardFake()
    const { wrapper } = await mountWithRef(SELECTIONS.graphGate)
    const item = await openCopyItem(wrapper)
    expect(item.disabled).toBe(false)
    expect(document.body.querySelector('[data-test="designer-inspector-copy-doc-id"]')).toBeNull()
    item.click()
    await settle()
    expect(clipboard.writes).toEqual(['flowgate.v02test.F74-1'])
  })

  it('shows no chip for a card without a number and keeps the document id as what the copy item copies', async () => {
    const clipboard = clipboardFake()
    const { wrapper } = await mountApp(InspectorHeader, { props: { target: targetOf(SELECTIONS.sequence) } })
    expect(wrapper.find('[data-test="designer-inspector-card-id"]').exists()).toBe(false)
    const item = await openCopyItem(wrapper)
    expect(document.body.querySelector('[data-test="designer-inspector-copy-doc-id"]')).toBeNull()
    item.click()
    await settle()
    expect(clipboard.writes).toEqual(['flowgate.v02.0048.0011-TR'])
  })
})
