import type { VueWrapper } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import TimelineMessage from '@/features/conversation/TimelineMessage.vue'
import { attachNativeMenuBlock } from '@/features/designer/contextMenu/entry'
import { downloadCapture } from '@testkit/browser/downloadCapture'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake, type ReplyInput } from '@testkit/network/apiFake'
import { notFound } from '@testkit/network/httpErrors'
import { settle } from '@testkit/time/settle'
import type { ConversationTurn, TurnImage } from '@/features/conversation/types'

// A message shows its images as a thumbnail row; one opens the original large (modal, Esc closes). The bytes come
// through the signed-in session and are shown from blob addresses.
const CONTENT = 'GET /api/v1/flows/p.m.0001/message-images/:image/content'
const contentPath = (image: TurnImage) => `/api/v1/flows/p.m.0001/message-images/${image.imageId}/content`

const image = (n: number): TurnImage => ({
  imageId: `img_${String(n).padStart(32, '0')}`, mediaType: 'image/png', size: 100, width: 40, height: 30,
  url: `/flowgate/api/v1/flows/p.m.0001/message-images/img_${String(n).padStart(32, '0')}/content`,
})
const turn = (speaker: 'user' | 'ai', images?: TurnImage[]): ConversationTurn => ({
  seq: 3, speaker, body: '이 화면 봐줘', createdAt: '2026-11-17T09:00:00Z', ...(images ? { images } : {}),
})

/** Answers every image content read with a small PNG, or with the given replies one after another. */
function serveImages(...replies: ReplyInput[]) {
  downloadCapture()
  apiFake.on(CONTENT, ...(replies.length ? replies : [apiFake.ok(new Blob(['x'], { type: 'image/png' }))]))
}

async function mountMessage(t: ConversationTurn) {
  return (await mountApp(TimelineMessage, { props: { turn: t, pending: false, failed: false } })).wrapper
}

const thumbs = (w: VueWrapper) => w.findAll('[data-test="tl-image"]')
const viewer = () => document.body.querySelector('[data-test="tl-image-viewer"]')
const byTest = (name: string) => document.body.querySelector(`[data-test="${name}"]`)
/** A mouse press from one element to another, as the browser reports it: the click goes to their common ancestor. */
function press(from: Element, to: Element = from) {
  from.dispatchEvent(new MouseEvent('pointerdown', { bubbles: true }))
  to.dispatchEvent(new MouseEvent('pointerup', { bubbles: true }))
  const target = from.contains(to) ? from : to.contains(from) ? to : from.parentElement!
  target.dispatchEvent(new MouseEvent('click', { bubbles: true }))
}

describe('message thumbnails', () => {
  it('shows one thumbnail per image under the text, fetched with the session and shown from blob addresses', async () => {
    serveImages()
    const w = await mountMessage(turn('user', [image(1), image(2)]))
    await settle()
    expect(thumbs(w)).toHaveLength(2)
    expect(apiFake.requests.map((r) => r.path)).toEqual([contentPath(image(1)), contentPath(image(2))])
    const srcs = w.findAll('img.tl-img-pic').map((img) => img.attributes('src'))
    expect(srcs).toEqual(['blob:http://localhost/1', 'blob:http://localhost/2'])
    // The content address (and any token) is never the picture's own address.
    for (const src of srcs) expect(src).not.toContain('/api/v1')
    expect(w.find('.tl-text').text()).toBe('이 화면 봐줘')
  })

  it('shows images on an AI message too, and nothing on a text message', async () => {
    serveImages()
    expect(thumbs(await mountMessage(turn('ai', [image(1)])))).toHaveLength(1)
    expect((await mountMessage(turn('user'))).find('[data-test="tl-images"]').exists()).toBe(false)
    expect((await mountMessage(turn('user', []))).find('[data-test="tl-images"]').exists()).toBe(false)
  })

  it('a thumbnail that could not be loaded says so and is tried again when pressed', async () => {
    serveImages(notFound(), apiFake.ok(new Blob(['x'], { type: 'image/png' })))
    const w = await mountMessage(turn('user', [image(1)]))
    await settle()
    expect(thumbs(w)[0].attributes('data-state')).toBe('failed')
    expect(w.get('[data-test="tl-image-failed"]').text()).toBe('불러오지 못했습니다')
    await thumbs(w)[0].trigger('click')
    await settle()
    expect(apiFake.requests).toHaveLength(2)
    expect(thumbs(w)[0].attributes('data-state')).toBe('ready')
    expect(viewer()).toBeNull()
  })
})

describe('original view', () => {
  it('offers the displayed original for download and follows image navigation', async () => {
    serveImages()
    const second = { ...image(2), mediaType: 'image/jpeg' }
    const w = await mountMessage(turn('user', [image(1), second]))
    await settle()
    await thumbs(w)[0].trigger('click')
    await settle()
    const download = () => byTest('tl-image-download') as HTMLAnchorElement
    expect(download().getAttribute('href')).toBe('blob:http://localhost/1')
    expect(download().download).toBe(`${image(1).imageId}.png`)
    expect(download().getAttribute('aria-label')).toBe('이미지 다운로드')
    ;(byTest('tl-image-next') as HTMLElement).click()
    await settle()
    expect(download().getAttribute('href')).toBe('blob:http://localhost/2')
    expect(download().download).toBe(`${second.imageId}.jpg`)
    expect(apiFake.requests).toHaveLength(2)
  })

  it('keeps native image saving available with the Designer context menu block installed', async () => {
    serveImages()
    const detach = attachNativeMenuBlock(document)
    try {
      const w = await mountMessage(turn('user', [image(1)]))
      await settle()
      const thumbEvent = new MouseEvent('contextmenu', { bubbles: true, cancelable: true })
      w.get('img.tl-img-pic').element.dispatchEvent(thumbEvent)
      expect(thumbEvent.defaultPrevented).toBe(false)
      await thumbs(w)[0].trigger('click')
      await settle()
      const fullEvent = new MouseEvent('contextmenu', { bubbles: true, cancelable: true })
      byTest('tl-image-full')!.dispatchEvent(fullEvent)
      expect(fullEvent.defaultPrevented).toBe(false)
      expect(viewer()).not.toBeNull()
      const backdropEvent = new MouseEvent('contextmenu', { bubbles: true, cancelable: true })
      viewer()!.dispatchEvent(backdropEvent)
      expect(backdropEvent.defaultPrevented).toBe(true)
    } finally {
      detach()
    }
  })

  it('opens the original large on press and closes with Esc', async () => {
    serveImages()
    const w = await mountMessage(turn('user', [image(1)]))
    await settle()
    expect(viewer()).toBeNull()
    await thumbs(w)[0].trigger('click')
    await settle()
    const dialog = viewer()
    expect(dialog).not.toBeNull()
    expect(dialog?.getAttribute('role')).toBe('dialog')
    expect(dialog?.getAttribute('aria-modal')).toBe('true')
    expect(dialog?.querySelector('[data-test="tl-image-full"]')?.getAttribute('src')).toBe('blob:http://localhost/1')
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    await settle()
    expect(viewer()).toBeNull()
  })

  it('closes with the ✕ and with a press on the backdrop, not on the picture', async () => {
    serveImages()
    const w = await mountMessage(turn('user', [image(1)]))
    await settle()
    await thumbs(w)[0].trigger('click')
    await settle()
    ;(byTest('tl-image-close') as HTMLElement).click()
    await settle()
    expect(viewer()).toBeNull()
    await thumbs(w)[0].trigger('click')
    await settle()
    press(byTest('tl-image-full')!)
    await settle()
    expect(viewer()).not.toBeNull()
    press(viewer()!)
    await settle()
    expect(viewer()).toBeNull()
  })

  it('stays open when a drag crosses between the picture and the backdrop', async () => {
    serveImages()
    const w = await mountMessage(turn('user', [image(1)]))
    await settle()
    await thumbs(w)[0].trigger('click')
    await settle()
    press(byTest('tl-image-full')!, viewer()!)
    await settle()
    expect(viewer()).not.toBeNull()
    press(viewer()!, byTest('tl-image-full')!)
    await settle()
    expect(viewer()).not.toBeNull()
    press(viewer()!)
    await settle()
    expect(viewer()).toBeNull()
  })

  it('steps between the images of the message', async () => {
    serveImages()
    const w = await mountMessage(turn('user', [image(1), image(2)]))
    await settle()
    await thumbs(w)[1].trigger('click')
    await settle()
    expect(byTest('tl-image-full')?.getAttribute('src')).toBe('blob:http://localhost/2')
    ;(byTest('tl-image-next') as HTMLElement).click()
    await settle()
    expect(byTest('tl-image-full')?.getAttribute('src')).toBe('blob:http://localhost/1')
  })

  it('does not offer stepping for a single image', async () => {
    serveImages()
    const w = await mountMessage(turn('user', [image(1)]))
    await settle()
    await thumbs(w)[0].trigger('click')
    await settle()
    expect(byTest('tl-image-next')).toBeNull()
  })
})
