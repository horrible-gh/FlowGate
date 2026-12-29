// Conversation session: the single owner of the part's state (current
// scope, chat list, the active chat's turns / activities / participants, providers, chat
// settings, the send and AI-run state). Not a Pinia store: ConversationPanel creates one and it
// lives and dies with the panel, like the Designer Center session. Screens read `state` and
// change it only through the actions; every server call goes through the ConversationSource.
//
// The send / retry / read / AI-run / settings rules are the ones the v0.1 ConversationView
// already follows (P0003, L0004, L0008, L0010, 0264, 0568); only the screen around them is new.
//
// command requests and run changes are re-read
// from the server — when a chat opens, on every AI-run polling tick, once right after the run
// ends and once after each decision — and each read replaces them as a whole. A new chat is a
// standalone CH; nothing is shown before the server has it.
import { readonly, type DeepReadonly } from 'vue'
import { createSessionCore } from './sessionCore'
import { createSessionFollowUps } from './sessionFollowUps'
import { createSessionRunDisplay } from './sessionRunDisplay'
import { createSessionProviders } from './sessionProviders'
import { createSessionChatList } from './sessionChatList'
import { createSessionReads } from './sessionReads'
import { createSessionChatCreate } from './sessionChatCreate'
import { createSessionResend } from './sessionResend'
import { createSessionSend } from './sessionSend'
import { createSessionAiRun } from './sessionAiRun'
import { createSessionActions } from './sessionActions'
import type { SessionContext } from './sessionContext'
import type { ConversationSession, ConversationSessionOptions, ConversationState } from './sessionContract'
import { sweepStoredSends } from './sessionOutbox'

export {
  ACTIVE_RUN_ADOPT_ATTEMPTS, CATCHUP_MAX_ROUNDS, FINAL_ACTIVITY_READ_ATTEMPTS, FINAL_TURN_READ_ATTEMPTS, FLOW_WAIT_POLL_MS,
  FULL_CHAT_REFRESH, PREPEND_PAGE_SIZE, REVISIT_CATCHUP_MIN_MS, RUN_ADOPT_GRACE_MS, RUN_HISTORY_DETAIL_LIMIT,
  RUN_HISTORY_INITIAL_LIMIT, RUN_HISTORY_MAX_LIMIT, RUN_POLL_MAX, RUN_POLL_MS, SEND_RESEND_DELAYS_MS, SEND_RETRY_MAX, START_RECOVERY_MS,
  START_RESEND_MAX, TURN_PAGE_SIZE, mergeChatRefresh,
} from './sessionContract'
export type {
  ChatProviderStatus, ChatRefresh, ConversationNotice, ConversationSession, ConversationSessionOptions, ConversationState,
  CreateChatContext, CreateChatResult, CreatedChat, FirstSendHold, SendTarget, StartStopState,
} from './sessionContract'
export { OUTBOX_TTL_MS, isInterruptedSendFailure, outboxStorageKey, readStoredSends, sweepStoredSends } from './sessionOutbox'
export type { StoredSend, StoredSendPhase } from './sessionOutbox'
export type { FollowUpView } from './followUps'
export type { ProviderOrigin } from './types'

export function createConversationSession(options: ConversationSessionOptions = {}): ConversationSession {
  const ctx = {} as SessionContext
  Object.assign(ctx, createSessionCore(ctx, options))
  Object.assign(ctx, createSessionFollowUps(ctx))
  Object.assign(ctx, createSessionRunDisplay(ctx))
  Object.assign(ctx, createSessionProviders(ctx))
  Object.assign(ctx, createSessionChatList(ctx))
  Object.assign(ctx, createSessionReads(ctx))
  Object.assign(ctx, createSessionChatCreate(ctx))
  Object.assign(ctx, createSessionResend(ctx))
  Object.assign(ctx, createSessionSend(ctx))
  Object.assign(ctx, createSessionAiRun(ctx))
  Object.assign(ctx, createSessionActions(ctx))
  const { activeChat, allowEdgeOnce, cancelFlowWait, catchUp, createChat, decideCommand, dismissNotice, dispose, flowRunning,
    followUp, hasProviders, heldDraftIntent, holdFirstSend, invokeAi, issueMention, loadOlder, loadSettings,
    mutateTurn, notify, providersLoaded, pushActivity, recover, recoverChatList, refreshSourceMode, reloadChats, renameActiveChat,
    replayStartStops, replyNow, reportRead, rereadActivities, resendInterrupted, retry, retryChatProvider, running, saveSettings,
    selectChat, selectProvider, send, setChatTitle, setCheckpoint, setManualCopyText, setScope, setSourceMode,
    showDraft, source, startDraft, startStop, state, stopRun, submission, timeline, titleGuard, titleRevision,
    unsentOf, wakeFlowWait } = ctx

  void loadSettings(state.scope)
  replayStartStops()
  sweepStoredSends()

  return {
    state: readonly(state) as DeepReadonly<ConversationState>,
    activeChat,
    timeline,
    running,
    followUp,
    flowRunning,
    startStop,
    hasProviders,
    submission,
    supportsActivities: source.supportsActivities,
    titleGuard: readonly(titleGuard),
    titleRevision,
    setScope,
    providersLoaded,
    reloadChats,
    recoverChatList,
    refreshSourceMode,
    resendInterrupted,
    selectChat,
    renameActiveChat,
    createChat,
    startDraft,
    showDraft,
    unsentOf,
    holdFirstSend,
    heldDraftIntent,
    setChatTitle,
    loadOlder,
    catchUp,
    recover,
    rereadActivities,
    send,
    retry,
    reportRead,
    decideCommand,
    selectProvider,
    retryChatProvider,
    setCheckpoint,
    supportsChatDocSettings: !!(source.fetchChatDocSettings && source.saveChatDocSettings),
    invokeAi,
    allowEdgeOnce,
    stopRun,
    replyNow,
    cancelFlowWait,
    wakeFlowWait,
    issueMention,
    setManualCopyText,
    mutateTurn,
    saveSettings,
    setSourceMode,
    pushActivity,
    notify,
    dismissNotice,
    dispose,
  }
}
