import { describe, expect, it } from 'vitest'
import {
  directFiles, FORBIDDEN, importBugLines, importViolations, listDifference, NOT_ALLOWED, readFolder, readSource, splitViolations, textViolations,
} from '@testkit/rules/folderRules'
import { importSpecifiers } from '@testkit/rules/importScan'
import { headerWidthViolations, shortcutViolations, storageWriteViolations, topMenuViolations } from '@testkit/rules/designerRules'
import { models } from '@testkit/rules/dictionaryRules'
import { realRoots } from '@testkit/rules/sourceFiles'

const { srcRoot } = realRoots
const TOP = 'features/designer/top'
const topFiles = () => readFolder(srcRoot, TOP, { recursive: false, extensions: /./ })

// What the top band may not reach, one pattern per kind of module; each kind is checked on its own.
const FORBIDDEN_LIBRARIES = /^pinia$|^axios$|^vue-router$|@vue-flow|\/center\//
const SHARED_MODULES = /^@shared\//
const SHELL_FILES = /\/shell\//
const FEATURE_MODULES = /@\/features\//

// The exact lines of each known bug. A line that is not listed here is a new violation and fails the plain check of its judgment.
const IMPORT_BEYOND_LIST_BUG = importBugLines({
  'DesignerHeader.vue': [
    '@/features/notifications/useNotificationBadge', '@/features/notifications/flowAiActivity', '@/features/notifications/useProjectFlowActivity',
    '@/features/notifications/DesignerNotifications.vue', '@/features/notifications/NotificationAiDetailHost.vue',
    '@/features/project/explorer/projectExplorerTree', '@shared/productName', '@/components/ui/LineIcon.vue',
  ],
  'DesignerToolbar.vue': [
    '@/features/flowAttachments/words', '@/features/flowAttachments/state', '../flowTerminal/words', '../flowTerminal/state',
    '../shell/rightDockTools', '@/core/display/fontScale',
  ],
}, NOT_ALLOWED)
const SHARED_BUG = importBugLines({ 'DesignerHeader.vue': ['@shared/productName'] }, FORBIDDEN)
const SHELL_BUG = importBugLines({ 'DesignerToolbar.vue': ['../shell/rightDockTools'] }, FORBIDDEN)
const FEATURE_BUG = importBugLines({
  'DesignerHeader.vue': [
    '@/features/notifications/useNotificationBadge', '@/features/notifications/flowAiActivity', '@/features/notifications/useProjectFlowActivity',
    '@/features/notifications/DesignerNotifications.vue', '@/features/notifications/NotificationAiDetailHost.vue', '@/features/project/explorer/projectExplorerTree',
  ],
  'DesignerToolbar.vue': ['@/features/flowAttachments/words', '@/features/flowAttachments/state'],
}, FORBIDDEN)
const TOP_SHORTCUT_TEXT = ['DesignerHeader.vue', 'DesignerToolbar.vue', 'designerTop.ts'].map((name) => `${name}: /Ctrl|F5|Shift\\+/`)
const TOOLBAR_BUG = ['toolbar has a command outside edit, view and validate']
const LABEL_BUG = ['the header has 1 labels, expected 2']

const forbidden = (pattern: RegExp): string[] => importViolations(topFiles(), { forbidden: pattern })
const allowedLines = (): string[] => importViolations(topFiles(), {
  allowed: [
    /^vue$/, /^vue-i18n$/, /^\.\/[A-Za-z]+(\.vue)?$/,
    // The account menu is shared with the main screen top bar; logout and the router live inside it.
    /^@\/core\/auth\/currentUser$/, /^@\/core\/auth\/AccountMenu\.vue$/,
    // Whether the Designer is the shown tab of the workspace (its document listeners).
    /^@\/core\/overlay\/panes$/,
    /^\.\/notifications\/(DesignerNotifications\.vue|useNotificationBadge)$/,
    /^\.\.\/projectExplorer\/projectExplorerTree$/,
  ],
})
const toolbarLines = async (): Promise<string[]> => topMenuViolations(await models.designerTop(), readSource(srcRoot, `${TOP}/DesignerToolbar.vue`))
const headerLines = (): string[] => headerWidthViolations(readSource(srcRoot, `${TOP}/DesignerHeader.vue`))

describe('designer top band boundaries', () => {
  it('holds exactly the header, its search, the menu bar, the toolbar and the model', () => {
    expect(listDifference(directFiles(srcRoot, TOP), ['DesignerHeader.vue', 'DesignerMenuBar.vue', 'DesignerToolbar.vue', 'GlobalSearch.vue', 'designerTop.ts'])).toEqual([])
  })

  it.fails('product bug: top files import notifications, project explorer, flow terminal and other modules beyond the allowed list', () => {
    expect(splitViolations(allowedLines(), IMPORT_BEYOND_LIST_BUG).known).toEqual([])
  })

  it('imports only the allowed modules in the top files, apart from the known imports', () => {
    expect(splitViolations(allowedLines(), IMPORT_BEYOND_LIST_BUG).rest).toEqual([])
  })

  it('keeps the model file free of any import', () => {
    expect(importSpecifiers(readSource(srcRoot, `${TOP}/designerTop.ts`))).toEqual([])
  })

  it('imports no store, request library, router, vue flow or center file', () => {
    expect(forbidden(FORBIDDEN_LIBRARIES)).toEqual([])
  })

  it.fails('product bug: DesignerHeader.vue imports the shared product name module', () => {
    expect(splitViolations(forbidden(SHARED_MODULES), SHARED_BUG).known).toEqual([])
  })

  it('imports no shared module in the top files, apart from the known import', () => {
    expect(splitViolations(forbidden(SHARED_MODULES), SHARED_BUG).rest).toEqual([])
  })

  it.fails('product bug: DesignerToolbar.vue imports a file of the shell', () => {
    expect(splitViolations(forbidden(SHELL_FILES), SHELL_BUG).known).toEqual([])
  })

  it('imports no file of the shell in the top files, apart from the known import', () => {
    expect(splitViolations(forbidden(SHELL_FILES), SHELL_BUG).rest).toEqual([])
  })

  it.fails('product bug: top files import notifications, flow attachments and project explorer feature modules', () => {
    expect(splitViolations(forbidden(FEATURE_MODULES), FEATURE_BUG).known).toEqual([])
  })

  it('imports no feature module in the top files, apart from the known imports', () => {
    expect(splitViolations(forbidden(FEATURE_MODULES), FEATURE_BUG).rest).toEqual([])
  })

  it('owns no state, session storage or request', () => {
    expect(textViolations(topFiles(), [{ pattern: /defineStore|sessionStorage|fetch\(|getRequest|postRequest/, reason: 'owner of state or of a request' }])).toEqual([])
  })

  it('writes only the shared preferred language key, from the header language switch', () => {
    expect(storageWriteViolations(topFiles(), 'DesignerHeader.vue', ["setItem('preferred_locale', code)"])).toEqual([])
  })

  it('header, toolbar and model texts carry no shortcut words', () => {
    expect(splitViolations(shortcutViolations(topFiles()), TOP_SHORTCUT_TEXT).known).toEqual([])
  })

  it('binds no keyboard event of its own and carries no shortcut word in any other top file', () => {
    expect(splitViolations(shortcutViolations(topFiles()), TOP_SHORTCUT_TEXT).rest).toEqual([])
  })

  it.fails('product bug: the toolbar has a command outside edit, view and validate', async () => {
    expect(splitViolations(await toolbarLines(), TOOLBAR_BUG).known).toEqual([])
  })

  it('keeps the menu bar to its six menus without a save or AI command and the toolbar free of node and connect tools', async () => {
    expect(splitViolations(await toolbarLines(), TOOLBAR_BUG).rest).toEqual([])
  })

  it.fails('product bug: the header has one designer-header-label, not two', () => {
    expect(splitViolations(headerLines(), LABEL_BUG).known).toEqual([])
  })

  it('keeps the header side groups at content width and clips the labels on narrow windows', () => {
    expect(splitViolations(headerLines(), LABEL_BUG).rest).toEqual([])
  })
})
