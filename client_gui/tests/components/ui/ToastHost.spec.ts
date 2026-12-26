import { nextTick } from 'vue'
import { describe, expect, it, onTestFinished } from 'vitest'
import ModalShell from '@/components/ui/ModalShell.vue'
import ToastHost from '@/components/ui/ToastHost.vue'
import { setPanes } from '@/core/overlay/panes'
import { mountApp } from '@testkit/mount/mountApp'
import { fakeClock } from '@testkit/time/fakeClock'

const HOST = '.ui-toast-host'

// The host is teleported to <body>, so it is looked up on the document.
const hostZIndex = () => Number((document.querySelector(HOST) as HTMLElement).style.zIndex)

async function openModal() {
  await mountApp(ModalShell, { props: { open: true } })
  return Number((document.querySelector('.ui-modal-overlay') as HTMLElement).style.zIndex)
}

describe('ToastHost', () => {
  it('leaves no room for the header over a workspace tab that has none', async () => {
    onTestFinished(() => setPanes(null))
    await mountApp(ToastHost, { props: { toasts: [{ id: 1, message: 'First', duration: 0 }], placement: 'top' } })
    const top = async (pane: string | null) => {
      setPanes(pane, ['designer', 'settings'])
      await nextTick()
      return (document.querySelector(HOST) as HTMLElement).style.top
    }
    expect([await top(null), await top('designer'), await top('settings')]).toEqual(['', '', '12px'])
  })

  it('renders nothing when there are no toasts', async () => {
    // The host must be drawn for a non-empty queue first, so a host that never renders cannot pass the empty check.
    const { wrapper } = await mountApp(ToastHost, { props: { toasts: [{ id: 1, message: 'First', duration: 0 }] } })
    const host = document.querySelector(HOST) as HTMLElement
    expect(host).not.toBeNull()
    expect(host.textContent).toContain('First')

    // Emptying a rendered queue removes the host.
    await wrapper.setProps({ toasts: [] })
    expect(document.querySelector(HOST)).toBeNull()

    // A fresh mount with an empty queue must also draw no host, so an initial-state-only regression is caught.
    wrapper.unmount()
    await mountApp(ToastHost, { props: { toasts: [] } })
    expect(document.querySelector(HOST)).toBeNull()
  })

  it('teleports multiple toasts into one shared stacking region, each rendering its own message', async () => {
    await mountApp(ToastHost, {
      props: {
        toasts: [
          { id: 1, message: 'First', duration: 0 },
          { id: 2, message: 'Second', duration: 0 },
        ],
      },
    })
    const host = document.querySelector(HOST) as HTMLElement
    expect(host).not.toBeNull()
    // jsdom does not apply scoped CSS, so the "no overlap" guarantee can only be checked structurally: both toasts
    // are direct children of one shared host, not two separately teleported regions.
    expect(host.children).toHaveLength(2)
    const items = host.querySelectorAll(':scope > .ui-toast')
    expect(items).toHaveLength(2)
    expect(items[0].textContent).toContain('First')
    expect(items[1].textContent).toContain('Second')
  })

  it('re-emits dismiss with the dismissed item id when a child Toast closes', async () => {
    // Toasts without a duration arm a real 4 s timer; the fake clock keeps it from ever firing.
    fakeClock()
    const { wrapper } = await mountApp(ToastHost, {
      props: {
        toasts: [
          { id: 'a', message: 'First' },
          { id: 'b', message: 'Second' },
        ],
      },
    })
    const closeButtons = document.querySelectorAll('.ui-toast-close')
    expect(closeButtons).toHaveLength(2)
    ;(closeButtons[1] as HTMLElement).dispatchEvent(new MouseEvent('click', { bubbles: true }))
    expect(wrapper.emitted('dismiss')).toHaveLength(1)
    expect(wrapper.emitted('dismiss')?.[0]).toEqual(['b'])
  })

  // A z-index allocated only once would leave the host under a modal opened after it first appeared.
  it('reallocates its z-index above a later-opened ModalShell once a new toast is added', async () => {
    const { wrapper } = await mountApp(ToastHost, { props: { toasts: [{ id: 1, message: 'First', duration: 0 }] } })
    const zBefore = hostZIndex()

    const modalZ = await openModal()
    expect(modalZ).toBeGreaterThan(zBefore)

    await wrapper.setProps({
      toasts: [
        { id: 1, message: 'First', duration: 0 },
        { id: 2, message: 'Second', duration: 0 },
      ],
    })
    expect(hostZIndex()).toBeGreaterThan(modalZ)
  })

  // The caller owns the queue, so a new toast can arrive in an update that keeps the length: an atomic replace.
  it('reallocates its z-index when a same-length toast replacement introduces a new id', async () => {
    const { wrapper } = await mountApp(ToastHost, { props: { toasts: [{ id: 1, message: 'First', duration: 0 }] } })
    const zBefore = hostZIndex()

    const modalZ = await openModal()
    expect(modalZ).toBeGreaterThan(zBefore)

    // Atomic replace, not append: the length stays 1 and only the id changes.
    await wrapper.setProps({ toasts: [{ id: 2, message: 'Second', duration: 0 }] })
    expect(hostZIndex()).toBeGreaterThan(modalZ)
  })

  // A full queue that drops the oldest toast and adds a new one in the same update also keeps its length.
  it('reallocates its z-index when a same-tick push and shift keep the queue length constant', async () => {
    const { wrapper } = await mountApp(ToastHost, {
      props: {
        toasts: [
          { id: 1, message: 'First', duration: 0 },
          { id: 2, message: 'Second', duration: 0 },
        ],
      },
    })
    const zBefore = hostZIndex()

    const modalZ = await openModal()
    expect(modalZ).toBeGreaterThan(zBefore)

    // Drop the oldest (id 1) and add a new one (id 3) in one update: the length stays 2.
    await wrapper.setProps({
      toasts: [
        { id: 2, message: 'Second', duration: 0 },
        { id: 3, message: 'Third', duration: 0 },
      ],
    })
    expect(hostZIndex()).toBeGreaterThan(modalZ)
  })
})
