import type { VueWrapper } from '@vue/test-utils'
import { beforeEach, describe, expect, it } from 'vitest'
import { INSPECTOR_REFRESH_COALESCE_MS } from '@/features/project/useInspectorResource'
import { httpError, networkError } from '@testkit/network/httpErrors'
import {
  decisionActions,
  decisionButtons,
  decisionCanvasLine,
  decisionContext,
  decisionMountRows,
  decisionTarget,
} from '@testkit/seed/features/designer/inspector/parts/decisionRowsHost'
import { decisionServer, type DecisionServer } from '@testkit/seed/features/designer/inspector/parts/decisionServer'
import { installInspectorFeatureMessages } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { restoreConnection } from '@testkit/seed/shared/connectionRestore'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

// A decision that the server refuses, or whose answer is lost or late, and the rows following the server after it.

let server: DecisionServer

beforeEach(() => {
  installInspectorFeatureMessages()
  server = decisionServer()
})

const failureText = (wrapper: VueWrapper) => wrapper.get('[data-test="document-decision-failure"]').text()
const disabledStates = (wrapper: VueWrapper) => decisionButtons(wrapper).map((button) => button.attributes('disabled') !== undefined)

describe('a refused or lost document decision', () => {
  it.each([403, 409, 500])('shows the server %s refusal and reads again without pretending success', async (status) => {
    server.answerWrites(httpError(status, { error: { message: 'decision refused' } }))
    const { wrapper } = await decisionMountRows()
    await decisionButtons(wrapper)[1].trigger('click')
    await settle()
    expect(failureText(wrapper)).toContain('decision refused')
    expect(server.reads()).toHaveLength(2)
    expect(decisionActions(wrapper)[1]).toBe('approve')
  })

  it.each([403, 409, 500])('keeps a %s refusal of a pending write across refreshes of the same card', async (status) => {
    const release = server.holdWrites()
    const { wrapper } = await decisionMountRows()
    await decisionButtons(wrapper)[1].trigger('click')
    await settle()
    // A Canvas or document event updates the selected card before the write's refusal arrives.
    const updated = { ...decisionTarget(), cardDocuments: [decisionCanvasLine('instruction', 'approved'), decisionCanvasLine('report', 'revised')] }
    server.review('approved', 'instruction')
    server.body.decision_version = 5
    server.body.context.draft_version = 2
    const moved = { ...updated, settingsContext: { ...decisionContext, draft_version: 2 } }
    await wrapper.setProps({ target: moved })
    await settle()
    expect(disabledStates(wrapper)).toEqual([true, true])
    const reads = server.reads().length
    release(httpError(status, { error: { message: `same card refused ${status}` } }))
    await settle()
    expect(failureText(wrapper)).toContain(`same card refused ${status}`)
    expect(server.reads()).toHaveLength(reads + 1)
    expect(decisionButtons(wrapper)[1].attributes('disabled')).toBeUndefined()
    expect(decisionActions(wrapper)[1]).toBe('approve')
    await wrapper.setProps({ target: { ...moved } })
    await settle()
    expect(failureText(wrapper)).toContain(`same card refused ${status}`)
  })

  it('recovers the committed state by a read when the answer is lost after the commit', async () => {
    const clock = fakeClock()
    server.answerWrites(() => {
      server.review('approved')
      return networkError()
    })
    const { wrapper } = await decisionMountRows()
    await decisionButtons(wrapper)[1].trigger('click')
    await settle()
    // The dropped connection holds the reads that follow until the connection check passes.
    await restoreConnection(clock)
    await settle()
    expect(decisionActions(wrapper)).toEqual(['reject', 'reject'])
    expect(wrapper.find('[data-test="document-decision-failure"]').exists()).toBe(true)
  })

  it('keeps the refusal of the same card when its ownership changes while the write is pending', async () => {
    const release = server.holdWrites()
    const { wrapper } = await decisionMountRows()
    await decisionButtons(wrapper)[1].trigger('click')
    await settle()
    await wrapper.setProps({ target: { ...decisionTarget(), ownership: 'conflict' } })
    await settle()
    release(httpError(409, { error: { message: 'ownership changed' } }))
    await settle()
    expect(failureText(wrapper)).toContain('ownership changed')
    expect(disabledStates(wrapper)).toEqual([true, true])
  })

  it('does not paint or report a late refusal onto another selected card', async () => {
    const release = server.holdWrites()
    const { wrapper, hostRequests } = await decisionMountRows()
    await decisionButtons(wrapper)[1].trigger('click')
    await settle()
    server.body.node_key = 'gn_b'
    await wrapper.setProps({ target: decisionTarget('gn_b') })
    await settle()
    release(httpError(500, { error: { message: 'old card failure' } }))
    await settle()
    expect(wrapper.find('[data-test="document-decision-failure"]').exists()).toBe(false)
    expect(decisionActions(wrapper)[1]).toBe('approve')
    expect(hostRequests).toContainEqual({ kind: 'refresh-flow', flowId: 'f' })
  })

  it('reads the durable state when the rows are mounted again, without waiting for a server event', async () => {
    const first = await decisionMountRows()
    first.wrapper.unmount()
    server.review('approved')
    const { wrapper } = await decisionMountRows()
    expect(decisionActions(wrapper)).toEqual(['reject', 'reject'])
    expect(server.writes()).toEqual([])
  })
})

describe('the decision rows following the server events', () => {
  it('reloads the card after a reconnect that may have missed events', async () => {
    const clock = fakeClock()
    const { wrapper, frames } = await decisionMountRows()
    server.review('approved')
    frames.reconnect()
    await clock.advance(INSPECTOR_REFRESH_COALESCE_MS)
    await settle()
    expect(decisionActions(wrapper)).toEqual(['reject', 'reject'])
  })

  it('reads both rows again on a document event of its Flow, and ignores the event of another Flow', async () => {
    const clock = fakeClock()
    const { wrapper, frames } = await decisionMountRows()
    const reads = server.reads().length
    frames.emit('doc_review_status_changed', { groupId: 'elsewhere', docId: 'doc_report' })
    await clock.advance(INSPECTOR_REFRESH_COALESCE_MS)
    await settle()
    expect(server.reads()).toHaveLength(reads)
    server.review('approved')
    frames.emit('doc_review_status_changed', { groupId: 'f', docId: 'doc_report' })
    await clock.advance(INSPECTOR_REFRESH_COALESCE_MS)
    await settle()
    expect(decisionActions(wrapper)).toEqual(['reject', 'reject'])
  })
})
