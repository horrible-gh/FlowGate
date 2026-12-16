// The Designer top band on screen: the replies the shell and its bell read besides the shell's own (an empty notification feed,
// no waiting merges, the account roles, the Flow canvas with its run), and the menu, tool and run helpers the top band specs share.
import type { VueWrapper } from '@vue/test-utils'
import { onTestFinished } from 'vitest'
import { setCurrentUser } from '@/core/auth/currentUser'
import { webLocksFake } from '@testkit/browser/webLocksFake'
import { apiFake } from '@testkit/network/apiFake'
import { accountRaw } from '@testkit/seed/features/ai/roleReplies'
import { phaseRunReplies, type PhaseRunReplies } from '@testkit/seed/features/designer/center/run/phaseRunReplies'
import { flowCanvasBody } from '@testkit/seed/features/designer/flowCanvasReplies'
import { activateCanvas, mountDesignerShell, type ShellProjectReplies } from '@testkit/seed/features/designer/shell/designerShellScreen'
import { prepareShell } from '@testkit/seed/features/designer/shell/shellScreenSetup'
import { emptyFeedBody } from '@testkit/seed/features/notifications/notificationReplies'
import { settle } from '@testkit/time/settle'

/** The Flow `Canvas` of the project Alpha, the one every top band spec opens. */
export const TOP_FLOW_ID = 'p.ui.0002'

/**
 * Everything a top band spec needs before the shell mounts: a signed-in person who is no admin, Web Locks in memory (the run
 * commands take one), the shell replies, Flow canvases that carry the Flow's current run, Flow runs answered in memory
 * (`phaseRunReplies`), an account whose AI roles are set up, and an empty notification feed. Call it first in the test.
 */
export function prepareTopBand(replies: ShellProjectReplies = {}): PhaseRunReplies {
  setCurrentUser({ username: 'test', email: null, isAdmin: false })
  onTestFinished(() => { setCurrentUser(null) })
  webLocksFake()
  prepareShell(replies, 'graph')
  const runs = phaseRunReplies()
  // A successful canvas read confirms the Flow's current run; without it every run command waits.
  apiFake.on('GET /api/v1/flows/:flow/canvas', (request) => {
    const flowId = decodeURIComponent(request.path.split('/')[4] ?? '')
    const run = runs.runs.get(flowId)
    return apiFake.ok({ ...flowCanvasBody(flowId, 'graph'), run: run ? { ...run, node_runs: [] } : null })
  })
  apiFake.on('GET /api/v1/me/ai-roles', apiFake.ok(accountRaw(true)))
  apiFake.on('GET /api/v1/projects/:project/notifications', apiFake.ok(emptyFeedBody))
  apiFake.on('GET /api/v1/merge-items', apiFake.ok({ items: [] }))
  return runs
}

/** Mount the shell of the project Alpha and open its Flow `Canvas`, the work state the band is checked in. */
export async function openTopBand(): Promise<VueWrapper> {
  const wrapper = await mountDesignerShell()
  await activateCanvas(wrapper)
  return wrapper
}

/** The title button of a menu of the menu bar. */
export const menuTitle = (wrapper: VueWrapper, key: string) => wrapper.get(`[data-test="designer-menu"][data-menu="${key}"]`)

/** The open menu pop, or an empty wrapper while none is open. */
export const openPop = (wrapper: VueWrapper) => wrapper.find('[data-test="designer-menu-pop"]')

/** Open a menu (it stays open when it already is) and return its pop. */
export async function openMenu(wrapper: VueWrapper, key: string) {
  if (openPop(wrapper).exists() && openPop(wrapper).attributes('data-menu') === key) return openPop(wrapper)
  await menuTitle(wrapper, key).trigger('click')
  return wrapper.get(`[data-test="designer-menu-pop"][data-menu="${key}"]`)
}

/** The texts of the items of a menu or submenu, without the check or dot mark. */
export const itemTexts = (pop: { findAll: (selector: string) => { text: () => string }[] }): string[] =>
  pop.findAll('.designer-menu-item').map((item) => item.text().replace(/^[✓●]/, '').trim())

/** The texts of the tool buttons of the toolbar, in order. */
export const toolTexts = (wrapper: VueWrapper): string[] =>
  wrapper.get('[data-test="designer-toolbar"]').findAll('button.designer-tool').map((button) => button.text())

/** A press somewhere outside the menu bar and the toolbar, which closes what is open. */
export async function clickOutside(): Promise<void> {
  document.body.dispatchEvent(new Event('pointerdown', { bubbles: true }))
  await settle(2)
}

/** The commands of the toolbar's run buttons, in order. */
export const runButtonCommands = (wrapper: VueWrapper): (string | undefined)[] =>
  wrapper.findAll('[data-test="designer-tool-run"]').map((button) => button.attributes('data-command'))

/** The toolbar's stop button. */
export const stopButton = (wrapper: VueWrapper) => wrapper.get('[data-test="designer-tool-run"][data-command="run.stop"]')

/** Press a run button of the toolbar and wait for the server's answer. */
export async function toolbarRun(wrapper: VueWrapper, command: string): Promise<void> {
  await wrapper.get(`[data-test="designer-tool-run"][data-command="${command}"]`).trigger('click')
  await settle(6)
}

/** Choose a run command in the Run menu and wait for the server's answer. */
export async function menuRun(wrapper: VueWrapper, command: string): Promise<void> {
  await (await openMenu(wrapper, 'run')).get(`[data-command="${command}"]`).trigger('click')
  await settle(6)
}

/** The run commands the server received (`POST <mode or action> <flow or run>` lines), in order. */
export const runWrites = (runs: PhaseRunReplies): string[] => runs.calls.filter((call) => call.startsWith('POST '))
