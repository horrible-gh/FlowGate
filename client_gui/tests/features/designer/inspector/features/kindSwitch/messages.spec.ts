import { describe, expect, it } from 'vitest'
import messages from '@/features/designer/inspector/features/kindSwitch/messages'
import { kindSwitchFailureKey, type KindSwitchFailureKind } from '@/features/designer/inspector/features/kindSwitch/kindSwitchModel'

const FAILURES: readonly KindSwitchFailureKind[] = [
  'graph', 'ownership_conflict', 'decided', 'children', 'collision', 'disposed', 'running', 'test_running', 'merging', 'question_open',
  'conflict', 'invalid', 'forbidden', 'not_found', 'network', 'other', 'superseded', 'body_unreadable', 'identity_unsafe', 'attachment',
]

const lookup = (tree: unknown, key: string) => key.split('.').reduce<unknown>((node, part) => (node as Record<string, unknown> | undefined)?.[part], tree)

/** Every leaf key of a locale's strings, dotted and sorted. */
const leaves = (tree: unknown, path = ''): string[] =>
  typeof tree === 'string' ? [path] : Object.entries(tree as Record<string, unknown>).flatMap(([key, node]) => leaves(node, path ? `${path}.${key}` : key)).sort()

const KEYS = [
  'label', 'kinds.R', 'kinds.B', 'badge_hint', 'menu_title',
  'reason.read_only_conflict', 'reason.read_only_revision', 'reason.read_only_archived', 'reason.disposed', 'reason.ai_running', 'reason.busy',
  ...FAILURES.map(kindSwitchFailureKey),
]

describe('kind switch strings', () => {
  it.each(['ko', 'en', 'ja'] as const)('%s has every key the rules and the screen use', (locale) => {
    for (const key of KEYS) expect(typeof lookup(messages[locale], key), `${locale} ${key}`).toBe('string')
  })

  it.each(['ko', 'en', 'ja'] as const)('%s has no key beyond those', (locale) => {
    expect(leaves(messages[locale])).toEqual([...KEYS].sort())
  })

  it.each([
    ['ko', ['AI 실행 중', '테스트 실행 중', '병합 중', '답할 질문 있음']],
    ['en', ['AI running', 'Test running', 'Merging', 'Question to answer']],
    ['ja', ['AI実行中', 'テスト実行中', 'マージ中', '未回答の質問あり']],
  ] as const)('%s names the work that locks the switch in short words', (locale, words) => {
    expect(['running', 'test_running', 'merging', 'question_open'].map((kind) => lookup(messages[locale], `failure.${kind}`))).toEqual(words)
    expect(lookup(messages[locale], 'reason.ai_running')).toBe(words[0])
  })

  it('names no document number, no Graph and no first run', () => {
    expect(JSON.stringify(messages)).not.toMatch(/번호|number|番号|graph (revision|flow|플로우|フロー)|첫 실행|first run|初回実行/i)
  })

  it.each(['ko', 'en', 'ja'] as const)('%s keeps no confirmation strings because a pick switches at once', (locale) => {
    expect(lookup(messages[locale], 'confirm')).toBeUndefined()
  })

  it('carries no words of undecided features', () => {
    expect(JSON.stringify(messages)).not.toMatch(/메모|memo|AI 전달|ai_delivery|tsc|위임|delegat|전개|expand/i)
  })
})
