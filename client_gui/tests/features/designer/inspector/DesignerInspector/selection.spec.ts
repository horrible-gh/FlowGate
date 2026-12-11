import { describe, expect, it } from 'vitest'
import { fixtureRegistry, SELECTIONS } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import {
  INJECTED_REGISTRY,
  LAYOUT_REGISTRY,
  TASK_NODE,
  UNKNOWN_NODE,
  byTest,
  clickTab,
  mountOnRegistry,
  selectionOfNode,
  tabLabels,
} from '@testkit/seed/features/designer/inspector/frameFixtures'

describe('DesignerInspector without a selected Node', () => {
  it('shows an empty area with no text and no header, tabs or Content area', async () => {
    const w = await mountOnRegistry({ selection: null }, INJECTED_REGISTRY)
    expect(byTest(w, 'designer-inspector').attributes('data-selected')).toBe('false')
    expect(byTest(w, 'designer-inspector-empty').text()).toBe('')
    expect(byTest(w, 'designer-inspector').text()).toBe('')
    expect(w.find('[data-test="designer-inspector-header"]').exists()).toBe(false)
    expect(w.find('[data-test="designer-inspector-tabs"]').exists()).toBe(false)
    expect(w.find('[data-test="designer-inspector-body"]').exists()).toBe(false)
  })
})

describe('DesignerInspector header', () => {
  it('shows the header row from the Graph Node: kind, title and state', async () => {
    const w = await mountOnRegistry({ selection: selectionOfNode(TASK_NODE) }, fixtureRegistry([]))
    expect(byTest(w, 'designer-inspector').attributes('data-selected')).toBe('true')
    expect(w.find('[data-test="designer-inspector-empty"]').exists()).toBe(false)
    expect(byTest(w, 'designer-inspector-header').attributes('data-kind')).toBe('task')
    expect(byTest(w, 'designer-inspector-kind').text()).toBe('작업')
    expect(byTest(w, 'designer-inspector-title').text()).toBe('토큰 갱신 로직 수정')
    expect(byTest(w, 'designer-inspector-title').attributes('title')).toBe('토큰 갱신 로직 수정')
    expect(byTest(w, 'designer-inspector-state').text()).toBe('진행 중')
    // No feature action is registered: the actions area is not rendered, but the header's own memo and menu controls are.
    expect(w.find('[data-test="designer-inspector-actions"]').exists()).toBe(false)
    expect(byTest(w, 'designer-inspector-memo').attributes('disabled')).toBeDefined()
    expect(byTest(w, 'designer-inspector-more').exists()).toBe(true)
  })

  it('shows an unknown kind with the default look and omits an unknown state', async () => {
    const w = await mountOnRegistry({ selection: selectionOfNode(UNKNOWN_NODE) }, INJECTED_REGISTRY)
    expect(byTest(w, 'designer-inspector-header').attributes('data-kind')).toBe('unknown')
    expect(byTest(w, 'designer-inspector-kind').text()).toBe('노드')
    expect(w.find('[data-test="designer-inspector-state"]').exists()).toBe(false)
  })

  it('lays out the registered header parts and one Content panel per tab, given the target', async () => {
    const w = await mountOnRegistry({ selection: selectionOfNode(TASK_NODE) }, INJECTED_REGISTRY)
    expect(byTest(w, 'injected-meta').text()).toBe('f:n2')
    expect(byTest(w, 'designer-inspector-actions').get('[data-test="injected-action"]').text()).toBe('go')
    expect(w.find('[data-test="injected-qna"]').exists()).toBe(false)
    await clickTab(w, 'Q&A')
    expect(byTest(w, 'injected-qna').text()).toBe('토큰 갱신 로직 수정')
  })

  it('puts header meta before the state chip and header actions in the actions area', async () => {
    const w = await mountOnRegistry({ selection: SELECTIONS.graph }, LAYOUT_REGISTRY)
    const order = [...byTest(w, 'designer-inspector-header').element.querySelectorAll('[data-test]')].map((el) => el.getAttribute('data-test'))
    expect(order.indexOf('probe-badge')).toBeLessThan(order.indexOf('designer-inspector-doc-status'))
    expect(order.indexOf('designer-inspector-doc-status')).toBeLessThan(order.indexOf('designer-inspector-state'))
    expect(byTest(w, 'designer-inspector-actions').get('[data-test="probe-actions"]').exists()).toBe(true)
    // Graph ownership: no settings registration applies.
    expect(tabLabels(w)).toEqual(['문서', '설정', 'Q&A (3)'])
  })
})

describe('DesignerInspector tab area for a Node', () => {
  it('keeps three tabs on a Node without a document; Q&A is an empty area without a sentence', async () => {
    const w = await mountOnRegistry({ selection: selectionOfNode(UNKNOWN_NODE) }, INJECTED_REGISTRY)
    expect(byTest(w, 'designer-inspector-title').text()).toBe('새 종류')
    expect(tabLabels(w)).toEqual(['문서', '설정', 'Q&A'])
    expect(byTest(w, 'designer-inspector-tab-state').attributes('data-state')).toBe('empty')
    await clickTab(w, 'Q&A')
    expect(byTest(w, 'designer-inspector-tab-state').attributes('data-state')).toBe('empty')
    expect(byTest(w, 'designer-inspector-tab-state').text()).toBe('')
    await clickTab(w, '설정')
    expect(byTest(w, 'designer-inspector-tab-state').attributes('data-state')).toBe('disabled')
  })

  it('keeps the three-tab frame and an empty document state on a Node without a document', async () => {
    const w = await mountOnRegistry({ selection: SELECTIONS.graphGate }, LAYOUT_REGISTRY)
    expect(byTest(w, 'designer-inspector').attributes('data-selected')).toBe('true')
    expect(byTest(w, 'designer-inspector-title').text()).toBe('확인 게이트')
    expect(byTest(w, 'probe-badge').exists()).toBe(true)
    expect(tabLabels(w)).toEqual(['문서', '설정', 'Q&A'])
    expect(byTest(w, 'designer-inspector-tab-state').attributes('data-state')).toBe('empty')
    expect(w.find('[data-test="designer-inspector-actions"]').exists()).toBe(false)
  })

  it('keeps three tabs and an empty state on a document Node when no feature is registered', async () => {
    const w = await mountOnRegistry({ selection: SELECTIONS.sequence }, fixtureRegistry([]))
    expect(byTest(w, 'designer-inspector-doc-status').text()).toBe('검수 대기')
    expect(tabLabels(w)).toEqual(['문서', '설정', 'Q&A'])
    expect(byTest(w, 'designer-inspector-tab-state').attributes('data-state')).toBe('empty')
    expect(w.find('[data-test="designer-inspector-actions"]').exists()).toBe(false)
  })
})
