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
    const s = src('features/git/gitPanel.css')
    const rows = rule(s, '.gx-resolver-file')
    expect(rows).toContain('min-height: 34px')
    for (const row of ['.gx-file', '.gx-files-more', '.gw-folder-head', '.gw-row']) expect(s).toContain(`${TOUCH} ${row},\n`)
    expect(rule(s, '.gw-row .gw-icon')).toContain('min-height: 34px')
    expect(src('features/git/GitQuickActions.vue')).toContain(`${TOUCH} .li { min-height:34px }`)
  })
})
