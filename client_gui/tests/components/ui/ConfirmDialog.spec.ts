import { h } from 'vue'
import { describe, expect, it } from 'vitest'
import ConfirmDialog from '@/components/ui/ConfirmDialog.vue'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'

// The dialog is teleported to <body> by ModalShell, so its DOM is looked up on the document.
function mountConfirm(props: Record<string, unknown> = {}) {
  return mountApp(ConfirmDialog, {
    props: { open: true, title: 'Delete item?', message: 'This cannot be undone.', ...props },
  })
}

describe('ConfirmDialog', () => {
  it('renders the caller-supplied title and message, owning no business text itself', async () => {
    await mountConfirm()
    expect(document.querySelector('.ui-confirm-title')?.textContent).toBe('Delete item?')
    expect(document.querySelector('.ui-confirm-message')?.textContent).toBe('This cannot be undone.')
  })

  it('emits confirm and cancel from the matching buttons, using the shared Button primitive', async () => {
    const { wrapper } = await mountConfirm()
    const buttons = Array.from(document.querySelectorAll('.ui-confirm-actions .ui-btn')) as HTMLElement[]
    expect(buttons).toHaveLength(2)

    buttons[0].dispatchEvent(new MouseEvent('click', { bubbles: true }))
    expect(wrapper.emitted('cancel')).toHaveLength(1)

    buttons[1].dispatchEvent(new MouseEvent('click', { bubbles: true }))
    expect(wrapper.emitted('confirm')).toHaveLength(1)
  })

  it('places Cancel before Confirm so the safe action gets initial focus, even in danger mode', async () => {
    await mountConfirm({ danger: true })
    await settle()
    const buttons = document.querySelectorAll('.ui-confirm-actions .ui-btn')
    expect(buttons[0].textContent).toBe('Cancel')
    expect(buttons[1].textContent).toBe('Confirm')
    expect(document.activeElement).toBe(buttons[0])
  })

  it('gives the confirm button danger styling only when danger is true', async () => {
    const normal = await mountConfirm({ danger: false })
    let confirmButton = document.querySelectorAll('.ui-confirm-actions .ui-btn')[1]
    expect(confirmButton.textContent).toBe('Confirm')
    expect(confirmButton.classList.contains('ui-btn--danger')).toBe(false)
    normal.wrapper.unmount()

    await mountConfirm({ danger: true })
    confirmButton = document.querySelectorAll('.ui-confirm-actions .ui-btn')[1]
    expect(confirmButton.textContent).toBe('Confirm')
    expect(confirmButton.classList.contains('ui-btn--danger')).toBe(true)
  })

  it('treats Escape as cancel', async () => {
    const { wrapper } = await mountConfirm()
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    await settle()
    expect(wrapper.emitted('cancel')).toHaveLength(1)
  })

  it('supports custom confirm and cancel labels', async () => {
    await mountConfirm({ confirmLabel: 'Delete', cancelLabel: 'Keep it' })
    const buttons = document.querySelectorAll('.ui-confirm-actions .ui-btn')
    expect(buttons[0].textContent).toBe('Keep it')
    expect(buttons[1].textContent).toBe('Delete')
  })

  it('exposes descriptionId to the message slot so structured slot content can wire aria-describedby itself', async () => {
    await mountApp(ConfirmDialog, {
      props: { open: true, title: 'Delete item?' },
      slots: {
        message: (scope: { descriptionId: string }) =>
          h('div', { id: scope.descriptionId, class: 'custom-message' }, [h('strong', 'Warning'), ' this cannot be undone.']),
      },
    })
    await settle()

    const surface = document.querySelector('.ui-modal-surface') as HTMLElement
    const describedby = surface.getAttribute('aria-describedby')
    expect(describedby).toBeTruthy()
    expect(document.getElementById(describedby as string)?.classList.contains('custom-message')).toBe(true)
  })

  it('forwards an explicit ariaDescribedby to ModalShell for message content that cannot own the generated id', async () => {
    await mountApp(ConfirmDialog, { props: { open: true, title: 'Delete item?', ariaDescribedby: 'external-desc' } })
    const surface = document.querySelector('.ui-modal-surface') as HTMLElement
    expect(surface.getAttribute('aria-describedby')).toBe('external-desc')
  })

  it('leads with a badge above the title: the caller icon, else a warning icon for danger and a help icon otherwise', async () => {
    const badge = () => document.querySelector<HTMLElement>('[data-test="ui-confirm-badge"]')!

    const danger = await mountConfirm({ danger: true })
    expect(badge().dataset.icon).toBe('alert')
    expect(document.querySelector('.ui-confirm-header')!.classList.contains('is-danger')).toBe(true)
    expect(document.querySelector('.ui-modal-surface')!.classList.contains('ui-confirm-surface')).toBe(true)
    danger.wrapper.unmount()

    const custom = await mountConfirm({ danger: true, icon: 'trash' })
    expect(badge().dataset.icon).toBe('trash')
    custom.wrapper.unmount()

    await mountConfirm()
    expect(badge().dataset.icon).toBe('help-circle')
    expect(document.querySelector('.ui-confirm-header')!.classList.contains('is-danger')).toBe(false)
    expect(badge().getAttribute('aria-hidden')).toBe('true')
  })
})
