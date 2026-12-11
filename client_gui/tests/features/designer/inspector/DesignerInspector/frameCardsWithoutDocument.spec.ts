import type { VueWrapper } from '@vue/test-utils'
import { describe, expect, it, onTestFinished } from 'vitest'
import { closeAllDocumentWindows, documentWindowList } from '@/features/documentWindow'
import { windowOpenCapture } from '@testkit/browser/windowOpenCapture'
import { mountFrame } from '@testkit/seed/features/designer/inspector/inspectorFrame'
import { SELECTIONS, selectionOf, UNASSIGNED_GRAPH, UNASSIGNED_REQ_NODE } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { settle } from '@testkit/time/settle'

const get = (wrapper: VueWrapper, test: string) => wrapper.get(`[data-test="${test}"]`)
const tabLabels = (wrapper: VueWrapper) => wrapper.findAll('[data-test="designer-inspector-tabs"] [role="tab"]').map((tab) => tab.text())
const sections = (wrapper: VueWrapper) => wrapper.findAll('[data-test="designer-inspector-section"]').map((section) => section.attributes('data-key'))

async function clickTab(wrapper: VueWrapper, label: string) {
  const tab = wrapper.findAll('[data-test="designer-inspector-tabs"] [role="tab"]').find((candidate) => candidate.text() === label)
  if (!tab) throw new Error(`no tab ${label}`)
  await tab.trigger('click')
  await settle()
}

async function openMenu(wrapper: VueWrapper) {
  await get(wrapper, 'designer-inspector-more').trigger('click')
  await settle()
  return [...document.body.querySelectorAll<HTMLElement>('.ui-dropdown-menu [role="menuitem"]')]
}

const graphNode = (fields: Record<string, unknown>) => ({ ...UNASSIGNED_REQ_NODE, document: null, ...fields })
const graphOwned = (node: ReturnType<typeof graphNode>, ownership = 'graph') => selectionOf({ ...UNASSIGNED_GRAPH, ownership, nodes: [node] } as typeof UNASSIGNED_GRAPH, node.id as string)

describe('the real registry on Nodes without a document', () => {
  it('shows a Graph gate with the result box owning the decisions and none in the card body', async () => {
    const { wrapper } = await mountFrame(SELECTIONS.graphGate)
    expect(tabLabels(wrapper)).toEqual(['문서', '설정', 'Q&A'])
    // The approval bar belongs to a Graph Flow's documents tab; a gate draws none, and the card memos follow the card lines.
    expect(sections(wrapper)).toEqual(['gateCard', 'cardMemo'])
    expect(wrapper.find('[data-test="inspector-card-approval"]').exists()).toBe(false)
    expect(get(wrapper, 'gate-result').text()).toContain('확인 결과')
    const confirm = get(wrapper, 'designer-inspector-header').get('[data-test="gate-confirm"]')
    expect(confirm.attributes('disabled')).toBeDefined()
  })

  it('shows a Graph R Node without a document with a hollow-dot line, the static badge and no settings', async () => {
    const { wrapper } = await mountFrame(graphOwned(graphNode({ id: 'gn_r' })))
    expect(tabLabels(wrapper)).toEqual(['문서', '설정', 'Q&A'])
    expect(sections(wrapper)).toEqual(['requirementCard', 'cardMemo'])
    expect(wrapper.find('[data-test="inspector-card-approval"]').exists()).toBe(false)
    expect(get(wrapper, 'inspector-requirement-card').get('[data-test="inspector-slot-state"]').attributes('title')).toBe('문서 없음')
    expect(get(wrapper, 'inspector-requirement-card').text()).not.toContain('아직 없음')
    expect(get(wrapper, 'designer-inspector-kind').text()).toBe('요구사항')
    await clickTab(wrapper, '설정')
    expect(sections(wrapper)).toEqual([])
    expect(wrapper.find('[data-test="inspector-requirement-settings"]').exists()).toBe(false)
  })

  it('shows a Graph research Node without a document with the run-card menu items disabled', async () => {
    const { wrapper } = await mountFrame(graphOwned(graphNode({ id: 'gn_n', kind: 'research', docType: 'N' })))
    expect(tabLabels(wrapper)).toEqual(['문서', '설정', 'Q&A'])
    expect(sections(wrapper)).toEqual(['researchCard', 'cardMemo'])
    expect(wrapper.find('[data-test="inspector-card-approval"]').exists()).toBe(false)
    const items = await openMenu(wrapper)
    expect(items.map((item) => item.textContent?.trim())).toEqual(['ID 복사', '실행 이력'])
    expect(items.slice(1).every((item) => (item as HTMLButtonElement).disabled)).toBe(true)
  })
})

describe('the layout of the Inspector', () => {
  it('keeps the tabs and a result line on a Graph gate without a document, with check settings and an empty Q&A', async () => {
    const { wrapper } = await mountFrame(SELECTIONS.graphGate)
    expect(tabLabels(wrapper)).toEqual(['문서', '설정', 'Q&A'])
    expect(get(wrapper, 'inspector-gate-card').get('[data-test="gate-result"] strong').text()).toBe('확인 결과')
    await clickTab(wrapper, 'Q&A')
    expect(get(wrapper, 'designer-inspector-tab-state').attributes('data-state')).toBe('empty')
    expect(get(wrapper, 'designer-inspector-tab-state').text()).toBe('')
    await clickTab(wrapper, '설정')
    expect(sections(wrapper)).toEqual(['checkSettings'])
    expect(wrapper.find('[data-test="designer-inspector-tab-state"]').exists()).toBe(false)
    expect(get(wrapper, 'inspector-check-settings').exists()).toBe(true)
  })

  it('shows only the card slots and opens the document in a window of this tab, never a browser tab', async () => {
    onTestFinished(closeAllDocumentWindows)
    const { wrapper } = await mountFrame(SELECTIONS.sequence)
    expect(sections(wrapper)).toContain('taskCard')
    expect(sections(wrapper)).not.toContain('documents')
    expect(get(wrapper, 'inspector-task-card').find('[data-test="inspector-slot-list"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="designer-inspector-details"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="inspector-documents"]').exists()).toBe(false)
    const body = get(wrapper, 'designer-inspector-body').text()
    expect(body).not.toContain('현재 문서')
    expect(body).not.toContain('문서 상태 open rev 0')
    expect(body).not.toContain('문서 작성·편집은')
    closeAllDocumentWindows()
    const open = windowOpenCapture()
    const docId = SELECTIONS.sequence.node.document!.docId
    const card = get(wrapper, 'inspector-task-card')
    expect(card.get('[data-test="inspector-slot-open"]').attributes('title')).toBe('열기')
    await card.get('[data-test="inspector-slot-open"]').trigger('click')
    expect(open.calls).toEqual([])
    expect(documentWindowList().map((win) => [win.docId, win.mode])).toEqual([[docId, 'view']])
    expect(card.get('[data-test="inspector-slot-edit"]').attributes('title')).toBe('편집')
    await card.get('[data-test="inspector-slot-edit"]').trigger('click')
    expect(documentWindowList().map((win) => [win.docId, win.mode])).toEqual([[docId, 'edit']])
  })

  it('shows the settings form on a Graph research card', async () => {
    const node = graphNode({
      id: 'gn_n_layout',
      kind: 'research',
      docType: 'N',
      definition: { nodeType: 'document', docType: 'N', paletteItemId: 'doc_n', label: '조사', assignee: null, rootBound: false },
    })
    const { wrapper } = await mountFrame(graphOwned(node))
    await clickTab(wrapper, '설정')
    expect(sections(wrapper)).toEqual(['settings'])
    expect(wrapper.find('[data-test="designer-inspector-tab-state"]').exists()).toBe(false)
    expect(get(wrapper, 'inspector-settings').attributes('data-source')).toBe('card')
    expect(wrapper.text()).not.toContain('아직 지원하지 않습니다')
  })

  it('keeps the settings tab of a Node without settings empty, without a reason line', async () => {
    const { wrapper } = await mountFrame(graphOwned(graphNode({ id: 'doc_n', kind: 'research', docType: 'N' }), 'unassigned'))
    await clickTab(wrapper, '설정')
    expect(sections(wrapper)).toEqual([])
    expect(get(wrapper, 'designer-inspector-tab-state').text()).toBe('')
    expect(wrapper.text()).not.toContain('실행 설정이 없습니다')
  })
})
