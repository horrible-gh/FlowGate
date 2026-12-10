// v02test.0074 card "6-화면": an AI answer draws its `fg-attachment` links as file chips (icon, the file's current name,
// size and ⬇). ⬇ downloads the original without opening the attachment window; the name asks the container to show the
// file's row; a deleted file is struck through with no button; a replaced one uses the file that is there now.
import type { VueWrapper } from '@vue/test-utils'
import { beforeEach, describe, expect, it } from 'vitest'
import { downloadCapture, type DownloadCapture } from '@testkit/browser/downloadCapture'
import { apiFake } from '@testkit/network/apiFake'
import { notFound } from '@testkit/network/httpErrors'
import { settle } from '@testkit/time/settle'
import {
  FLOW, KEY_GONE, KEY_MD, KEY_NEW, KEY_OLD, KEY_PNG, available, deleted, fetchedPaths, flowFile, focusLog, mountMessage, replaced, serveFlowFiles, turnOf,
} from '@testkit/seed/features/conversation/fileChipFixture'

const BODY = `설계는 [attachment_renewal_45_R.md](fg-attachment:${KEY_MD})에 있고 화면은 [shot.png](fg-attachment:${KEY_PNG}) 입니다.`
const chips = (wrapper: VueWrapper) => wrapper.findAll('[data-test="tl-file-chip"]')
let capture: DownloadCapture

beforeEach(() => {
  serveFlowFiles()
  capture = downloadCapture()
})

describe('an AI answer draws fg-attachment links as file chips', () => {
  it('shows icon, the current name, the size and the download button for a file that is there', async () => {
    const wrapper = await mountMessage(turnOf('ai', BODY, [available(KEY_MD, 'report.md', 8601), available(KEY_PNG, 'shot.png', 41 * 1024)]))
    const [md, png] = chips(wrapper)
    expect(chips(wrapper)).toHaveLength(2)
    expect(md.attributes('data-status')).toBe('available')
    expect(md.attributes('data-attachment-key')).toBe(KEY_MD)
    // the server's current name, not the text the AI wrote.
    expect(md.get('[data-test="tl-file-chip-name"]').text()).toBe('report.md')
    expect(md.get('[data-test="tl-file-chip-size"]').text()).toBe('8.4 KB')
    expect(md.get('[data-test="tl-file-chip-download"]').attributes('aria-label')).toBe('report.md 다운로드')
    expect(md.find('[data-test="tl-file-chip-tag"]').exists()).toBe(false)
    expect(md.get('.tl-fchip-ico').text()).toBe('📄')
    expect(png.get('.tl-fchip-ico').text()).toBe('🖼')
    expect(png.get('[data-test="tl-file-chip-size"]').text()).toBe('41.0 KB')
    // the sentence around the chips is still there, in order.
    expect(wrapper.get('[data-test="tl-md"]').text()).toMatch(/^설계는.*report\.md.*에 있고 화면은.*shot\.png.*입니다\.$/s)
  })

  it('is never an ordinary link and never leaves the address in the page', async () => {
    const wrapper = await mountMessage(turnOf('ai', `${BODY}\n\n[문서](https://example.com/doc)`, [available(KEY_MD, 'report.md', 1), available(KEY_PNG, 'shot.png', 1)]))
    const anchors = wrapper.findAll('[data-test="tl-md"] a')
    expect(anchors.map((a) => a.attributes('href'))).toEqual(['https://example.com/doc'])
    expect(wrapper.get('[data-test="tl-md"]').html()).not.toContain('fg-attachment:')
    expect(wrapper.get('[data-test="tl-md"]').text()).not.toContain('](')
  })

  it('escapes a file name that looks like HTML', async () => {
    const wrapper = await mountMessage(turnOf('ai', `[x](fg-attachment:${KEY_MD})`, [available(KEY_MD, '<img src=x onerror=1>.md', 5)]))
    expect(wrapper.find('[data-test="tl-md"] img').exists()).toBe(false)
    expect(chips(wrapper)[0].get('[data-test="tl-file-chip-name"]').text()).toBe('<img src=x onerror=1>.md')
    expect(chips(wrapper)[0].attributes('data-file-name')).toBe('<img src=x onerror=1>.md')
  })

  it('leaves a link written inside code as code', async () => {
    const wrapper = await mountMessage(turnOf('ai', ['형식:', '', '```', `[이름](fg-attachment:${KEY_MD})`, '```', '', `그리고 \`[a](fg-attachment:${KEY_MD})\``].join('\n'), []))
    expect(chips(wrapper)).toHaveLength(0)
    expect(wrapper.get('[data-test="tl-md"] pre code').text()).toContain(`[이름](fg-attachment:${KEY_MD})`)
    expect(wrapper.find('[data-test="tl-linked-files"]').exists()).toBe(false)
  })

  it('the download button downloads the original at once from the Flow attachment address and does not open the window', async () => {
    const wrapper = await mountMessage(turnOf('ai', BODY, [available(KEY_MD, 'report.md', 8601), available(KEY_PNG, 'shot.png', 1)]))
    await chips(wrapper)[0].get('[data-test="tl-file-chip-download"]').trigger('click')
    await settle(3)
    expect(fetchedPaths()).toEqual([flowFile(KEY_MD)])
    expect(capture.downloads.map((d) => d.filename)).toEqual(['report.md'])
    expect(focusLog.calls).toEqual([])
    expect(wrapper.find('[data-test="tl-file-error"]').exists()).toBe(false)
  })

  it('says so when the download fails', async () => {
    apiFake.on('GET /api/v1/flows/:id/attachments/:key', notFound())
    const wrapper = await mountMessage(turnOf('ai', BODY, [available(KEY_MD, 'report.md', 8601), available(KEY_PNG, 'shot.png', 1)]))
    await chips(wrapper)[1].get('[data-test="tl-file-chip-download"]').trigger('click')
    await settle(3)
    expect(capture.downloads).toHaveLength(0)
    expect(wrapper.get('[data-test="tl-file-error"]').text()).toBe('파일을 받지 못했습니다. 잠시 뒤 다시 시도해 주세요.')
  })

  it('the name asks the container to show that file in the attachment window, without downloading', async () => {
    const wrapper = await mountMessage(turnOf('ai', BODY, [available(KEY_MD, 'report.md', 8601), available(KEY_PNG, 'shot.png', 1)]))
    await chips(wrapper)[1].get('[data-test="tl-file-chip-name"]').trigger('click')
    await settle(3)
    expect(focusLog.calls).toEqual([[FLOW, KEY_PNG]])
    expect(fetchedPaths()).toEqual([])
    expect(wrapper.find('[data-test="tl-file-error"]').exists()).toBe(false)
  })

  it('says so when the attachment window cannot show the file', async () => {
    focusLog.answer = false
    const wrapper = await mountMessage(turnOf('ai', BODY, [available(KEY_MD, 'report.md', 8601), available(KEY_PNG, 'shot.png', 1)]))
    await chips(wrapper)[0].get('[data-test="tl-file-chip-name"]').trigger('click')
    await settle(3)
    expect(wrapper.get('[data-test="tl-file-error"]').text()).toBe('첨부파일 창에서 이 파일을 찾지 못했습니다.')
  })

  it('a deleted file: struck-through chip with a deleted tag and no button', async () => {
    const wrapper = await mountMessage(turnOf('ai', `예전 초안 [old_draft_R.md](fg-attachment:${KEY_OLD})은 없습니다.`, [deleted(KEY_OLD, null)]))
    const chip = chips(wrapper)[0]
    expect(chip.attributes('data-status')).toBe('deleted')
    expect(chip.classes()).toContain('tl-fchip--deleted')
    // the server could not tell the name: the text the AI wrote is kept.
    expect(chip.get('[data-test="tl-file-chip-name"]').text()).toBe('old_draft_R.md')
    expect(chip.get('[data-test="tl-file-chip-tag"]').text()).toBe('삭제됨')
    expect(chip.findAll('button')).toHaveLength(0)
    expect(chip.find('[data-test="tl-file-chip-size"]').exists()).toBe(false)
    await chip.get('[data-test="tl-file-chip-name"]').trigger('click')
    await settle(3)
    expect(focusLog.calls).toEqual([])
    expect(fetchedPaths()).toEqual([])
    // nothing to list either.
    expect(wrapper.find('[data-test="tl-linked-files"]').exists()).toBe(false)
  })

  it('a replaced file: replaced tag, and both download and the name use the file that is there now', async () => {
    const wrapper = await mountMessage(turnOf('ai', `[spec.md](fg-attachment:${KEY_GONE})`, [replaced(KEY_GONE, 'spec.md', 2048, KEY_NEW)]))
    const chip = chips(wrapper)[0]
    expect(chip.attributes('data-status')).toBe('replaced')
    expect(chip.get('[data-test="tl-file-chip-tag"]').text()).toBe('변경됨')
    expect(chip.get('[data-test="tl-file-chip-size"]').text()).toBe('2.0 KB')
    await chip.get('[data-test="tl-file-chip-download"]').trigger('click')
    await settle(3)
    expect(fetchedPaths()).toEqual([flowFile(KEY_NEW)])
    expect(capture.downloads.map((d) => d.filename)).toEqual(['spec.md'])
    await chip.get('[data-test="tl-file-chip-name"]').trigger('click')
    await settle(3)
    expect(focusLog.calls).toEqual([[FLOW, KEY_NEW]])
  })

  it('follows a later state of the same message (the file was deleted afterwards)', async () => {
    const wrapper = await mountMessage(turnOf('ai', `[report.md](fg-attachment:${KEY_MD})`, [available(KEY_MD, 'report.md', 10)]))
    expect(chips(wrapper)[0].attributes('data-status')).toBe('available')
    await wrapper.setProps({ turn: turnOf('ai', `[report.md](fg-attachment:${KEY_MD})`, [deleted(KEY_MD, 'report.md')]) })
    expect(chips(wrapper)[0].attributes('data-status')).toBe('deleted')
    expect(chips(wrapper)[0].findAll('button')).toHaveLength(0)
    expect(wrapper.find('[data-test="tl-linked-files"]').exists()).toBe(false)
  })

  it('still draws a chip when the server said nothing about the key, and its buttons still work', async () => {
    const wrapper = await mountMessage(turnOf('ai', `[report.md](fg-attachment:${KEY_MD})`))
    const chip = chips(wrapper)[0]
    expect(chip.attributes('data-status')).toBe('unknown')
    expect(chip.get('[data-test="tl-file-chip-name"]').text()).toBe('report.md')
    expect(chip.find('[data-test="tl-file-chip-size"]').exists()).toBe(false)
    await chip.get('[data-test="tl-file-chip-download"]').trigger('click')
    await settle(3)
    expect(fetchedPaths()).toEqual([flowFile(KEY_MD)])
  })

  it('without a panel around it the chip draws and its buttons report instead of throwing', async () => {
    const wrapper = await mountMessage(turnOf('ai', `[report.md](fg-attachment:${KEY_MD})`, [available(KEY_MD, 'report.md', 10)]), false)
    await chips(wrapper)[0].get('[data-test="tl-file-chip-download"]').trigger('click')
    await settle(3)
    expect(fetchedPaths()).toEqual([])
    expect(wrapper.get('[data-test="tl-file-error"]').exists()).toBe(true)
  })

  it('keeps the code block copy button working next to chips', async () => {
    const wrapper = await mountMessage(turnOf('ai', [`[report.md](fg-attachment:${KEY_MD})`, '', '```ts', 'const a = 1', '```'].join('\n'), [available(KEY_MD, 'report.md', 10)]))
    expect(wrapper.find('.code-copy-btn').exists()).toBe(true)
    expect(chips(wrapper)).toHaveLength(1)
  })
})
