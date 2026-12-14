// What the Designer shell specs need before a mount: every read the shell makes is answered, the right Dock tools start
// from a fresh page, and helpers to bring the File tool into the Dock as a tab and to switch right Dock tabs.
import type { VueWrapper } from '@vue/test-utils'
import { openFile, resetRightDockToolsForTest, setFloating } from '@/features/designer/shell/rightDockTools'
import { resetRightDockSettingsForTest } from '@/features/settings/preferences/rightDockSettings'
import { resetDesignerViewSettingsForTest } from '@/features/settings/preferences/designerViewSettings'
import { eventSourceFake } from '@testkit/browser/eventSourceFake'
import type { ResizeObserverFake } from '@testkit/browser/resizeObserverFake'
import { apiFake } from '@testkit/network/apiFake'
import { serverError } from '@testkit/network/httpErrors'
import { flowCanvasReplies } from '@testkit/seed/features/designer/flowCanvasReplies'
import { canvasEnvironment, serveShellProject, type ShellProjectReplies } from '@testkit/seed/features/designer/shell/designerShellScreen'
import { settle } from '@testkit/time/settle'

/**
 * Reads the shell makes that a spec does not serve (permissions, saved settings, run state, chat lists ...) fail with a
 * server error, so the screen shows what it shows when such a read fails. Register it first: later routes win.
 */
export function failUnservedShellReads(): void {
  apiFake.on('GET /api/*', serverError())
  apiFake.on('GET /auth/*', serverError())
}

/**
 * The state every shell spec starts from: the right Dock tools of a fresh page, a server event stream the test controls,
 * the shell replies of `serveShellProject`, the Flow canvas and archive reads, and the Vue Flow environment.
 */
export function prepareShell(replies: ShellProjectReplies = {}, ownership = 'unassigned'): ResizeObserverFake {
  resetRightDockSettingsForTest()
  resetRightDockToolsForTest()
  resetDesignerViewSettingsForTest()
  eventSourceFake()
  failUnservedShellReads()
  apiFake.on('PATCH /api/v1/me/ui-settings', (request) => apiFake.ok({ ok: true, settings: request.body }))
  serveShellProject(replies)
  flowCanvasReplies(ownership)
  return canvasEnvironment()
}

/** The names of the tabs of the right Dock, in order. */
export const rightTabNames = (wrapper: VueWrapper): string[] =>
  wrapper.findAll('[data-test="designer-right-tool-tabs"] [role="tab"]').map((tab) => tab.text())

/** Choose a tab of the right Dock by its name. */
export async function selectRightTab(wrapper: VueWrapper, label: string): Promise<void> {
  const tab = wrapper.findAll('[data-test="designer-right-tool-tabs"] [role="tab"]').find((button) => button.text() === label)
  if (!tab) throw new Error(`right tab not rendered: ${label}`)
  await tab.trigger('click')
  await settle(6)
}

/** Open the File tool as a tab of the right Dock (it opens in a window at first) and show it. */
export async function openFileToolAsTab(wrapper: VueWrapper): Promise<void> {
  setFloating('file', false)
  openFile()
  await settle(3)
  await selectRightTab(wrapper, '파일')
}

/** The requests that read the file tree of a Flow worktree. */
export const fileTreeReads = (groupId: string) =>
  apiFake.requests.filter((request) => request.method === 'GET' && request.path === `/api/v1/projects/p/git/groups/${groupId}/tree`)

/** The requests that read the group tree of a project. */
export const groupTreeReads = () =>
  apiFake.requests.filter((request) => request.method === 'GET' && request.path.endsWith('/groups/tree'))
