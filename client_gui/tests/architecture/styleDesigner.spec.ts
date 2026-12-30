import { describe, expect, it } from 'vitest'
import { themeTokenViolations } from '@testkit/rules/designerRules'
import { readSource, splitViolations } from '@testkit/rules/folderRules'
import { realRoots } from '@testkit/rules/sourceFiles'
import { blockFrom, ruleBodyOf, ruleByPattern, ruleFromSelector, ruleViolations, styleAfter, textExpectationViolations } from '@testkit/rules/styleRules'

const { srcRoot } = realRoots
const NARROW = '@media (max-width: 1120px)'
const INSPECTOR = 'features/designer/inspector/DesignerInspector.vue'
const MENU_VIEW = 'features/designer/contextMenu/DesignerContextMenu.vue'

describe('designer at narrow widths', () => {
  const narrow = () => blockFrom(readSource(srcRoot, 'app/App.vue'), NARROW) ?? ''

  it('keeps the full-screen app shell pinned to the viewport', () => {
    expect(textExpectationViolations('App.vue narrow block', narrow(), {
      has: [
        /\.gui-app-shell\.is-fullscreen\s*\{[^}]*height:\s*100vh;[^}]*overflow:\s*hidden;/,
        /\.gui-app-shell\.is-fullscreen \.gui-route-content\s*\{[^}]*overflow:\s*hidden;/,
      ],
    })).toEqual([])
  })

  it('lets ordinary screens still scroll as a page', () => {
    expect(textExpectationViolations('App.vue narrow block', narrow(), { has: [/\.gui-app-shell\s*\{[^}]*height:\s*auto;[^}]*overflow:\s*visible;/] })).toEqual([])
  })

  it('has no page-height minimum of its own in the designer shell at that width', () => {
    expect(textExpectationViolations('DesignerShell.vue', readSource(srcRoot, 'features/designer/shell/DesignerShell.vue'), { lacks: [NARROW] })).toEqual([])
  })
})

describe('scenario list', () => {
  it('draws a pass after a fix and a case carried out again after a fail in purple', () => {
    const style = styleAfter(readSource(srcRoot, 'features/documentWindow/TestScenarioList.vue'), '<style scoped>')
    expect(ruleViolations('TestScenarioList.vue', style, ruleFromSelector, [
      { selector: '.tsl-result--fixed', has: ['border-color: var(--fg2-purple, #9b72ff);', ' color: var(--fg2-purple, #9b72ff);'] },
      { selector: '.tsl-result--retested', has: ['border-color: var(--fg2-purple, #9b72ff);', ' color: var(--fg2-purple, #9b72ff);'] },
    ])).toEqual([])
    const caseWindow = styleAfter(readSource(srcRoot, 'features/designer/inspector/features/testSpec/windows/CaseWindow.vue'), '<style scoped>')
    expect(ruleViolations('CaseWindow.vue', caseWindow, ruleFromSelector, [
      { selector: '.execution--retested :deep(.inspector-segment-option.is-on)', has: [' color: var(--fg2-purple, #9b72ff);'] },
    ])).toEqual([])
  })
})

describe('designer tab strips at narrow widths', () => {
  it('keeps every inspector tab on screen: tabs shrink to the minimum and the strip never wraps', () => {
    const style = styleAfter(readSource(srcRoot, INSPECTOR), '<style scoped>')
    expect(ruleViolations('DesignerInspector.vue', style, ruleFromSelector, [
      // The gap and side padding come from the tab strip style, not from a CSS literal that could drift.
      { selector: '.designer-inspector-tabs', has: [/flex-wrap:\s*nowrap;/, /min-width:\s*0;/], lacks: [/\bgap:|\bpadding:/] },
      {
        selector: '.designer-inspector-tabs :deep(.ui-tab)',
        has: [/flex:\s*0 1 auto;/, /min-width:\s*var\(--inspector-tab-min-width\);/, /box-sizing:\s*border-box;/, /text-overflow:\s*ellipsis;/, /white-space:\s*nowrap;/],
      },
    ])).toEqual([])
  })

  const dockLines = (file: string, selector: string): string[] => {
    const style = styleAfter(readSource(srcRoot, `features/designer/shell/${file}`), '<style scoped>')
    const expectations = [
      { selector, has: [/flex-wrap:\s*nowrap;/] },
      {
        selector: `${selector} :deep(.ui-tab)`,
        has: [
          /flex:\s*1 1 0;/, /min-width:\s*0;/, /box-sizing:\s*border-box;/, /white-space:\s*nowrap;/, /overflow:\s*hidden;/, /text-overflow:\s*ellipsis;/,
          /border:\s*1px solid var\(--fg2-line-strong\);/,
        ],
      },
      { selector: `${selector} :deep(.ui-tab.is-active)`, has: [/background:\s*var\(--fg2-status-info-bg\);/] },
      ...(file === 'DesignerRightDock.vue'
        ? [
            { selector: '.designer-right-tab-icon', has: [/flex:\s*none;/] },
            { selector: '.designer-right-tab-label', has: [/min-width:\s*0;/, /text-overflow:\s*ellipsis;/] },
          ]
        : []),
    ]
    return ruleViolations(file, style, ruleFromSelector, expectations)
  }

  // The lines of each known bug; every other line of the same dock must stay empty.
  for (const [file, selector, bug, known] of [
    ['ExplorerModeTabs.vue', '.explorer-mode-tabs', 'ExplorerModeTabs.vue has no scoped tab rules', /: no rule for /],
    ['DesignerRightDock.vue', '.designer-right-tabs', 'the right dock tab rule lacks min-width: 0', /\.designer-right-tabs :deep\(\.ui-tab\) lacks \/min-width/],
  ] as const) {
    it.fails(`product bug: ${bug}`, () => {
      expect(splitViolations(dockLines(file, selector), known).known).toEqual([])
    })

    it(`keeps the other tab rules of ${file} to the shared dock tab style`, () => {
      expect(splitViolations(dockLines(file, selector), known).rest).toEqual([])
    })
  }
})

describe('test case window lines keep their height', () => {
  const CASE_WINDOW = 'features/designer/inspector/features/testSpec/windows/CaseWindow.vue'
  const SEGMENT = 'features/designer/inspector/parts/InspectorSegment.vue'

  it('holds every reason line and the result line to one line of fixed height, cut instead of wrapped', () => {
    const css = styleAfter(readSource(srcRoot, CASE_WINDOW), '<style scoped>')
    expect(ruleViolations('CaseWindow.vue', css, ruleFromSelector, [
      { selector: '.reason-slot', has: [/height:\s*16px;/, /overflow:\s*hidden;/, /flex:\s*none;/, /align-self:\s*stretch;/], lacks: [/min-height/, /flex-wrap:\s*wrap/] },
      { selector: '.slot-text', has: [/white-space:\s*nowrap;/, /text-overflow:\s*ellipsis;/, /overflow:\s*hidden;/, /min-width:\s*0;/] },
      // a button in flight keeps its width: the spinner is laid over the hidden label, not beside it.
      { selector: '.steady :deep(.ui-btn-spinner)', has: [/position:\s*absolute;/] },
      { selector: '.steady.is-loading :deep(.ui-btn-content)', has: [/visibility:\s*hidden;/] },
    ])).toEqual([])
  })

  it('keeps a result option\'s width while it is in flight', () => {
    const css = styleAfter(readSource(srcRoot, SEGMENT), '<style scoped>')
    expect(ruleViolations('InspectorSegment.vue', css, ruleFromSelector, [
      { selector: '.inspector-segment-option.is-loading .inspector-segment-label', has: [/visibility:\s*hidden;/] },
      { selector: '.inspector-segment-spinner', has: [/position:\s*absolute;/] },
    ])).toEqual([])
  })
})

describe('project explorer row styles', () => {
  const style = () => styleAfter(readSource(srcRoot, 'features/project/explorer/ExplorerRowFrame.vue'), '<style scoped>')

  it('gives the selected background to the selected line and the bar with a faint tint to the open line', () => {
    expect(ruleViolations('ExplorerRowFrame.vue', style(), ruleBodyOf(''), [
      { selector: '.explorer-row:hover', has: ['background: var(--explorer-row-hover-bg, var(--fg2-hover, rgba(255, 255, 255, 0.05)));'] },
      { selector: '.explorer-row.is-selected', has: ['background: var(--fg2-selected, var(--fg2-line));'], lacks: ['box-shadow'] },
      { selector: '.explorer-row.is-active', has: ['background: var(--fg2-status-info-bg);', 'box-shadow: inset 2px 0 0 var(--fg2-blue);'], lacks: ['--fg2-selected'] },
      { selector: '.explorer-node:focus-visible > .explorer-row', has: ['outline: 2px solid var(--fg2-focus);', 'outline-offset: -2px;'] },
    ])).toEqual([])
  })

  it('keeps the bar in the FlowGate theme, also under the focus outline, and hovers in grey', () => {
    expect(ruleViolations('ExplorerRowFrame.vue', style(), ruleBodyOf(':where(:root[data-flowgate-theme]) '), [
      { selector: '.explorer-row', has: ['--explorer-row-hover-bg: rgba(255, 255, 255, 0.12);'], lacks: ['background:'] },
      { selector: '.explorer-row.is-active', has: ['border-radius: 0 '], lacks: ['box-shadow', 'background'] },
      { selector: '.explorer-row.is-selected.is-active', has: ['background: var(--fg2-selected);'], lacks: ['box-shadow'] },
      {
        selector: '.explorer-node:focus-visible > .explorer-row.is-active',
        has: ['box-shadow: inset 4px 0 0 var(--fg2-side), inset 6px 0 0 var(--fg2-blue);'],
        lacks: ['outline'],
      },
    ])).toEqual([])
    expect(textExpectationViolations('ExplorerRowFrame.vue', style(), { lacks: ['box-shadow: none'] })).toEqual([])
  })
})

describe('designer context menu styles', () => {
  it('uses only theme tokens that the theme file defines', () => {
    expect(themeTokenViolations(readSource(srcRoot, MENU_VIEW), readSource(srcRoot, 'app/styles/theme.css'))).toEqual([])
  })

  it('carries the mock-up sizes in its source CSS: width 186 to 236, 5px padding, 33px items, 16px icon column', () => {
    const css = styleAfter(readSource(srcRoot, MENU_VIEW), '<style scoped>')
    expect(ruleViolations('DesignerContextMenu.vue', css, ruleByPattern, [
      {
        selector: '.designer-context-panel',
        has: [
          'min-width: min(186px, calc(100vw - 16px))', 'max-width: min(236px, calc(100vw - 16px))', 'max-height: calc(100vh - 16px)',
          'padding: 5px', 'border-radius: var(--fg2-control-radius-lg)', 'box-shadow: 0 14px 38px',
        ],
      },
      { selector: '.designer-context-item', has: ['gap: 10px', 'min-height: 33px', 'padding: 7px 9px', 'border-radius: 5px'] },
      { selector: '.designer-context-item[aria-disabled="true"]', has: ['opacity: 0.4'] },
      { selector: '.designer-context-icon', has: ['flex: 0 0 16px', 'font-size: 13px'] },
      { selector: '.designer-context-label', has: ['white-space: nowrap'] },
      { selector: '.designer-context-separator', has: ['height: 1px', 'margin: 5px'] },
    ])).toEqual([])
  })
})
