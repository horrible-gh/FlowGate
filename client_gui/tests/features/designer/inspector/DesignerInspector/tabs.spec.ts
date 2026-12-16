import { describe, expect, it } from 'vitest'
import {
  INSPECTOR_TAB_GAP,
  INSPECTOR_TAB_MIN_WIDTH,
  INSPECTOR_TAB_STRIP_PADDING_X,
} from '@/features/designer/inspector/inspectorTabs'
import { fixtureRegistry, probePart, registration, SELECTIONS } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import {
  COUNTED_TARGETS,
  INJECTED_REGISTRY,
  LAYOUT_REGISTRY,
  REQUIREMENT_NODE,
  TASK_NODE,
  activeTabLabel,
  byTest,
  clickTab,
  mountOnRegistry,
  pressOnTab,
  qnaCount,
  sectionKeys,
  selectionOfNode,
  tabLabels,
} from '@testkit/seed/features/designer/inspector/frameFixtures'

describe('DesignerInspector tabs', () => {
  it('shows the three tabs without AI with the document tab selected and its registered Content, no placeholder', async () => {
    const w = await mountOnRegistry({ selection: selectionOfNode(TASK_NODE) }, INJECTED_REGISTRY)
    expect(tabLabels(w)).toEqual(['문서', '설정', 'Q&A'])
    expect(activeTabLabel(w)).toBe('문서')
    const body = byTest(w, 'designer-inspector-body')
    expect(body.attributes('role')).toBe('tabpanel')
    expect(body.attributes('data-tab')).toBe('documents')
    expect(byTest(w, 'injected-documents').text()).toBe('토큰 갱신 로직 수정')
    expect(w.find('[data-test="designer-inspector-placeholder"]').exists()).toBe(false)
  })

  it('switches the Content area with the tab', async () => {
    const w = await mountOnRegistry({ selection: selectionOfNode(TASK_NODE) }, INJECTED_REGISTRY)
    await clickTab(w, 'Q&A')
    expect(activeTabLabel(w)).toBe('Q&A')
    expect(byTest(w, 'designer-inspector-body').attributes('data-tab')).toBe('qna')
    expect(byTest(w, 'injected-qna').exists()).toBe(true)
    expect(w.find('[data-test="injected-documents"]').exists()).toBe(false)
  })

  it('moves the selection along the tab order with ArrowRight and ArrowLeft, wrapping around', async () => {
    const w = await mountOnRegistry({ selection: selectionOfNode(TASK_NODE) }, INJECTED_REGISTRY)
    await pressOnTab(w, '문서', 'ArrowRight')
    expect(activeTabLabel(w)).toBe('설정')
    await pressOnTab(w, '설정', 'ArrowRight')
    expect(activeTabLabel(w)).toBe('Q&A')
    await pressOnTab(w, 'Q&A', 'ArrowRight')
    expect(activeTabLabel(w)).toBe('문서')
    await pressOnTab(w, '문서', 'ArrowLeft')
    expect(activeTabLabel(w)).toBe('Q&A')
  })

  it('keeps the selected tab when another Node is selected and after a moment with no selection', async () => {
    const w = await mountOnRegistry({ selection: selectionOfNode(TASK_NODE) }, INJECTED_REGISTRY)
    await clickTab(w, 'Q&A')
    await w.setProps({ selection: selectionOfNode(REQUIREMENT_NODE) })
    expect(byTest(w, 'designer-inspector-title').text()).toBe('로그인 토큰 만료 개선')
    expect(activeTabLabel(w)).toBe('Q&A')
    await w.setProps({ selection: null })
    await w.setProps({ selection: selectionOfNode(TASK_NODE) })
    expect(activeTabLabel(w)).toBe('Q&A')
  })

  it('keeps the settings tab visible and selected when the next Node has no settings contribution', async () => {
    const w = await mountOnRegistry({ selection: selectionOfNode(TASK_NODE) }, INJECTED_REGISTRY)
    await clickTab(w, '설정')
    await w.setProps({ selection: selectionOfNode(REQUIREMENT_NODE) })
    expect(tabLabels(w)).toEqual(['문서', '설정', 'Q&A'])
    expect(activeTabLabel(w)).toBe('설정')
    expect(byTest(w, 'designer-inspector-tab-state').attributes('data-state')).toBe('disabled')
    await w.setProps({ selection: selectionOfNode(TASK_NODE) })
    expect(activeTabLabel(w)).toBe('설정')
    expect(byTest(w, 'injected-settings').exists()).toBe(true)
  })

  it('applies the strip geometry to the rendered tab row and keeps all three tabs clickable', async () => {
    const w = await mountOnRegistry({ selection: selectionOfNode(TASK_NODE) }, INJECTED_REGISTRY)
    const strip = byTest(w, 'designer-inspector-tabs').element as HTMLElement
    expect(strip.style.gap).toBe(`${INSPECTOR_TAB_GAP}px`)
    expect(strip.style.paddingLeft).toBe(`${INSPECTOR_TAB_STRIP_PADDING_X}px`)
    expect(strip.style.paddingRight).toBe(`${INSPECTOR_TAB_STRIP_PADDING_X}px`)
    expect(strip.style.getPropertyValue('--inspector-tab-min-width')).toBe(`${INSPECTOR_TAB_MIN_WIDTH}px`)
    // The trailing tab is a live tab like the others: reaching it changes the Content area.
    await clickTab(w, '설정')
    expect(byTest(w, 'designer-inspector-body').attributes('data-tab')).toBe('settings')
  })
})

describe('DesignerInspector tabs on a registry of parts', () => {
  it('shows the tabs in a fixed order and keeps the contributed Q&A number', async () => {
    const w = await mountOnRegistry({ selection: SELECTIONS.sequence }, LAYOUT_REGISTRY)
    expect(tabLabels(w)).toEqual(['문서', '설정', 'Q&A (3)'])
    expect(activeTabLabel(w)).toBe('문서')
    expect(byTest(w, 'designer-inspector-body').attributes('data-tab')).toBe('documents')
    expect(sectionKeys(w)).toEqual(['documents'])
    expect(byTest(w, 'probe-documents').attributes('data-doc')).toBe('flowgate.v02.0048.0011-TR')
  })

  it('shows only the card slots of a work plan card on the document tab, not the common documents section', async () => {
    const node = SELECTIONS.unassigned.node
    const plan = { ...SELECTIONS.unassigned, node: { ...node, document: { ...node.document!, typeCode: 'WP' } } }
    const w = await mountOnRegistry({ selection: plan }, LAYOUT_REGISTRY)
    expect(sectionKeys(w)).toEqual(['workPlan'])
    expect(tabLabels(w)).toEqual(['문서', '설정', 'Q&A (3)'])
  })

  it('keeps the selected tab across Nodes, including an empty settings tab', async () => {
    const w = await mountOnRegistry({ selection: SELECTIONS.sequence }, LAYOUT_REGISTRY)
    await clickTab(w, '설정')
    expect(sectionKeys(w)).toEqual(['settings'])
    await w.setProps({ selection: null })
    await w.setProps({ selection: SELECTIONS.sequence })
    expect(activeTabLabel(w)).toBe('설정')
    // A documentless Node keeps three tabs and the selected settings state.
    await w.setProps({ selection: SELECTIONS.graphGate })
    await w.setProps({ selection: SELECTIONS.sequence })
    expect(activeTabLabel(w)).toBe('설정')
    await w.setProps({ selection: SELECTIONS.graph })
    expect(activeTabLabel(w)).toBe('설정')
    expect(byTest(w, 'designer-inspector-tab-state').attributes('data-state')).toBe('disabled')
    await w.setProps({ selection: SELECTIONS.sequence })
    expect(activeTabLabel(w)).toBe('설정')
    await clickTab(w, 'Q&A (3)')
    await w.setProps({ selection: SELECTIONS.unassigned })
    expect(activeTabLabel(w)).toBe('Q&A (3)')
    expect(sectionKeys(w)).toEqual(['qna'])
  })

  it('gives a tab number supplier the target only while its registration applies', async () => {
    const counted = fixtureRegistry([
      registration({ key: 'qna', order: 700, cardKinds: ['task'], tab: { key: 'qna', component: probePart('qna'), count: qnaCount } }),
      registration({ key: 'documents', order: 500, tab: { key: 'documents', component: probePart('documents') } }),
    ])
    COUNTED_TARGETS.length = 0
    const w = await mountOnRegistry({ selection: SELECTIONS.sequence }, counted)
    expect(tabLabels(w)).toEqual(['문서', '설정', 'Q&A (3)'])
    await w.setProps({ selection: SELECTIONS.graph })
    expect(tabLabels(w)).toEqual(['문서', '설정', 'Q&A'])
    expect(COUNTED_TARGETS).toContain('flowgate.v02.0048.0011-TR')
    expect(COUNTED_TARGETS).not.toContain('flowgate.v02.0049.0007-TS')
  })
})
