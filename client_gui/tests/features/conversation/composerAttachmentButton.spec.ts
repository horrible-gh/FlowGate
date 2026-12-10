// v02test.0074 card 1 (0011-T: drawn like the mockup — paperclip line icon, bordered square, corner badge): the attachments
// button of the chat input (right of the AI picker and the source mode icons). It asks the container to open / close the
// Flow's attachment window and shows the waiting AI upload requests as a yellow badge.
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import { settle } from '@testkit/time/settle'
import { serveComposerReplies } from '@testkit/seed/features/conversation/composerReplies'
import { mountComposer } from '@testkit/seed/features/conversation/composerQuickRowHarness'

let w: VueWrapper
const find = (sel: string) => w.find(`[data-test="${sel}"]`)

beforeEach(() => {
  serveComposerReplies([])
})

describe('attachments button of the chat input', () => {
  it('sits right of the AI picker and the source mode icons, before the settings side', async () => {
    w = await mountComposer()
    const button = find('conv-attachments').element
    const follows = (a: Element, b: Element) => !!(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING)
    expect(follows(w.findComponent({ name: 'ComposerModelPicker' }).element, button)).toBe(true)
    expect(follows(w.findComponent({ name: 'ComposerSourceModes' }).element, button)).toBe(true)
    expect(follows(button, w.get('.conv-assist-spacer').element)).toBe(true)
  })

  // 0011-T: the emoji is gone; the button draws the shared Lucide paperclip line icon (LineIcon), like the mode icons.
  it('draws the paperclip line icon (an SVG), not an emoji', async () => {
    w = await mountComposer()
    const button = find('conv-attachments')
    expect(button.text()).not.toContain('📎')
    const icon = button.find('svg')
    expect(icon.exists()).toBe(true)
    expect(icon.attributes('data-icon')).toBe('paperclip')
    expect(icon.attributes('aria-hidden')).toBe('true')
    expect(icon.classes()).toContain('conv-attach-icon')
    expect(icon.find('path').exists()).toBe(true)
  })

  it('is a plain bordered button (not the ghost Button) with an accessible name and title', async () => {
    w = await mountComposer()
    const button = find('conv-attachments')
    expect(button.element.tagName).toBe('BUTTON')
    expect(button.classes()).toContain('conv-attach')
    expect(button.classes()).not.toContain('ui-btn--ghost')
    expect(button.attributes('type')).toBe('button')
    expect(button.attributes('aria-label')).toBe('첨부파일')
    expect(button.attributes('title')).toBe('첨부파일')
  })

  it('asks the container to toggle the window on every press', async () => {
    w = await mountComposer()
    await find('conv-attachments').trigger('click')
    await find('conv-attachments').trigger('click')
    expect(w.emitted('toggle-attachments')).toHaveLength(2)
  })

  it('does not send the form when pressed', async () => {
    const onSend = vi.fn(async () => true)
    w = await mountComposer({ onSend })
    await find('conv-attachments').trigger('click')
    expect(onSend).not.toHaveBeenCalled()
  })

  it('shows pressed while the window is open', async () => {
    w = await mountComposer({ attachmentsOpen: false })
    expect(find('conv-attachments').attributes('aria-pressed')).toBe('false')
    expect(find('conv-attachments').classes()).not.toContain('is-open')
    await w.setProps({ attachmentsOpen: true })
    expect(find('conv-attachments').attributes('aria-pressed')).toBe('true')
    expect(find('conv-attachments').classes()).toContain('is-open')
    await w.setProps({ attachmentsOpen: false })
    expect(find('conv-attachments').attributes('aria-pressed')).toBe('false')
    expect(find('conv-attachments').classes()).not.toContain('is-open')
  })

  it('puts the badge inside the button (its top-right corner), after the icon', async () => {
    w = await mountComposer({ attachmentsPending: 2 })
    const badge = find('conv-attachments-badge')
    expect(badge.element.parentElement).toBe(find('conv-attachments').element)
    const icon = find('conv-attachments').find('svg').element
    expect(!!(icon.compareDocumentPosition(badge.element) & Node.DOCUMENT_POSITION_FOLLOWING)).toBe(true)
  })

  it('caps the badge at 99+ while the label keeps the real count', async () => {
    w = await mountComposer({ attachmentsPending: 99 })
    expect(find('conv-attachments-badge').text()).toBe('99')
    await w.setProps({ attachmentsPending: 120 })
    expect(find('conv-attachments-badge').text()).toBe('99+')
    expect(find('conv-attachments').attributes('aria-label')).toBe('첨부파일 · 승인 대기 120건')
  })

  it('shows the waiting count as a badge, and none at 0', async () => {
    w = await mountComposer()
    expect(find('conv-attachments-badge').exists()).toBe(false)
    await w.setProps({ attachmentsPending: 3 })
    expect(find('conv-attachments-badge').text()).toBe('3')
    expect(find('conv-attachments').attributes('aria-label')).toBe('첨부파일 · 승인 대기 3건')
    await w.setProps({ attachmentsPending: 0 })
    await settle()
    expect(find('conv-attachments-badge').exists()).toBe(false)
  })
})
