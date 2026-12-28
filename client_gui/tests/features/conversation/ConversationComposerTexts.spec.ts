import type { VueWrapper } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { draftUserId, type DraftOwner, type DraftSendSnapshot } from '@/features/conversation/drafts'
import { indexedDbFake } from '@testkit/browser/indexedDbFake'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import {
  COMPOSER_CHAT as CHAT,
  COMPOSER_FLOW as FLOW,
  imageFile,
  mountComposer,
  pasteInto as paste,
  restoreImageWork,
  serveMessageImages,
} from '@testkit/seed/features/conversation/messageImageComposer'
import { rawText, serveMessageTexts, textIdOf, uploadedText } from '@testkit/seed/features/conversation/messageTextComposer'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

// A long pasted text becomes a file: a chip above the input, uploaded at once, sent as `texts`, opened back into the
// input or taken out. Short pastes and typed text stay in the input.
afterEach(() => restoreImageWork())

const LONG = 'a'.repeat(1001)
const LINES = Array.from({ length: 21 }, (_, n) => `줄 ${n + 1}`).join('\n')
const chips = (w: VueWrapper) => w.findAll('[data-test="text-chip"]')
const states = (w: VueWrapper) => chips(w).map((chip) => chip.attributes('data-status'))
const input = (w: VueWrapper) => w.get<HTMLTextAreaElement>('[data-test="conv-input"]')
const send = (w: VueWrapper) => w.get('[data-test="conv-send"]')
const press = async (w: VueWrapper, name: string, index = 0) => { await w.findAll(`[data-test="${name}"]`)[index].trigger('click'); await settle() }
const submit = async (w: VueWrapper) => { await w.get('[data-test="conv-composer"]').trigger('submit'); await settle() }
const pasteText = async (w: VueWrapper, text: string) => { const event = paste(w, [], text); await settle(); return event.defaultPrevented }
const snapshotOf = (onSend: { mock: { calls: unknown[][] } }) => onSend.mock.calls[0][1] as DraftSendSnapshot & { owner: DraftOwner }

describe('what becomes a file', () => {
  it.each([
    ['1,001 characters', LONG, '1,001자 · 1줄'],
    ['1,001 characters outside the basic plane', '𠮷'.repeat(1001), '1,001자 · 1줄'],
    ['21 short lines', LINES, `${[...LINES].length}자 · 21줄`],
    ['21 lines with Windows breaks', LINES.replaceAll('\n', '\r\n'), `${[...LINES].length + 20}자 · 21줄`],
    ['999 characters and a Windows break', `${'a'.repeat(999)}\r\n`, '1,001자 · 1줄'],
  ])('%s makes one chip, uploaded exactly as pasted', async (_name, text, size) => {
    const { upload } = serveMessageTexts()
    const w = await mountComposer()
    expect(await pasteText(w, text)).toBe(true)
    expect(states(w)).toEqual(['ready'])
    expect(w.get('[data-test="text-chip-size"]').text()).toBe(size)
    expect(await uploadedText(upload)).toBe(text)
    expect(input(w).element.value).toBe('')
  })

  it.each([
    ['1,000 characters', 'a'.repeat(1000)],
    ['1,000 characters outside the basic plane', '𠮷'.repeat(1000)],
    ['998 characters and a Windows break', `${'a'.repeat(998)}\r\n`],
    ['20 lines', LINES.split('\n').slice(1).join('\n')],
    ['20 lines and a last break', `${LINES.split('\n').slice(1).join('\n')}\n`],
  ])('%s go into the input', async (_name, text) => {
    const { upload } = serveMessageTexts()
    const w = await mountComposer()
    expect(await pasteText(w, text)).toBe(false)
    expect(chips(w)).toHaveLength(0)
    expect(upload.requests).toHaveLength(0)
  })

  it('typed text stays text however long it is', async () => {
    const onSend = vi.fn(async () => true)
    const w = await mountComposer({ onSend })
    await input(w).setValue(LONG)
    await submit(w)
    expect(chips(w)).toHaveLength(0)
    expect(onSend.mock.calls[0]).toEqual([LONG, expect.not.objectContaining({ texts: expect.anything() }), expect.anything()])
  })

  it('a long text copied together with an image is the text', async () => {
    serveMessageTexts()
    const { upload } = serveMessageImages()
    const w = await mountComposer()
    paste(w, [imageFile()], LONG)
    await settle()
    expect(states(w)).toEqual(['ready'])
    expect(upload.requests).toHaveLength(0)
  })
})

describe('sending chips', () => {
  it('a chip alone is sent, and leaves the composer without being deleted', async () => {
    const { remove } = serveMessageTexts()
    const onSend = vi.fn(async () => true)
    const w = await mountComposer({ onSend })
    expect(send(w).attributes('disabled')).toBeDefined()
    await pasteText(w, LONG)
    await pasteText(w, LINES)
    expect(send(w).attributes('disabled')).toBeUndefined()
    await submit(w)
    expect(onSend.mock.calls[0][0 as never]).toBe('')
    expect(snapshotOf(onSend).texts?.map((text) => [text.textId, text.lines])).toEqual([[textIdOf(1), 1], [textIdOf(2), 21]])
    expect(chips(w)).toHaveLength(0)
    expect(remove.requests).toHaveLength(0)
  })

  it('goes to an AI that takes no images when an image is with it', async () => {
    serveMessageTexts()
    serveMessageImages()
    const onSend = vi.fn(async () => true)
    const w = await mountComposer({ onSend, selectedProviderId: 'x', providers: [{ id: 'x', name: 'X', acceptsImages: false }] })
    paste(w, [imageFile()])
    await settle()
    await submit(w)
    expect(onSend).not.toHaveBeenCalled()
    await pasteText(w, LONG)
    await submit(w)
    expect(snapshotOf(onSend)).toMatchObject({ images: [expect.any(String)], texts: [{ textId: textIdOf(1) }] })
  })

  it('waits while the file is made, and a failed one is made again from the pasted text', async () => {
    const pending = apiFake.hold()
    const { upload } = serveMessageTexts({ uploads: [pending.reply] })
    const onSend = vi.fn(async () => true)
    const w = await mountComposer({ onSend })
    await input(w).setValue('본문')
    await pasteText(w, LONG)
    expect(w.get('[data-test="text-chip-making"]').text()).toBe('파일로 만드는 중')
    await submit(w)
    pending.release(httpError(500))
    await settle()
    expect(states(w)).toEqual(['failed'])
    expect(chips(w)[0].text()).toContain('파일로 만들지 못했습니다')
    await submit(w)
    expect(onSend).not.toHaveBeenCalled()
    await press(w, 'text-chip-retry')
    expect(states(w)).toEqual(['ready'])
    expect(await uploadedText(upload, 1)).toBe(LONG)
  })

  it('a text the server refuses as too large is not made into a file and holds the send', async () => {
    serveMessageTexts({ uploads: [httpError(413)] })
    const w = await mountComposer()
    await pasteText(w, LONG)
    expect(states(w)).toEqual(['big'])
    expect(chips(w)[0].text()).toContain('파일 크기 상한을 넘습니다')
    expect(send(w).attributes('disabled')).toBeDefined()
  })
})

describe('a chip in the composer', () => {
  it('each chip is taken out on its own', async () => {
    const { remove } = serveMessageTexts()
    const w = await mountComposer()
    await pasteText(w, LONG)
    await pasteText(w, LINES)
    await press(w, 'text-chip-remove', 0)
    expect(chips(w)).toHaveLength(1)
    expect(chips(w)[0].text()).toContain('줄 1')
    expect(remove.requests.map((r) => r.path)).toEqual([`/api/v1/flows/${FLOW}/message-texts/${textIdOf(1)}`])
  })

  it('a chip opens into the input on a new line after what is typed', async () => {
    serveMessageTexts()
    const w = await mountComposer()
    await input(w).setValue('앞 글')
    await pasteText(w, LONG)
    await pasteText(w, LINES)
    await press(w, 'text-chip-expand', 1)
    expect(input(w).element.value).toBe(`앞 글\n${LINES}`)
    expect(states(w)).toEqual(['ready'])
  })

  it('a chip that would make the message too long stays, with a notice', async () => {
    serveMessageTexts()
    const w = await mountComposer()
    await input(w).setValue('앞')
    await pasteText(w, 'a'.repeat(65_533))
    await press(w, 'text-chip-expand')
    expect(w.get('[data-test="conv-text-notice"]').text()).toContain('메시지 본문 상한(65,536바이트)을 넘어 펼칠 수 없습니다')
    expect(input(w).element.value).toBe('앞')
    expect(chips(w)).toHaveLength(1)
    await input(w).setValue('')
    await press(w, 'text-chip-expand')
    expect(input(w).element.value).toHaveLength(65_533)
  })

  it('a chip that only composing its letters makes too long stays as well', async () => {
    serveMessageTexts()
    const w = await mountComposer()
    // 40,000 bytes as pasted, 80,000 as the server composes it.
    await pasteText(w, '\u0344'.repeat(20_000))
    await press(w, 'text-chip-expand')
    expect(w.find('[data-test="conv-text-notice"]').exists()).toBe(true)
    expect(input(w).element.value).toBe('')
    expect(states(w)).toEqual(['ready'])
  })

  it('opens the full text, and Escape closes it', async () => {
    serveMessageTexts()
    const w = await mountComposer()
    await pasteText(w, LINES)
    expect(w.get('[data-test="text-chip-open"]').attributes('aria-label')).toBe('붙여넣은 글 보기: 줄 1')
    await press(w, 'text-chip-open')
    const dialog = document.body.querySelector('[data-test="text-viewer"]')
    expect(dialog?.getAttribute('aria-label')).toBe('붙여넣은 글 전문')
    expect(dialog?.querySelector('pre')?.textContent).toBe(LINES)
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    await settle()
    expect(document.body.querySelector('[data-test="text-viewer"]')).toBeNull()
  })
})

describe('chips kept with the draft', () => {
  it('a made file comes back after a reload and is sent once the server showed it', async () => {
    serveMessageTexts({ contents: [apiFake.ok(new Blob([LINES]))] })
    const first = await mountComposer()
    await pasteText(first, LINES)
    first.unmount()
    const onSend = vi.fn(async () => true)
    const w = await mountComposer({ onSend })
    await submit(w)
    expect(onSend).not.toHaveBeenCalled()
    await waitUntil(() => states(w)[0] === 'ready')
    expect(w.get('[data-test="text-chip-size"]').text()).toContain('21줄')
    await press(w, 'text-chip-expand')
    expect(input(w).element.value).toBe(LINES)
  })

  it('a text whose file was not made yet is not lost by a reload', async () => {
    const { upload } = serveMessageTexts({ uploads: [httpError(500)] })
    const first = await mountComposer()
    await pasteText(first, LONG)
    expect(states(first)).toEqual(['failed'])
    first.unmount()
    const w = await mountComposer()
    await settle()
    expect(states(w)).toEqual(['ready'])
    expect(await uploadedText(upload, 1)).toBe(LONG)
  })

  // More than the 5,000,000 characters jsdom's localStorage takes.
  const HUGE = `${'abcd '.repeat(1_000_000)}end`

  it('a too large text is still there after a reload, whole', async () => {
    const browser = indexedDbFake()
    const { upload } = serveMessageTexts({ uploads: [httpError(413)] })
    const first = await mountComposer()
    await pasteText(first, HUGE)
    await waitUntil(() => states(first)[0] === 'big' && browser.kept().length === 1)
    first.unmount()
    const w = await mountComposer()
    await settle()
    expect(states(w)).toEqual(['big'])
    await press(w, 'text-chip-open')
    const shown = () => document.body.querySelector('[data-test="text-viewer-body"]')
    await waitUntil(() => shown()?.getAttribute('aria-busy') === 'false')
    expect(shown()?.textContent === HUGE).toBe(true)
    expect(upload.requests).toHaveLength(1)
    await press(w, 'text-chip-remove')
    await waitUntil(() => browser.kept().length === 0)
  })

  it('a failed text too long for localStorage is uploaded again after a reload, and kept only until then', async () => {
    const browser = indexedDbFake()
    const { upload } = serveMessageTexts({ uploads: [httpError(500)] })
    const first = await mountComposer()
    await pasteText(first, HUGE)
    await waitUntil(() => states(first)[0] === 'failed' && browser.kept().length === 1)
    first.unmount()
    const w = await mountComposer()
    await waitUntil(() => states(w)[0] === 'ready' && browser.kept().length === 0)
    expect(await uploadedText(upload, 1) === HUGE).toBe(true)
  })

  it('a file the server no longer has holds the send until its chip is taken out', async () => {
    serveMessageTexts({ contents: [httpError(404)] })
    localStorage.setItem(`flowgate.user.${draftUserId()}.chat.drafts.${CHAT}.texts`,
      JSON.stringify([{ ...rawText(1), textId: textIdOf(1), name: '' }]))
    const w = await mountComposer()
    await settle()
    expect(states(w)).toEqual(['failed'])
    expect(send(w).attributes('disabled')).toBeDefined()
    await press(w, 'text-chip-remove')
    expect(chips(w)).toHaveLength(0)
  })
})
