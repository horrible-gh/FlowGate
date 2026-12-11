import { describe, expect, it, vi } from 'vitest'
import { fittedSize, prepareImage, type ImageSize } from '@/features/conversation/imageResize'
import { MAX_IMAGE_DIMENSION } from '@/features/conversation/messageImages'

// Shrinking before upload: the long side is brought to 1568px, PNG stays PNG and everything else becomes WebP.
const png = (name = 'a.png') => new File([new Uint8Array([1, 2, 3])], name, { type: 'image/png' })
const jpg = (name = 'a.jpg') => new File([new Uint8Array([1, 2, 3])], name, { type: 'image/jpeg' })

/** The browser work `prepareImage` is handed: a decoder that answers `size` (or fails) and an encoder that answers `out`. */
function browserWork(size: ImageSize | Error, out: Blob = new Blob([])) {
  const measure = vi.fn(async (_file: Blob): Promise<ImageSize> => {
    if (size instanceof Error) throw size
    return size
  })
  const resize = vi.fn(async (_file: Blob, _target: ImageSize): Promise<Blob> => out)
  return { measure, resize }
}

describe('shrinking before upload (long side over 1568px)', () => {
  it('keeps the original bytes while the long side fits (the limit itself fits)', async () => {
    const work = browserWork({ width: MAX_IMAGE_DIMENSION, height: 900 })
    const file = png()
    const prepared = await prepareImage(file, work)
    expect(work.resize).not.toHaveBeenCalled()
    expect(prepared).toEqual({ blob: file, filename: 'a.png', resized: false })
  })

  it('scales a larger image to fit and keeps PNG as PNG', async () => {
    const out = new Blob(['p'], { type: 'image/png' })
    const work = browserWork({ width: 3136, height: 1000 }, out)
    const prepared = await prepareImage(png('shot.png'), work)
    expect(work.resize).toHaveBeenCalledTimes(1)
    expect(work.resize.mock.calls[0][1]).toEqual({ width: 1568, height: 500 })
    expect(prepared).toEqual({ blob: out, filename: 'shot.png', resized: true })
  })

  it('exports every other format as WebP', async () => {
    const out = new Blob(['w'], { type: 'image/webp' })
    const work = browserWork({ width: 1000, height: 4000 }, out)
    const prepared = await prepareImage(jpg('photo.jpeg'), work)
    expect(work.resize.mock.calls[0][1]).toEqual({ width: 392, height: 1568 })
    expect(prepared.filename).toBe('photo.webp')
    expect(prepared.blob.type).toBe('image/webp')
  })

  it('fitted size never goes over the limit or below one pixel', () => {
    expect(fittedSize({ width: 1568, height: 1568 })).toEqual({ width: 1568, height: 1568 })
    expect(fittedSize({ width: 100000, height: 10 })).toEqual({ width: 1568, height: 1 })
  })

  it('an image the browser cannot decode is rejected, not uploaded as it is', async () => {
    const work = browserWork(new Error('decode_failed'))
    await expect(prepareImage(png(), work)).rejects.toThrow('decode_failed')
  })
})
