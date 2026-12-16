import { beforeEach, describe, expect, it } from 'vitest'
import { disposeFlowAttachmentOperations } from '@/features/flowAttachments/operations'
import FlowAttachmentWindow from '@/features/flowAttachments/FlowAttachmentWindow.vue'
import { FOCUS_HIGHLIGHT_MS, focusAttachment } from '@/features/flowAttachments/focus'
import { scrollIntoViewCapture } from '@testkit/browser/scrollIntoViewCapture'
import { attachmentServer, flowFile } from '@testkit/seed/features/flowAttachments/attachmentReplies'
import { datedFiles } from '@testkit/seed/features/flowAttachments/windowFiles'
import { mountHost } from '@testkit/seed/features/flowAttachments/windowFixtures'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

describe('focusAttachment', () => {
  beforeEach(() => {
    disposeFlowAttachmentOperations()
  })

  it('opens the window, scrolls to the row and lights it for about two seconds', async () => {
    const clock = fakeClock()
    const scroll = scrollIntoViewCapture()
    attachmentServer(datedFiles())
    const { wrapper, screen } = await mountHost()
    const shown = await focusAttachment('A', 'k3')
    expect(shown).toBe(true)
    expect(wrapper.findAllComponents(FlowAttachmentWindow)).toHaveLength(1)
    expect(screen.row('k3').classes()).toContain('flash')
    expect(scroll.calls.map((call) => call.element.getAttribute('data-key'))).toEqual(['k3'])
    await clock.advance(FOCUS_HIGHLIGHT_MS - 1)
    expect(screen.row('k3').classes()).toContain('flash')
    await clock.advance(1)
    expect(screen.row('k3').classes()).not.toContain('flash')
  })

  it('keeps the one open window and drops a chip and a search that hide the file', async () => {
    fakeClock()
    attachmentServer(datedFiles())
    const { wrapper, host, screen } = await mountHost()
    await host.open()
    await settle(2)
    await screen.control('filter-ai').trigger('click')
    await screen.control('search').setValue('epsilon')
    expect(screen.rowKeys()).toEqual(['k5'])
    expect(await focusAttachment('A', 'k1')).toBe(true)
    expect(wrapper.findAllComponents(FlowAttachmentWindow)).toHaveLength(1)
    expect(screen.control('filter-all').attributes('aria-pressed')).toBe('true')
    expect((screen.control('search').element as HTMLInputElement).value).toBe('')
    expect(screen.rowKeys()).toContain('k1')
    expect(screen.row('k1').classes()).toContain('flash')
  })

  it('keeps a chip that does not hide the file', async () => {
    fakeClock()
    attachmentServer(datedFiles())
    const { host, screen } = await mountHost()
    await host.open()
    await settle(2)
    await screen.control('filter-ai').trigger('click')
    expect(await focusAttachment('A', 'k2')).toBe(true)
    expect(screen.control('filter-ai').attributes('aria-pressed')).toBe('true')
  })

  it('reads the list again for a file that is not in it yet', async () => {
    fakeClock()
    const server = attachmentServer(datedFiles())
    const { host, screen } = await mountHost()
    await host.open()
    await settle(2)
    server.files = [...datedFiles(), flowFile('new', { display_name: 'fresh.md', uploaded_at: '2026-11-06T09:00:00Z', origin: 'ai' })]
    expect(await focusAttachment('A', 'new')).toBe(true)
    expect(screen.rowKeys()[0]).toBe('new')
    expect(screen.row('new').classes()).toContain('flash')
  })

  it('ends quietly with false for a file the Flow does not have', async () => {
    fakeClock()
    const scroll = scrollIntoViewCapture()
    attachmentServer(datedFiles())
    const { wrapper } = await mountHost()
    expect(await focusAttachment('A', 'missing')).toBe(false)
    await settle()
    expect(wrapper.findAll('.fa-row').length).toBeGreaterThan(0)
    expect(wrapper.findAll('.fa-row.flash')).toHaveLength(0)
    expect(scroll.calls).toEqual([])
  })

  it('answers false without a host, for another Flow without a window and for empty arguments', async () => {
    fakeClock()
    attachmentServer(datedFiles())
    expect(await focusAttachment('A', 'k1')).toBe(false)
    const { wrapper } = await mountHost()
    expect(await focusAttachment('Z', 'k1')).toBe(false)
    expect(wrapper.findAllComponents(FlowAttachmentWindow)).toHaveLength(0)
    expect(await focusAttachment('', 'k1')).toBe(false)
    expect(await focusAttachment('A', '')).toBe(false)
    wrapper.unmount()
    expect(await focusAttachment('A', 'k1')).toBe(false)
  })

  it('brings the window of a Flow that is already open to the front when it is not the current Flow', async () => {
    fakeClock()
    attachmentServer(datedFiles())
    const { wrapper, host } = await mountHost()
    await host.open()
    await settle(2)
    await wrapper.setProps({ flowId: 'B', title: 'Flow B' })
    await settle(2)
    expect(await focusAttachment('A', 'k2')).toBe(true)
    const [windowA] = wrapper.findAllComponents(FlowAttachmentWindow)
    expect(windowA!.props('focused')).toBe(true)
    expect(windowA!.find('[data-key="k2"]').classes()).toContain('flash')
  })
})
