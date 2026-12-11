// v02test.0074 card "6-화면": the inputs of a file chip, with no screen: the link states the server sends with a turn,
// the address of a link, the preview kind of a linked file and a person's text with its chips.
import { describe, expect, it } from 'vitest'
import { attachmentKeyOf, plainTextWithChips, previewKindOf } from '@/features/conversation/attachmentLinks'
import { toTurn } from '@/features/conversation/turnsApi'
import { KEY_GONE, KEY_MD, KEY_NEW, KEY_OLD, KEY_PNG, available, deleted, replaced } from '@testkit/seed/features/conversation/fileChipFixture'

describe('the server state of a turn\'s links (attachment_links)', () => {
  it('reads available / replaced / deleted entries and leaves out what it cannot use', () => {
    const parsed = toTurn({
      seq: 3, speaker: 'ai', body: 'x',
      attachment_links: [
        { key: KEY_MD, status: 'available', name: 'report.md', size: 8601, replacement_key: null },
        { key: KEY_GONE, status: 'replaced', name: 'spec.md', size: 12, replacement_key: KEY_NEW },
        { key: KEY_OLD, status: 'deleted', name: 'old_draft.md', size: null, replacement_key: null },
        { key: 'x1', status: 'replaced', name: 'n.md', size: 1, replacement_key: null },
        { key: '', status: 'available' },
        { key: 'x2', status: 'archived' },
        null,
      ],
    } as never)
    expect(parsed.attachmentLinks).toEqual([
      available(KEY_MD, 'report.md', 8601),
      replaced(KEY_GONE, 'spec.md', 12, KEY_NEW),
      deleted(KEY_OLD, 'old_draft.md'),
      // replaced without the new key cannot be downloaded: shown as deleted, never guessed.
      { key: 'x1', status: 'deleted', name: 'n.md', size: 1, replacementKey: null },
    ])
  })

  it('keeps "the server said nothing" apart from "no links", and drops the list of a deleted message', () => {
    expect(toTurn({ seq: 1, speaker: 'user', body: 'a' } as never).attachmentLinks).toBeUndefined()
    expect(toTurn({ seq: 1, speaker: 'user', body: 'a', attachment_links: [] } as never).attachmentLinks).toEqual([])
    expect(toTurn({ seq: 1, speaker: 'user', body: '', deleted_at: '2026-11-22T00:00:00Z', attachment_links: [available(KEY_MD, 'a', 1)] } as never).attachmentLinks).toBeUndefined()
  })
})

describe('the address of a link and the preview kind of a file', () => {
  it('takes only fg-attachment addresses with a key', () => {
    expect(attachmentKeyOf(`fg-attachment:${KEY_MD}`)).toBe(KEY_MD)
    expect(attachmentKeyOf(` <fg-attachment:${KEY_MD}> `)).toBe(KEY_MD)
    expect(attachmentKeyOf('https://example.com/a')).toBeNull()
    expect(attachmentKeyOf('fg-attachment:')).toBeNull()
    expect(attachmentKeyOf('fg-attachment:a b')).toBeNull()
    expect(attachmentKeyOf('javascript:fg-attachment:abc')).toBeNull()
  })

  it('decides the preview kind from the name and size only', () => {
    expect(previewKindOf('a.md', 10)).toBe('text')
    expect(previewKindOf('a.JSON', 1024 * 1024)).toBe('text')
    expect(previewKindOf('a.log', 1024 * 1024 + 1)).toBe('none')
    expect(previewKindOf('a.PNG', 10 * 1024 * 1024)).toBe('image')
    expect(previewKindOf('a.png', 10 * 1024 * 1024 + 1)).toBe('none')
    expect(previewKindOf('a.pdf', 10)).toBe('none')
    expect(previewKindOf('a.md', null)).toBe('none')
  })
})

describe('a person\'s text with its chips, without a screen', () => {
  it('chips only the keys the server listed, every link while the server has not answered yet, and never the image form', () => {
    const labels = { deleted: 'D', replaced: 'R', open: (n: string) => n, download: (n: string) => n }
    const text = `\`[a](fg-attachment:${KEY_OLD})\` 와 [b](fg-attachment:${KEY_MD}) 와 ![c](fg-attachment:${KEY_PNG})`
    const listed = plainTextWithChips(text, [available(KEY_MD, 'b.md', 1)], labels)!
    expect(listed.match(/data-test="tl-file-chip"/g)).toHaveLength(1)
    expect(listed).toContain(`[a](fg-attachment:${KEY_OLD})`)
    expect(listed).toContain(`![c](fg-attachment:${KEY_PNG})`)
    const pending = plainTextWithChips(text, undefined, labels)!
    expect(pending.match(/data-test="tl-file-chip"/g)).toHaveLength(2)
    expect(pending).toContain(`![c](fg-attachment:${KEY_PNG})`)
    expect(plainTextWithChips('fg-attachment: 라는 글자만', undefined, labels)).toBeNull()
    expect(plainTextWithChips('링크 없음', undefined, labels)).toBeNull()
  })
})
