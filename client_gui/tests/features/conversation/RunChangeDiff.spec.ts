import { DOMWrapper } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'
import i18n from '@shared/i18n'
import RunChangeDiff from '@/features/conversation/RunChangeDiff.vue'
import RunChangeWindow from '@/features/conversation/RunChangeWindow.vue'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'
import { changeActivity, numberedLines, readyDiff, storedDiff } from '@testkit/seed/features/conversation/runChangeData'
import type { RunFileDiff } from '@/features/conversation/types'

async function render(diff: RunFileDiff) {
  const { wrapper } = await mountApp(RunChangeDiff, { props: { fileDiff: readyDiff(diff) } })
  return wrapper
}

describe('integrated context view', () => {
  it.each([[100, 50, 46, 47], [3000, 2500, 2496, 497]])('projects %i lines around change %i before limiting the DOM', async (n, changed, before, after) => {
    const old = numberedLines(n)
    const w = await render(storedDiff(old, old.replace(`line ${changed}\n`, 'replacement\n')))
    expect(w.attributes('data-mode')).toBe('changes')
    expect(w.findAll('.rc-diff-line')).toHaveLength(8)
    expect(w.findAll('[data-kind="gap"]').map((r) => r.text())).toEqual([`… ${before}줄 생략`, `… ${after}줄 생략`])
    const del = w.get('[data-kind="del"]')
    const add = w.get('[data-kind="add"]')
    expect(del.text()).toContain(`-line ${changed}`)
    expect(add.text()).toContain('+replacement')
    expect(del.get('[data-side="old"]').text()).toBe(String(changed))
    expect(del.get('[data-side="new"]').text()).toBe('')
    expect(add.get('[data-side="old"]').text()).toBe('')
    expect(add.get('[data-side="new"]').text()).toBe(String(changed))
    expect(w.find('[data-test="rc-diff-more"]').exists()).toBe(false)
    expect(w.find('[data-test="rc-diff-alignment-limit"]').exists()).toBe(false)
  })

  it('shows alignment fallback separately from paging and hides it in full mode', async () => {
    // 1001 x 1001 changed lines is over the alignment cell limit, so the middle is shown as removed then added.
    const oldText = Array.from({ length: 1001 }, (_, i) => `old ${i}`).join('\n')
    const newText = Array.from({ length: 1001 }, (_, i) => `new ${i}`).join('\n')
    const w = await render(storedDiff(oldText, newText))
    const limit = w.get('[data-test="rc-diff-alignment-limit"]')
    expect(limit.text()).toBe(i18n.global.t('gui.conversation.diff.alignment_limit'))
    expect(limit.element).not.toBe(w.get('[data-test="rc-diff-more"]').element)
    expect(w.get('[data-test="rc-diff-more"]').text()).toContain(i18n.global.t('gui.conversation.diff.remaining_changes', { n: 2 }))
    expect(w.get('[data-test="rc-diff-more"]').text()).not.toContain(limit.text())
    await w.setProps({ mode: 'full' })
    expect(w.find('[data-test="rc-diff-alignment-limit"]').exists()).toBe(false)
    expect(w.get('[data-test="rc-diff-full"]').text()).toContain('new 0')
  })

  it('counts only hidden changes, pages projected rows including gaps, and resets on mode/file changes', async () => {
    // 1995 additions + three context rows + gap + three context rows + final addition.
    const middle = numberedLines(20)
    const added = Array.from({ length: 1995 }, (_, i) => `added ${i}`).join('\n')
    const diff = storedDiff(middle, `${added}\n${middle}\nlast addition`)
    const w = await render(diff)
    expect(w.findAll('.rc-diff-line')).toHaveLength(1999)
    expect(w.findAll('[data-kind="gap"]')).toHaveLength(1)
    expect(w.get('[data-test="rc-diff-more"]').text()).toContain(i18n.global.t('gui.conversation.diff.remaining_changes', { n: 1 }))
    await w.get('[data-test="rc-diff-show-more"]').trigger('click')
    expect(w.findAll('[data-kind="add"]')).toHaveLength(1996)
    expect(w.get('[data-test="rc-diff-lines"]').text()).toContain('+last addition')
    expect(w.find('[data-test="rc-diff-more"]').exists()).toBe(false)
    await w.setProps({ mode: 'full' })
    await w.setProps({ mode: 'changes' })
    expect(w.findAll('.rc-diff-line')).toHaveLength(1999)
    await w.get('[data-test="rc-diff-show-more"]').trigger('click')
    await w.setProps({ fileDiff: readyDiff({ ...diff, path: 'b.ts' }) })
    expect(w.findAll('.rc-diff-line')).toHaveLength(1999)
  })

  it.each(['add', 'del'] as const)('preserves all %s rows through successive pages', async (kind) => {
    const w = await render(kind === 'add' ? storedDiff(null, numberedLines(4500)) : storedDiff(numberedLines(4500), null))
    expect(w.findAll(`[data-kind="${kind}"]`)).toHaveLength(2000)
    expect(w.get('[data-test="rc-diff-more"]').text()).toContain('2500')
    await w.get('[data-test="rc-diff-show-more"]').trigger('click')
    expect(w.findAll(`[data-kind="${kind}"]`)).toHaveLength(4000)
    await w.get('[data-test="rc-diff-show-more"]').trigger('click')
    expect(w.findAll(`[data-kind="${kind}"]`)).toHaveLength(4500)
    expect(w.find('[data-test="rc-diff-more"]').exists()).toBe(false)
    await w.setProps({ mode: 'full' })
    expect(w.get('[data-test="rc-diff-basis"]').attributes('data-basis')).toBe(kind === 'del' ? 'before_delete' : 'after')
  })

  it.each(['unchanged', 'empty', 'binary', 'truncated', 'loading', 'error'] as const)('preserves the %s notice', async (kind) => {
    const diff = storedDiff(kind === 'empty' ? '' : 'same', kind === 'empty' ? '' : 'same')
    if (kind === 'binary') diff.new.binary = true
    if (kind === 'truncated') diff.new.truncated = true
    const w = await render(diff)
    if (kind === 'loading' || kind === 'error') await w.setProps({ fileDiff: { ...readyDiff(diff), status: kind } })
    const notice = kind === 'binary' || kind === 'truncated' ? 'unavailable' : kind === 'loading' || kind === 'error' ? kind : 'empty'
    expect(w.find(`[data-test="rc-diff-${notice}"]`).exists()).toBe(true)
    expect(w.findAll('.rc-diff-line')).toHaveLength(0)
  })

  it('escapes stored HTML in both modes', async () => {
    const html = '<img src=x onerror="alert(1)"><script>alert(2)</script>'
    const w = await render(storedDiff('old', html))
    for (const mode of ['changes', 'full'] as const) {
      await w.setProps({ mode })
      expect(w.text()).toContain(html)
      expect(w.find('img').exists()).toBe(false)
      expect(w.find('script').exists()).toBe(false)
    }
  })

  it('integrates window toggles and file selection with projection and the existing cache', async () => {
    const old = numberedLines(100)
    const loadDiff = vi.fn(async (_chat: string, _run: string, path: string) => storedDiff(old, old.replace('line 50\n', `${path} changed\n`), path))
    const activity = changeActivity('R1', ['a.ts', 'b.ts'], 1)
    await mountApp(RunChangeWindow, { props: { chatId: 'p.m.0001.0002-CH', activity, index: 0, requestVersion: 0, loadDiff } })
    await settle()
    const body = new DOMWrapper(document.body)
    expect(body.findAll('.rc-diff-line')).toHaveLength(8)
    await body.get('[data-test="rc-mode-full"]').trigger('click')
    expect(body.findAll('[data-test="rc-diff-full-line"]')).toHaveLength(100)
    await body.get('[data-test="rc-window-file"][data-path="b.ts"]').trigger('click')
    await settle()
    expect(body.get('[data-test="rc-diff"]').attributes('data-mode')).toBe('full')
    await body.get('[data-test="rc-mode-changes"]').trigger('click')
    expect(body.findAll('.rc-diff-line')).toHaveLength(8)
    expect(body.get('[data-kind="add"]').text()).toContain('+b.ts changed')
    await body.get('[data-test="rc-window-file"][data-path="a.ts"]').trigger('click')
    await settle()
    expect(body.get('[data-test="rc-diff"]').attributes('data-mode')).toBe('changes')
    expect(body.findAll('.rc-diff-line')).toHaveLength(8)
    expect(loadDiff).toHaveBeenCalledTimes(2)
  })
})
