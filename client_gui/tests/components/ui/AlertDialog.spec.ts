import { h } from 'vue'
import { describe, expect, it } from 'vitest'
import AlertDialog from '@/components/ui/AlertDialog.vue'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'

// The dialog is teleported to <body> by ModalShell, so its DOM is looked up on the document.
function mountAlert(props: Record<string, unknown> = {}) {
  return mountApp(AlertDialog, {
    props: { open: true, title: 'Session expired', message: 'Please sign in again.', ...props },
  })
}

describe('AlertDialog', () => {
  it('uses the alertdialog role', async () => {
    await mountAlert()
    expect(document.querySelector('.ui-modal-surface')?.getAttribute('role')).toBe('alertdialog')
  })

  it('renders the caller-supplied title and message and a single acknowledge button defaulting to OK', async () => {
    await mountAlert()
    expect(document.querySelector('.ui-alert-title')?.textContent).toBe('Session expired')
    expect(document.querySelector('.ui-alert-message')?.textContent).toBe('Please sign in again.')
    const buttons = document.querySelectorAll('.ui-alert-actions .ui-btn')
    expect(buttons).toHaveLength(1)
    expect(buttons[0].textContent?.trim()).toBe('OK')
  })

  it('supports a custom acknowledge label', async () => {
    await mountAlert({ acknowledgeLabel: 'Got it' })
    expect(document.querySelector('.ui-alert-actions .ui-btn')?.textContent?.trim()).toBe('Got it')
  })

  it('emits close from the acknowledge button and from Escape, never auto-dismissing on its own', async () => {
    const { wrapper } = await mountAlert()
    const button = document.querySelector('.ui-alert-actions .ui-btn') as HTMLElement
    button.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    expect(wrapper.emitted('close')).toHaveLength(1)

    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    await settle()
    expect(wrapper.emitted('close')).toHaveLength(2)
  })

  it('applies the requested tone to the message and to the acknowledge button', async () => {
    await mountAlert({ tone: 'danger' })
    expect(document.querySelector('.ui-alert-message')?.classList.contains('ui-alert-message--danger')).toBe(true)
    expect(document.querySelector('.ui-alert-actions .ui-btn')?.classList.contains('ui-btn--danger')).toBe(true)
  })

  it('never closes on a backdrop click', async () => {
    const { wrapper } = await mountAlert()
    const overlay = document.querySelector('.ui-modal-overlay') as HTMLElement
    expect(overlay).not.toBeNull()
    overlay.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))
    overlay.dispatchEvent(new MouseEvent('mouseup', { bubbles: true }))
    await settle()
    expect(wrapper.emitted('close')).toBeUndefined()
  })

  it('exposes descriptionId to the message slot so structured slot content can wire aria-describedby itself', async () => {
    await mountApp(AlertDialog, {
      props: { open: true, title: 'Session expired' },
      slots: {
        message: (scope: { descriptionId: string }) =>
          h('div', { id: scope.descriptionId, class: 'custom-message' }, 'Please sign in again.'),
      },
    })
    await settle()

    const surface = document.querySelector('.ui-modal-surface') as HTMLElement
    const describedby = surface.getAttribute('aria-describedby')
    expect(describedby).toBeTruthy()
    expect(document.getElementById(describedby as string)?.classList.contains('custom-message')).toBe(true)
  })

  it('forwards an explicit ariaDescribedby to ModalShell for message content that cannot own the generated id', async () => {
    await mountApp(AlertDialog, { props: { open: true, title: 'Session expired', ariaDescribedby: 'external-desc' } })
    const surface = document.querySelector('.ui-modal-surface') as HTMLElement
    expect(surface.getAttribute('aria-describedby')).toBe('external-desc')
  })
})
