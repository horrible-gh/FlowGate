import { describe, expect, it } from 'vitest'
import { toQuickMessage, type QuickMessage } from '@/features/conversation/quickMessages/api'
import { quickBlock as block } from '@/features/conversation/quickMessages/quickMarkup'
import { buildOutgoingText } from '@/features/conversation/quickMessages/useQuickMessages'

const qm = (id: number, title: string, message: string, kind: 'sticky' | 'once', sortOrder = id): QuickMessage =>
  ({ id, title, message, kind, sortOrder })

describe('outgoing text and list rows', () => {
  it('wraps each quick message in its marker block after the typed text (card 4), and alone when nothing is typed', () => {
    const a = qm(1, 'A', '문구 A', 'sticky')
    const b = qm(2, 'B', '문구 B', 'once')
    expect(buildOutgoingText('안녕', [a, b])).toBe(`안녕\n\n${block(a)}\n\n${block(b)}`)
    expect(buildOutgoingText('   ', [a])).toBe(block(a))
    expect(buildOutgoingText('안녕', [])).toBe('안녕')
    expect(block(a)).toBe('<!--fg-quick kind="sticky" title="A"-->\n문구 A\n<!--/fg-quick-->')
  })

  it('normalizes a server row and drops rows without an id or text', () => {
    expect(toQuickMessage({ id: 4, title: '제목', message: ' 문구 ', kind: 'sticky', sort_order: 2 }))
      .toEqual({ id: 4, title: '제목', message: '문구', kind: 'sticky', sortOrder: 2 })
    expect(toQuickMessage({ id: 5, title: '', message: '아주 긴 문구가 여기에 들어갑니다', kind: 'weird' }))
      .toEqual({ id: 5, title: '아주 긴 문구가 여기에', message: '아주 긴 문구가 여기에 들어갑니다', kind: 'once', sortOrder: 0 })
    expect(toQuickMessage({ id: 'x', message: 'a' })).toBeNull()
    expect(toQuickMessage({ id: 6, message: '  ' })).toBeNull()
  })
})
