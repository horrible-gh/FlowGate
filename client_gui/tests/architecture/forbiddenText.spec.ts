import { describe, expect, it } from 'vitest'
import { readClientFile, splitViolations } from '@testkit/rules/folderRules'
import {
  appDictionaryParts, clientFolders, codeFilesOf, nativeDialogUses, nativeDialogViolations, productNameLiteralViolations,
  removedNameViolations, slotLineKeyViolations,
} from '@testkit/rules/forbiddenText'
import { realRoots } from '@testkit/rules/sourceFiles'
import { textExpectationViolations } from '@testkit/rules/styleRules'

const { srcRoot, testsRoot } = realRoots

// The files that show the product name; every locale folder of the app dictionaries is added to them.
const NAME_FILES = [
  'src/app/i18n/ko.ts', 'src/app/i18n/en.ts', 'src/app/i18n/ja.ts',
  'src/shared/i18n/ko.ts', 'src/shared/i18n/en.ts', 'src/shared/i18n/ja.ts',
  'src/features/documentWindow/specialDocumentModel.ts', 'src/app/components/Topbar.vue',
  'src/app/components/Sidebar.vue', 'src/login/LoginApp.vue', 'src/features/designer/top/DesignerHeader.vue',
  'scripts/third-party-notices.ts', 'index.html', 'login.html',
]

// The removed name is put together here so this file does not spell it either.
const REMOVED_NAME = ['after', 'review'].join('_')
// The exact lines of each known bug. A line that is not listed here is a new violation and stays in the rest of its judgment.
const REMOVED_NAME_BUG = [
  'ai/cardSettings/messages.ts', 'designer/center/graph/cardStateView.ts', 'designer/inspector/features/settings/SettingsTab.vue',
  'designer/inspector/features/settings/cardRolesModel.ts', 'designer/inspector/features/settings/cardSettingsModel.ts',
  'designer/inspector/features/settings/useSettingsFieldText.ts', 'designer/inspector/parts/InspectorRunSettings.vue',
].map((path) => `src/features/${path}: ${REMOVED_NAME}`)
const DICTIONARY_PART_BUG = [
  'ko/designerPanels.ts', 'ko/settings.ts', 'ko/settingsScopes.ts', 'ko/settingsSystem.ts', 'en/designerPanels.ts', 'en/settings.ts', 'ja/designerPanels.ts', 'ja/settings.ts',
].map((path) => `src/app/i18n/${path}`)
const SLOT_CALLERS = [
  'DesignSlots.vue', 'GateSlots.vue', 'RequirementSlots.vue', 'ResearchSlots.vue', 'TaskSlots.vue', 'TestSpecTab.vue', 'WorkPlanTab.vue',
]
const productNameLines = (): string[] => {
  const parts = ['ko', 'en', 'ja'].flatMap((locale) => appDictionaryParts(srcRoot, locale))
  return productNameLiteralViolations(srcRoot, [...NAME_FILES, ...parts])
}
const slotLines = (): string[] => slotLineKeyViolations(srcRoot, SLOT_CALLERS)

describe('no browser-native dialogs', () => {
  it('catches native dialog uses', () => {
    for (const code of [
      "if (window.confirm('x')) go()",
      "window.alert('x')",
      "const name = window.prompt('x')",
      "globalThis.confirm('x')",
      'const ask = window.confirm',
      "if (confirm('x')) go()",
      "alert('x')",
      '<button @click="confirm(\'x\')">x</button>',
    ]) {
      expect(nativeDialogUses(code), code).toHaveLength(1)
    }
    expect(nativeDialogUses("const a = 1\n\nwindow.confirm('x')")).toEqual(["3  window.confirm('x')"])
  })

  it('leaves same-named members, declarations, locals and comments alone', () => {
    for (const code of [
      "session.confirm('x')",
      "ctx.confirm({ title: 'x' })",
      'openConfirm()',
      'async function confirm(): Promise<void> {}',
      '  confirm(request: GitConfirmRequest, stillValid?: () => boolean): void',
      '  confirm(): Promise<void>',
      "const { worktree, confirm } = useGitWorktree()\nconfirm({ title: 'x' })",
      '// the confirm() service layer',
      ' * a confirm (the large badge)',
      '<!-- triangle-alert (alert) -->',
      "const ops = ['confirm']",
      '<div role="alert" @confirm="onConfirm" />',
    ]) {
      expect(nativeDialogUses(code), code).toEqual([])
    }
  })

  it('has none in src', () => {
    expect(codeFilesOf(srcRoot)).toContain('app/App.vue')
    expect(nativeDialogViolations(srcRoot)).toEqual([])
  })
})

describe('removed or fixed words', () => {
  it.fails('product bug: the removed run-after-review setting name still appears in seven source files', () => {
    expect(splitViolations(removedNameViolations(clientFolders(srcRoot, testsRoot)), REMOVED_NAME_BUG).known).toEqual([])
  })

  it('keeps the other removed names out of src, preview and the specs', () => {
    expect(splitViolations(removedNameViolations(clientFolders(srcRoot, testsRoot)), REMOVED_NAME_BUG).rest).toEqual([])
  })

  it.fails('product bug: app dictionary part files write the product name as a literal', () => {
    expect(splitViolations(productNameLines(), DICTIONARY_PART_BUG).known).toEqual([])
  })

  it('writes the product name as a literal only in the files that may', () => {
    expect(splitViolations(productNameLines(), DICTIONARY_PART_BUG).rest).toEqual([])
  })

  it('lets the build fill both html titles from the constant', () => {
    for (const file of ['index.html', 'login.html']) {
      expect(textExpectationViolations(file, readClientFile(srcRoot, file), { has: ['<title>%PRODUCT_NAME%</title>'] })).toEqual([])
    }
    expect(textExpectationViolations('vite.config.ts', readClientFile(srcRoot, 'vite.config.ts'), { has: ['replace(/%PRODUCT_NAME%/g, PRODUCT_NAME)'] })).toEqual([])
  })

  it.fails('product bug: TestSpecTab.vue no longer calls openCardLineAction', () => {
    expect(splitViolations(slotLines(), ['missing caller: TestSpecTab.vue']).known).toEqual([])
  })

  it('has every other slot list call openCardLineAction with the kind key and open no other window opener', () => {
    expect(splitViolations(slotLines(), ['missing caller: TestSpecTab.vue']).rest).toEqual([])
  })
})
