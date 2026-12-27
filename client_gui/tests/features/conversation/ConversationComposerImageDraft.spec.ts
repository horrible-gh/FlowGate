import type { VueWrapper } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { draftKey, draftUserId, loadDraftImages, saveDraftImages, type DraftOwner } from '@/features/conversation/drafts'
import { apiFake } from '@testkit/network/apiFake'
import { forbidden, httpError, notFound } from '@testkit/network/httpErrors'
import {
  COMPOSER_FLOW as FLOW,
  imageFile as file,
  imageIdOf,
  mountComposer,
  pasteInto as paste,
  rawImage,
  restoreImageWork,
  serveMessageImages,
} from '@testkit/seed/features/conversation/messageImageComposer'
import { settle } from '@testkit/time/settle'

// Taking an image out of the composer, the AI that cannot read images, and the image ids kept with a draft: a draft
// image is shown again from its id and is checked on the server before the send may carry it.
afterEach(() => restoreImageWork())

const png = () => apiFake.ok(new Blob(['x'], { type: 'image/png' }))
const send = (w: VueWrapper) => w.get('[data-test="conv-send"]')
const thumbs = (w: VueWrapper) => w.findAll('[data-test="conv-image"]')
const type = async (w: VueWrapper, text: string) => { await w.get('[data-test="conv-input"]').setValue(text) }
const submit = async (w: VueWrapper) => { await w.get('[data-test="conv-composer"]').trigger('submit'); await settle() }
const press = async (w: VueWrapper, name: string) => { await w.get(`[data-test="${name}"]`).trigger('click') }
const enter = (w: VueWrapper) => w.get('[data-test="conv-input"]').trigger('keydown', { key: 'Enter' })
const owner = (): DraftOwner => ({ userId: draftUserId(), projectId: 'p', groupId: FLOW, intentId: '', chatId: 'p.m.0001.0002-CH' })
const sentImages = (onSend: { mock: { calls: unknown[][] } }) => (onSend.mock.calls[0][1] as { images?: string[] }).images

describe('taking an image out', () => {
  it('the remove button on an uploaded temp image deletes it on the server', async () => {
    const { remove } = serveMessageImages()
    const w = await mountComposer()
    paste(w, [file()])
    await settle()
    await press(w, 'conv-image-remove')
    await settle()
    expect(thumbs(w)).toHaveLength(0)
    expect(remove.requests.map((r) => r.path)).toEqual([`/api/v1/flows/${FLOW}/message-images/${imageIdOf(1)}`])
  })

  it('the remove button while it uploads removes the thumbnail and deletes the image once it is up', async () => {
    const pending = apiFake.hold()
    const { remove } = serveMessageImages({ uploads: [pending.reply] })
    const w = await mountComposer()
    paste(w, [file()])
    await settle()
    await press(w, 'conv-image-remove')
    expect(thumbs(w)).toHaveLength(0)
    expect(remove.requests).toHaveLength(0)
    pending.release(apiFake.ok({ ok: true, image: rawImage(1) }))
    await settle()
    expect(remove.requests.map((r) => r.path)).toEqual([`/api/v1/flows/${FLOW}/message-images/${imageIdOf(1)}`])
    expect(thumbs(w)).toHaveLength(0)
  })

  it('an image a failed message still carries is taken out of the input but not deleted on the server', async () => {
    const { remove } = serveMessageImages()
    const w = await mountComposer({ unsentImageIds: [imageIdOf(1)] })
    paste(w, [file()])
    await settle()
    await press(w, 'conv-image-remove')
    await settle()
    expect(thumbs(w)).toHaveLength(0)
    expect(remove.requests).toHaveLength(0)
  })

  it('the remove button on a failed image removes it without a server call', async () => {
    const { remove } = serveMessageImages({ uploads: [httpError(500, { ok: false })] })
    const w = await mountComposer()
    paste(w, [file()])
    await settle()
    await press(w, 'conv-image-remove')
    expect(thumbs(w)).toHaveLength(0)
    expect(remove.requests).toHaveLength(0)
  })
})

describe('the AI that cannot take images', () => {
  const providers = [
    { id: 'claude', name: 'Claude', acceptsImages: true },
    { id: 'codex', name: 'Codex', acceptsImages: false },
    { id: 'old', name: 'Old' },
  ]
  const notice = (w: VueWrapper) => w.find('[data-test="conv-image-unsupported-ai"]').exists()

  it('shows no unsupported-AI notice and allows sending when accepts_images=false', async () => {
    serveMessageImages()
    const onSend = vi.fn(async () => true)
    const w = await mountComposer({ providers, selectedProviderId: 'codex', onSend })
    await type(w, 'look')
    paste(w, [file()])
    await settle()
    expect(notice(w)).toBe(false)
    expect(send(w).attributes('disabled')).toBeUndefined()
    await submit(w)
    expect(onSend).toHaveBeenCalledTimes(1)
  })

  it.each([
    ['an open chat', {}],
    ['a new chat', { chatId: null, draftIntentId: 'intent-1' }],
    ['a chat whose AI answers', { running: true, stopState: 'available' }],
  ])('does not send images alone to an AI that cannot take them, says why and keeps them: %s', async (_case, props) => {
    serveMessageImages()
    const onSend = vi.fn(async () => true)
    const w = await mountComposer({ providers, selectedProviderId: 'codex', onSend, ...props })
    paste(w, [file()])
    await settle()
    expect(w.find('[data-test="conv-image-notice"]').exists()).toBe(false)
    await submit(w)
    expect(onSend).not.toHaveBeenCalled()
    expect(w.get('[data-test="conv-image-notice"]').text()).toContain('이 AI는 이미지를 받지 못해 이미지만 보낼 수 없습니다')
    expect(thumbs(w)).toHaveLength(1)
    // An AI that takes images: the notice goes and the same images are sent.
    await w.setProps({ selectedProviderId: 'claude' })
    expect(w.find('[data-test="conv-image-notice"]').exists()).toBe(false)
    await submit(w)
    expect(sentImages(onSend)).toEqual([imageIdOf(1)])
  })

  it('keeps the unsupported-AI notice absent across AI changes and image removal', async () => {
    serveMessageImages()
    const w = await mountComposer({ providers, selectedProviderId: 'claude' })
    paste(w, [file()])
    await settle()
    expect(notice(w)).toBe(false)
    await w.setProps({ selectedProviderId: 'old' })
    expect(notice(w)).toBe(false)
    await w.setProps({ selectedProviderId: 'codex' })
    expect(notice(w)).toBe(false)
    await press(w, 'conv-image-remove')
    expect(notice(w)).toBe(false)
    const empty = await mountComposer({ providers, selectedProviderId: 'codex' })
    expect(notice(empty)).toBe(false)
  })
})

describe('draft images', () => {
  it('keeps only the image ids of the draft', async () => {
    serveMessageImages()
    const w = await mountComposer()
    paste(w, [file()])
    await settle()
    expect(loadDraftImages(owner())).toEqual([imageIdOf(1)])
    expect(localStorage.getItem(`${draftKey(owner())}.images`) ?? '').toBe(JSON.stringify([imageIdOf(1)]))
    await press(w, 'conv-image-remove')
    expect(loadDraftImages(owner())).toEqual([])
  })

  it('shows a draft image again from its id', async () => {
    const { content } = serveMessageImages()
    saveDraftImages(owner(), [imageIdOf(7)])
    const w = await mountComposer()
    await settle()
    expect(content.requests.map((r) => r.path)).toEqual([`/api/v1/flows/${FLOW}/message-images/${imageIdOf(7)}/content`])
    expect(thumbs(w)).toHaveLength(1)
    expect(thumbs(w)[0].attributes('data-status')).toBe('ready')
  })

  it('holds the send (button and Enter) while a restored image is being checked, and sends it once the check passed', async () => {
    const check = apiFake.hold()
    serveMessageImages({ contents: [check.reply] })
    saveDraftImages(owner(), [imageIdOf(7)])
    const onSend = vi.fn(async () => true)
    const w = await mountComposer({ onSend })
    await type(w, '복원 확인')
    await settle()
    // The content answer is still pending: the image is not known to exist yet.
    expect(thumbs(w)[0].attributes('data-status')).toBe('checking')
    expect(w.get('[data-test="conv-image-checking"]').text()).toBe('확인 중')
    expect(send(w).attributes('disabled')).toBeDefined()
    await enter(w)
    await submit(w)
    expect(onSend).not.toHaveBeenCalled()
    // Still in the draft while it is checked.
    expect(loadDraftImages(owner())).toEqual([imageIdOf(7)])
    check.release(png())
    await settle()
    expect(thumbs(w)[0].attributes('data-status')).toBe('ready')
    expect(send(w).attributes('disabled')).toBeUndefined()
    await submit(w)
    expect(onSend).toHaveBeenCalledTimes(1)
    expect(sentImages(onSend)).toEqual([imageIdOf(7)])
  })

  it('never sends a restored image whose check ends in 404: the pending check blocked it, the 404 keeps it blocked', async () => {
    const check = apiFake.hold()
    serveMessageImages({ contents: [check.reply] })
    saveDraftImages(owner(), [imageIdOf(7)])
    const onSend = vi.fn(async () => true)
    const w = await mountComposer({ onSend })
    await type(w, 'x')
    await settle()
    await enter(w)
    expect(onSend).not.toHaveBeenCalled()
    check.release(notFound())
    await settle()
    expect(thumbs(w)[0].attributes('data-status')).toBe('missing')
    expect(send(w).attributes('disabled')).toBeDefined()
    await enter(w)
    await submit(w)
    expect(onSend).not.toHaveBeenCalled()
    expect(loadDraftImages(owner())).toEqual([])
  })

  it('a 403 answer also marks it gone; an unanswered check stays held, keeps the id in the draft and can be retried', async () => {
    serveMessageImages({ contents: [forbidden(), httpError(500), png()] })
    saveDraftImages(owner(), [imageIdOf(7), imageIdOf(8)])
    const onSend = vi.fn(async () => true)
    const w = await mountComposer({ onSend })
    await type(w, 'x')
    await settle()
    expect(thumbs(w).map((t) => t.attributes('data-status'))).toEqual(['missing', 'failed'])
    expect(w.get('[data-test="conv-image-error"]').text()).toContain('확인하지 못했습니다')
    expect(send(w).attributes('disabled')).toBeDefined()
    // The id of the unconfirmed image is not lost from the draft.
    expect(loadDraftImages(owner())).toEqual([imageIdOf(8)])
    await press(w, 'conv-image-retry')
    await settle()
    expect(thumbs(w)[1].attributes('data-status')).toBe('ready')
    // The gone one still holds the send until it is taken out.
    expect(send(w).attributes('disabled')).toBeDefined()
    await press(w, 'conv-image-remove')
    expect(send(w).attributes('disabled')).toBeUndefined()
    await submit(w)
    expect(sentImages(onSend)).toEqual([imageIdOf(8)])
  })

  it('the remove button on an image that is still being checked takes it out and deletes the temp image', async () => {
    const check = apiFake.hold()
    const { remove } = serveMessageImages({ contents: [check.reply] })
    saveDraftImages(owner(), [imageIdOf(7)])
    const w = await mountComposer()
    await settle()
    await press(w, 'conv-image-remove')
    expect(thumbs(w)).toHaveLength(0)
    expect(remove.requests.map((r) => r.path)).toEqual([`/api/v1/flows/${FLOW}/message-images/${imageIdOf(7)}`])
    expect(loadDraftImages(owner())).toEqual([])
    check.release(png())
    await settle()
    expect(thumbs(w)).toHaveLength(0)
  })

  it('shows a draft image the server already cleaned up (24 hours) as gone and holds the send until it is removed', async () => {
    const { remove } = serveMessageImages({ contents: [notFound()] })
    saveDraftImages(owner(), [imageIdOf(7)])
    const onSend = vi.fn(async () => true)
    const w = await mountComposer({ onSend })
    await type(w, 'x')
    await settle()
    expect(thumbs(w)[0].attributes('data-status')).toBe('missing')
    expect(w.get('[data-test="conv-image-missing"]').text()).toContain('사라진 이미지')
    expect(send(w).attributes('disabled')).toBeDefined()
    expect(loadDraftImages(owner())).toEqual([])
    await press(w, 'conv-image-remove')
    expect(send(w).attributes('disabled')).toBeUndefined()
    expect(remove.requests).toHaveLength(0)
  })
})
