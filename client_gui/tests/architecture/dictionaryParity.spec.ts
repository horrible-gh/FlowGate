import { describe, expect, it } from 'vitest'
import { readFolder, readSource } from '@testkit/rules/folderRules'
import {
  appCatalogs, keyParityViolations, leafKeys, leafMap, literalKeyViolations, missingKeyViolations, parameterNames, parameterParityViolations,
  productNameConstant, sessionNoticeViolations, sharedCatalogs, worktreeNoticeViolations,
} from '@testkit/rules/dictionaryRules'
import { runCommandViolations } from '@testkit/rules/designerDictionary'
import { realRoots } from '@testkit/rules/sourceFiles'

const { srcRoot } = realRoots

// Keys the common fixes read.
const FIX_KEYS = [
  'common.minimize', 'common.restore',
  'project.dialog.title', 'project.dialog.created_toast', 'project.list.load_failed', 'project.row.updated',
  'project.create.title', 'project.create.color_option', 'project.create.failed',
  'ai.providers.kind_custom', 'ai.request_failed.settings_load', 'ai.request_failed.role_delete',
]

describe('app dictionary parity', () => {
  it('has the same keys in every language', async () => {
    expect(keyParityViolations(await appCatalogs())).toEqual([])
  })

  it('has the same named interpolation parameters for every key', async () => {
    expect(parameterParityViolations(await appCatalogs())).toEqual([])
  })

  it('carries the keys the common fixes read, with their parameters', async () => {
    const catalogs = await appCatalogs()
    expect(missingKeyViolations(catalogs, FIX_KEYS)).toEqual([])
    const ko = leafMap(catalogs.ko)
    expect(parameterNames(ko.get('project.dialog.created_toast') ?? '')).toBe('name')
    expect(parameterNames(ko.get('project.row.updated') ?? '')).toBe('date')
  })

  it('has the same conversation message keys in every language', async () => {
    const catalogs = await appCatalogs()
    expect(leafKeys(catalogs.ko.conversation).length).toBeGreaterThan(50)
    expect(keyParityViolations(catalogs, (tree) => tree.conversation)).toEqual([])
  })

  it('has every gui.conversation key used in the conversation part', async () => {
    const known = new Set(leafKeys((await appCatalogs()).ko.conversation).map((key) => `gui.conversation.${key}`))
    expect(literalKeyViolations(readFolder(srcRoot, 'features/conversation', { extensions: /./ }), /['`](gui\.conversation\.[a-z_.]+)['`]/, known)).toEqual([])
  })

  it('has the same git message keys in every language', async () => {
    const catalogs = await appCatalogs()
    expect(leafKeys(catalogs.ko.git).length).toBeGreaterThan(80)
    expect(keyParityViolations(catalogs, (tree) => tree.git)).toEqual([])
  })

  it('has every literal gui.git key used in the git part', async () => {
    const known = new Set(leafKeys((await appCatalogs()).ko.git).map((key) => `gui.git.${key}`))
    expect(literalKeyViolations(readFolder(srcRoot, 'features/git', { extensions: /./ }), /['`](gui\.git\.[a-z_.]+)['`]/, known)).toEqual([])
  })

  it('has a notice text for every code the git session can raise', async () => {
    expect(sessionNoticeViolations(readSource(srcRoot, 'features/git/gitSession.ts'), (await appCatalogs()).ko)).toEqual([])
  })

  it('has a text for every worktree notice and every disabled reason code', async () => {
    expect(worktreeNoticeViolations(
      readSource(srcRoot, 'features/git/gitWorktreeSession.ts'),
      readSource(srcRoot, 'features/git/worktreeReasons.ts'),
      (await appCatalogs()).ko,
    )).toEqual([])
  })

  it('has the run mode labels and the same filled recovery texts in every language', async () => {
    expect(runCommandViolations(await appCatalogs(), 13)).toEqual([])
  })
})

describe('product name dictionary values', () => {
  it('keeps the displayed name byte-identical', async () => {
    const shared = await sharedCatalogs()
    expect(await productNameConstant()).toBe('FlowGate')
    expect([shared.ko.auth.login.title, shared.en.auth.login.title, shared.ja.auth.login.title]).toEqual(['FlowGate 로그인', 'FlowGate Sign In', 'FlowGate ログイン'])
  })

  it('keeps the app version, about title and sender label byte-identical', async () => {
    const app = await appCatalogs()
    expect([app.ko.sidebar.version, app.en.sidebar.version, app.ja.sidebar.version]).toEqual(['FlowGate v0.2', 'FlowGate v0.2', 'FlowGate v0.2'])
    expect(JSON.stringify([app.ko, app.en, app.ja])).toContain('"FlowGate 정보"')
    expect(JSON.stringify([app.ko, app.en, app.ja])).toContain('"About FlowGate"')
  })
})
