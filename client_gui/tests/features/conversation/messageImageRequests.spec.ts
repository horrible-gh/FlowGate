import { describe, expect, it } from 'vitest'
import {
  ConversationRequestError,
  deleteMessageImage,
  fetchMessageImageBlob,
  fetchProviders,
  messageImageRequestPath,
  messageImageUrl,
  postTurn,
  toTurn,
  uploadMessageImage,
} from '@/features/conversation/api'
import { imageErrorKey } from '@/features/conversation/messageImages'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'

// The screen's image calls: upload by flow id, delete, authenticated content, the `images` field of a turn, and
// `accepts_images` of a provider.
const CHAT = 'p.m.0001.0002-CH'
const IMG = { image_id: `img_${'a'.repeat(32)}`, media_type: 'image/png', size: 12, width: 30, height: 20, url: `/flowgate/api/v1/flows/p.m.0001/message-images/img_${'a'.repeat(32)}/content` }
const UPLOAD = 'POST /api/v1/flows/p.m.0001/message-images'

describe('message image requests', () => {
  it('uploads one multipart `file` to the flow (group id), not to a chat', async () => {
    const upload = apiFake.on(UPLOAD, apiFake.ok({ ok: true, image: IMG }))
    const blob = new Blob([new Uint8Array([1, 2, 3])], { type: 'image/png' })
    const image = await uploadMessageImage('p.m.0001', blob, 'shot.png')
    expect(upload.requests).toHaveLength(1)
    const [request] = upload.requests
    expect(request.path).toBe('/api/v1/flows/p.m.0001/message-images')
    const file = (request.body as { file: unknown }).file
    expect(file).toBeInstanceOf(Blob)
    expect((file as File).name).toBe('shot.png')
    expect(image).toEqual({ imageId: IMG.image_id, mediaType: 'image/png', size: 12, width: 30, height: 20, url: IMG.url })
  })

  it('does not use the document attachment API', async () => {
    apiFake.on(UPLOAD, apiFake.ok({ image: IMG }))
    await uploadMessageImage('p.m.0001', new Blob(['x']), 'a.png')
    expect(apiFake.requests[0].path).not.toContain('attachments')
  })

  it('maps a refusal to the code and status the composer reads', async () => {
    apiFake.on(UPLOAD, httpError(413, { ok: false, error: { code: 'message_image_too_large' } }))
    const failure = await uploadMessageImage('p.m.0001', new Blob(['x']), 'a.png').catch((e) => e)
    expect(failure).toBeInstanceOf(ConversationRequestError)
    expect(failure).toMatchObject({ status: 413, code: 'message_image_too_large' })
    expect(imageErrorKey(failure)).toBe('too_large')
  })

  it.each([
    [415, 'message_image_unsupported_type', 'unsupported'],
    [422, 'message_image_too_large_dimension', 'dimension'],
    [409, 'message_image_flow_disposed', 'disposed'],
    [403, 'message_image_forbidden', 'forbidden'],
    [null, null, 'failed'],
    [500, null, 'failed'],
  ])('reads %s %s as %s', (status, code, key) => {
    expect(imageErrorKey(new ConversationRequestError('', status as number | null, code as string | null))).toBe(key)
  })

  it('deletes a temp image by flow and image id', async () => {
    apiFake.on('DELETE /api/v1/flows/p.m.0001/message-images/:image', apiFake.ok({ ok: true }))
    await deleteMessageImage('p.m.0001', IMG.image_id)
    expect(apiFake.sequence()).toEqual([`DELETE /api/v1/flows/p.m.0001/message-images/${IMG.image_id}`])
  })

  it('reads the bytes through the session request, from the part of the url from /api/v1 on, with no token in it', async () => {
    const blob = new Blob(['x'], { type: 'image/png' })
    apiFake.on('GET /api/v1/flows/p.m.0001/message-images/:image/content', apiFake.ok(blob))
    expect(await fetchMessageImageBlob(IMG.url)).toBe(blob)
    const path = apiFake.requests[0].path
    expect(path).toBe(`/api/v1/flows/p.m.0001/message-images/${IMG.image_id}/content`)
    expect(path).not.toMatch(/token|access|auth/i)
    expect(messageImageRequestPath(IMG.url)).toBe(path)
    expect(messageImageUrl('p.m.0001', IMG.image_id)).toBe(path)
  })
})

describe('turn wire', () => {
  it('lists the images of a turn (metadata only) and leaves the field off a text turn', () => {
    expect(toTurn({ seq: 3, speaker: 'user', body: 'look', images: [IMG] }).images).toEqual([
      { imageId: IMG.image_id, mediaType: 'image/png', size: 12, width: 30, height: 20, url: IMG.url },
    ])
    expect(toTurn({ seq: 4, speaker: 'user', body: 'text', images: [] })).not.toHaveProperty('images')
    expect(toTurn({ seq: 5, speaker: 'user', body: 'old server' })).not.toHaveProperty('images')
    // An entry without an id or an address cannot be shown.
    expect(toTurn({ seq: 6, speaker: 'user', body: 'x', images: [{ media_type: 'image/png' }, IMG] }).images).toHaveLength(1)
  })

  it('posts `images: [image_id…]` with the turn, never bytes, and nothing when there are none', async () => {
    const post = apiFake.on(`POST /api/v1/documents/${CHAT}/conversation/turn`, apiFake.ok({ turn: { seq: 1, speaker: 'user', body: 'look' }, head_seq: 1 }))
    await postTurn(CHAT, { body: 'look', idempotencyKey: 'sess_aaaaaaaa', basedOnSeq: 0, images: [IMG.image_id] })
    expect(post.requests[0].body).toEqual({ body: 'look', idempotency_key: 'sess_aaaaaaaa', based_on_seq: 0, images: [IMG.image_id] })
    await postTurn(CHAT, { body: 'plain', idempotencyKey: 'sess_bbbbbbbb', basedOnSeq: 1 })
    expect(post.requests[1].body).not.toHaveProperty('images')
  })

  it('reads `accepts_images` of a provider; absent stays unknown', async () => {
    apiFake.on('GET /api/v1/ai-invoke/providers', apiFake.ok({ providers: [
      { id: 'a', name: 'Claude', accepts_images: true },
      { id: 'b', name: 'Codex', accepts_images: false },
      { id: 'c', name: 'Old' },
    ], default_provider_id: 'a' }))
    const list = await fetchProviders('p')
    expect(list.providers).toEqual([
      { id: 'a', name: 'Claude', acceptsImages: true },
      { id: 'b', name: 'Codex', acceptsImages: false },
      { id: 'c', name: 'Old' },
    ])
  })
})
