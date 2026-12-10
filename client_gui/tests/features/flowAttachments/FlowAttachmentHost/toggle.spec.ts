import { beforeEach, describe, expect, it } from 'vitest'
import { disposeFlowAttachmentOperations } from '@/features/flowAttachments/operations'
import { flowAttachmentUi } from '@/features/flowAttachments/state'
import { attachmentServer } from '@testkit/seed/features/flowAttachments/attachmentReplies'
import { mountHost } from '@testkit/seed/features/flowAttachments/windowFixtures'
import { settle } from '@testkit/time/settle'

describe('attachment host toggle', () => {
  beforeEach(() => {
    disposeFlowAttachmentOperations()
  })

  it('registers the toggle while mounted and removes it on unmount', async () => {
    attachmentServer()
    const { wrapper } = await mountHost({ flowId: 'p.m.0001' })
    expect(typeof flowAttachmentUi.toggle).toBe('function')
    wrapper.unmount()
    expect(flowAttachmentUi.toggle).toBeNull()
  })

  it('opens the window, then closes it on the next press', async () => {
    attachmentServer()
    const { wrapper } = await mountHost({ flowId: 'p.m.0001' })
    expect(wrapper.find('[data-test="flow-attachment-window"]').exists()).toBe(false)
    flowAttachmentUi.toggle!()
    await settle(2)
    expect(wrapper.find('[data-test="flow-attachment-window"]').exists()).toBe(true)
    expect(flowAttachmentUi.currentOpen).toBe(true)
    flowAttachmentUi.toggle!()
    await settle(2)
    expect(wrapper.find('[data-test="flow-attachment-window"]').exists()).toBe(false)
    expect(flowAttachmentUi.currentOpen).toBe(false)
  })

  it('does nothing without an open Flow', async () => {
    attachmentServer()
    const { wrapper } = await mountHost({ flowId: null })
    flowAttachmentUi.toggle!()
    await settle(2)
    expect(wrapper.find('[data-test="flow-attachment-window"]').exists()).toBe(false)
    expect(flowAttachmentUi.currentOpen).toBe(false)
  })

  it('exposes open, close and toggle for the shell', async () => {
    attachmentServer()
    const { host } = await mountHost({ flowId: 'p.m.0001' })
    await host.open()
    await settle(2)
    expect(flowAttachmentUi.currentOpen).toBe(true)
    host.close('p.m.0001')
    await settle(2)
    expect(flowAttachmentUi.currentOpen).toBe(false)
    host.toggle()
    await settle(2)
    expect(flowAttachmentUi.currentOpen).toBe(true)
  })
})
