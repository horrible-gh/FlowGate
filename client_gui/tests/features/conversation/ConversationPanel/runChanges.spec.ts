import { DOMWrapper } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import type { WorkChangeActivity } from '@/features/conversation/types'
import { conversationTurn } from '@testkit/seed/features/conversation/conversationSourceFake'
import { callsOf, mountPanel } from '@testkit/seed/features/conversation/panelMount'
import { settle } from '@testkit/time/settle'

const A = 'p.m.0001.0002-CH'

const change: WorkChangeActivity = {
  kind: 'change',
  id: 'run-1',
  runId: 'run-1',
  createdAt: null,
  files: [
    { path: 'src/a.ts', status: 'M', insertions: 1, deletions: 1 },
    { path: 'assets/logo.png', status: 'A', insertions: null, deletions: null },
  ],
  filesChanged: 2,
  insertions: 1,
  deletions: 1,
  anchor: { seq: 2, position: 'after', state: 'reply' },
}

const diff = {
  runId: 'run-1',
  path: 'src/a.ts',
  status: 'M',
  old: { exists: true, binary: false, truncated: false, size: 8, content: 'keep\nold\n' },
  new: { exists: true, binary: false, truncated: false, size: 8, content: 'keep\nnew\n' },
}

const withChange = (activity: WorkChangeActivity, diffs = {}) => ({
  chats: [{ id: A, title: '빌드 확인', updatedAt: '2026-10-06T09:00:00Z' }],
  turns: { [A]: [conversationTurn(1, 'user', '빌드 돌려 줘', '2026-10-06T08:02:00Z'), conversationTurn(2, 'ai', '돌렸습니다', '2026-10-06T08:03:00Z')] },
  activities: { [A]: [activity] },
  diffs,
})

describe('run change cards', () => {
  it('summarizes a work change, opens its own window and emits the open-change notification', async () => {
    const { wrapper, find, windowFind } = await mountPanel(withChange({
      ...change,
      id: 'c1',
      runId: 'c1',
      files: [
        { path: 'client/src/main/components/ConversationView.vue', status: 'M', insertions: 30, deletions: 10 },
        { path: 'client/src/x.ts', status: 'A', insertions: 4, deletions: 1 },
      ],
      insertions: 34,
      deletions: 11,
    }))
    const card = find('tl-change')
    expect(card.find('[data-test="tl-change-count"]').text()).toBe('2 files')
    expect(card.find('[data-test="tl-change-added"]').text()).toBe('+34')
    expect(card.find('[data-test="tl-change-removed"]').text()).toBe('−11')
    expect(card.text()).toContain('ConversationView.vue 외 1')
    await card.find('[data-test="tl-change-open"]').trigger('click')
    const emitted = wrapper.emitted('open-change')
    expect(emitted).toHaveLength(1)
    expect((emitted![0][0] as { id: string }).id).toBe('c1')
    await settle()
    expect(windowFind('rc-window').exists()).toBe(true)
    expect(find('conv-log').find('[data-test="rc-diff"]').exists()).toBe(false)
  })

  it('lists the files with status and numbers and says there are no statistics for a binary file', async () => {
    const { find, findAll } = await mountPanel(withChange(change))
    const rows = findAll('tl-change-file')
    expect(rows.map((row) => row.attributes('data-path'))).toEqual(['src/a.ts', 'assets/logo.png'])
    expect(['.tl-file-status', '.tl-file-path', '.tl-file-nums'].map((selector) => rows[0].find(selector).text())).toEqual(['M', 'src/a.ts', '+1 −1'])
    expect(rows[1].text()).toContain('통계 없음')
    expect(find('tl-change-count').text()).toBe('2 files')
  })

  it('opens the stored diff in a modeless window outside the timeline and closes it', async () => {
    const { find, findAll, calls, windowFind } = await mountPanel(withChange(change, { 'run-1\nsrc/a.ts': diff }))
    await findAll('tl-change-file')[0].trigger('click')
    await settle()
    expect(callsOf(calls, 'fetchRunFileDiff')).toContainEqual([A, 'run-1', 'src/a.ts'])
    expect(find('conv-log').find('[data-test="rc-diff"]').exists()).toBe(false)
    expect(windowFind('rc-window').exists()).toBe(true)
    const lines = windowFind('rc-diff-lines').findAll('.rc-diff-line')
    expect(lines.map(line => line.attributes('data-kind'))).toEqual(['context', 'del', 'add'])
    expect(lines.map(line => [line.get('[data-side="old"]').text(), line.get('[data-side="new"]').text()])).toEqual([['1', '1'], ['2', ''], ['', '2']])
    expect(lines.map(line => line.text())).toEqual(['11 keep', '2-old', '2+new'])
    await new DOMWrapper(document.body).find('[data-modeless-action="close"]').trigger('click')
    expect(windowFind('rc-window').exists()).toBe(false)
  })

  it('says why a binary file has no line diff and shows a failed read', async () => {
    const { findAll, windowFind } = await mountPanel(withChange(change, {
      'run-1\nassets/logo.png': { ...diff, path: 'assets/logo.png', status: 'A', new: { ...diff.new, binary: true, content: null } },
    }))
    await findAll('tl-change-file')[1].trigger('click')
    await settle()
    expect(windowFind('rc-diff-unavailable').text()).toContain('바이너리')
    await findAll('tl-change-file')[0].trigger('click')
    await settle()
    expect(windowFind('rc-diff-error').exists()).toBe(true)
  })
})
