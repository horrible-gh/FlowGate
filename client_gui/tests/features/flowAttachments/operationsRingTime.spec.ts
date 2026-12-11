import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import FlowAttachmentWindow from '@/features/flowAttachments/FlowAttachmentWindow.vue'
import { mountApp } from '@testkit/mount/mountApp'
import { commonStubs } from '@testkit/mount/commonStubs'
import { attachmentServer, flowFile } from '@testkit/seed/features/flowAttachments/attachmentReplies'
import { endSession, startSession } from '@testkit/seed/features/flowAttachments/operationsFixtures'
import { fakeClock } from '@testkit/time/fakeClock'
import { waitUntil } from '@testkit/time/waitUntil'

const props = { flowId: 'A', projectId: 'p', title: 'Flow A', position: 0, readOnly: false, current: true, focused: true, zIndex: 1 }
const mountWindow = () => mountApp(FlowAttachmentWindow, { props, stubs: { ...commonStubs, AttachmentRequestItem: true } })

beforeEach(() => {
  startSession()
})
afterEach(endSession)

describe('undo ring of a pending delete', () => {
  it('continues the ring when the window is opened again, starting as far along as the time already spent', async () => {
    const clock = fakeClock()
    attachmentServer([flowFile('a')])
    const first = await mountWindow()
    await waitUntil(() => first.wrapper.find('[data-test="flow-attachment-delete"]').exists())
    await first.wrapper.get('[data-test="flow-attachment-delete"]').trigger('click')
    await clock.advance(3000)
    first.wrapper.unmount()
    const second = await mountWindow()
    await waitUntil(() => second.wrapper.find('[data-test="flow-attachment-undo"] .fa-ring rect').exists())
    const ring = second.wrapper.get('[data-test="flow-attachment-undo"] .fa-ring rect').element as SVGElement
    expect(ring.style.animationDelay).toBe('-3000ms')
  })
})
