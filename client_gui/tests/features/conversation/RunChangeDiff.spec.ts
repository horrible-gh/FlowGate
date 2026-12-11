import { DOMWrapper } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'
import i18n from '@shared/i18n'
import RunChangeWindow from '@/features/conversation/RunChangeWindow.vue'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'
import { changeActivity, numberedLines, readyDiff, storedDiff } from '@testkit/seed/features/conversation/runChangeData'

import { renderRunChangeDiff as render } from '@testkit/seed/features/conversation/runChangeDiffScreen'

describe('integrated context view', () => {
  it.each([[100, 50, 46, 47], [3000, 2500, 2496, 497]])('projects %i lines around change %i before limiting the DOM', async (n, changed, before, after) => {
    const old = numberedLines(n)
    const w = await render(storedDiff(old, old.replace(`line ${changed}\n`, 'replacement\n')))
    expect(w.get('[data-test="rc-diff"]').attributes('data-mode')).toBe('changes')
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
