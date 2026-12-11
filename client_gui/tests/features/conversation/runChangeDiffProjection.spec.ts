import { describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { numberedLines, readyDiff, storedDiff } from '@testkit/seed/features/conversation/runChangeData'
import { renderRunChangeDiff as render } from '@testkit/seed/features/conversation/runChangeDiffScreen'

describe('large stored diff rows', () => {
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
})
