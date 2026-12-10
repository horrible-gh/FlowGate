// A Flow with two chats: the first has an AI answer, a command request waiting for approval, a work change and two participants.
import { conversationTurn, type ConversationFakeData } from '@testkit/seed/features/conversation/conversationSourceFake'

export const PANEL_CHAT_A = 'p.m.0001.0002-CH'
export const PANEL_CHAT_B = 'p.m.0001.0004-CH'

/** Data for `mountPanel`. The first chat is open after the mount; fields of `init` replace the ones given here. */
export function panelChats(init: Partial<ConversationFakeData> = {}): Partial<ConversationFakeData> {
  return {
    chats: [
      { id: PANEL_CHAT_A, title: '인증 오류 조사 · 작업 대화', updatedAt: '2026-10-06T09:00:00Z' },
      { id: PANEL_CHAT_B, title: 'Git 충돌 원인 확인', updatedAt: '2026-10-01T08:00:00Z' },
    ],
    turns: {
      [PANEL_CHAT_A]: [
        conversationTurn(1, 'user', '조사 결과 기준으로 수정하고 테스트는 돌리지 마.', '2026-10-06T08:02:00Z'),
        conversationTurn(2, 'ai', '요청한 범위만 수정했습니다.', '2026-10-06T08:03:00Z', { displayName: 'Claude Opus 5' }),
      ],
      [PANEL_CHAT_B]: [conversationTurn(1, 'user', 'git 상태 확인', '2026-10-01T08:00:00Z')],
    },
    activities: {
      [PANEL_CHAT_A]: [
        {
          kind: 'command', id: 'k1', runId: 'c1', createdAt: '2026-10-06T08:02:30Z', command: 'git diff -- client/src/main',
          state: 'pending_approval', anchor: { seq: 2, position: 'before', state: 'reply' },
        },
        {
          kind: 'change', id: 'c1', runId: 'c1', createdAt: '2026-10-06T08:04:00Z',
          files: [
            { path: 'client/src/main/components/ConversationView.vue', status: 'M', insertions: 30, deletions: 10 },
            { path: 'client/src/x.ts', status: 'A', insertions: 4, deletions: 1 },
          ],
          filesChanged: 2, insertions: 34, deletions: 11, anchor: { seq: 2, position: 'after', state: 'reply' },
        },
      ],
    },
    participants: [
      { key: 'u:test', kind: 'user', displayName: 'test', lastReadSeq: 2 },
      { key: 'ai:opus', kind: 'ai', displayName: 'Opus', lastReadSeq: 1 },
    ],
    ...init,
  }
}
