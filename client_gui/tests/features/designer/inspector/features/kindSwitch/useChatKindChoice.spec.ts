import { describe, expect, it } from 'vitest'
import { chatKindChoiceGate, type ChatKindChoiceFlow } from '@/features/designer/inspector/features/kindSwitch/useChatKindChoice'
import { toKindSwitchPreview } from '@/features/document'
import { FLOW, ROOT_R, judgedRefusal } from '@testkit/seed/features/designer/inspector/features/kindSwitch/kindSwitchServer'

// The chat's kind row follows the badge's rule: shown where the badge is open, absent where it is locked or not drawn.

const CONFIRMED: ChatKindChoiceFlow = { ownership: 'graph', viewMode: 'revision', viewsLatest: true, archived: false }

const previewOf = (judgement: Record<string, unknown> | null = null) => toKindSwitchPreview({
  doc_id: ROOT_R, project_id: 'flowgate', group_id: FLOW, type_code: 'R', seq: 1, title: 'Root', status: 'draft',
  group_disposed: false, root_conversion: judgement,
})

const shown = (flow: Partial<ChatKindChoiceFlow>, judgement: Record<string, unknown> | null = null, active = false) =>
  chatKindChoiceGate(previewOf(judgement), { ...CONFIRMED, ...flow }, { active }).shown

describe('the chat kind row', () => {
  it.each([
    ['an unassigned Flow', { ownership: 'unassigned', viewMode: 'draft' }, true],
    ['a confirmed Flow in its latest revision view', {}, true],
    ['a confirmed Flow in a past revision view', { viewsLatest: false }, false],
    ['an archived Flow', { archived: true }, false],
    ['a sequence Flow', { ownership: 'v01', viewMode: null }, false],
  ] as const)('on %s: shown %s', (_label, flow, expected) => {
    expect(shown(flow)).toBe(expected)
  })

  it.each(['flow_ai_running', 'flow_test_running', 'flow_merging', 'flow_question_open'])('is absent while the server judges %s', (code) => {
    expect(shown({}, judgedRefusal(code))).toBe(false)
  })

  it('is absent while an AI run owns the group', () => {
    expect(shown({}, null, true)).toBe(false)
  })
})
