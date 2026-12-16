import { describe, expect, it } from 'vitest'
import { chatEventRefresh } from '@/features/conversation/conversationEvents'

const GROUP = 'p.m.0001'
const A = 'p.m.0001.0002-CH'
const B = 'p.m.0001.0003-CH'
const target = { projectId: 'p', groupId: GROUP, chatId: A }

describe('chatEventRefresh: which frames are about the open chat', () => {
  it('matches the chat by doc_id, or by payload.doc_id for command and run-change frames', () => {
    expect(chatEventRefresh({ type: 'conversation_turn_appended', payload: {}, groupId: GROUP, docId: A }, target)).toEqual({ turns: true })
    expect(chatEventRefresh({ type: 'ai_invoke_started', payload: {}, groupId: GROUP, docId: A }, target)).toEqual({ run: true })
    expect(chatEventRefresh({ type: 'chat_command_updated', payload: { doc_id: A }, groupId: GROUP, docId: null }, target)).toEqual({ activities: true })
    expect(chatEventRefresh({ type: 'chat_run_changes', payload: { doc_id: A, group_id: GROUP }, groupId: GROUP, docId: null }, target)).toEqual({ activities: true })
    expect(chatEventRefresh({ type: 'ai_invoke_finished', payload: {}, groupId: GROUP, docId: A }, target)).toEqual({ turns: true, activities: true, history: true })
  })

  it('ignores another chat, another Flow, a frame without a chat and an event it does not listen to', () => {
    expect(chatEventRefresh({ type: 'conversation_turn_appended', payload: {}, groupId: GROUP, docId: B }, target)).toBeNull()
    expect(chatEventRefresh({ type: 'conversation_turn_appended', payload: {}, groupId: 'p.m.0002', docId: A }, target)).toBeNull()
    expect(chatEventRefresh({ type: 'chat_command_updated', payload: {}, groupId: GROUP, docId: null }, target)).toBeNull()
    expect(chatEventRefresh({ type: 'group_view_refresh', payload: {}, groupId: GROUP, docId: A }, target)).toBeNull()
    expect(chatEventRefresh({ type: 'toString', payload: {}, groupId: GROUP, docId: A }, target)).toBeNull()
  })
})
