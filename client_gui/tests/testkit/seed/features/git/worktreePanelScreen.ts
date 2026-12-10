// Helpers for the worktree area of the Git panel specs: the panel over in-memory Git and worktree sources, the Git modeless tabs, the rows and the commit line, and the worktree call records.
import type { ProjectGitStatus } from '@/features/project'
import type { GitSource } from '@/features/git'
import type { WorktreeCounts, WorktreeFile, WorktreeStatus } from '@/features/git/types'
import { mountPanel, qa } from '@testkit/seed/features/git/gitPanelScreen'
import { createGitSourceFake, type SourceCall } from '@testkit/seed/features/git/gitSourceFake'
import { worktreeFile } from '@testkit/seed/features/git/worktreeData'
import { createWorktreeSourceFake } from '@testkit/seed/features/git/worktreeSourceFake'
import { settle } from '@testkit/time/settle'

/** A worktree source and a Git source that reads it (`worktree`), both in memory. */
export function setupWorktree(wtStatus?: WorktreeStatus, gitInit?: ProjectGitStatus | null, gitOverrides: Partial<GitSource> = {}) {
  const wt = createWorktreeSourceFake(wtStatus ? { status: wtStatus } : {})
  const fake = createGitSourceFake(gitInit === undefined ? {} : { status: gitInit }, { worktree: wt.source, ...gitOverrides })
  return { wt, fake }
}

export type WorktreeSetup = ReturnType<typeof setupWorktree>

export const worktreeEntry = (tab: string) => document.body.querySelector<HTMLElement>(`[data-test="git-worktree-entry"][data-tab="${tab}"]`)

/** Opens the Git modeless on `tab` from its footer entry, or stays on the first tab it opens on. */
export async function openGitWindowTab(tab: string): Promise<void> {
  const diff = worktreeEntry('diff')
  if (!diff) throw new Error('missing the Diff entry')
  diff.click()
  await settle()
  if (tab === 'diff') return
  const win = document.body.querySelector<HTMLElement>(`[data-test="git-window-tab"][data-tab="${tab}"]`)
  if (!win) throw new Error(`missing window tab ${tab}`)
  win.click()
  await settle()
}

export async function openFiles(): Promise<void> {
  if (!worktreeEntry('diff')) return
  await openGitWindowTab('files')
}

/** Mounts the panel; the Git modeless is opened on its files tab unless `window` is false. */
export async function mountWorktree(t: WorktreeSetup, props: Record<string, unknown> = {}, opts: { window?: boolean } = {}) {
  const wrapper = await mountPanel(t.fake, props)
  if (opts.window !== false) await openFiles()
  return wrapper
}

export const rowEl = (path: string, section = 'changes') =>
  document.body.querySelector<HTMLElement>(`[data-test="git-row"][data-path="${path}"][data-section="${section}"]`)

export const inRow = (path: string, sel: string, section = 'changes') =>
  rowEl(path, section)?.querySelector<HTMLElement>(`[data-test="${sel}"]`) ?? null

/** Clicks an element and waits for the screen to settle. */
export async function clickEl(el: HTMLElement | null): Promise<void> {
  if (!el) throw new Error('missing element')
  el.click()
  await settle()
}

export const confirmText = () => qa('.ui-confirm-message').map((el) => el.textContent).join(' ')
export const dialogOpen = () => qa('.ui-confirm-message').length > 0

/** `folders` × `per` files, every ninth a new file. */
export function many(folders: number, per: number): WorktreeFile[] {
  const files: WorktreeFile[] = []
  for (let f = 0; f < folders; f++) {
    for (let i = 0; i < per; i++) {
      const path = `pkg/f${String(f).padStart(2, '0')}/file_${String(i).padStart(3, '0')}.ts`
      files.push(i % 9 === 0 ? added(path) : worktreeFile(path))
    }
  }
  return files
}

export const counts = (overrides: Partial<WorktreeCounts>): WorktreeCounts => ({
  changed: 0,
  staged: 0,
  unstaged: 0,
  untracked: 0,
  excludedNewUntracked: 0,
  hidden: 0,
  managedDirty: 0,
  unsupported: 0,
  ...overrides,
})

export const staged = (path: string, overrides: Partial<WorktreeFile> = {}) =>
  worktreeFile(path, { staged: 'M', unstaged: null, canStage: false, canUnstage: true, ...overrides })

export const added = (path: string) =>
  worktreeFile(path, { inHead: false, unstaged: null, untracked: true, canRevert: false, canRemove: true })

/** The arguments of each call of one worktree source method, oldest first. */
export const callsOfWorktree = (rec: { calls: SourceCall[] }, method: string): unknown[][] =>
  rec.calls.filter((call) => call.method === method).map((call) => call.args)
export const countWorktree = (rec: { calls: SourceCall[] }, method: string): number => callsOfWorktree(rec, method).length
