// Flow numbers ahead of the names in the Project Explorer rows, the archived mark, the module key, and the search by display id.
import { beforeEach, describe, expect, it } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import { OPEN_CARD_EVENT } from '@/features/designer/inspector/features/verification/verificationModel'
import { apiFake } from '@testkit/network/apiFake'
import { serverError } from '@testkit/network/httpErrors'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { mountExplorer, rawNode, treeBody, TREE_ROUTE } from '@testkit/seed/features/project/explorer/explorerTree'

const SEARCH_ROUTE = 'GET /api/v1/search/documents'
// Longer than the explorer's own typing delay before it reads the server.
const LOOKUP_WAIT_MS = 600

const NODES = [
  rawNode({ id: 'project:p', parent_id: null, node_type: 'project', label: 'Alpha' }),
  rawNode({ id: 'module:p:ui', parent_id: 'project:p', node_type: 'module', label: 'ui', title: 'UI 개선' }),
  rawNode({ id: 'p.ui.0001', parent_id: 'module:p:ui', node_type: 'group', label: 'Designer', number: '0001', flow_label: 'F1' }),
  rawNode({ id: 'p.ui.0012', parent_id: 'module:p:ui', node_type: 'group', label: 'Canvas', number: '0012', flow_label: 'F12' }),
  rawNode({ id: 'p.ui.0103', parent_id: 'module:p:ui', node_type: 'group', label: 'Canvas', number: '0103', flow_label: 'F103', archived_at: '2026-11-01' }),
]

const CARD_ITEM = {
  doc_id: 'p.ui.0012.0005-T', type: 'T', title: '화면 표시', group_id: 'p.ui.0012', match: 'card',
  card: {
    group_id: 'p.ui.0012', node_key: 'gn_card3',
    flow_ref: { flow_no: 12, label: 'F12', module_ref: 'ui.F12', full: 'p.ui.F12' },
    card_ref: { card_no: 3, local: '#3', short: 'F12-3', module_ref: 'ui.F12-3', full: 'p.ui.F12-3' },
  },
}

let clock: FakeClock

beforeEach(() => {
  clock = fakeClock()
  apiFake.on(TREE_ROUTE, (request) => apiFake.ok(treeBody(
    request.query.include_archived === 'true' ? NODES : NODES.filter((node) => !node.archived_at),
  )))
})

const serveSearch = (items: unknown[]) => apiFake.on(SEARCH_ROUTE, apiFake.ok({ ok: true, items }))
const searchCalls = () => apiFake.requests.filter((request) => request.method === 'GET' && request.path === '/api/v1/search/documents')

function row(w: VueWrapper, kind: 'group' | 'flow', id: string) {
  const found = w.findAll(`[data-test="project-explorer-${kind}"]`).find((r) => r.attributes('data-row-id') === id)
  if (!found) throw new Error(`row not rendered: ${id}`)
  return found
}

async function search(w: VueWrapper, text: string) {
  await w.get('[data-test="project-explorer-search"]').setValue(text)
  await clock.advance(LOOKUP_WAIT_MS)
  await settle(3)
}

async function pressEnter(w: VueWrapper) {
  await w.get('[data-test="project-explorer-search"]').trigger('keydown', { key: 'Enter' })
  await settle(3)
}

const numberWidths = (w: VueWrapper) =>
  w.findAll('[data-test="project-explorer-flow-number"]').map((el) => (el.element as HTMLElement).style.minWidth)

describe('Project Explorer Flow numbers', () => {
  it('draws the F number ahead of the name, one column width per Group, the count untouched', async () => {
    const w = await mountExplorer()
    row(w, 'group', 'module:p:ui').find('.explorer-row').element.dispatchEvent(new MouseEvent('click', { bubbles: true, detail: 1 }))
    await settle()
    const flow = row(w, 'flow', 'p.ui.0012')
    const number = flow.get('[data-test="project-explorer-flow-number"]')
    const label = flow.get('[data-test="project-explorer-label"]')
    expect(number.text()).toBe('F12')
    expect(label.text()).toBe('Canvas')
    // Number first, then the name, on the same line.
    expect(number.element.compareDocumentPosition(label.element) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(flow.attributes('aria-label')).toBe('F12 Canvas')
    // Same width on every line of the Group: both F1 and F12 get the widest, here 3 characters.
    expect(numberWidths(w)).toEqual(['3ch', '3ch'])
    expect(row(w, 'group', 'module:p:ui').find('.row-count').text()).toBe('2')
  })

  it('shows the module key on hovering the Group', async () => {
    const w = await mountExplorer()
    const title = row(w, 'group', 'module:p:ui').find('.explorer-row').attributes('title')
    expect(title).toBe('UI 개선 · ID에 쓰는 이름: ui')
    expect(row(w, 'group', 'module:p:ui').attributes('aria-label')).toBe('UI 개선')
  })

  it('tells same-name Flows apart by number and marks the archived one', async () => {
    const w = await mountExplorer()
    await w.get('[data-test="project-explorer-include-archived"]').setValue(true)
    await settle(3)
    row(w, 'group', 'module:p:ui').find('.explorer-row').element.dispatchEvent(new MouseEvent('click', { bubbles: true, detail: 1 }))
    await settle()
    const live = row(w, 'flow', 'p.ui.0012')
    const archived = row(w, 'flow', 'p.ui.0103')
    expect(live.attributes('aria-label')).toBe('F12 Canvas')
    expect(archived.attributes('aria-label')).toBe('F103 Canvas')
    expect(live.find('[data-test="project-explorer-archived"]').exists()).toBe(false)
    expect(archived.get('[data-test="project-explorer-archived"]').text()).toBe('아카이브')
    expect(archived.classes()).toContain('is-archived')
    // F103 widens the column of every Flow of that Group.
    expect(numberWidths(w)).toEqual(['4ch', '4ch', '4ch'])
  })
})

describe('Project Explorer search by display id', () => {
  it('finds F12, 12 and f0012 and opens that Flow on Enter without asking the server', async () => {
    const w = await mountExplorer()
    for (const text of ['F12', '12', 'f0012', 'p.ui.F12']) {
      await search(w, text)
      expect(w.findAll('[data-test="project-explorer-flow"]').map((r) => r.attributes('data-row-id')), text).toEqual(['p.ui.0012'])
    }
    await pressEnter(w)
    expect(w.emitted('activate-flow')?.at(-1)?.[0]).toMatchObject({ projectId: 'p', groupId: 'module:p:ui', flowId: 'p.ui.0012', flowName: 'Canvas' })
    expect(searchCalls()).toHaveLength(0)
  })

  it('puts the matching card-number search result on top, and Enter opens its Flow and selects the card', async () => {
    serveSearch([CARD_ITEM, { doc_id: 'p.ui.0001.0001-R', title: 'F12-3 in a title', group_id: 'p.ui.0001' }])
    const w = await mountExplorer()
    const opened: unknown[] = []
    const listener = (event: Event) => opened.push((event as CustomEvent).detail)
    window.addEventListener(OPEN_CARD_EVENT, listener)
    try {
      await search(w, 'F12-3')
      expect(searchCalls().at(-1)?.query).toEqual({ q: 'F12-3', project: 'p', limit: '20' })
      const cards = w.findAll('[data-test="project-explorer-card"]')
      // Only the exact card match, not the title hit of the same answer.
      expect(cards).toHaveLength(1)
      expect(cards[0].find('.project-explorer-card-id').text()).toBe('F12-3')
      expect(cards[0].text()).toContain('화면 표시')
      expect(cards[0].attributes('title')).toBe('p.ui.F12-3')
      // The tree under it shows that card's Flow with its number ahead.
      expect(w.findAll('[data-test="project-explorer-flow"]').map((r) => r.attributes('aria-label'))).toEqual(['F12 Canvas'])

      await pressEnter(w)
      expect(w.emitted('activate-flow')?.at(-1)?.[0]).toMatchObject({ flowId: 'p.ui.0012', groupId: 'module:p:ui' })
      expect(opened).toEqual([{ projectId: 'p', flowId: 'p.ui.0012', nodeKey: 'gn_card3', flowName: 'Canvas' }])

      // A click on the card row opens it the same way.
      await w.get('[data-test="project-explorer-card"]').trigger('click')
      expect(opened).toHaveLength(2)
    } finally {
      window.removeEventListener(OPEN_CARD_EVENT, listener)
    }
  })

  it('reads the full id too, and #3 only in the open Flow', async () => {
    serveSearch([CARD_ITEM])
    const w = await mountExplorer({ projectId: 'p', activeFlowId: null })
    await search(w, 'p.ui.F12-3')
    expect(searchCalls().at(-1)?.query).toEqual({ q: 'p.ui.F12-3', project: 'p', limit: '20' })
    expect(w.findAll('[data-test="project-explorer-card"]')).toHaveLength(1)

    const before = searchCalls().length
    await search(w, '#3')
    expect(searchCalls()).toHaveLength(before)
    expect(w.find('[data-test="project-explorer-card-results"]').exists()).toBe(false)

    await w.setProps({ activeFlowId: 'p.ui.0012' })
    await clock.advance(LOOKUP_WAIT_MS)
    await settle(3)
    expect(searchCalls().at(-1)?.query).toEqual({ q: '#3', project: 'p', limit: '20', flow: 'p.ui.0012' })
    expect(w.findAll('[data-test="project-explorer-card"]')).toHaveLength(1)
  })

  it('drops the card when the query stops being a card id, and a name search never asks for one', async () => {
    serveSearch([CARD_ITEM])
    const w = await mountExplorer()
    await search(w, 'F12-3')
    expect(w.findAll('[data-test="project-explorer-card"]')).toHaveLength(1)
    const before = searchCalls().length
    await search(w, 'Canvas')
    expect(w.find('[data-test="project-explorer-card-results"]').exists()).toBe(false)
    expect(searchCalls()).toHaveLength(before)
    // Enter on a name search does nothing.
    await pressEnter(w)
    expect(w.emitted('activate-flow')).toBeUndefined()
  })

  it('shows no card when the lookup fails, and the tree match stays', async () => {
    apiFake.on(SEARCH_ROUTE, serverError())
    const w = await mountExplorer()
    await search(w, 'F12-3')
    expect(w.find('[data-test="project-explorer-card-results"]').exists()).toBe(false)
    expect(w.findAll('[data-test="project-explorer-flow"]').map((r) => r.attributes('data-row-id'))).toEqual(['p.ui.0012'])
  })
})
