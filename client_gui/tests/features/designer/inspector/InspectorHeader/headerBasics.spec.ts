import { describe, expect, it } from 'vitest'
import { h } from 'vue'
import InspectorHeader from '@/features/designer/inspector/InspectorHeader.vue'
import { clipboardFake } from '@testkit/browser/clipboardFake'
import { mountApp } from '@testkit/mount/mountApp'
import { SELECTIONS, targetOf } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

const SEQUENCE = targetOf(SELECTIONS.sequence)

async function openCopyItem(wrapper: Awaited<ReturnType<typeof mountApp>>['wrapper']) {
  await wrapper.get('[data-test="designer-inspector-more"]').trigger('click')
  await settle()
  const item = document.body.querySelector<HTMLButtonElement>('[data-test="designer-inspector-copy-id"]')
  if (!item) throw new Error('menu not opened')
  return item
}

describe('InspectorHeader', () => {
  // The header alone, with no memo part in its slot, keeps the dim memo button that a Node without a document shows.
  it('shows the memo button disabled with its reason when no memo part fills it, and the more button', async () => {
    const { wrapper } = await mountApp(InspectorHeader, { props: { target: SEQUENCE } })
    const memo = wrapper.get('[data-test="designer-inspector-memo"]')
    expect(memo.text()).toBe('✎ 메모')
    expect(memo.attributes('disabled')).toBeDefined()
    expect(memo.attributes('title')).toBe('문서가 있는 카드에 메모를 남길 수 있습니다')
    expect(wrapper.get('[data-test="designer-inspector-more"]').attributes('aria-label')).toBe('더보기')
    expect(wrapper.find('[data-test="designer-inspector-read-only"]').exists()).toBe(false)
    expect(wrapper.get('[data-test="designer-inspector-header"]').attributes('data-read-only')).toBe('')
  })

  // The header attribute the narrow-Inspector rules read still follows the target, so it is a normal test, not a product bug.
  it('marks the header with the read-only reason of an ownership conflict', async () => {
    const { wrapper } = await mountApp(InspectorHeader, { props: { target: targetOf(SELECTIONS.conflict) } })
    expect(wrapper.get('[data-test="designer-inspector-header"]').attributes('data-read-only')).toBe('conflict')
  })

  // The header has no read-only tag on purpose: the reason stays in the data-read-only attribute only.
  it('draws no read-only tag for an ownership conflict', async () => {
    const { wrapper } = await mountApp(InspectorHeader, { props: { target: targetOf(SELECTIONS.conflict) } })
    expect(wrapper.find('[data-test="designer-inspector-read-only"]').exists()).toBe(false)
    expect(wrapper.get('[data-test="designer-inspector-header"]').text()).not.toContain('읽기 전용')
  })

  it('copies the bound document id from the more menu and says so for a moment', async () => {
    const clock = fakeClock()
    const clipboard = clipboardFake()
    const { wrapper } = await mountApp(InspectorHeader, { props: { target: SEQUENCE } })
    const item = await openCopyItem(wrapper)
    expect(item.disabled).toBe(false)
    expect(item.textContent).toBe('ID 복사')
    item.click()
    await settle()
    expect(clipboard.writes).toEqual(['flowgate.v02.0048.0011-TR'])
    expect(item.textContent).toBe('ID 복사됨')
    await clock.advance(1600)
    await settle()
    expect(item.textContent).toBe('ID 복사')
  })

  it('keeps the copy item of a Node without a document disabled and copies nothing', async () => {
    const clipboard = clipboardFake()
    const { wrapper } = await mountApp(InspectorHeader, { props: { target: targetOf(SELECTIONS.graphGate) } })
    const item = await openCopyItem(wrapper)
    expect(item.disabled).toBe(true)
    item.click()
    await settle()
    expect(clipboard.writes).toEqual([])
  })

  // On the 264px Inspector the work plan meta badge pushed the more button out of the line.
  it('puts a card meta part in its own shrinkable place before the memo button, with the more button last', async () => {
    const { wrapper } = await mountApp(InspectorHeader, {
      props: { target: SEQUENCE },
      slots: { meta: () => h('span', { 'data-test': 'meta-part' }, '작성 사람') },
    })
    const meta = wrapper.get('[data-test="designer-inspector-meta"]')
    expect(meta.classes()).toContain('inspector-header-meta')
    expect(meta.get('[data-test="meta-part"]').text()).toBe('작성 사람')
    const items = Array.from(wrapper.get('[data-test="designer-inspector-header"]').element.children)
    expect(items.indexOf(meta.element)).toBeLessThan(items.indexOf(wrapper.get('[data-test="designer-inspector-memo"]').element))
    expect(items.at(-1)?.querySelector('[data-test="designer-inspector-more"]')).not.toBeNull()
    const plain = await mountApp(InspectorHeader, { props: { target: SEQUENCE } })
    expect(plain.wrapper.find('[data-test="designer-inspector-meta"]').exists()).toBe(false)
  })

  // jsdom has no layout, so the DOM shape the narrow rule moves is checked here; the rule itself is a source check.
  it('sits in its size frame with the state-line parts as header items', async () => {
    const { wrapper } = await mountApp(InspectorHeader, {
      props: { target: targetOf(SELECTIONS.conflict) },
      slots: { actions: () => h('button', { 'data-test': 'probe-action' }, '승인') },
    })
    const header = wrapper.get('[data-test="designer-inspector-header"]').element
    const frame = header.parentElement!
    expect(frame.classList.contains('inspector-header-frame')).toBe(true)
    expect(Array.from(frame.children)).toEqual([header])
    const items = Array.from(header.children)
    for (const test of ['designer-inspector-pill', 'designer-inspector-actions']) {
      expect(items, test).toContain(wrapper.get(`[data-test="${test}"]`).element)
    }
    expect(wrapper.get('[data-test="designer-inspector-actions"]').get('[data-test="probe-action"]').text()).toBe('승인')
  })

  it('keeps the state-line items of an ownership conflict to the pill, with no read-only tag', async () => {
    const { wrapper } = await mountApp(InspectorHeader, { props: { target: targetOf(SELECTIONS.conflict) } })
    const header = wrapper.get('[data-test="designer-inspector-header"]').element
    expect(Array.from(header.children)).toContain(wrapper.get('[data-test="designer-inspector-pill"]').element)
    expect(wrapper.find('[data-test="designer-inspector-read-only"]').exists()).toBe(false)
  })

  it('follows the locale', async () => {
    const { wrapper } = await mountApp(InspectorHeader, { props: { target: targetOf(SELECTIONS.conflict) }, locale: 'en' })
    expect(wrapper.get('[data-test="designer-inspector-memo"]').text()).toBe('✎ Memo')
  })

  it('draws no read-only tag for an ownership conflict in English', async () => {
    const { wrapper } = await mountApp(InspectorHeader, { props: { target: targetOf(SELECTIONS.conflict) }, locale: 'en' })
    expect(wrapper.find('[data-test="designer-inspector-read-only"]').exists()).toBe(false)
    expect(wrapper.get('[data-test="designer-inspector-header"]').text()).not.toContain('Read only')
  })
})
