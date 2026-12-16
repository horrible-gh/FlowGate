// Mounts the Designer context menu view on a menu host and gives short readers for its panels, buttons and keys.
import { mount, type VueWrapper } from '@vue/test-utils'
import { createI18n } from 'vue-i18n'
import DesignerContextMenu from '@/features/designer/contextMenu/DesignerContextMenu.vue'
import { createDesignerMenuHost } from '@/features/designer/contextMenu/host'
import { modelFor, targets } from '@testkit/seed/features/designer/contextMenu/menuFixtures'
import { settle } from '@testkit/time/settle'

export const q = (selector: string) => document.querySelector<HTMLElement>(selector)!
export const menu = () => q('[data-level="0"]')
export const button = (name: string) => q('[data-key="' + name + '"]')

/** Send a key to the focused element and wait for the menu to react. */
export async function key(name: string): Promise<void> {
  document.activeElement!.dispatchEvent(new KeyboardEvent('keydown', { key: name, bubbles: true, cancelable: true }))
  await settle()
}

export function menuI18n() {
  return createI18n({ legacy: false, locale: 'ko', fallbackLocale: 'en' })
}

export interface OpenedMenu {
  wrapper: VueWrapper
  host: ReturnType<typeof createDesignerMenuHost>
  trigger: HTMLButtonElement
  i18n: ReturnType<typeof menuI18n>
}

/** Mount the view, give a trigger button the focus, and open `model` at (40, 50). The first model is the Flow tab menu. */
export async function openMenu(model = modelFor(targets[5])): Promise<OpenedMenu> {
  const trigger = document.createElement('button')
  document.body.append(trigger)
  trigger.focus()
  const host = createDesignerMenuHost()
  const i18n = menuI18n()
  const wrapper = mount(DesignerContextMenu, { props: { host }, attachTo: document.body, global: { plugins: [i18n] } }) as VueWrapper
  host.open(model, { x: 40, y: 50 })
  await settle()
  return { wrapper, host, trigger, i18n }
}
