import { describe, expect, it } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import { apiFake } from '@testkit/network/apiFake'
import { settle } from '@testkit/time/settle'
import { serveComposerReplies } from '@testkit/seed/features/conversation/composerReplies'
import { mountComposer } from '@testkit/seed/features/conversation/composerQuickRowHarness'

// flowgate.v02test.0074.0013-T (TR0014): a file dropped on the chat input is never opened by the browser, also while
// a message is being sent or the input is locked. Nothing is attached then; drags without files keep their default.
// The drag starts with dropEffect 'copy', so a page that leaves it alone shows as 'copy' and the 'none' checks mean something.
function drag(target: Element, type: 'dragover' | 'drop', types: string[] = ['Files']) {
  const transfer = { types, files: [new File([new Uint8Array([1, 2, 3])], 'shot.png', { type: 'image/png' })], dropEffect: 'copy' }
  const event = new Event(type, { bubbles: true, cancelable: true })
  Object.assign(event, { dataTransfer: transfer })
  target.dispatchEvent(event)
  return { event, transfer }
}

const composerEl = (w: VueWrapper) => w.get('[data-test="conv-composer"]').element
const writesSent = () => apiFake.requests.filter((r) => r.method !== 'GET')

describe('chat input file drop never reaches the browser (0074 TR0014)', () => {
  for (const [name, props] of [['sending', { sending: true }], ['disabled', { disabled: true }], ['read-only', { readOnly: true }]] as const) {
    it(`while ${name}: dragover / drop are prevented, dropEffect none, nothing is attached`, async () => {
      serveComposerReplies([])
      const w = await mountComposer(props)
      const over = drag(composerEl(w), 'dragover')
      expect(over.event.defaultPrevented).toBe(true)
      expect(over.transfer.dropEffect).toBe('none')
      await settle(3)
      expect(w.get('[data-test="conv-composer"]').classes()).not.toContain('is-dragging')
      expect(drag(composerEl(w), 'drop').event.defaultPrevented).toBe(true)
      await settle(3)
      expect(writesSent()).toHaveLength(0)
      expect(w.findAll('[data-test="conv-image"]')).toHaveLength(0)
    })
  }

  it('when the input can take files, dragover still shows the drop state and copies', async () => {
    serveComposerReplies([])
    const w = await mountComposer()
    const over = drag(composerEl(w), 'dragover')
    expect(over.event.defaultPrevented).toBe(true)
    expect(over.transfer.dropEffect).toBe('copy')
    await settle(3)
    expect(w.get('[data-test="conv-composer"]').classes()).toContain('is-dragging')
  })

  it('drags without files (text, quick message order) keep their default', async () => {
    serveComposerReplies([])
    const w = await mountComposer({ sending: true })
    expect(drag(composerEl(w), 'dragover', ['text/plain']).event.defaultPrevented).toBe(false)
    expect(drag(composerEl(w), 'drop', ['text/plain']).event.defaultPrevented).toBe(false)
  })
})
