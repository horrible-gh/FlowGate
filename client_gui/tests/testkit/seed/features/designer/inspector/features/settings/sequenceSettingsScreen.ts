// The v0.1 sequence settings tab mounted on one Node, with the run settings fields read and set the way a person does.
import type { DOMWrapper, VueWrapper } from '@vue/test-utils'
import SettingsTab from '@/features/designer/inspector/features/settings/SettingsTab.vue'
import { INSPECTOR_HOST, type InspectorHostIntent } from '@/features/designer/inspector/inspectorHost'
import type { InspectorTarget } from '@/features/designer/inspector/inspectorTarget'
import { mountApp } from '@testkit/mount/mountApp'
import { installInspectorFeatureMessages } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { projectEventFrames, type ProjectEventFrames } from '@testkit/seed/features/project/projectEventFrames'
import { settle } from '@testkit/time/settle'

export type SettingsField = 'provider' | 'reviewCount' | 'reviewer'

const RUN_FIELD = { provider: 'run_ai', reviewCount: 'review_count', reviewer: 'review_ai' } as const

export interface SettingsTabScreen {
  wrapper: VueWrapper
  /** The host intents the tab sent, in order. */
  intents: InspectorHostIntent[]
  /** The server side of the project event stream; call `open()` once the tab is mounted. */
  frames: ProjectEventFrames
}

/** Mount the settings tab on a target with a host that records its intents. */
export async function mountSettingsTab(target: InspectorTarget): Promise<SettingsTabScreen> {
  installInspectorFeatureMessages()
  const frames = projectEventFrames()
  const intents: InspectorHostIntent[] = []
  const { wrapper } = await mountApp(SettingsTab, {
    props: { target },
    provide: { [INSPECTOR_HOST as symbol]: { request: (intent: InspectorHostIntent) => { intents.push(intent) } } },
  })
  await settle(3)
  return { wrapper, intents, frames }
}

export const selectOf = (w: VueWrapper, name: SettingsField): DOMWrapper<Element> => w.find(`select[data-test="inspector-run-settings-${RUN_FIELD[name]}"]`)
export const runSelect = (w: VueWrapper, field: string): DOMWrapper<Element> => w.find(`select[data-test="inspector-run-settings-${field}"]`)
export const valueOf = (w: VueWrapper, name: SettingsField): string => (selectOf(w, name).element as HTMLSelectElement).value
export const optionLabels = (w: VueWrapper, name: SettingsField): string[] => selectOf(w, name).findAll('option').map((option) => option.text())
export const isDisabled = (el: DOMWrapper<Element>): boolean => el.attributes('disabled') !== undefined

/** The tooltip on a field's label (why it is off). */
export const hintOf = (el: DOMWrapper<Element>): string | null =>
  el.element.closest('[data-test="inspector-control-row"]')!.querySelector('.inspector-control-label')!.getAttribute('title')

/** The red ! of a refused change beside the field: its tooltip, or null. */
export function failureOf(w: VueWrapper, field: string): string | null {
  const icon = w.find(`[data-test="inspector-failure-icon"][data-field="${field}"]`)
  return icon.exists() ? (icon.attributes('title') ?? null) : null
}

/** How many refresh-flow intents were sent. */
export const refreshesOf = (intents: InspectorHostIntent[]): number => intents.filter((intent) => intent.kind === 'refresh-flow').length

export async function choose(w: VueWrapper, name: SettingsField, value: string): Promise<void> {
  await selectOf(w, name).setValue(value)
  await settle(3)
}
