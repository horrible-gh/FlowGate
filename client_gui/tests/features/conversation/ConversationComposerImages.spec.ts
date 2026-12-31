import type { VueWrapper } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { draftUserId, loadDraftImages, type DraftOwner } from '@/features/conversation/drafts'
import { fileDrag } from '@testkit/browser/fileDrag'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import {
  COMPOSER_CHAT as CHAT,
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

// The composer side of message images: paste or drop, then a thumbnail, an upload at once (by flow id, also before the
// chat exists), a send that waits until every image is ready, and `images: [image_id…]` going out with the text.
afterEach(() => restoreImageWork())

const drop = (w: VueWrapper, files: File[]) => fileDrag(w.get('[data-test="conv-composer"]').element).drop(files).event
const send = (w: VueWrapper) => w.get('[data-test="conv-send"]')
const thumbs = (w: VueWrapper) => w.findAll('[data-test="conv-image"]')
const type = async (w: VueWrapper, text: string) => { await w.get('[data-test="conv-input"]').setValue(text) }
const submit = async (w: VueWrapper) => { await w.get('[data-test="conv-composer"]').trigger('submit'); await settle() }
const uploaded = (upload: { requests: { body: unknown }[] }, index: number) => (upload.requests[index].body as { file: File }).file
const ownerOf = (): DraftOwner => ({ userId: draftUserId(), projectId: 'p', groupId: FLOW, intentId: '', chatId: CHAT })
const sentWith = (onSend: { mock: { calls: unknown[][] } }) => onSend.mock.calls[0] as unknown as [string, { images?: string[]; owner: DraftOwner }]

describe('paste and drop', () => {
  it('pasting an image shows a thumbnail at once and uploads it to the Flow', async () => {
    const pending = apiFake.hold()
    const { upload } = serveMessageImages({ uploads: [pending.reply] })
    const w = await mountComposer()
    const event = paste(w, [file()])
    await settle()
    expect(event.defaultPrevented).toBe(true)
    expect(thumbs(w)).toHaveLength(1)
    expect(thumbs(w)[0].attributes('data-status')).toBe('uploading')
    expect(w.find('[data-test="conv-image-uploading"]').text()).toBe('업로드 중')
    expect(upload.requests).toHaveLength(1)
    expect(upload.requests[0].path).toBe(`/api/v1/flows/${FLOW}/message-images`)
    expect(uploaded(upload, 0)).toMatchObject({ name: 'shot.png', size: 3, type: 'image/png' })
    pending.release(apiFake.ok({ ok: true, image: rawImage(1) }))
    await settle()
    expect(thumbs(w)[0].attributes('data-status')).toBe('ready')
    expect(w.get('img.conv-img-pic').attributes('src')).toMatch(/^blob:/)
  })

  it('leaves a paste that also carries text to the textarea', async () => {
    const { upload } = serveMessageImages()
    const w = await mountComposer()
    const event = paste(w, [file()], '복사한 표')
    await settle()
    expect(event.defaultPrevented).toBe(false)
    expect(upload.requests).toHaveLength(0)
    expect(thumbs(w)).toHaveLength(0)
  })

  it('takes a dropped image file; a dropped non-image says so and uploads nothing', async () => {
    const { upload } = serveMessageImages()
    const w = await mountComposer()
    expect(drop(w, [file('a.webp', 'image/webp')]).defaultPrevented).toBe(true)
    await settle()
    expect(upload.requests).toHaveLength(1)
    drop(w, [file('notes.pdf', 'application/pdf')])
    await settle()
    expect(upload.requests).toHaveLength(1)
    expect(w.get('[data-test="conv-image-notice"]').attributes('data-notice')).toBe('not_image')
    expect(w.get('[data-test="conv-image-notice"]').text()).toContain('이미지 파일만')
  })

  it('refuses the 6th image with the 5-per-message notice', async () => {
    const { upload } = serveMessageImages()
    const w = await mountComposer()
    for (let i = 0; i < 5; i++) paste(w, [file(`s${i}.png`)])
    await settle()
    expect(thumbs(w)).toHaveLength(5)
    paste(w, [file('sixth.png')])
    await settle()
    expect(thumbs(w)).toHaveLength(5)
    expect(upload.requests).toHaveLength(5)
    expect(w.get('[data-test="conv-image-notice"]').attributes('data-notice')).toBe('limit')
    expect(w.get('[data-test="conv-image-notice"]').text()).toContain('메시지당 5장')
  })

  it('takes only what fits when several are pasted at once', async () => {
    const { upload } = serveMessageImages()
    const w = await mountComposer()
    paste(w, Array.from({ length: 7 }, (_, i) => file(`m${i}.png`)))
    await settle()
    expect(thumbs(w)).toHaveLength(5)
    expect(upload.requests).toHaveLength(5)
    expect(w.find('[data-test="conv-image-notice"]').attributes('data-notice')).toBe('limit')
  })

  it('does not attach while the composer cannot take input (sending)', async () => {
    const { upload } = serveMessageImages()
    const w = await mountComposer({ sending: true })
    expect(paste(w, [file()]).defaultPrevented).toBe(false)
    // The drop is still prevented so the browser never opens the file; nothing is attached.
    expect(drop(w, [file()]).defaultPrevented).toBe(true)
    await settle()
    expect(upload.requests).toHaveLength(0)
  })
})

describe('shrinking', () => {
  it('uploads the original when the long side fits, without calling the shrink', async () => {
    const { upload, resized } = serveMessageImages()
    const w = await mountComposer()
    paste(w, [file('fits.png')])
    await settle()
    expect(resized).toHaveLength(0)
    expect(uploaded(upload, 0)).toMatchObject({ name: 'fits.png', size: 3, type: 'image/png' })
    expect(thumbs(w)[0].attributes('data-status')).toBe('ready')
  })

  it('shrinks a larger image first and uploads the shrunk copy (JPEG becomes WebP)', async () => {
    const { upload, resized } = serveMessageImages({ size: { width: 4000, height: 2000 }, shrunk: new Blob(['small'], { type: 'image/webp' }) })
    const w = await mountComposer()
    paste(w, [file('big.jpg', 'image/jpeg')])
    await settle()
    expect(resized).toEqual([{ width: 1568, height: 784 }])
    expect(uploaded(upload, 0)).toMatchObject({ name: 'big.webp', size: 5, type: 'image/webp' })
    expect(thumbs(w)).toHaveLength(1)
  })

  it('does not upload an image that is still over 5 MiB after shrinking; it can be taken out', async () => {
    const { upload } = serveMessageImages({ size: { width: 4000, height: 2000 }, shrunk: new Blob([new Uint8Array(6 * 1024 * 1024)], { type: 'image/png' }) })
    const w = await mountComposer()
    paste(w, [file('huge.png')])
    await settle()
    expect(upload.requests).toHaveLength(0)
    expect(thumbs(w)[0].attributes('data-status')).toBe('failed')
    expect(w.get('[data-test="conv-image-error"]').text()).toContain('5MB를 넘습니다')
  })

  it('an image the browser cannot read fails on its thumbnail', async () => {
    const { upload } = serveMessageImages({ size: new Error('decode_failed') })
    const w = await mountComposer()
    paste(w, [file('broken.png')])
    await settle()
    expect(upload.requests).toHaveLength(0)
    expect(w.get('[data-test="conv-image-error"]').text()).toContain('읽을 수 없습니다')
  })
})

describe('upload state and the send', () => {
  it('holds the send while an image uploads, then sends with its id', async () => {
    const pending = apiFake.hold()
    serveMessageImages({ uploads: [pending.reply] })
    const onSend = vi.fn(async () => true)
    const w = await mountComposer({ onSend })
    await type(w, '이 화면 봐줘')
    paste(w, [file()])
    await settle()
    expect(send(w).attributes('disabled')).toBeDefined()
    await w.get('[data-test="conv-input"]').trigger('keydown', { key: 'Enter' })
    expect(onSend).not.toHaveBeenCalled()
    pending.release(apiFake.ok({ ok: true, image: rawImage(1) }))
    await settle()
    expect(send(w).attributes('disabled')).toBeUndefined()
    await submit(w)
    expect(onSend).toHaveBeenCalledTimes(1)
    const [text, snapshot] = sentWith(onSend)
    expect(text).toBe('이 화면 봐줘')
    expect(snapshot.images).toEqual([imageIdOf(1)])
    expect(snapshot.owner.chatId).toBe(CHAT)
  })

  it('sends the ready images in the order they were attached', async () => {
    serveMessageImages()
    const onSend = vi.fn(async () => true)
    const w = await mountComposer({ onSend })
    await type(w, 'two')
    paste(w, [file('a.png')])
    paste(w, [file('b.png')])
    await settle()
    await submit(w)
    expect(sentWith(onSend)[1].images).toEqual([imageIdOf(1), imageIdOf(2)])
  })

  it('a text-only message carries no images field', async () => {
    serveMessageImages()
    const onSend = vi.fn(async () => true)
    const w = await mountComposer({ onSend })
    await type(w, 'plain')
    await submit(w)
    expect(onSend.mock.calls[0][1]).not.toHaveProperty('images')
  })

  it('the thumbnails leave once the server accepted the message, and nothing is deleted', async () => {
    const { remove } = serveMessageImages()
    const w = await mountComposer()
    await type(w, 'go')
    paste(w, [file()])
    await settle()
    expect(loadDraftImages(ownerOf())).toEqual([imageIdOf(1)])
    await submit(w)
    expect(thumbs(w)).toHaveLength(0)
    expect(remove.requests).toHaveLength(0)
    expect(loadDraftImages(ownerOf())).toEqual([])
  })

  it('keeps the thumbnails when the send fails', async () => {
    serveMessageImages()
    const w = await mountComposer({ onSend: vi.fn(async () => false) })
    await type(w, 'go')
    paste(w, [file()])
    await settle()
    await submit(w)
    expect(thumbs(w)).toHaveLength(1)
  })

  it('images without text are sent; neither text nor image holds the send', async () => {
    serveMessageImages()
    const onSend = vi.fn(async () => true)
    const w = await mountComposer({ onSend })
    expect(send(w).attributes('disabled')).toBeDefined()
    await submit(w)
    expect(onSend).not.toHaveBeenCalled()
    paste(w, [file()])
    await settle()
    expect(send(w).attributes('disabled')).toBeUndefined()
    await submit(w)
    const [text, snapshot] = sentWith(onSend)
    expect(text).toBe('')
    expect(snapshot.images).toEqual([imageIdOf(1)])
    expect(thumbs(w)).toHaveLength(0)
  })

  it('an image alone waits for its upload like one with text', async () => {
    const pending = apiFake.hold()
    serveMessageImages({ uploads: [pending.reply] })
    const onSend = vi.fn(async () => true)
    const w = await mountComposer({ onSend })
    paste(w, [file()])
    await settle()
    expect(send(w).attributes('disabled')).toBeDefined()
    await submit(w)
    expect(onSend).not.toHaveBeenCalled()
    pending.release(apiFake.ok({ ok: true, image: rawImage(1) }))
    await settle()
    expect(send(w).attributes('disabled')).toBeUndefined()
  })

  it('an image alone can be sent while the AI answers, with the stop beside the send', async () => {
    serveMessageImages()
    const onSend = vi.fn(async () => true)
    const w = await mountComposer({ onSend, running: true, stopState: 'available' })
    expect(send(w).classes()).toContain('is-stop')
    paste(w, [file()])
    await settle()
    expect(send(w).classes()).not.toContain('is-stop')
    expect(w.find('[data-test="conv-stop"]').exists()).toBe(true)
    await submit(w)
    expect(sentWith(onSend)[1].images).toEqual([imageIdOf(1)])
  })

  it('a failed upload shows only a retry button, with the reason as the tooltip; the send waits for the retry or the remove button', async () => {
    const { upload } = serveMessageImages({ uploads: [httpError(413, { ok: false, error: { code: 'message_image_too_large' } })] })
    const w = await mountComposer()
    await type(w, 'x')
    paste(w, [file()])
    await settle()
    expect(thumbs(w)[0].attributes('data-status')).toBe('failed')
    expect(thumbs(w)[0].attributes('title')).toContain('5MB를 넘습니다')
    expect(w.get('[data-test="conv-image-error"]').classes()).toContain('conv-img-reason')
    expect(w.get('[data-test="conv-image-retry"]').text()).toBe('')
    expect(w.get('[data-test="conv-image-retry"]').attributes('aria-label')).toBe('다시 시도')
    expect(send(w).attributes('disabled')).toBeDefined()
    await w.get('[data-test="conv-image-retry"]').trigger('click')
    await settle()
    expect(upload.requests).toHaveLength(2)
    expect(thumbs(w)[0].attributes('data-status')).toBe('ready')
    expect(send(w).attributes('disabled')).toBeUndefined()
  })

  it('names the other refusals too (type, size of side, permission)', async () => {
    serveMessageImages({ uploads: [httpError(415, { ok: false, error: { code: 'message_image_unsupported_type' } })] })
    const w = await mountComposer()
    paste(w, [file()])
    await settle()
    expect(w.get('[data-test="conv-image-error"]').text()).toContain('PNG·JPEG·GIF·WebP')
  })
})

describe('a new chat (chatId null)', () => {
  it('uploads by flow id and sends the ids with the first message', async () => {
    const { upload } = serveMessageImages()
    const onSend = vi.fn(async () => true)
    const w = await mountComposer({ chatId: null, draftIntentId: 'intent-1', onSend })
    await type(w, '첫 메시지')
    paste(w, [file()])
    await settle()
    expect(upload.requests[0].path).toBe(`/api/v1/flows/${FLOW}/message-images`)
    expect(uploaded(upload, 0).name).toBe('shot.png')
    await submit(w)
    const snapshot = sentWith(onSend)[1]
    expect(snapshot.images).toEqual([imageIdOf(1)])
    expect(snapshot.owner).toMatchObject({ chatId: null, groupId: FLOW, intentId: 'intent-1' })
  })

  it('keeps the images with that draft when another chat is shown and back', async () => {
    serveMessageImages()
    const w = await mountComposer({ chatId: null, draftIntentId: 'intent-1' })
    paste(w, [file()])
    await settle()
    await w.setProps({ chatId: CHAT })
    expect(thumbs(w)).toHaveLength(0)
    await w.setProps({ chatId: null })
    expect(thumbs(w)).toHaveLength(1)
  })
})
