// In-memory ConversationSource for the session and panel specs. It behaves like the server for activities: a decision changes what the next read returns.
import { ConversationRequestError, DEFAULT_CHAT_SETTINGS } from '@/features/conversation/api'
import { chatErrorActivity, type ChatErrorRecord } from '@/features/conversation/chatErrors'
import type { ConversationSource } from '@/features/conversation/conversationSource'
import type {
  AiRunState,
  ChatSettings,
  ChatSummary,
  CommandRequestActivity,
  ConversationActivity,
  ConversationParticipant,
  ConversationScope,
  ConversationTurn,
  RunFileDiff,
} from '@/features/conversation/types'

export interface ConversationFakeData {
  chats: ChatSummary[]
  turns: Record<string, ConversationTurn[]>
  activities: Record<string, ConversationActivity[]>
  /** Run id to every stored command of the run, for a chat whose `activities` hold only its newest ones. */
  runCommands: Record<string, CommandRequestActivity[]>
  participants: ConversationParticipant[]
  /** The signed-in person's key, given with the turns when set. */
  myParticipantKey?: string
  settings: ChatSettings
  /** Run id to the statuses that successive `fetchRun` calls return (the last one repeats). */
  runs: Record<string, Array<'running' | 'finished'>>
  /** A turn that lands in a chat once `fetchRun` of this run reports finished. */
  replies: Record<string, { chatId: string; turn: ConversationTurn }>
  activeRun: string | null
  runDetails: Record<string, AiRunState>
  /** `${runId}\n${path}` to the stored run change file diff. */
  diffs: Record<string, RunFileDiff>
  /** Client request id to the run the server admitted for that press (a resend gets it back). */
  admitted: Record<string, string>
  /** Chat id to the chat errors the server recorded (read back with the activities). */
  chatErrors: Record<string, ChatErrorRecord[]>
}

/** One call of a source method: its name and arguments. */
export interface ConversationCall {
  method: string
  args: unknown[]
}

export function conversationTurn(
  seq: number,
  speaker: 'user' | 'ai',
  body: string,
  createdAt: string | null = null,
  extra: Partial<ConversationTurn> = {},
): ConversationTurn {
  return { seq, speaker, body, createdAt, ...extra }
}

/** The error a source method throws for a refused request: a message, the HTTP status and the server code. */
export function conversationRequestError(status: number, message = 'failed', code: string | null = null): ConversationRequestError {
  return new ConversationRequestError(message, status, code)
}

/**
 * Make a ConversationSource over the data `init` changes. Hand `overrides` for methods to answer differently. A call of any
 * method is written to `calls`, and `once` changes the answer of the next call of a method (several calls queue up).
 */
export function createConversationSourceFake(init: Partial<ConversationFakeData> = {}, overrides: Partial<ConversationSource> = {}) {
  const data: ConversationFakeData = {
    chats: init.chats ?? [],
    turns: init.turns ?? {},
    activities: init.activities ?? {},
    runCommands: init.runCommands ?? {},
    participants: init.participants ?? [],
    myParticipantKey: init.myParticipantKey,
    settings: init.settings ?? { ...DEFAULT_CHAT_SETTINGS },
    runs: init.runs ?? {},
    replies: init.replies ?? {},
    activeRun: init.activeRun ?? null,
    runDetails: init.runDetails ?? {},
    diffs: init.diffs ?? {},
    admitted: init.admitted ?? {},
    chatErrors: init.chatErrors ?? {},
  }
  let nextSeq = 100
  // Like the server, an auto title debt is kept here: paid once, ended by a rename; the title comes from the first user turn.
  const owedTitles = new Map<string, string>(data.chats.filter((c) => c.autoTitle?.state === 'owed').map((c) => [c.id, c.autoTitle!.provisionalTitle]))
  let runCounter = 0
  const runCalls: Record<string, number> = {}
  const runChats: Record<string, string> = {}

  const methods: ConversationSource = {
    listChats: async () => data.chats.map((c) => ({ ...c })),
    renameChat: async (chatId, title) => {
      const chat = data.chats.find((c) => c.id === chatId)!
      owedTitles.delete(chatId)
      chat.autoTitle = { state: 'manual', provisionalTitle: chat.autoTitle?.provisionalTitle ?? chat.title }
      chat.title = title
      return { ...chat }
    },
    autoTitleChat: async (chatId) => {
      const chat = data.chats.find((c) => c.id === chatId)!
      const provisional = owedTitles.get(chatId)
      if (provisional === undefined) throw new ConversationRequestError('not owed', 409, 'conversation_auto_title_not_owed')
      if (chat.title !== provisional) throw new ConversationRequestError('changed', 409, 'conversation_title_changed')
      const first = (data.turns[chatId] ?? []).find((t) => t.speaker === 'user' && t.body.trim())
      if (!first) throw new ConversationRequestError('no user turn', 409, 'conversation_auto_title_no_message')
      owedTitles.delete(chatId)
      chat.autoTitle = { state: 'done', provisionalTitle: provisional }
      chat.title = `AI: ${first.body}`
      return { ...chat }
    },
    createChat: async (_scope, title, options) => {
      const chat: ChatSummary = {
        id: `p.m.0001.00${data.chats.length + 10}-CH`,
        title,
        updatedAt: '2026-10-06T09:00:00Z',
        ...(options?.autoTitle ? { autoTitle: { state: 'owed', provisionalTitle: title } as const } : {}),
      }
      if (options?.autoTitle) owedTitles.set(chat.id, title)
      data.chats.unshift(chat)
      data.turns[chat.id] = []
      return { ...chat }
    },
    fetchTurns: async (chatId, query) => {
      const all = data.turns[chatId] ?? []
      let list = all
      if (query.afterSeq != null) list = all.filter((t) => t.seq > query.afterSeq!)
      if (query.beforeSeq != null) list = all.filter((t) => t.seq < query.beforeSeq!)
      const head = all.reduce((m, t) => Math.max(m, t.seq), 0)
      return { turns: list.map((t) => ({ ...t })), participants: data.participants, myReadSeq: null, headSeq: head, nextAfterSeq: null, prevBeforeSeq: null,
        ...(data.myParticipantKey ? { myParticipantKey: data.myParticipantKey } : {}) }
    },
    postTurn: async (chatId, input) => {
      nextSeq += 1
      const saved = conversationTurn(nextSeq, 'user', input.body, '2026-10-06T10:00:00Z')
      ;(data.turns[chatId] ??= []).push(saved)
      return { turn: { ...saved }, headSeq: nextSeq }
    },
    markRead: async (_chatId, seq) => seq,
    supportsActivities: true,
    listActivities: async (chatId) => [
      ...(data.activities[chatId] ?? []).map((a) => ({ ...a })),
      ...(data.chatErrors[chatId] ?? []).map((record) => chatErrorActivity(chatId, record)),
    ],
    listRunCommands: async (chatId, runId) =>
      (data.runCommands[runId] ?? (data.activities[chatId] ?? []).filter((a): a is CommandRequestActivity => a.kind === 'command' && a.runId === runId))
        .map((a) => ({ ...a })),
    decideCommand: async (chatId, commandId, decision) => {
      const list = data.activities[chatId] ?? []
      const at = list.findIndex((a) => a.id === commandId)
      const found = list[at] as CommandRequestActivity
      const decided: CommandRequestActivity =
        decision === 'approve' ? { ...found, state: 'approved' } : { ...found, state: 'rejected', rejectedBy: 'user' }
      list.splice(at, 1, decided)
      return { ...decided }
    },
    fetchRunFileDiff: async (_chatId, runId, path) => {
      const diff = data.diffs[`${runId}\n${path}`]
      if (!diff) throw new ConversationRequestError('not found', 404, 'chat_run_change_path_not_found')
      return { ...diff }
    },
    listProviders: async () => ({ providers: [{ id: 'opus', name: 'Opus 5' }, { id: 'sonnet', name: 'Sonnet 5' }], defaultProviderId: 'opus' }),
    // Like the server, a press it has already admitted gets its run back, never a second one.
    startChatRun: async (chatId, _providerId, clientRequestId) => {
      if (clientRequestId && data.admitted[clientRequestId]) return data.admitted[clientRequestId]
      runCounter += 1
      const id = `run-${runCounter}`
      runChats[id] = chatId
      data.runs[id] ??= ['running', 'finished']
      if (clientRequestId) data.admitted[clientRequestId] = id
      return id
    },
    fetchRun: async (runId) => {
      const seq = data.runs[runId] ?? ['finished']
      const i = Math.min(runCalls[runId] ?? 0, seq.length - 1)
      runCalls[runId] = (runCalls[runId] ?? 0) + 1
      const status = seq[i]
      const reply = data.replies[runId]
      if (status === 'finished' && reply) {
        const list = (data.turns[reply.chatId] ??= [])
        if (!list.some((t) => t.seq === reply.turn.seq)) list.push({ ...reply.turn, sourceRunId: reply.turn.sourceRunId ?? runId })
      }
      if (data.runDetails[runId]) return { ...data.runDetails[runId] }
      return {
        runId,
        status,
        endReason: status === 'finished' ? 'exited' : null,
        outcome: status === 'finished' ? 'complete' : null,
        exitCode: status === 'finished' ? 0 : null,
        docRef:
          reply?.chatId ??
          runChats[runId] ??
          data.chats.find((chat) => (data.activities[chat.id] ?? []).some((activity) => activity.runId === runId))?.id ??
          data.chats[0]?.id ??
          null,
        actionScope: 'chat',
        groupId: null,
      }
    },
    listRuns: async (_scope: ConversationScope, limit) => {
      const all = Object.values(data.runDetails).map((run) => ({ runId: run.runId, docRef: run.docRef ?? null }))
      return { items: all.slice(0, limit), total: all.length, hasMore: all.length > limit }
    },
    cancelRun: async () => undefined,
    fetchActiveChatRun: async () => data.activeRun,
    fetchChatSettings: async (scope) => ({ ...data.settings, sourceAccessScope: scope ?? null }),
    saveChatSettings: async (given, scope) => {
      const patch = given as Record<string, unknown>
      if (patch.send_action) data.settings.sendAction = patch.send_action as ChatSettings['sendAction']
      if (patch.context_mode) data.settings.contextMode = patch.context_mode as ChatSettings['contextMode']
      if (patch.context_turns) data.settings.contextTurns = patch.context_turns as number
      if (patch.source_access_mode) data.settings.sourceAccessMode = patch.source_access_mode as ChatSettings['sourceAccessMode']
      if ('provider_id' in patch) data.settings.providerId = (patch.provider_id as string | null) ?? null
      if ('timeout_seconds' in patch) data.settings.timeoutSeconds = patch.timeout_seconds as number | null
      if ('command_timeout_seconds' in patch) data.settings.commandTimeoutSeconds = patch.command_timeout_seconds as number | null
      if ('card_followup_limit' in patch) data.settings.cardFollowupLimit = patch.card_followup_limit as number | null
      if ('case_self_check_auto_approve' in patch) data.settings.caseSelfCheckAutoApprove = patch.case_self_check_auto_approve as boolean
      if (patch.edge_context_level) data.settings.edgeContextLevel = patch.edge_context_level as ChatSettings['edgeContextLevel']
      if (patch.commit_message_mode) data.settings.commitMessageMode = patch.commit_message_mode as ChatSettings['commitMessageMode']
      if ('commit_message_style' in patch) data.settings.commitMessageStyle = patch.commit_message_style as string
      return { ...data.settings, sourceAccessScope: scope ?? null }
    },
    issueChatMention: async (chatId) => `@mention ${chatId}`,
    // Like the server, one record per id: a repeat is answered, not stored twice.
    recordChatError: async (chatId, record) => {
      const list = (data.chatErrors[chatId] ??= [])
      if (!list.some((r) => r.id === record.id)) list.push({ ...record })
    },
    ...overrides,
  }

  const calls: ConversationCall[] = []
  const queued = new Map<string, Array<(...args: any[]) => unknown>>()
  const source = Object.fromEntries(
    Object.entries(methods).map(([name, member]) => {
      if (typeof member !== 'function') return [name, member]
      const recorded = (...args: unknown[]) => {
        calls.push({ method: name, args })
        const replacement = queued.get(name)?.shift()
        return (replacement ?? member)(...args)
      }
      return [name, recorded]
    }),
  ) as unknown as ConversationSource
  return {
    source,
    data,
    calls,
    once: (method: keyof ConversationSource & string, replacement: (...args: any[]) => unknown) => {
      queued.set(method, [...(queued.get(method) ?? []), replacement])
    },
  }
}
