import { beforeEach, describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import {
  decisionActions,
  decisionButtons,
  decisionCanvasLine,
  decisionLines,
  decisionMountRows,
  decisionTarget,
} from '@testkit/seed/features/designer/inspector/parts/decisionRowsHost'
import { decisionServer, type DecisionServer } from '@testkit/seed/features/designer/inspector/parts/decisionServer'
import { installInspectorFeatureMessages } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { settle } from '@testkit/time/settle'

// The approve / reject icon of a card's document rows: where it sits, what it does, what it sends and when it is off.

let server: DecisionServer

beforeEach(() => {
  installInspectorFeatureMessages()
  server = decisionServer()
})

describe('the decision icon of the document rows', () => {
  it('puts one icon last on every row, after the history and open buttons, as a native button with an accessible name', async () => {
    const { wrapper } = await decisionMountRows()
    expect(decisionButtons(wrapper)).toHaveLength(2)
    for (const row of wrapper.findAll('[data-test="inspector-slot"]')) {
      const order = row.findAll('button').map((button) => button.attributes('data-test'))
      expect(order.slice(-3)).toEqual(['inspector-slot-history', 'inspector-slot-open', 'inspector-document-decision'])
      expect(row.findAll('[role="separator"]')).toHaveLength(2)
      const button = row.get('[data-test="inspector-document-decision"]')
      expect(button.element.tagName).toBe('BUTTON')
      expect(button.attributes('type')).toBe('button')
      expect(button.attributes('title')).toBe(button.attributes('aria-label'))
      expect(button.attributes('data-action')).toBe('approve')
    }
  })

  it.each([
    ['approved', 'reject'],
    ['wf_done', 'reject'],
    ['pending_review', 'approve'],
    ['rejected', 'approve'],
    ['revised', 'approve'],
    [null, 'approve'],
  ])('server state %s offers exactly one action: %s', async (state, action) => {
    server.review(state, 'instruction')
    const { wrapper } = await decisionMountRows()
    expect(decisionActions(wrapper)[0]).toBe(action)
  })

  it('sends the card, document, revision, version, context and a request key; a pending write blocks both rows without a guessed toggle', async () => {
    const release = server.holdWrites()
    const { wrapper, hostRequests } = await decisionMountRows()
    const captured = structuredClone(server.body)
    await decisionButtons(wrapper)[1].trigger('click')
    await settle()
    expect(server.writes()).toHaveLength(1)
    const [request] = server.writes()
    expect(request.path).toBe('/api/v1/flows/f/nodes/gn_a/documents/report/decision')
    expect(request.body).toEqual({
      action: 'approve',
      doc_id: 'doc_report',
      expected_revision: 3,
      expected_decision_version: 4,
      expected_context: captured.context,
      request_key: expect.any(String),
    })
    expect((request.body as { request_key: string }).request_key).toMatch(/^[A-Za-z0-9_.:-]{1,128}$/)
    expect(decisionButtons(wrapper).map((button) => button.attributes('disabled') !== undefined)).toEqual([true, true])
    expect(decisionActions(wrapper)[1]).toBe('approve')
    await decisionButtons(wrapper)[0].trigger('click')
    await settle()
    expect(server.writes()).toHaveLength(1)

    server.review('approved')
    // The write's own answer is a stale view on purpose: the read that follows is what the rows show.
    release(apiFake.ok(captured))
    await settle()
    expect(decisionActions(wrapper)).toEqual(['reject', 'reject'])
    expect(hostRequests).toContainEqual({ kind: 'refresh-flow', flowId: 'f' })
  })

  it('paints both rows from the committed cascade when the instruction is rejected', async () => {
    server.review('approved')
    server.answerWrites(() => {
      server.review('rejected')
      return apiFake.ok(structuredClone(server.body))
    })
    const { wrapper } = await decisionMountRows()
    await decisionButtons(wrapper)[0].trigger('click')
    await settle()
    expect(server.writes()[0].body).toMatchObject({ action: 'reject' })
    expect(decisionActions(wrapper)).toEqual(['approve', 'approve'])
    expect(wrapper.findAll('[data-test="inspector-slot-state"]').map((state) => state.attributes('data-tone'))).toEqual(['danger', 'danger'])
  })

  it('keeps the icons off for a refused capability and for a missing document, and sends nothing', async () => {
    server.body.capabilities.report.approve = { allowed: false, reason: { code: 'document_decision_locked' } }
    const { wrapper } = await decisionMountRows()
    expect(decisionButtons(wrapper)[1].attributes('disabled')).toBeDefined()
    expect(decisionButtons(wrapper)[1].attributes('title')).toContain('document_decision_locked')
    await wrapper.setProps({
      slots: [{ ...decisionLines[0], id: null, empty: true }, decisionLines[1]],
      target: { ...decisionTarget(), settingsContext: { run_id: null, graph_revision_no: 99, draft_version: 1 } },
    })
    await settle()
    expect(decisionButtons(wrapper).map((button) => button.attributes('disabled') !== undefined)).toEqual([true, true])
    expect(server.writes()).toEqual([])
  })

  it('lets an unassigned Graph draft decide before the first run, while a sequence Flow keeps its existing screen', async () => {
    const { wrapper } = await decisionMountRows({ target: { ...decisionTarget(), ownership: 'unassigned' } })
    expect(decisionButtons(wrapper).map((button) => button.attributes('disabled'))).toEqual([undefined, undefined])
    await wrapper.setProps({ target: { ...decisionTarget(), ownership: 'v01' } })
    await settle()
    expect(decisionButtons(wrapper)).toHaveLength(0)
  })

  it('replaces an old approved Canvas badge when the server has invalidated the approval', async () => {
    server.review('pending_review', 'instruction')
    const { wrapper } = await decisionMountRows({
      slots: [{ ...decisionLines[0], state: { label: 'old approved', tone: 'success' } }, decisionLines[1]],
      target: { ...decisionTarget(), cardDocuments: [decisionCanvasLine('instruction', 'approved'), decisionCanvasLine('report')] },
    })
    expect(decisionActions(wrapper)[0]).toBe('approve')
    expect(wrapper.findAll('[data-test="inspector-slot-state"]')[0].attributes('data-tone')).toBe('warning')
  })

  it.each([
    ['ko', '승인'],
    ['en', 'Approve'],
    ['ja', '承認'],
  ] as const)('names the icon in %s', async (locale, word) => {
    const { wrapper } = await decisionMountRows({}, locale)
    expect(decisionButtons(wrapper)[0].attributes('aria-label')).toContain(word)
  })
})
