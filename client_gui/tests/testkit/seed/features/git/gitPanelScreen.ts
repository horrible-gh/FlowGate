// Helpers for the Git panel and connect window specs: the panel over an in-memory GitSource, the screen's fields and buttons, and the token checks.
import { DesignerGitPanel, type GitSource } from '@/features/git'
import type { GitConfigSave, GitConfigView } from '@/features/git/types'
import { mountApp } from '@testkit/mount/mountApp'
import { GIT_GROUP_ID, GIT_PROJECT_ID, createGitSourceFake, gitStatus } from '@testkit/seed/features/git/gitSourceFake'
import { apiFake } from '@testkit/network/apiFake'
import { developerProject, projectRow } from '@testkit/seed/shared/permissions/capabilityAnswers'
import { settle } from '@testkit/time/settle'

export const PROJECT = GIT_PROJECT_ID
export const GROUP = GIT_GROUP_ID
export const FLOW = { groupId: GIT_GROUP_ID, name: '인증 오류 조사' }
export const GIT_URL = 'https://github.com/org/repo.git'
// A made-up token: the specs check that it never shows up in the page, the events, the logs or the saved request.
export const TOKEN = 'token-never-shown'

export type GitFake = ReturnType<typeof createGitSourceFake>

/** A project with Git off. */
export const offStatus = () => gitStatus({ enabled: false, baseBranch: null, pending: [] })

/** The server's answer to a settings save: Git is on, a token is stored. */
export function serveSave(fake: GitFake, input: GitConfigSave): GitConfigView {
  fake.db.status = gitStatus({ pending: [] })
  return {
    configured: true,
    repoUrl: input.repoUrl,
    provider: input.provider,
    username: input.username,
    baseBranch: input.baseBranch,
    enabled: true,
    hasSecret: true,
  }
}

/** A source with Git off; a save turns it on, as the real server does. The overrides replace members. */
export function offlineSource(overrides: Partial<GitSource> = {}): GitFake {
  const fake: GitFake = createGitSourceFake({ status: offStatus() }, {
    saveGitConfig: async (_projectId: string, input: GitConfigSave) => serveSave(fake, input),
    ...overrides,
  })
  return fake
}

export function serveGitPanelRoutes(capabilities: ReturnType<typeof developerProject> | null = developerProject(), serveEmptyRun = true) {
  apiFake.on('GET /api/v1/projects', capabilities ? apiFake.ok({ data: [projectRow(PROJECT, capabilities)] }) : apiFake.hold().reply)
  if (serveEmptyRun) apiFake.on('GET /api/v1/flows/:flow/runs/current', apiFake.ok({ run: null }))
  apiFake.on('GET /api/v1/projects/:project/capabilities', capabilities ? apiFake.ok({ capabilities }) : apiFake.hold().reply)
}

export async function mountPanel(fake: GitFake, props: Record<string, unknown> = {}, capabilities: ReturnType<typeof developerProject> | null = developerProject(), serveEmptyRun = true) {
  serveGitPanelRoutes(capabilities, serveEmptyRun)
  const { wrapper } = await mountApp(DesignerGitPanel, {
    props: { projectId: PROJECT, flow: FLOW, source: fake.source, ...props },
  })
  await settle()
  return wrapper
}

export const q = <T extends HTMLElement = HTMLElement>(sel: string) => document.body.querySelector<T>(`[data-test="${sel}"]`)
export const qa = (sel: string) => [...document.body.querySelectorAll<HTMLElement>(sel)]
export const text = (sel: string) => q(sel)?.textContent?.replace(/\s+/g, ' ').trim() ?? ''

/** A click on a data-test element; `turns` event-loop turns are waited for afterwards. */
export async function click(sel: string, turns = 1) {
  const el = q(sel)
  if (!el) throw new Error(`missing ${sel}`)
  el.click()
  await settle(turns)
}

export async function typeInto(sel: string, value: string) {
  const el = q<HTMLInputElement>(sel)
  if (!el) throw new Error(`missing ${sel}`)
  el.value = value
  el.dispatchEvent(new Event('input'))
  await settle()
}

export async function choose(sel: string, value: string) {
  const el = q<HTMLSelectElement>(sel)
  if (!el) throw new Error(`missing ${sel}`)
  el.value = value
  el.dispatchEvent(new Event('change'))
  await settle()
}

/** The titlebar button of the open modeless window (`minimize`, `close`). */
export const modelessButton = (action: string) =>
  document.body.querySelector<HTMLButtonElement>(`.ui-modeless-titlebar-actions button[data-modeless-action="${action}"]`)

export const dialogButtons = () => qa('.ui-confirm-actions button').map((button) => button.textContent!.trim())
export const dialogMessage = () => document.body.querySelector('.ui-confirm-message')!.textContent!

/** Presses the last button of the confirm dialog (the one that goes ahead). */
export async function confirmDialog(turns = 1) {
  const button = qa('.ui-confirm-actions button').at(-1)
  if (!button) throw new Error('no confirm dialog')
  button.click()
  await settle(turns)
}

/** The arguments of each call of one source method, oldest first. */
export const callsOf = (fake: GitFake, method: string): unknown[][] =>
  fake.calls.filter((call) => call.method === method).map((call) => call.args)
export const countOf = (fake: GitFake, method: string): number => callsOf(fake, method).length
export const methodOrder = (fake: GitFake): string[] => fake.calls.map((call) => call.method)

export const connected = () =>
  q('git-unlinked') === null && q('git-status-error') === null && q<HTMLElement>('git-head')?.style.display === ''

export const failedRead = () =>
  q('git-status-error') !== null &&
  text('git-status-error-reason') === '서버와 통신하지 못했습니다.' &&
  q('git-unlinked') === null &&
  q<HTMLElement>('git-head')?.style.display === ''

/** Opens the connect window and fills it with the Flow's repository; `token` null leaves the token field empty. */
export async function openAndFill(token: string | null = TOKEN) {
  await click('git-unlinked-connect')
  await typeInto('git-connect-remote', GIT_URL)
  await choose('git-connect-provider', 'github')
  await typeInto('git-connect-username', 'dev')
  if (token) await typeInto('git-connect-secret', token)
  await typeInto('git-connect-branch', 'v0.2')
}
