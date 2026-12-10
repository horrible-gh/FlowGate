// v02test.0074 card "6-화면": a person's message draws the same chips and stays plain text otherwise; the container's
// Flow and its attachment window reach the chips of the open chat.
import { beforeEach, describe, expect, it } from 'vitest'
import { downloadCapture, type DownloadCapture } from '@testkit/browser/downloadCapture'
import { conversationTurn } from '@testkit/seed/features/conversation/conversationSourceFake'
import { mountPanel } from '@testkit/seed/features/conversation/panelMount'
import { settle } from '@testkit/time/settle'
import {
  FLOW, KEY_MD, available, fetchedPaths, flowFile, focusFile, focusLog, mountMessage, serveFlowFiles, turnOf,
} from '@testkit/seed/features/conversation/fileChipFixture'

const CHAT = 'p.m.0074.0002-CH'
let capture: DownloadCapture

beforeEach(() => {
  serveFlowFiles()
  capture = downloadCapture()
})

describe('a person\'s message draws the same chip and stays plain text otherwise', () => {
  it('draws the chip, escapes the rest and keeps the line breaks', async () => {
    const body = `<b>굵게</b> 아님\n이 파일 [report.md](fg-attachment:${KEY_MD}) 봐줘 **별표**`
    const wrapper = await mountMessage(turnOf('user', body, [available(KEY_MD, 'report.md', 8601)], 1))
    const box = wrapper.get('[data-test="tl-user-links"]')
    expect(box.find('b').exists()).toBe(false)
    expect(box.find('strong').exists()).toBe(false)
    expect(box.text()).toContain('<b>굵게</b> 아님')
    expect(box.text()).toContain('**별표**')
    expect(box.element.innerHTML).toContain('아님\n이 파일')
    const chip = wrapper.findAll('[data-test="tl-file-chip"]')[0]
    expect(chip.attributes('data-status')).toBe('available')
    expect(chip.get('[data-test="tl-file-chip-size"]').text()).toBe('8.4 KB')
    await chip.get('[data-test="tl-file-chip-download"]').trigger('click')
    await settle(3)
    expect(fetchedPaths()).toEqual([flowFile(KEY_MD)])
    expect(capture.downloads.map((d) => d.filename)).toEqual(['report.md'])
    await chip.get('[data-test="tl-file-chip-name"]').trigger('click')
    await settle(3)
    expect(focusLog.calls).toEqual([[FLOW, KEY_MD]])
    // the list under an answer is for answers only.
    expect(wrapper.find('[data-test="tl-linked-files"]').exists()).toBe(false)
  })

  it('shows a message without such a link exactly as before', async () => {
    const wrapper = await mountMessage(turnOf('user', '그냥 [링크](https://example.com) 글', [], 1))
    expect(wrapper.find('[data-test="tl-user-links"]').exists()).toBe(false)
    expect(wrapper.get('.tl-text').text()).toBe('그냥 [링크](https://example.com) 글')
    expect(wrapper.get('.tl-text').element.children).toHaveLength(0)
  })
})

describe('the panel hands the chips its Flow and the container\'s focusAttachment', () => {
  const chatTurns = () => ({
    chats: [{ id: CHAT, title: '파일', updatedAt: '2026-11-22T08:00:00Z' }],
    turns: {
      [CHAT]: [
        conversationTurn(1, 'user', '파일 줘', '2026-11-22T08:02:00Z'),
        conversationTurn(2, 'ai', `여기 [report.md](fg-attachment:${KEY_MD})`, '2026-11-22T08:03:00Z', { attachmentLinks: [available(KEY_MD, 'report.md', 8601)] }),
      ],
    },
  })

  it('a chip name in the open chat calls focusAttachment(flow, key); the download button downloads from that Flow', async () => {
    const panel = await mountPanel(chatTurns(), { groupId: FLOW, focusAttachment: focusFile })
    const chip = panel.find('tl-file-chip')
    await chip.get('[data-test="tl-file-chip-name"]').trigger('click')
    await settle(3)
    expect(focusLog.calls).toEqual([[FLOW, KEY_MD]])
    await chip.get('[data-test="tl-file-chip-download"]').trigger('click')
    await settle(3)
    expect(fetchedPaths()).toEqual([flowFile(KEY_MD)])
    expect(capture.downloads.map((d) => d.filename)).toEqual(['report.md'])
  })

  it('without a focusAttachment from the container the name reports that the file was not found', async () => {
    const panel = await mountPanel(chatTurns(), { groupId: FLOW })
    await panel.find('tl-file-chip-name').trigger('click')
    await settle(3)
    expect(panel.find('tl-file-error').text()).toBe('첨부파일 창에서 이 파일을 찾지 못했습니다.')
  })
})
