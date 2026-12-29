import { describe, expect, it } from 'vitest'
import {
  exactImportViolations, importPresenceViolations, importViolations, lineCountViolations, pathViolations, readFiles, readFolder,
  splitViolations, allowedPathViolations, filesUnder, unscopedStyleViolations,
} from '@testkit/rules/folderRules'
import { importSpecifiers } from '@testkit/rules/importScan'
import { realRoots } from '@testkit/rules/sourceFiles'

const { srcRoot } = realRoots
const STYLED = /\.(?:ts|vue|css)$/
const dashboard = () => readFolder(srcRoot, 'app/dashboard', { extensions: STYLED })
const wholeSource = () => readFolder(srcRoot, '', { extensions: STYLED })

// The exact lines of each known bug. A line that is not listed here is a new violation and fails the plain check of its judgment.
const APP_IMPORT_BUG = [
  'app/App.vue: import unexpected: ./components/ForbiddenNotice.vue',
  'app/App.vue: import unexpected: ./mobile/mobileMessages',
  'app/App.vue: import unexpected: @/core/device',
]
const UNSCOPED_STYLE_BUG = [
  'components/ui/Combobox.vue', 'components/ui/FloatingTip.vue', 'components/ui/Input.vue', 'features/conversation/ConversationComposer.vue',
  'features/conversation/ConversationHeader.vue', 'features/conversation/TimelineActivity.vue', 'features/conversation/TimelineMessage.vue',
  'features/designer/fileMenu/DesignerFlowCreateDialog.vue', 'features/designer/fileMenu/FlowBaseBranchDialog.vue', 'features/files/FileViewerWindow.vue',
  'features/settings/components/AgentEditDialog.vue',
].map((path) => `${path}: <style>`)
  .concat(['features/settings/views/WorkspaceDetailView.vue: <style src="./workspaceTeamLinks.css">'])
const unscopedLines = () => unscopedStyleViolations(wholeSource().filter((file) => file.path.endsWith('.vue')))

const APP_IMPORTS = [
  // The one connection banner while the server cannot be reached.
  './components/ConnectionBanner.vue',
  './components/Sidebar.vue',
  './components/Topbar.vue',
  // The tab screens beside the Designer and their taskbar.
  './workspace/WorkspaceFrame.vue',
  './workspace/workspace',
  // How the Designer is shown to open a Flow from a question.
  '@/core/overlay/flowOpenPort',
  '@/core/overlay/panes',
  '@/features/documentWindow',
  '@/features/licenses',
  '@/features/project',
  // The Q&A windows opened outside the Designer (notifications).
  '@/features/qna',
  // The merge windows load with the Designer (defineAsyncComponent).
  'vue',
  'vue-router',
]
const appImportLines = () => exactImportViolations(readFiles(srcRoot, ['app/App.vue'])[0]!, APP_IMPORTS)

describe('app shell and dashboard boundaries', () => {
  it('keeps the dashboard in app/dashboard and removes the placeholder view', () => {
    expect(pathViolations(srcRoot, { present: ['app/dashboard/DashboardView.vue'], absent: ['app/views/DashboardPlaceholderView.vue'] })).toEqual([])
  })

  it('lets app/dashboard reach the project feature only through its public open interface', () => {
    const violations = importViolations(dashboard(), {
      forbidden: /^@shared\/(api|projects|auth)|^axios$|^pinia$|^@\/features\//,
      except: (_path, specifier) => specifier === '@/features/project',
    })
    expect(violations).toEqual([])
  })

  it('lets only the dashboard view, not the presentational action card, reach the project public surface', () => {
    const [view, card] = readFiles(srcRoot, ['app/dashboard/DashboardView.vue', 'app/dashboard/DashboardActionCard.vue'])
    expect(importPresenceViolations(view!, { has: ['@/features/project'] })).toEqual([])
    expect(importPresenceViolations(card!, { lacks: ['@/features/project'] })).toEqual([])
  })

  it('keeps every dashboard component under 320 lines', () => {
    expect(lineCountViolations(dashboard().filter((file) => file.path.endsWith('.vue')), 320)).toEqual([])
  })

  it.fails('product bug: App.vue imports ForbiddenNotice, mobileMessages and core/device beyond the layout-only list', () => {
    expect(splitViolations(appImportLines(), APP_IMPORT_BUG).known).toEqual([])
  })

  it('imports every module of the layout-only list in App.vue and no other module beyond the three known ones', () => {
    expect(splitViolations(appImportLines(), APP_IMPORT_BUG).rest).toEqual([])
  })

  it('never embeds or imports the earlier version screens', () => {
    const violations = importViolations(wholeSource(), { body: /<iframe/i, forbidden: /client\/src\/|MainPanel|\/main\/components\// })
    expect(violations).toEqual([])
  })

  it.fails('product bug: twelve style tags in ui, conversation, designer, files and settings files are not scoped', () => {
    expect(splitViolations(unscopedLines(), UNSCOPED_STYLE_BUG).known).toEqual([])
  })

  it('scopes every other style tag', () => {
    expect(splitViolations(unscopedLines(), UNSCOPED_STYLE_BUG).rest).toEqual([])
  })

  it('imports no earlier version global stylesheet and loads the theme from main', () => {
    expect(importViolations(wholeSource(), { body: /@shared\/(app|variables)\.css/ })).toEqual([])
    const [main] = readFiles(srcRoot, ['app/main.ts'])
    expect(importSpecifiers(main!.text)).toContain('./styles/theme.css')
  })

  it('keeps components to its readme and the four shared groups', () => {
    expect(allowedPathViolations(filesUnder(srcRoot, 'components'), /^(README\.md|(ui|explorer|inspector|flow)\/)/, ['README.md'])).toEqual([])
  })

  it('keeps the ui primitives free of feature, API, store and router meaning', () => {
    const primitives = readFolder(srcRoot, 'components/ui')
    expect(primitives.length).toBeGreaterThan(0)
    expect(importViolations(primitives, { forbidden: /^@shared\/(api|projects|auth)|^axios$|^pinia$|^@\/features\/|^vue-router$/ })).toEqual([])
  })
})
