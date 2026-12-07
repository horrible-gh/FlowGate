import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

const src = (path: string) => readFileSync(resolve(__dirname, '../../../src', path), 'utf8')
const css = (file: string) => src(`features/conversation/${file}`)
const TOUCH = "html[data-device]:not([data-device='desktop'])"

/** The body of the rule whose selector list ends with `selector` (the text between `{` and `}`). */
function rule(source: string, selector: string): string {
  const head = `${TOUCH} ${selector} {`
  const start = source.indexOf(head)
  expect(start, head).toBeGreaterThanOrEqual(0)
  return source.slice(start + head.length, source.indexOf('}', start))
}

/** The unscoped touch block (the last <style> of the file). */
const touchBlock = (source: string) => source.slice(source.lastIndexOf('<style>'))

// An ::after / ::before box is placed from the button's padding box, so a 1px border adds 1px to each inset:
// 36px button → inset -5px, 32px → -7px, 18px → -14px (44 = outer − 2 × border + 2 × |inset|).
describe('touch sizes: PC-like visible size, 44px touch areas counted with the border (F91-13)', () => {
  it('message header buttons stay 18px; ⧉ and ⋯ get 44×44 areas 26px apart', () => {
    const s = css('TimelineMessage.vue')
    expect(touchBlock(s)).not.toMatch(/min-(width|height): 44px/)
    expect(rule(s, '.tl-more .tlm-btn::after')).toContain('inset: -13px -14px -15px')
    expect(rule(s, '.tl-copy + .tl-sr + .tl-more')).toContain('margin-left: 21px')
    expect(rule(s, '.tl-retry::after')).toContain('height: 44px')
  })

  it('activity buttons are 28px and file rows 26px; ⧉ keeps clear of a button next to it', () => {
    const s = css('TimelineActivity.vue')
    expect(touchBlock(s)).not.toMatch(/min-(width|height): 44px/)
    expect(rule(s, '.tl-act-btn')).toContain('height: 28px')
    expect(rule(s, '.tl-act-btn::after')).toContain('inset: -9px -3px')
    expect(rule(s, '.tl-change-file')).toContain('min-height: 26px')
    expect(rule(s, '.tl-copy::after')).toContain('inset: -14px')
    expect(rule(s, '.tl-act-btn + .tl-sr + .tl-copy')).toContain('margin-left: 9px')
    expect(rule(s, '.tl-status .tl-copy')).toContain('margin-block: 5px')
  })

  it('the input line is 44px; mic and send are 36×36 with the same margins, 8px apart, 44×44 areas', () => {
    const s = css('ConversationComposer.vue')
    expect(rule(s, '.conv-input')).toContain('height: 44px')
    expect(rule(s, '.conv-input')).toContain('margin-right: 4px')
    const buttons = rule(s, '.conv-pill .cvb-mic')
    expect(buttons).toContain('width: 36px')
    expect(buttons).toContain('height: 36px')
    expect(buttons).toContain('margin: 4px 0')
    expect(s).toContain(`${TOUCH} .conv-send,\n${TOUCH} .conv-pill .cvb-mic {`)
    expect(rule(s, '.conv-pill .conv-stop-side')).toContain('margin-right: 8px')
    expect(rule(s, '.conv-pill .cvb-mic::after')).toContain('inset: -5px')
    expect(rule(s, '.conv-pill')).toContain('padding-right: 4px')
  })

  it('the row below the input has 32px buttons 12px apart with 44px areas', () => {
    const s = css('ConversationComposer.vue')
    expect(rule(s, '.conv-assist')).toContain('gap: 12px')
    expect(rule(s, '.conv-assist .ctm-btn')).toContain('width: 32px')
    expect(rule(s, '.conv-assist .cmp-model-btn::before')).toContain('inset: -7px')
    expect(rule(s, '.conv-assist .csm button::before')).toContain('inset: -7px -1px -7px 0')
    expect(rule(s, '.conv-compose .conv-quick button::after')).toContain('inset: -7px -1px')
  })

  it('the conversation head is 44px with 32px buttons', () => {
    const s = css('ConversationHeader.vue')
    expect(rule(s, '.conv-head')).toContain('height: 44px')
    expect(rule(s, '.conv-head-btn')).toContain('width: 32px')
    expect(rule(s, '.conv-head-btn::after')).toContain('inset: -7px')
  })

  it('Git file and folder rows are 34px list rows', () => {
    const s = src('features/git/gitPanelDiff.css')
    expect(src('features/git/gitPanel.css')).not.toContain('[data-device]')
    expect(rule(s, '.gx-resolver-file')).toContain('min-height: 34px')
    for (const row of ['.gx-file', '.gx-files-more', '.gw-folder-head', '.gw-row', '.gx-pick-item']) expect(s).toContain(`${TOUCH} ${row},\n`)
    expect(rule(s, '.gw-row .gw-icon::after')).toContain('inset: -1px -6px')
    expect(s).toContain(`${TOUCH} .gw-entry { height: 34px; }`)
    expect(src('features/git/GitQuickActions.vue')).toContain(`${TOUCH} .li { min-height:34px }`)
  })
})

describe('Git touch sizes: only input fields keep a visible 44px (F91-17)', () => {
  const git = (file: string) => src(`features/git/${file}`)
  const WIN = '.ui-modeless-panel:has(.station, .gx-window, .gxc-body, .gw-win)'

  it('in the Git panel stylesheet only input fields and the window title bar are 44px high', () => {
    const s = git('gitPanelDiff.css').replace(/\/\*[\s\S]*?\*\//g, '')
    const tall = [...s.matchAll(/([^{}]*)\{[^}]*min-height: 44px/g)].flatMap((m) => m[1].split(/,\n/).map((x) => x.trim()))
    expect(tall.length).toBeGreaterThan(0)
    for (const selector of tall) {
      expect(selector).toMatch(/\.(gx-input|gxc-row input|gxc-row select|gw-input|gw-select|gw-commit-input|gw-diff-search|ui-modeless-titlebar)$/)
    }
  })

  it('buttons are 32px with a centred 44px area; neighbouring areas are kept apart', () => {
    const s = git('gitPanelDiff.css')
    expect(rule(s, '.gw-diff-back')).toContain('height: 32px')
    expect(rule(s, '.gx-header .gx-header-refresh.ui-icon-btn')).toContain('width: 32px')
    const area = rule(s, '.gw-win-tab::after')
    expect(area).toContain('width: max(100%, 44px)')
    expect(area).toContain('height: max(100%, 44px)')
    expect(rule(s, '.gw-merge-field .gw-fetch::after')).toContain('right: -1px')
    expect(s).toContain(`${TOUCH} .gw-apply { --gw-merge-gap: 12px; }`)
    expect(rule(s, '.gw-row .gw-row-btns')).toContain('gap: 12px')
    expect(s).toContain(`${TOUCH} .gx-actions { row-gap: 12px; }`)
  })

  it('the Git windows title bar is like the file viewer: 32px buttons 12px apart, 44×44 areas', () => {
    const s = git('gitPanelDiff.css')
    expect(rule(s, `${WIN} .ui-modeless-titlebar`)).toContain('min-height: 44px')
    expect(rule(s, `${WIN} .ui-modeless-titlebar-actions`)).toContain('gap: 12px')
    expect(rule(s, `${WIN} .ui-modeless-titlebar-actions [data-modeless-action]`)).toContain('height: 32px')
    expect(rule(s, `${WIN} .ui-modeless-titlebar-actions [data-modeless-action]::after`)).toContain('width: 44px')
  })

  it('quick actions, the panel footer and the station window keep 44px only on inputs', () => {
    const q = git('GitQuickActions.vue')
    expect(q.match(/min-height:44px/g)).toHaveLength(1)
    expect(q).toContain(`${TOUCH} .pick { min-height:44px; font-size:16px }`)
    expect(q).toContain(`${TOUCH} .ib.sm { position:relative; width:32px; height:32px }`)
    expect(q).toContain(`${TOUCH} .mseg button::after { content:''; position:absolute; inset:-7px -1px -7px 0 }`)
    expect(q).toContain(`${TOUCH} .gq-diff::after { content:''; position:absolute; inset:0 -8px }`)
    const footer = git('GitWorktreePanel.vue')
    expect(footer).not.toContain('min-height:44px')
    expect(footer).toContain(`${TOUCH} .gq-footer button { position:relative; width:32px; height:32px }`)
    const station = git('GitStationWindow.vue')
    expect(station.match(/min-height:44px/g)).toHaveLength(1)
    expect(station).toContain(`${TOUCH} .station input { min-height:44px; font-size:16px }`)
    expect(station).toContain(`${TOUCH} .station-list button { min-height:34px }`)
  })

  it('touch areas stay inside their row and are not clipped; a file or folder row is pressable end to end', () => {
    const s = git('gitPanelDiff.css')
    // The minimized connect window: the title lets the 44px area out, the button clips its own text.
    const title = rule(s, `${WIN} .ui-modeless-title:has(> .gxc-restore)`)
    expect(title).toContain('position: relative')
    expect(title).toContain('overflow: visible')
    const restore = rule(s, `${WIN} .gxc-restore`)
    expect(restore).toContain('overflow: hidden')
    expect(restore).not.toContain('position: relative')
    expect(rule(s, `${WIN} .gxc-restore::after`)).toContain('height: 44px')
    // The quick actions diff button is as high as its row inside the bottom border (33px), not 34px.
    const q = git('GitQuickActions.vue')
    expect(q).toContain(`${TOUCH} .gq-diff { position:relative; align-self:stretch; min-width:28px }`)
    expect(q).not.toMatch(/\.gq-diff \{[^}]*min-height/)
    // File rows and folder heads are labels of their checkbox on a phone or tablet; the PC keeps a <div>.
    for (const file of ['GitChangeRow.vue', 'GitChangeFolder.vue']) expect(git(file)).toContain(`:is="isDesktop ? 'div' : 'label'"`)
    expect(s).toContain(`${TOUCH} .gw-row { padding-right: 6px; }`)
  })
})
