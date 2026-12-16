import { describe, expect, it } from 'vitest'
import { copyToClipboard } from '@/core/interaction/clipboard'
import { clipboardFake } from '@testkit/browser/clipboardFake'
import { clipboardUnavailable, execCommandFake } from '@testkit/seed/core/interaction/clipboardCopy'

describe('copyToClipboard', () => {
  it('uses the Clipboard API when it is available', async () => {
    const clipboard = clipboardFake()
    const legacy = execCommandFake(true)

    expect(await copyToClipboard('command')).toBe(true)

    expect(clipboard.writes).toEqual(['command'])
    expect(legacy.commands).toEqual([])
  })

  it.each([
    ['missing', []],
    ['denied', ['command']],
  ] as const)('copies inside the supplied modal after the Clipboard API is %s', async (mode, attempted) => {
    const api = clipboardUnavailable(mode)
    const legacy = execCommandFake(true)
    const modal = document.createElement('div')
    document.body.appendChild(modal)

    expect(await copyToClipboard('command', modal)).toBe(true)

    expect(api.attempts).toEqual(attempted)
    expect(legacy.commands).toEqual(['copy'])
    // The text area was inside the modal, focused and fully selected when the command ran.
    expect(legacy.copies).toHaveLength(1)
    expect(legacy.copies[0]?.parent).toBe(modal)
    expect(legacy.copies[0]).toMatchObject({ value: 'command', selectionStart: 0, selectionEnd: 7 })
    expect(modal.childElementCount).toBe(0)
  })

  it('returns false after the legacy command is refused', async () => {
    clipboardUnavailable('missing')
    execCommandFake(false)

    expect(await copyToClipboard('command')).toBe(false)

    expect(document.querySelector('textarea')).toBeNull()
  })

  it('returns false after the legacy command throws', async () => {
    clipboardUnavailable('missing')
    execCommandFake(new Error('denied'))

    expect(await copyToClipboard('command')).toBe(false)

    expect(document.querySelector('textarea')).toBeNull()
  })
})
