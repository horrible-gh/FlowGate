import { beforeEach, describe, expect, it } from 'vitest'
import { disposeFlowAttachmentOperations } from '@/features/flowAttachments/operations'
import { viewportSize } from '@testkit/browser/viewportSize'
import { attachmentServer } from '@testkit/seed/features/flowAttachments/attachmentReplies'
import { mountWindow } from '@testkit/seed/features/flowAttachments/windowFixtures'

// The window is teleported to the body here, as in the app: its size and place are set on that element itself.
const windowElement = () => document.body.querySelector('[data-test="flow-attachment-window"]') as HTMLElement

describe('first size of the attachment window', () => {
  beforeEach(() => {
    disposeFlowAttachmentOperations()
  })

  it('opens at the full size inside a large viewport', async () => {
    attachmentServer()
    viewportSize(1440, 900)
    await mountWindow({}, { realTeleport: true })
    const element = windowElement()
    expect(element.style.width).toBe('720px')
    expect(element.style.height).toBe('600px')
    expect(parseFloat(element.style.left) + 720).toBeLessThanOrEqual(1440)
    expect(parseFloat(element.style.top) + 600).toBeLessThanOrEqual(900)
  })

  it('shrinks to the viewport minus a margin in a small viewport and stays on screen', async () => {
    attachmentServer()
    viewportSize(640, 480)
    await mountWindow({}, { realTeleport: true })
    const element = windowElement()
    expect(element.style.width).toBe('615px')
    expect(element.style.height).toBe('455px')
    expect(parseFloat(element.style.left) + 615).toBeLessThanOrEqual(640)
    expect(parseFloat(element.style.top) + 455).toBeLessThanOrEqual(480)
  })
})
