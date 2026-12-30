// Conversation API adapter. The conversation calls are the contracts the
// v0.1 ConversationView / MainPanel already use (no Designer-only conversation API);
// adds the Conversation production contract: standalone chat
// creation, command / run change activity and command decisions. This file only adds the
// request shapes and the snake_case-to-frontend-model boundary.
//
//   chat list      GET   /api/v1/documents?project_id&group_id&type_code=CH
//   rename         PATCH /api/v1/documents/{doc_id}                 { title }
//   new chat       POST  /api/v1/conversations                      { project_id, group_id, title }
//   AI title       POST  /api/v1/conversations/{doc_id}/auto-title  { provider_id }
//   activity       GET   /api/v1/chat-activity/{doc_id}             commands + counts per run + run changes, anchored
//   run commands   GET   /api/v1/chat-activity/{doc_id}?run_id=     every command of one run
//   run file diff  GET   /api/v1/chat-activity/{doc_id}/runs/{run_id}/diff?path=
//   decision       POST  /api/v1/chat-commands/{request_id}/decision  { decision }
//   turns          GET   /api/v1/documents/{doc_id}/conversation/turns
//   allow once     POST  /api/v1/documents/{doc_id}/conversation/turns/{seq}/edge-allowance
//   send           POST  /api/v1/documents/{doc_id}/conversation/turn
//   read position  POST  /api/v1/documents/{doc_id}/conversation/read
//   providers      GET   /api/v1/ai-invoke/providers?project=
//   AI call        POST  /api/v1/ai-invoke/start (action_scope chat) · GET /ai-invoke/{run}
//                  POST  /api/v1/ai-invoke/{run}/cancel · GET /ai-invoke/active?group_id=
//   chat settings  GET/PATCH /api/v1/me/chat-settings  (with the Flow scope: also the Flow's provider_id)
//   per-chat       GET/PATCH /api/v1/documents/{doc_id}/conversation/settings  { context_checkpoint_seq, context_checkpoint_kind }
//   commit style   GET/PATCH /api/v1/projects/{project_id}/settings  { commit_message_mode, commit_message_style }
//   mention copy   POST  /api/v1/token/issue                        (action_scope chat)

export type { BackgroundReadOption } from '@shared/api'
export { ConversationRequestError, splitGroupId } from './apiRequest'
export { autoTitleChat, createChat, fetchChats, issueChatMention, renameChat } from './chatsApi'
export type { CreateChatOptions } from './chatsApi'
export {
  decideCaseSelfCheck,
  decideCommand,
  fetchActivities,
  fetchRunCommands,
  fetchRunFileDiff,
  recordChatError,
  toAttachmentActivity,
  toAttachmentGroups,
  toAttachmentRequest,
  toCaseSelfChecks,
  toChatErrorRecords,
  toCommand,
  toCommandRuns,
  toRunChange,
} from './chatActivityApi'
export type { RawCommand, RawRunChange } from './chatActivityApi'
export {
  deleteMessageImage,
  deleteMessageText,
  fetchFlowAttachment,
  fetchFlowAttachmentsZip,
  fetchMessageImageBlob,
  fetchMessageText,
  fetchTurns,
  markRead,
  messageImageRequestPath,
  messageImageUrl,
  messageTextUrl,
  mutateTurn,
  newIdempotencyKey,
  postTurn,
  registerEdgeAllowance,
  toParticipant,
  toTurn,
  toTurnAttachmentLinks,
  toTurnImages,
  toTurnTexts,
  uploadMessageImage,
  uploadMessageText,
} from './turnsApi'
export type { PostTurnInput, RawTurnImage, TurnsQuery } from './turnsApi'
export {
  cancelChatStart,
  cancelRun,
  fetchActiveChatRun,
  fetchChatRuns,
  fetchFlowRunStatus,
  fetchProviders,
  fetchRun,
  fetchRunDetails,
  startChatRun,
} from './chatRunApi'
export type { ChatRunState, ChatStartCancel } from './chatRunApi'
export {
  DEFAULT_CHAT_SETTINGS,
  fetchChatDocSettings,
  fetchChatSettings,
  fetchMyAiPrefs,
  fetchProjectCommitMessage,
  saveChatDocSettings,
  saveChatSettings,
  saveMyAiPrefs,
  saveProjectCommitMessage,
  toChatSettings,
} from './chatSettingsApi'
