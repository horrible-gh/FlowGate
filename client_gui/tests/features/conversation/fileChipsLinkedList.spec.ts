// the files an answer links, listed once more under it with [미리보기] (inline, text or image
// only), [다운로드] (the original) and, from two files up, [모두 받기(ZIP)]. The name goes to the attachment window.
import { DOMWrapper, type VueWrapper } from '@vue/test-utils'
import { beforeEach, describe, expect, it } from 'vitest'
import { downloadCapture, type DownloadCapture } from '@testkit/browser/downloadCapture'
import { apiFake } from '@testkit/network/apiFake'
import { forbidden, notFound } from '@testkit/network/httpErrors'
import { settle } from '@testkit/time/settle'
import {
  FLOW, KEY_GONE, KEY_MD, KEY_NEW, KEY_OLD, KEY_PNG, available, deleted, fetchedPaths, flowFile, focusLog, mountMessage, replaced, serveFlowFiles, turnOf,
} from '@testkit/seed/features/conversation/fileChipFixture'
import { linkedFilesOf } from '@/features/conversation/attachmentLinks'

const BODY = `[a](fg-attachment:${KEY_MD}) [b](fg-attachment:${KEY_PNG}) [a 다시](fg-attachment:${KEY_MD}) [c](fg-attachment:${KEY_OLD}) [d](fg-attachment:${KEY_GONE})`
const LINKS = [available(KEY_MD, 'report.md', 8601), available(KEY_PNG, 'shot.png', 41 * 1024), deleted(KEY_OLD, 'old_draft.md'), replaced(KEY_GONE, 'spec.md', 2048, KEY_NEW)]
const files = (wrapper: VueWrapper) => wrapper.findAll('[data-test="tl-linked-file"]')
let capture: DownloadCapture

beforeEach(() => {
  serveFlowFiles()
  capture = downloadCapture()
})

describe('the linked files under an answer', () => {
  it('lists each existing file once (a replaced link as the file there now), not the deleted one', async () => {
    expect(linkedFilesOf(LINKS)).toEqual([
      { key: KEY_MD, name: 'report.md', size: 8601, replaced: false },
      { key: KEY_PNG, name: 'shot.png', size: 41 * 1024, replaced: false },
      { key: KEY_NEW, name: 'spec.md', size: 2048, replaced: true },
    ])
    expect(linkedFilesOf(undefined)).toEqual([])
    const wrapper = await mountMessage(turnOf('ai', BODY, LINKS))
    expect(wrapper.get('[data-test="tl-linked-count"]').text()).toBe('이 답변에 링크된 파일 3개')
    expect(files(wrapper).map((file) => file.attributes('data-attachment-key'))).toEqual([KEY_MD, KEY_PNG, KEY_NEW])
    expect(files(wrapper).map((file) => file.get('[data-test="tl-linked-name"]').text())).toEqual(['report.md', 'shot.png', 'spec.md'])
    expect(files(wrapper)[0].get('[data-test="tl-linked-size"]').text()).toBe('8.4 KB')
    expect(files(wrapper)[2].get('[data-test="tl-linked-replaced"]').text()).toBe('변경됨')
    for (const [i, file] of files(wrapper).entries()) {
      expect(file.get('[data-test="tl-linked-preview"]').text()).toBe('미리보기')
      // Icon only: no visible word, the name stays in the accessible label and the tooltip.
      const download = file.get('[data-test="tl-linked-download"]')
      expect(download.text()).toBe('⬇')
      const label = `${['report.md', 'shot.png', 'spec.md'][i]} 다운로드`
      expect(download.attributes('aria-label')).toBe(label)
      expect(download.attributes('title')).toBe(label)
    }
  })

  it('offers the ZIP download from two files up and sends the listed keys', async () => {
    const one = await mountMessage(turnOf('ai', `[a](fg-attachment:${KEY_MD})`, [available(KEY_MD, 'report.md', 1)]))
    expect(one.get('[data-test="tl-linked-count"]').text()).toBe('이 답변에 링크된 파일 1개')
    expect(one.find('[data-test="tl-linked-zip"]').exists()).toBe(false)

    const wrapper = await mountMessage(turnOf('ai', BODY, LINKS))
    expect(wrapper.get('[data-test="tl-linked-zip"]').text()).toBe('모두 받기(ZIP)')
    await wrapper.get('[data-test="tl-linked-zip"]').trigger('click')
    await settle(3)
    const posts = apiFake.requests.filter((request) => request.method === 'POST')
    expect(posts.map((request) => request.path)).toEqual([`/api/v1/flows/${FLOW}/attachments-zip`])
    expect(posts[0].body).toEqual({ keys: [KEY_MD, KEY_PNG, KEY_NEW] })
    expect(capture.downloads.map((d) => d.filename)).toEqual([`${FLOW}_attachments.zip`])
  })

  it('download button downloads that file and reports a failure', async () => {
    const wrapper = await mountMessage(turnOf('ai', BODY, LINKS))
    await files(wrapper)[2].get('[data-test="tl-linked-download"]').trigger('click')
    await settle(3)
    expect(fetchedPaths()).toEqual([flowFile(KEY_NEW)])
    expect(capture.downloads.map((d) => d.filename)).toEqual(['spec.md'])
    apiFake.on('GET /api/v1/flows/:id/attachments/:key', notFound())
    await files(wrapper)[0].get('[data-test="tl-linked-download"]').trigger('click')
    await settle(3)
    expect(wrapper.get('[data-test="tl-linked-error"]').text()).toBe('파일을 받지 못했습니다. 잠시 뒤 다시 시도해 주세요.')
    apiFake.on('POST /api/v1/flows/:id/attachments-zip', forbidden())
    await wrapper.get('[data-test="tl-linked-zip"]').trigger('click')
    await settle(3)
    expect(wrapper.get('[data-test="tl-linked-error"]').exists()).toBe(true)
    expect(capture.downloads).toHaveLength(1)
  })

  it('preview button shows a text file as text (never as HTML), an image as an image, and closes again', async () => {
    const wrapper = await mountMessage(turnOf('ai', BODY, LINKS))
    await files(wrapper)[0].get('[data-test="tl-linked-preview"]').trigger('click')
    await settle(3)
    expect(fetchedPaths()).toEqual([flowFile(KEY_MD)])
    const text = wrapper.get('[data-test="tl-linked-preview-text"]')
    expect(text.text()).toBe('# 설계\n<b>본문</b>')
    expect(text.find('b').exists()).toBe(false)
    expect(capture.downloads).toHaveLength(0)
    expect(files(wrapper)[0].get('[data-test="tl-linked-preview"]').text()).toBe('미리보기 닫기')

    // another file: the first preview closes (one at a time).
    await files(wrapper)[1].get('[data-test="tl-linked-preview"]').trigger('click')
    await settle(3)
    expect(wrapper.find('[data-test="tl-linked-preview-text"]').exists()).toBe(false)
    expect(wrapper.get('[data-test="tl-linked-preview-image"]').attributes('src')).toMatch(/^blob:/)

    await files(wrapper)[1].get('[data-test="tl-linked-preview"]').trigger('click')
    expect(wrapper.find('[data-test="tl-linked-preview-body"]').exists()).toBe(false)
  })

  it('opens a previewed image large with zoom, and returns to the preview when it closes', async () => {
    const page = new DOMWrapper(document.body)
    const wrapper = await mountMessage(turnOf('ai', BODY, LINKS))
    await files(wrapper)[1].get('[data-test="tl-linked-preview"]').trigger('click')
    await settle(3)
    const small = wrapper.get('[data-test="tl-linked-preview-image"]')
    const enlarge = wrapper.get<HTMLButtonElement>('[data-test="preview-image-enlarge"]')
    expect(enlarge.attributes('aria-label')).toBe('shot.png 크게 보기')
    expect(page.find('[data-test="tl-image-viewer"]').exists()).toBe(false)

    enlarge.element.focus()
    await enlarge.trigger('click')
    await settle(3)
    expect(page.get('[data-test="tl-image-full"]').attributes('src')).toBe(small.attributes('src'))
    expect(page.get('[data-test="tl-image-download"]').attributes('download')).toBe('shot.png')
    await page.get('[data-test="tl-image-viewer"]').trigger('wheel', { deltaY: -400 })
    expect(page.get('[data-test="tl-image-full"]').classes()).toContain('tl-imgview-pic--zoomed')

    await page.get('[data-test="tl-image-close"]').trigger('click')
    await settle(3)
    expect(page.find('[data-test="tl-image-viewer"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="tl-linked-preview-image"]').exists()).toBe(true)
    expect(document.activeElement).toBe(enlarge.element)
  })

  it('says a file cannot be previewed without fetching it, and reports a failed read', async () => {
    const wrapper = await mountMessage(turnOf('ai', `[z](fg-attachment:${KEY_MD}) [m](fg-attachment:${KEY_PNG})`, [available(KEY_MD, 'bundle.zip', 100), available(KEY_PNG, 'notes.md', 10)]))
    await files(wrapper)[0].get('[data-test="tl-linked-preview"]').trigger('click')
    await settle(3)
    expect(wrapper.get('[data-test="tl-linked-preview-none"]').text()).toBe('미리 볼 수 없는 파일입니다. 다운로드해서 확인해 주세요.')
    expect(fetchedPaths()).toEqual([])
    apiFake.on('GET /api/v1/flows/:id/attachments/:key', notFound())
    await files(wrapper)[1].get('[data-test="tl-linked-preview"]').trigger('click')
    await settle(3)
    expect(wrapper.get('[data-test="tl-linked-preview-body"]').text()).toBe('미리보기를 불러오지 못했습니다.')
  })

  it('the name in the list goes to the attachment window too', async () => {
    const wrapper = await mountMessage(turnOf('ai', BODY, LINKS))
    await files(wrapper)[2].get('[data-test="tl-linked-name"]').trigger('click')
    await settle(3)
    expect(focusLog.calls).toEqual([[FLOW, KEY_NEW]])
    focusLog.answer = false
    await files(wrapper)[0].get('[data-test="tl-linked-name"]').trigger('click')
    await settle(3)
    expect(wrapper.get('[data-test="tl-linked-error"]').text()).toBe('첨부파일 창에서 이 파일을 찾지 못했습니다.')
  })
})
