import { DOMWrapper, type VueWrapper } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'
import i18n from '@shared/i18n'
import { APP_MESSAGES } from '@/app/i18n'
import RunChangeWindow from '@/features/conversation/RunChangeWindow.vue'
import { mountApp } from '@testkit/mount/mountApp'
import { deferred } from '@testkit/time/deferred'
import { settle } from '@testkit/time/settle'
import { CHANGE_CHAT, PATH_A, PATH_B, changeActivity, storedDiff } from '@testkit/seed/features/conversation/runChangeData'
import type { RunFileDiff, WorkChangeActivity } from '@/features/conversation/types'

// The change window's window-local `Changed / All` view mode.
let wrapper: VueWrapper | null = null

type Answers = Record<string, RunFileDiff | Error>
function loader(answers: Answers) {
  return vi.fn(async (_chat: string, runId: string, path: string) => {
    const answer = answers[`${runId}\n${path}`]
    if (!answer) throw new Error('missing fixture')
    if (answer instanceof Error) throw answer
    return structuredClone(answer)
  })
}
const DEFAULT: Answers = {
  [`R1\n${PATH_A}`]: storedDiff('keep 1\nold\nkeep 2\n', 'keep 1\nnew\nkeep 2\n', PATH_A, 'R1'),
  [`R1\n${PATH_B}`]: storedDiff('b old\n', 'b new\n', PATH_B, 'R1'),
  [`R2\n${PATH_A}`]: storedDiff('r2 old\n', 'r2 new\n', PATH_A, 'R2'),
}
async function mountWindow(answers: Answers = DEFAULT, activity: WorkChangeActivity = changeActivity('R1', [PATH_A, PATH_B])) {
  const loadDiff = loader(answers)
  wrapper = (await mountApp(RunChangeWindow, { props: { chatId: CHANGE_CHAT, activity, index: 0, requestVersion: 0, loadDiff } })).wrapper
  await settle()
  return loadDiff
}
const body = () => new DOMWrapper(document.body)
const viewer = () => body().find('[data-test="rc-window"]')
const q = (sel: string) => viewer().find(`[data-test="${sel}"]`)
const row = (path: string) => viewer().find(`[data-test="rc-window-file"][data-path="${path}"]`)
const fullLines = () => viewer().findAll('[data-test="rc-diff-full-line"]')
// Counting large pages does not need thousands of Vue test wrappers.
const fullLineCount = () => viewer().element.querySelectorAll('[data-test="rc-diff-full-line"]').length
const modeOf = () => q('rc-diff').attributes('data-mode')
async function click(sel: string) {
  await q(sel).trigger('click')
  await settle()
}
function expectMode(mode: 'changes' | 'full') {
  expect(q('rc-mode-changes').attributes('aria-pressed')).toBe(String(mode === 'changes'))
  expect(q('rc-mode-full').attributes('aria-pressed')).toBe(String(mode === 'full'))
  expect(modeOf()).toBe(mode)
}

describe('change window view mode', () => {
  it('opens in changes mode with the unchanged diff rendering', async () => {
    await mountWindow()
    expectMode('changes')
    expect(q('rc-mode-changes').text()).toBe('변경')
    expect(q('rc-mode-full').text()).toBe('전체')
    const text = q('rc-diff-lines').text()
    expect(text).toContain('-old')
    expect(text).toContain('+new')
    expect(q('rc-diff-full').exists()).toBe(false)
    expect(q('rc-diff-basis').exists()).toBe(false)
  })

  it('full shows the stored run end text with line numbers, the after-run basis and no add/del colour, without another read', async () => {
    const loadDiff = await mountWindow()
    expect(loadDiff).toHaveBeenCalledTimes(1)
    await click('rc-mode-full')
    expectMode('full')
    expect(q('rc-diff-basis').text()).toBe('실행 후')
    expect(q('rc-diff-basis').attributes('data-basis')).toBe('after')
    expect(fullLines().map((line) => line.text())).toEqual(['1keep 1', '2new', '3keep 2'])
    expect(fullLines().map((line) => line.find('.rc-diff-no').text())).toEqual(['1', '2', '3'])
    expect(q('rc-diff-full').text()).not.toContain('old')
    expect(viewer().find('.rc-diff-line--add').exists()).toBe(false)
    expect(viewer().find('.rc-diff-line--del').exists()).toBe(false)
    expect(q('rc-diff-lines').exists()).toBe(false)
    await click('rc-mode-changes')
    expectMode('changes')
    expect(q('rc-diff-lines').text()).toContain('+new')
    await click('rc-mode-full')
    expect(loadDiff).toHaveBeenCalledTimes(1)
  })

  it('full shows the run start text with the before-delete basis for a file the run deleted', async () => {
    const deleted = storedDiff('gone 1\r\ngone 2\r\n', null, PATH_A, 'R1')
    await mountWindow({ [`R1\n${PATH_A}`]: deleted }, changeActivity('R1', [PATH_A]))
    await click('rc-mode-full')
    expect(q('rc-diff-basis').text()).toBe('삭제 전')
    expect(q('rc-diff-basis').attributes('data-basis')).toBe('before_delete')
    expect(fullLines().map((line) => line.text())).toEqual(['1gone 1', '2gone 2'])
  })

  it('keeps the mode across file selection and reads each file once', async () => {
    const loadDiff = await mountWindow()
    await click('rc-mode-full')
    await row(PATH_B).trigger('click')
    await settle()
    expect(row(PATH_B).attributes('aria-pressed')).toBe('true')
    expectMode('full')
    expect(fullLines().map((line) => line.text())).toEqual(['1b new'])
    await row(PATH_A).trigger('click')
    await settle()
    expectMode('full')
    await click('rc-mode-changes')
    await click('rc-mode-full')
    expect(loadDiff.mock.calls).toEqual([[CHANGE_CHAT, 'R1', PATH_A], [CHANGE_CHAT, 'R1', PATH_B]])
  })

  it('starts a new window instance in changes mode', async () => {
    await mountWindow()
    await click('rc-mode-full')
    expectMode('full')
    wrapper!.unmount()
    wrapper = null
    await mountWindow()
    expectMode('changes')
  })

  it('keeps the chosen mode when the same window is invalidated by a run change', async () => {
    const loadDiff = await mountWindow()
    await click('rc-mode-full')
    await wrapper!.setProps({ activity: changeActivity('R2', [PATH_A]) })
    await settle()
    expect(loadDiff.mock.calls.at(-1)).toEqual([CHANGE_CHAT, 'R2', PATH_A])
    expectMode('full')
    expect(fullLines().map((line) => line.text())).toEqual(['1r2 new'])
  })

  it('pages a full text over 2,000 lines with show more', async () => {
    const big = Array.from({ length: 4500 }, (_, i) => `line ${i + 1}`).join('\n')
    await mountWindow({
      [`R1\n${PATH_A}`]: storedDiff('', big, PATH_A, 'R1'),
      [`R1\n${PATH_B}`]: storedDiff('b old\n', 'b new\n', PATH_B, 'R1'),
    })
    await click('rc-mode-full')
    expect(fullLineCount()).toBe(2000)
    expect(q('rc-diff-more').text()).toContain('2500')
    expect(q('rc-diff-show-more').text()).toBe('더 보기')
    await click('rc-diff-show-more')
    expect(fullLineCount()).toBe(4000)
    expect(q('rc-diff-more').text()).toContain('500')
    await click('rc-diff-show-more')
    expect(fullLineCount()).toBe(4500)
    expect(viewer().element.querySelector('[data-test="rc-diff-full-line"]:last-child')!.textContent).toBe('4500line 4500')
    expect(q('rc-diff-show-more').exists()).toBe(false)
    expect(q('rc-diff-more').exists()).toBe(false)
  })

  async function openExpandedPage() {
    const big = Array.from({ length: 2100 }, (_, i) => `line ${i + 1}`).join('\n')
    await mountWindow({
      [`R1\n${PATH_A}`]: storedDiff('', big, PATH_A, 'R1'),
      [`R1\n${PATH_B}`]: storedDiff('b old\n', 'b new\n', PATH_B, 'R1'),
    })
    await click('rc-mode-full')
    await click('rc-diff-show-more')
    expect(fullLineCount()).toBe(2100)
  }

  it('resets the expanded page on a mode change', async () => {
    await openExpandedPage()
    await click('rc-mode-changes')
    await click('rc-mode-full')
    expect(fullLineCount()).toBe(2000)
  })

  it('resets the expanded page on a file change', async () => {
    await openExpandedPage()
    await row(PATH_B).trigger('click')
    await settle()
    await row(PATH_A).trigger('click')
    await settle()
    expect(fullLineCount()).toBe(2000)
  })

  it.each(['binary', 'too_large', 'error', 'missing_text', 'loading'] as const)('shows no original text in full mode for %s', async (kind) => {
    const answer = storedDiff('secret old\n', 'secret new\n', PATH_A, 'R1')
    if (kind === 'binary') answer.new.binary = true
    if (kind === 'too_large') answer.new.truncated = true
    if (kind === 'missing_text') answer.new.content = null
    const answers: Answers = { [`R1\n${PATH_A}`]: kind === 'error' ? new Error('boom') : answer }
    const loadDiff = await mountWindow(answers, changeActivity('R1', [PATH_A]))
    if (kind === 'loading') {
      const gate = deferred<RunFileDiff>()
      loadDiff.mockImplementationOnce(() => gate.promise)
      await wrapper!.setProps({ activity: changeActivity('R9', [PATH_A]) })
      await settle()
    }
    await click('rc-mode-full')
    expectMode('full')
    expect(q('rc-diff-full').exists()).toBe(false)
    expect(q('rc-diff-basis').exists()).toBe(false)
    expect(viewer().text()).not.toContain('secret')
    if (kind === 'binary' || kind === 'too_large') {
      expect(q('rc-diff-unavailable').text()).toBe(i18n.global.t(`gui.conversation.diff.${kind}`))
    } else if (kind === 'loading') {
      expect(q('rc-diff-loading').exists()).toBe(true)
    } else {
      expect(q('rc-diff-error').exists()).toBe(true)
    }
  })

  it.each(['ko', 'en', 'ja'] as const)('has every %s mode / projection key, keeping the existing ones', (locale) => {
    const diffMessages = (APP_MESSAGES[locale].conversation as unknown as { diff: Record<string, string> }).diff
    for (const key of ['loading', 'failed', 'binary', 'too_large', 'empty', 'more_lines',
      'mode_label', 'mode_changes', 'mode_full', 'full_basis_after', 'full_basis_before_delete',
      'show_more', 'omitted_lines', 'alignment_limit', 'remaining_changes']) {
      expect(typeof diffMessages[key], `${locale}.${key}`).toBe('string')
      expect(diffMessages[key].length, `${locale}.${key}`).toBeGreaterThan(0)
    }
    i18n.global.locale.value = locale
    expect(i18n.global.t('gui.conversation.diff.omitted_lines', { n: 7 })).toContain('7')
    expect(i18n.global.t('gui.conversation.diff.remaining_changes', { n: 9 })).toContain('9')
    expect(i18n.global.t('gui.conversation.diff.alignment_limit')).toContain(i18n.global.t('gui.conversation.diff.mode_full'))
  })

  it('prints stored text only through interpolation', async () => {
    const html = '<img src=x onerror="alert(1)"><b>bold</b>'
    await mountWindow({ [`R1\n${PATH_A}`]: storedDiff('plain\n', `${html}\n`, PATH_A, 'R1') }, changeActivity('R1', [PATH_A]))
    for (const mode of ['rc-mode-changes', 'rc-mode-full']) {
      await click(mode)
      expect(viewer().text()).toContain(html)
      expect(viewer().find('img').exists()).toBe(false)
      expect(viewer().find('b').exists()).toBe(false)
    }
  })
})
