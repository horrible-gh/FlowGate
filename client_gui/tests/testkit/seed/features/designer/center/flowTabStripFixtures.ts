// Mounts the Flow tab strip and gives its elements the sizes and positions jsdom cannot measure.
import type { VueWrapper } from '@vue/test-utils'
import FlowTabStrip from '@/features/designer/center/FlowTabStrip.vue'
import { elementSize } from '@testkit/browser/elementSize'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'

export async function mountStrip(props: Record<string, unknown>, locale: 'ko' | 'en' | 'ja' = 'ko'): Promise<VueWrapper> {
  const { wrapper } = await mountApp(FlowTabStrip, { props, locale })
  return wrapper
}

export const tabOf = (w: VueWrapper, id: string) => w.get(`[data-test="designer-flow-tab"][data-flow-id="${id}"]`)
export const buttonOf = (w: VueWrapper, id: string) => tabOf(w, id).get('[data-test="designer-flow-tab-button"]')
export const listButton = (w: VueWrapper) => w.find('[data-test="designer-flow-tab-list-button"]')
export const listItems = (): HTMLElement[] =>
  [...document.body.querySelectorAll<HTMLElement>('[data-test="designer-flow-tab-list-item"]')]

/** The tabs are `content` px wide in a bar `bar` px wide: the list button shows while the content is wider. */
export async function setStripWidths(w: VueWrapper, content: number, bar: number): Promise<void> {
  const strip = w.get('[data-test="designer-flow-tabs"]').element as HTMLElement
  elementSize(strip, { width: Math.min(content, bar), scrollWidth: content })
  elementSize(w.get('[data-test="designer-flow-tab-bar"]').element as HTMLElement, { width: bar })
  strip.dispatchEvent(new Event('scroll'))
  await settle(2)
}

/** The tabs named in `visible` sit inside the strip's 200 px view; the others start beyond its right edge. */
export async function placeTabs(w: VueWrapper, flowIds: string[], visible: string[]): Promise<void> {
  const strip = w.get('[data-test="designer-flow-tabs"]').element as HTMLElement
  elementSize(strip, { width: 200, height: 36, scrollWidth: 600 })
  elementSize(w.get('[data-test="designer-flow-tab-bar"]').element as HTMLElement, { width: 200 })
  flowIds.forEach((flowId, index) => {
    const left = visible.includes(flowId) ? index * 60 : 300 + index * 60
    elementSize(tabOf(w, flowId).element as HTMLElement, { left, width: 60, height: 36 })
  })
  strip.dispatchEvent(new Event('scroll'))
  await settle(2)
}
