// Mounts of the check card (section, header action, Inspector frame, composable probe) with their Host and event stream, and the dialog's screen helpers.
import { expect } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import { defineComponent, h, type Component } from 'vue'
import type { FlowGraphSelection } from '@/features/designer/center/graph/flowGraph'
import DesignerInspector from '@/features/designer/inspector/DesignerInspector.vue'
import { useCheck } from '@/features/designer/inspector/features/check/useCheck'
import { INSPECTOR_HOST, type InspectorHostIntent } from '@/features/designer/inspector/inspectorHost'
import type { InspectorRegistry } from '@/features/designer/inspector/inspectorRegistry'
import type { InspectorTarget } from '@/features/designer/inspector/inspectorTarget'
import { INSPECTOR_REFRESH_COALESCE_MS } from '@/features/project/useInspectorResource'
import { getRetryDelayMs } from '@shared/api'
import { mountApp } from '@testkit/mount/mountApp'
import { acTarget } from '@testkit/seed/features/designer/inspector/features/check/checkServer'
import { installInspectorFeatureMessages } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { projectEventFrames, type ProjectEventFrames } from '@testkit/seed/features/project/projectEventFrames'
import type { FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

export interface MountedCheck {
  wrapper: VueWrapper
  /** What the card sent to its Host, in order. */
  intents: InspectorHostIntent[]
  /** The server side of the project event stream (not open until the test opens it). */
  frames: ProjectEventFrames
}

/** Mount the section (CheckTab) or the header action (CheckAction) on a target, with a Host that records its intents. */
export async function mountCheck(component: Component, target: InspectorTarget = acTarget()): Promise<MountedCheck> {
  installInspectorFeatureMessages()
  const intents: InspectorHostIntent[] = []
  const frames = projectEventFrames()
  const { wrapper } = await mountApp(component, {
    props: { target },
    provide: { [INSPECTOR_HOST as symbol]: { request: (intent: InspectorHostIntent) => void intents.push(intent) } },
  })
  await settle(3)
  return { wrapper, intents, frames }
}

export interface MountedCheckFrame {
  wrapper: VueWrapper
  frames: ProjectEventFrames
}

/** Mount the Inspector frame on a selection with the real registry (or the given one). Call `checkServer()` first. */
export async function mountCheckFrame(selection: FlowGraphSelection, registry?: InspectorRegistry): Promise<MountedCheckFrame> {
  const frames = projectEventFrames()
  const { wrapper } = await mountApp(DesignerInspector, { props: { selection, registry } })
  frames.open()
  await settle(3)
  return { wrapper, frames }
}

/** `useCheck` alone in a probe component, its state handed out. Call `checkServer()` first. */
export async function mountProbe(target: InspectorTarget = acTarget()): Promise<ReturnType<typeof useCheck>> {
  projectEventFrames()
  let state: ReturnType<typeof useCheck> | null = null
  const Probe = defineComponent({
    setup() {
      state = useCheck(() => target)
      return () => h('div')
    },
  })
  await mountApp(Probe, { provide: { [INSPECTOR_HOST as symbol]: { request: () => undefined } } })
  await settle(3)
  return state!
}

export const el = (w: VueWrapper, name: string) => w.find(`[data-test="${name}"]`)
export const isDisabled = (w: VueWrapper, name: string) => el(w, name).attributes('disabled') !== undefined
export const inDialog = (name: string) => document.body.querySelector<HTMLElement>(`[data-test="${name}"]`)
export const line = (w: VueWrapper) => el(w, 'check-action-line')
export const choiceLabels = () => [...document.body.querySelectorAll('[data-test^="check-choice-"] strong')].map((node) => node.textContent)
export const selectedChoice = () =>
  document.body.querySelector('[data-test^="check-choice-"][data-selected="true"]')?.getAttribute('data-test')?.replace('check-choice-', '') ?? null

export async function click(w: VueWrapper, name: string): Promise<void> {
  await el(w, name).trigger('click')
  await settle(3)
}

export async function openDialog(w: VueWrapper): Promise<void> {
  await click(w, 'check-approve')
  expect(inDialog('check-dialog')).not.toBeNull()
}

export async function choose(choice: string): Promise<void> {
  const input = document.body.querySelector<HTMLInputElement>(`[data-test="check-choice-${choice}"] input`)!
  input.checked = true
  input.dispatchEvent(new Event('change'))
  await settle(3)
}

export async function submit(): Promise<void> {
  inDialog('check-dialog-submit')!.click()
  await settle(3)
}

/** Move the clock through the wait of a refresh window that the event hub coalesces (the source's constant). */
export async function settleRefresh(clock: FakeClock): Promise<void> {
  await clock.advance(INSPECTOR_REFRESH_COALESCE_MS)
  await settle(3)
}

/** Move the clock through the retries of a read that found no connection (the shared API's five waits). */
export async function passReadRetries(clock: FakeClock): Promise<void> {
  const waits = [0, 1, 2, 3, 4].map((attempt) => getRetryDelayMs(attempt))
  await clock.advance(waits.reduce((total, ms) => total + ms, 0))
  await settle(3)
}
