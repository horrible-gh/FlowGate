// Props, mounts and screen readers for the specs of the Flow attachment window and its host.
import type { VueWrapper } from '@vue/test-utils'
import FlowAttachmentHost from '@/features/flowAttachments/FlowAttachmentHost.vue'
import FlowAttachmentWindow from '@/features/flowAttachments/FlowAttachmentWindow.vue'
import { commonStubs } from '@testkit/mount/commonStubs'
import { exposed } from '@testkit/mount/exposed'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'

/** What the window opens for the specs: members it opened with `defineExpose`. */
export interface WindowApi {
  add: (files: File[]) => void
  reload: () => Promise<void>
  reveal: () => void
  undoLast: () => boolean
  focusFile: (key: string) => Promise<boolean>
}

/** What the host opened with `defineExpose`. */
export interface HostApi {
  open: (files?: File[]) => Promise<void>
  close: (id: string) => void
  toggle: () => void
}

export interface MountChoices {
  /** Render the window where the app does (`body`) instead of in place. Needed only to read its size and place. */
  realTeleport?: boolean
  locale?: 'ko' | 'en' | 'ja'
}

export const windowProps = (overrides: Record<string, unknown> = {}): Record<string, unknown> => ({
  flowId: 'A', projectId: 'p', title: 'Flow A', position: 0, readOnly: false, current: true, focused: true, zIndex: 1, ...overrides,
})

export const hostProps = (overrides: Record<string, unknown> = {}): Record<string, unknown> => ({
  flowId: 'A', projectId: 'p', title: 'Flow A', isReadOnly: () => false, ...overrides,
})

/** Mount one attachment window and wait for its first list read. */
export async function mountWindow(overrides: Record<string, unknown> = {}, choices: MountChoices = {}) {
  const { wrapper } = await mountApp(FlowAttachmentWindow, {
    props: windowProps(overrides),
    stubs: choices.realTeleport ? undefined : commonStubs,
    locale: choices.locale,
  })
  await settle(2)
  return { wrapper, view: exposed<WindowApi>(wrapper), screen: screenOf(wrapper) }
}

/** Mount the host without opening a window. */
export async function mountHost(overrides: Record<string, unknown> = {}, choices: MountChoices = {}) {
  const { wrapper } = await mountApp(FlowAttachmentHost, { props: hostProps(overrides), stubs: commonStubs, locale: choices.locale })
  return { wrapper, host: exposed<HostApi>(wrapper), screen: screenOf(wrapper) }
}

/** Short readers of what a window shows; every selector is a `data-test` name of the window. */
export function screenOf(wrapper: VueWrapper) {
  const rows = () => wrapper.findAll('[data-test="flow-attachment-row"]')
  return {
    control: (name: string) => wrapper.get(`[data-test="flow-attachment-${name}"]`),
    row: (key: string) => wrapper.get(`[data-test="flow-attachment-row"][data-key="${key}"]`),
    rowKeys: () => rows().map((row) => row.attributes('data-key')),
    checkedKeys: () => rows().filter((row) => (row.get('input').element as HTMLInputElement).checked).map((row) => row.attributes('data-key')),
    selectedKeys: () => wrapper.findAll('.fa-row.selected').map((row) => row.attributes('data-key')),
    goneKeys: () => wrapper.findAll('.fa-row.gone').map((row) => row.attributes('data-key')),
    chipCount: (chip: string) => wrapper.get(`[data-test="flow-attachment-filter-${chip}"] [data-test="flow-attachment-filter-count"]`).text(),
    barOpen: () => wrapper.get('[data-test="flow-attachment-bar"]').classes().includes('open'),
  }
}

