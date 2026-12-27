import { describe, expect, it } from 'vitest'
import { readSource } from '@testkit/rules/folderRules'
import { realRoots } from '@testkit/rules/sourceFiles'
import {
  blockFrom, lastStyleBlock, ruleBodyOf, ruleFromSelector, ruleViolations, styleAfter, tallSelectorViolations, textExpectationViolations,
} from '@testkit/rules/styleRules'

const { srcRoot } = realRoots
const TOUCH = "html[data-device]:not([data-device='desktop'])"
const conversation = (file: string) => readSource(srcRoot, `features/conversation/${file}`)
const git = (file: string) => readSource(srcRoot, `features/git/${file}`)
const styleOf = (file: string) => (file.endsWith('.vue') ? styleAfter(git(file), '<style') : git(file))
const touchRule = ruleBodyOf(`${TOUCH} `)
const WIN = '.ui-modeless-panel:has(.station, .gx-window, .gxc-body, .gw-win)'
const NO_TALL_AREA = { lacks: [/min-(width|height): 44px/] }

describe('composer AI picker popover width', () => {
  it('makes the composer an inline-size container', () => {
    expect(ruleViolations('conversationComposer.css', conversation('conversationComposer.css'), ruleFromSelector, [
      { selector: '.conv-compose', has: [/container-type:\s*inline-size;/] },
    ])).toEqual([])
  })

  it('caps the popover to the composer width, border included', () => {
    expect(ruleViolations('ComposerModelPicker.vue', styleAfter(conversation('ComposerModelPicker.vue'), '<style'), ruleFromSelector, [
      {
        selector: '.cmp-model-pop',
        has: [/left:\s*0;/, /box-sizing:\s*border-box;/, /max-width:\s*min\(360px,\s*100cqw\);/, /min-width:\s*min\(220px,\s*100cqw\);/],
        lacks: [/vw\)/],
      },
    ])).toEqual([])
  })
})

describe('touch sizes: desktop-like visible size, 44px touch areas counted with the border', () => {
  it('keeps message header buttons small, with 44×44 areas 26px apart', () => {
    const text = conversation('TimelineMessage.vue')
    expect(textExpectationViolations('TimelineMessage.vue touch block', lastStyleBlock(text), NO_TALL_AREA)).toEqual([])
    expect(ruleViolations('TimelineMessage.vue', text, touchRule, [
      { selector: '.tl-more .tlm-btn::after', has: ['inset: -13px -14px -15px'] },
      { selector: '.tl-copy + .tl-sr + .tl-more', has: ['margin-left: 21px'] },
      { selector: '.tl-retry::after', has: ['height: 44px'] },
    ])).toEqual([])
  })

  it('keeps activity buttons at 28px and file rows at 26px, with the copy button clear of its neighbour', () => {
    const text = conversation('TimelineActivity.vue')
    expect(textExpectationViolations('TimelineActivity.vue touch block', lastStyleBlock(text), NO_TALL_AREA)).toEqual([])
    expect(ruleViolations('TimelineActivity.vue', text, touchRule, [
      { selector: '.tl-act-btn', has: ['height: 28px'] },
      { selector: '.tl-act-btn::after', has: ['inset: -9px -3px'] },
      { selector: '.tl-change-file', has: ['min-height: 26px'] },
      { selector: '.tl-copy::after', has: ['inset: -14px'] },
      { selector: '.tl-act-btn + .tl-sr + .tl-copy', has: ['margin-left: 9px'] },
      { selector: '.tl-status .tl-copy', has: ['margin-block: 5px'] },
    ])).toEqual([])
  })

  it('makes the input line 44px, with mic and send buttons of 36×36 and 44×44 areas', () => {
    const text = conversation('ConversationComposer.vue')
    expect(ruleViolations('ConversationComposer.vue', text, touchRule, [
      { selector: '.conv-input', has: ['height: 44px', 'margin-right: 4px'] },
      { selector: '.conv-pill .cvb-mic', has: ['width: 36px', 'height: 36px', 'margin: 4px 0'] },
      { selector: '.conv-pill .conv-stop-side', has: ['margin-right: 8px'] },
      { selector: '.conv-pill .cvb-mic::after', has: ['inset: -5px'] },
      { selector: '.conv-pill', has: ['padding-right: 4px'] },
    ])).toEqual([])
    expect(textExpectationViolations('ConversationComposer.vue', text, { has: [`${TOUCH} .conv-send,\n${TOUCH} .conv-pill .cvb-mic {`] })).toEqual([])
  })

  it('gives the row below the input 32px buttons 12px apart with 44px areas', () => {
    expect(ruleViolations('ConversationComposer.vue', conversation('ConversationComposer.vue'), touchRule, [
      { selector: '.conv-assist', has: ['gap: 12px'] },
      { selector: '.conv-assist .ctm-btn', has: ['width: 32px'] },
      { selector: '.conv-assist .cmp-model-btn::before', has: ['inset: -7px'] },
      { selector: '.conv-assist .csm button::before', has: ['inset: -7px -1px -7px 0'] },
      { selector: '.conv-compose .conv-quick button::after', has: ['inset: -7px -1px'] },
    ])).toEqual([])
  })

  it('makes the conversation head 44px with 32px buttons', () => {
    expect(ruleViolations('ConversationHeader.vue', conversation('ConversationHeader.vue'), touchRule, [
      { selector: '.conv-head', has: ['height: 44px'] },
      { selector: '.conv-head-btn', has: ['width: 32px'] },
      { selector: '.conv-head-btn::after', has: ['inset: -7px'] },
    ])).toEqual([])
  })

  it('makes git file and folder rows 34px list rows', () => {
    const diff = git('gitPanelDiff.css')
    expect(textExpectationViolations('gitPanel.css', git('gitPanel.css'), { lacks: ['[data-device]'] })).toEqual([])
    expect(ruleViolations('gitPanelDiff.css', diff, touchRule, [
      { selector: '.gx-resolver-file', has: ['min-height: 34px'] },
      { selector: '.gw-row .gw-icon::after', has: ['inset: -1px -6px'] },
    ])).toEqual([])
    expect(textExpectationViolations('gitPanelDiff.css', diff, {
      has: [
        ...['.gx-file', '.gx-files-more', '.gw-folder-head', '.gw-row', '.gx-pick-item'].map((row) => `${TOUCH} ${row},\n`),
        `${TOUCH} .gw-entry { height: 34px; }`,
      ],
    })).toEqual([])
    expect(textExpectationViolations('GitQuickActions.vue', git('GitQuickActions.vue'), { has: [`${TOUCH} .li { min-height:34px }`] })).toEqual([])
  })
})

describe('git touch sizes: only input fields keep a visible 44px', () => {
  it('makes only input fields and the window title bar 44px high in the git panel stylesheet', () => {
    expect(tallSelectorViolations(
      'gitPanelDiff.css',
      git('gitPanelDiff.css'),
      /\.(gx-input|gxc-row input|gxc-row select|gw-input|gw-select|gw-commit-input|gw-diff-search|ui-modeless-titlebar)$/,
    )).toEqual([])
  })

  it('makes buttons 32px with a centred 44px area and keeps neighbouring areas apart', () => {
    const diff = git('gitPanelDiff.css')
    expect(ruleViolations('gitPanelDiff.css', diff, touchRule, [
      { selector: '.gw-diff-back', has: ['height: 32px'] },
      { selector: '.gx-header .gx-header-refresh.ui-icon-btn', has: ['width: 32px'] },
      { selector: '.gw-win-tab::after', has: ['width: max(100%, 44px)', 'height: max(100%, 44px)'] },
      { selector: '.gw-merge-field .gw-fetch::after', has: ['right: -1px'] },
      { selector: '.gw-row .gw-row-btns', has: ['gap: 12px'] },
    ])).toEqual([])
    expect(textExpectationViolations('gitPanelDiff.css', diff, { has: [`${TOUCH} .gw-apply { --gw-merge-gap: 12px; }`, `${TOUCH} .gx-actions { row-gap: 12px; }`] })).toEqual([])
  })

  it('makes the git windows title bar like the file viewer: 32px buttons 12px apart, 44×44 areas', () => {
    expect(ruleViolations('gitPanelDiff.css', git('gitPanelDiff.css'), touchRule, [
      { selector: `${WIN} .ui-modeless-titlebar`, has: ['min-height: 44px'] },
      { selector: `${WIN} .ui-modeless-titlebar-actions`, has: ['gap: 12px'] },
      { selector: `${WIN} .ui-modeless-titlebar-actions [data-modeless-action]`, has: ['height: 32px'] },
      { selector: `${WIN} .ui-modeless-titlebar-actions [data-modeless-action]::after`, has: ['width: 44px'] },
    ])).toEqual([])
  })

  it('keeps 44px only on inputs in the quick actions, the panel footer and the station', () => {
    expect(textExpectationViolations('GitQuickActions.vue', git('GitQuickActions.vue'), {
      counts: [{ pattern: /min-height:44px/, times: 1 }],
      has: [
        `${TOUCH} .pick { min-height:44px; font-size:16px }`,
        `${TOUCH} .ib.sm { position:relative; width:32px; height:32px }`,
        `${TOUCH} .mseg button::after { content:''; position:absolute; inset:-7px -1px -7px 0 }`,
        `${TOUCH} .gq-diff::after { content:''; position:absolute; inset:0 -8px }`,
      ],
    })).toEqual([])
    expect(textExpectationViolations('GitWorktreePanel.vue', git('GitWorktreePanel.vue'), {
      lacks: ['min-height:44px'],
      has: [`${TOUCH} .gq-footer button { position:relative; width:32px; height:32px }`],
    })).toEqual([])
    expect(textExpectationViolations('GitStation.vue', git('GitStation.vue'), { lacks: ['min-height:44px'] })).toEqual([])
    expect(textExpectationViolations('GitStationBranches.vue', git('GitStationBranches.vue'), {
      counts: [{ pattern: /min-height:44px/, times: 1 }],
      has: [`${TOUCH} .branches input { min-height:44px; font-size:16px }`, `${TOUCH} .branch-row button { min-height:34px }`],
    })).toEqual([])
    expect(textExpectationViolations('GitStationActions.vue', git('GitStationActions.vue'), {
      counts: [{ pattern: /min-height:44px/, times: 1 }],
      has: [`${TOUCH} .popup select { min-height:44px; font-size:16px }`],
    })).toEqual([])
  })

  it('keeps the buttons of the station graph bar in view where it is narrow, and opens the side columns below it', () => {
    const graph = git('GitStationGraph.vue')
    const station = git('GitStation.vue')
    const SIDES = '.station-columns .station-left,.station-columns .station-right'
    const NARROW = '@container (width < 802px)'
    // Beside the side columns the bar goes on to another line instead of pushing a button out of the clipped window.
    expect(ruleViolations('GitStationGraph.vue', graph, ruleFromSelector, [
      { selector: '.graph-bar', has: ['flex-wrap: wrap', 'min-height: 50px'], lacks: [/[^-]height:/, 'overflow'] },
    ])).toEqual([])
    // Alone it is lower and keeps one line, where only the switch gets narrower. A phone has no graph.
    expect(ruleViolations('GitStationGraph.vue one line', blockFrom(graph, NARROW) ?? '', ruleFromSelector, [
      { selector: '.graph-bar', has: ['flex-wrap: nowrap', 'min-height: 42px', 'padding: 4px 10px'], lacks: [/[^-]height:/] },
      { selector: '.graph-modes', has: ['flex: 0 1 auto', 'min-width: 0'] },
    ])).toEqual([])
    // The least three columns are 200 + 360 + 240px inside a border of 1px on each side.
    expect(ruleViolations('GitStation.vue', blockFrom(station, NARROW) ?? '', ruleFromSelector, [
      { selector: '.station-columns', has: ['grid-template-columns:minmax(0, 1fr)'] },
      { selector: SIDES, has: ['top:50px'] },
    ])).toEqual([])
    expect(textExpectationViolations('GitStation.vue', station, { has: ['LEAST: Widths = { left: 200, right: 240 }', 'CENTER_LEAST = 360'], lacks: ['760px', '800px'] })).toEqual([])
    // What keeps a merge back is a warning; only a wrong name is an error.
    expect(ruleViolations('GitStationActions.vue', git('GitStationActions.vue'), ruleFromSelector, [
      { selector: '\n.popup-stop', has: ['var(--fg2-status-warning-fg)'] },
      { selector: '.popup-stop.is-error', has: ['var(--fg2-status-danger-fg)'] },
    ])).toEqual([])
  })

  it('shows the base on the graph bar without its folder rather than a part of each, and a row of the graph in one colour', () => {
    expect(ruleViolations('GitStation.vue', git('GitStation.vue'), ruleFromSelector, [
      { selector: '.station-base', has: ['flex:1 0 84px', 'min-width:84px', 'max-width:max-content', 'justify-items:end', 'overflow:hidden'] },
      { selector: '.station-base-box', has: ['min-width:84px', 'max-width:100%'] },
      { selector: '.station-base-box.is-whole', has: ['width:max-content', 'max-width:none', 'visibility:hidden'] },
      { selector: '.station-base-text', has: ['min-width:0', 'text-overflow:ellipsis'] },
      { selector: '.station-band > span', has: ['monospace'] },
    ])).toEqual([])
    expect(ruleViolations('GitStationGraph.vue', git('GitStationGraph.vue'), ruleFromSelector, [
      { selector: '.graph-scroll', has: ['overflow: hidden auto'] },
      { selector: '.graph-row', has: ['background: var(--row)'] },
      { selector: '.graph-row.is-tight', has: ['gap: 5px', 'padding-right: 4px'] },
      { selector: '.is-tight :is(.graph-lines, .graph-open)', has: ['margin-right: 3px'] },
      { selector: '.graph-end', has: ['box-sizing: border-box', 'overflow: hidden', 'text-overflow: ellipsis'] },
      { selector: '.graph-more-text', has: ['min-width: 0', 'text-overflow: ellipsis'] },
      { selector: '.is-over .graph-side', has: ['position: absolute'], lacks: ['background'] },
      { selector: '.is-over .graph-acts', has: ['padding: 0 4px 0 5px', 'linear-gradient(var(--row), var(--row)), var(--fg2-panel)'], lacks: ['box-sizing'] },
      { selector: '\n.graph-acts', has: ['gap: 3px'] },
      { selector: '.graph .graph-act', has: ['width: 28px'] },
      { selector: '.graph .is-over .graph-act', has: ['min-width: 0'] },
    ])).toEqual([])
    // The graph counts the padding of the icons into their greatest width.
    expect(ruleViolations('theme.css', readSource(srcRoot, 'app/styles/theme.css'), ruleFromSelector, [
      { selector: '*::after', has: ['box-sizing: border-box'] },
    ])).toEqual([])
  })

  it('gives the station on a phone the sizes of its design over the touch sizes', () => {
    expect(ruleViolations('GitStationPhone.vue', git('GitStationPhone.vue'), ruleFromSelector, [
      { selector: '.phone-bar', has: ['position: sticky', 'linear-gradient(var(--fg2-inset-bg), var(--fg2-inset-bg)), var(--fg2-panel)'] },
      { selector: '.phone-act', has: ['height: 40px'] },
      { selector: '.phone-commits button', has: ['min-height: 44px'] },
    ])).toEqual([])
    expect(ruleViolations('GitStationBranches.vue', git('GitStationBranches.vue'), ruleFromSelector, [
      { selector: 'html[data-device] .branches.is-phone input', has: ['height: 40px', 'min-height: 0', 'font-size: 16px'] },
      { selector: '.branches.is-phone .branch-row button', has: ['height: 44px'] },
    ])).toEqual([])
    expect(ruleViolations('GitStationActions.vue', git('GitStationActions.vue'), ruleFromSelector, [
      { selector: '.popup.is-sheet', has: ['right: 0', 'bottom: 0', 'left: 0', 'width: auto'] },
      { selector: 'html[data-device] .popup.is-sheet select', has: ['height: 42px', 'min-height: 0', 'font-size: 16px'] },
    ])).toEqual([])
  })

  it('leaves every off-scale size, corner and dashed line of the git feature to the FlowGate theme names', () => {
    const files = [
      'gitPanel.css', 'gitPanelConnect.css', 'gitPanelWorktree.css', 'gitPanelApply.css', 'gitPanelDiff.css', 'GitAbortFailures.vue', 'GitConflictCard.vue',
      'GitQuickActions.vue', 'GitWorktreePanel.vue', 'GitStation.vue', 'GitStationActions.vue', 'GitStationBranches.vue', 'GitStationDetail.vue', 'GitStationGraph.vue', 'GitStationPhone.vue',
    ]
    for (const file of files) {
      expect(textExpectationViolations(file, styleOf(file), {
        lacks: [/font(-size)?:\s*(\d+ )?(9|10)(\.5)?px/, /font(-size)?:\s*(\d+ )?1[1-4]\.5px/, /border-radius:\s*[467]px/, /(solid|\dpx|style:)\s*(dashed|dotted)/],
      })).toEqual([])
    }
  })

  it('keeps touch areas inside their row, unclipped, and makes a file or folder row pressable end to end', () => {
    const diff = git('gitPanelDiff.css')
    expect(ruleViolations('gitPanelDiff.css', diff, touchRule, [
      // The minimized connect window: the title lets the 44px area out, the button clips its own text.
      { selector: `${WIN} .ui-modeless-title:has(> .gxc-restore)`, has: ['position: relative', 'overflow: visible'] },
      { selector: `${WIN} .gxc-restore`, has: ['overflow: hidden'], lacks: ['position: relative'] },
      { selector: `${WIN} .gxc-restore::after`, has: ['height: 44px'] },
    ])).toEqual([])
    expect(textExpectationViolations('GitQuickActions.vue', git('GitQuickActions.vue'), {
      // The diff button is as high as its row inside the bottom border, not 34px.
      has: [`${TOUCH} .gq-diff { position:relative; align-self:stretch; min-width:28px }`],
      lacks: [/\.gq-diff \{[^}]*min-height/],
    })).toEqual([])
    // File rows and folder heads are labels of their checkbox on a phone or tablet; the desktop keeps a <div>.
    for (const file of ['GitChangeRow.vue', 'GitChangeFolder.vue']) {
      expect(textExpectationViolations(file, git(file), { has: [`:is="isDesktop ? 'div' : 'label'"`] })).toEqual([])
    }
    expect(textExpectationViolations('gitPanelDiff.css', diff, { has: [`${TOUCH} .gw-row { padding-right: 6px; }`] })).toEqual([])
  })
})
