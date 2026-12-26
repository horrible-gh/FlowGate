// the open chat hears the server's events. Until now the part had no push channel
// (conversationSource.ts): a chat was brought up to date only by the poll of a run it tracks, so a run started
// elsewhere, a run missed when the chat opened, or a message / command / run change written while no run was
// polled stayed off screen until the panel was visited again. The container hands in the project event stream
// (`subscribeEvents`, the project hub's subscribe; this part knows no store) and every frame about the open chat
// asks the session to recover what it may have changed (session.recover). Events are signals, never state: the
// session reads the server again, merging turns by seq and replacing activities by id, so a frame heard twice or
// late shows nothing twice. A reconnect of the stream (frames may be missing) asks for everything.
import { onScopeDispose, watch } from 'vue'
import { FULL_CHAT_REFRESH, mergeChatRefresh, type ChatRefresh } from './conversationSession'

/** Frames within this window of the first are one recovery. */
export const CHAT_EVENT_COALESCE_MS = 200

/** One server event (the project hub's frame: SSE event name, payload and routing fields). */
export interface ChatEventFrame {
  type: string
  payload: Record<string, unknown>
  groupId: string | null
  docId: string | null
}

export interface ChatEventSubscription {
  events: readonly string[]
  event(frame: ChatEventFrame): void
  /** The stream reconnected after a drop. */
  resync?(): void
}

/** Subscribes to a project's events; returns the unsubscribe. */
export type SubscribeChatEvents = (projectId: string, subscription: ChatEventSubscription) => () => void

/**
 * What each server event may have changed in its chat. The CH is the frame's doc_id for a turn and for an AI run
 * (the run's doc_ref); command requests and run changes travel with a null doc_id and the CH in `payload.doc_id`.
 * - conversation_turn_appended: a message was stored (by anyone, from anywhere).
 * - ai_invoke_started: a run of the chat began — it is adopted and polled.
 * - ai_invoke_finished: it ended — its reply, changes and terminal state (the poll's own end when it is polled).
 * - chat_command_updated / chat_run_changes: a command request changed state / a run's changed files were stored.
 * - attachment_request_updated: an AI attachment upload request of the chat was made or decided (flowgate.chat.0017).
 * - evidence_delete_request_updated: a chat AI request to delete a test evidence file was made or decided.
 * - case_self_check_updated: a chat AI request to judge test cases itself was made, decided or ended, or a verdict was recorded.
 */
export const CHAT_EVENT_REFRESH: Readonly<Record<string, ChatRefresh>> = Object.freeze({
  conversation_turn_appended: { turns: true },
  ai_invoke_started: { run: true },
  ai_invoke_finished: { turns: true, activities: true, history: true },
  chat_command_updated: { activities: true },
  chat_run_changes: { activities: true },
  attachment_request_updated: { activities: true },
  evidence_delete_request_updated: { activities: true },
  case_self_check_updated: { activities: true },
})

/**
 * My source mode of a Flow changed on the server: saved in another window, taken by an edit-once call, given back. It is
 * about the Flow, not one chat, so a draft hears it too. The mode shown is read again (session.refreshSourceMode).
 */
export const SOURCE_MODE_EVENT = 'chat_source_mode_changed'

export const CHAT_REFRESH_EVENTS: readonly string[] = Object.freeze([...Object.keys(CHAT_EVENT_REFRESH), SOURCE_MODE_EVENT])

/** The open chat a frame is matched against. */
export interface ChatEventTarget {
  projectId: string
  groupId: string
  chatId: string
}

const text = (value: unknown): string | null => (typeof value === 'string' && value ? value : null)

/** What the frame asks the open chat to read again, or null when it is not about that chat. */
export function chatEventRefresh(frame: ChatEventFrame, target: ChatEventTarget): ChatRefresh | null {
  const parts = Object.prototype.hasOwnProperty.call(CHAT_EVENT_REFRESH, frame.type) ? CHAT_EVENT_REFRESH[frame.type] : null
  if (!parts) return null
  const groupId = frame.groupId ?? text(frame.payload.group_id)
  if (groupId !== null && groupId !== target.groupId) return null
  const docId = frame.docId ?? text(frame.payload.doc_id) ?? text(frame.payload.doc_ref)
  return docId === target.chatId ? (frame.type === 'conversation_turn_appended' && frame.payload.changed ? { ...parts, revised: true } : parts) : null
}

/**
 * B3: who wants to hear that the connection is back — the stream reopened after a drop, or the
 * browser went online again. Given, the subscription follows `projectId` (the panel's scope) instead of the open chat,
 * so it exists while no chat is open: the chat list fails exactly when none could be opened.
 * ②: online also asks the open chat to read everything again, as a reconnect of the stream
 * does — a browser back online without a stream reconnect used to recover the chat list only, and the open chat's
 * turns, run and history stayed as the failure left them.
 */
export interface ChatConnectionRestored {
  projectId: () => string | null
  restored: () => void
}

/** Who shows the source mode of which Flow: told when that mode may have changed (its event, or missed frames). */
export interface SourceModeWatch {
  groupId: () => string | null
  changed: () => void
}

const targetKey = (target: ChatEventTarget | null) => (target ? `${target.projectId}\n${target.groupId}\n${target.chatId}` : '')

/**
 * Calls `refresh` with what the open chat should read again: the union of the matching frames heard within
 * CHAT_EVENT_COALESCE_MS, or everything after a reconnect. One subscription per project, kept across chat and Flow
 * switches of that project; the target is read when a frame arrives, and a pending request belongs to the target
 * it was raised for. Must run in a component setup or an effect scope; stops with it. No subscriber: nothing.
 * `connection` is told when the stream reconnects or the browser is online again, `mode` when the source mode of its
 * Flow may have changed.
 */
export function useChatEvents(
  subscribe: SubscribeChatEvents | null | undefined,
  target: () => ChatEventTarget | null,
  refresh: (parts: ChatRefresh) => void,
  connection?: ChatConnectionRestored,
  mode?: SourceModeWatch,
): void {
  let pending: { timer: ReturnType<typeof setTimeout>; parts: ChatRefresh } | null = null

  const cancel = () => {
    if (pending !== null) clearTimeout(pending.timer)
    pending = null
  }
  const signal = (parts: ChatRefresh) => {
    if (pending !== null) {
      pending.parts = mergeChatRefresh(pending.parts, parts)
      return
    }
    const entry = {
      parts: mergeChatRefresh(null, parts),
      timer: setTimeout(() => {
        if (pending !== entry) return
        pending = null
        refresh(entry.parts)
      }, CHAT_EVENT_COALESCE_MS),
    }
    pending = entry
  }

  watch(
    () => connection?.projectId() ?? target()?.projectId ?? null,
    (projectId, _previous, onCleanup) => {
      if (!subscribe || projectId === null) return
      onCleanup(
        subscribe(projectId, {
          events: CHAT_REFRESH_EVENTS,
          event: (frame) => {
            if (frame.type === SOURCE_MODE_EVENT) {
              const groupId = frame.groupId ?? text(frame.payload.group_id)
              if (groupId !== null && groupId === mode?.groupId()) mode.changed()
              return
            }
            const current = target()
            const parts = current && current.projectId === projectId ? chatEventRefresh(frame, current) : null
            if (parts) signal(parts)
          },
          resync: () => {
            connection?.restored()
            mode?.changed()
            if (target() !== null) signal(FULL_CHAT_REFRESH)
          },
        }),
      )
    },
    { immediate: true },
  )
  watch(() => targetKey(target()), cancel)
  onScopeDispose(cancel)
  if (connection && typeof window !== 'undefined') {
    // ②: like a reconnect — the list (when it failed) and the open chat. The session holds the request while the
    // chat is opening or a message is being sent, and drops it for another chat (its generation).
    const online = () => {
      connection.restored()
      mode?.changed()
      if (target() !== null) signal(FULL_CHAT_REFRESH)
    }
    window.addEventListener('online', online)
    onScopeDispose(() => window.removeEventListener('online', online))
  }
}
