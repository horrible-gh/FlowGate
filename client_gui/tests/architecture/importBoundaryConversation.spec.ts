import { describe, expect, it } from 'vitest'
import { consumerViolations, filesUnder, importBugLines, importViolations, listDifference, NOT_ALLOWED, readFiles, readFolder, splitViolations } from '@testkit/rules/folderRules'
import { realRoots } from '@testkit/rules/sourceFiles'

const { srcRoot } = realRoots
const FOLDER = 'features/conversation'
const everyFile = () => readFolder(srcRoot, FOLDER, { extensions: /./ })

// The files only these may import the shared transport from.
const TRANSPORT_FILES = [
  'api.ts', 'voice/api.ts', 'quickMessages/api.ts',
  'apiRequest.ts', 'chatActivityApi.ts', 'chatRunApi.ts', 'chatSettingsApi.ts', 'chatsApi.ts', 'turnsApi.ts',
  'flowChatActivity.ts',
]

const PART_FILES = [
  // Message images: the composer's thumbnails, the message's thumbnails with the original view, the composer's image
  // state, the browser-side shrink and the limits and refusal wording.
  // Long pasted texts: the limits, the composer's state of them, the chip (composer and message) and the full text window.
  // The texts the server has no file of are kept in this browser's IndexedDB.
  'messageTexts.ts', 'composerTexts.ts', 'draftTextStore.ts', 'TextChip.vue', 'TextViewer.vue',
  'ComposerImageStrip.vue', 'ComposerModelPicker.vue', 'ComposerSettings.vue',
  // The settings window's AI tab and the window's place, size and tab memory.
  'ComposerAiSettings.vue',
  // The commit message row of its Conversation tab: the project's value, read and saved on its own.
  'ComposerCommitMessage.vue', 'useProjectCommitMessage.ts',
  // The number and unit time input of the command limit and the chat time limit.
  'ComposerDurationInput.vue',
  // The count input of the card follow-up.
  'ComposerCountInput.vue',
  'floatingWindow.ts', 'ComposerSourceModes.vue', 'ComposerToolsMenu.vue', 'ConversationComposer.vue', 'ConversationHeader.vue',
  'ConversationPanel.vue', 'ConversationParticipants.vue', 'ConversationTimeline.vue', 'RunChangeDiff.vue', 'RunChangeWindow.vue',
  'TimelineActivity.vue',
  // The commands of an AI run: the line in the chat, its rules, and the list and detail windows.
  'TimelineCommands.vue', 'commandGroup.ts', 'CommandIconButton.vue', 'CommandListWindow.vue', 'CommandDetailWindow.vue', 'useCommandWindows.ts',
  // The copy button feedback shared by the status lines and the command detail.
  'useCopyFeedback.ts',
  // The per-run fold state of a change card with more than five files.
  'changeFold.ts',
  // The request of a chat AI to judge test cases itself.
  'TimelineCaseSelfCheck.vue',
  // The evidence delete and upload requests of an AI run: the line in the chat, its rules and state, and the list and detail windows.
  'TimelineFileRequests.vue', 'fileRequests.ts', 'fileRequestGroup.ts', 'FileRequestDecision.vue', 'FileRequestListWindow.vue',
  'FileRequestDetailWindow.vue', 'useFileRequests.ts', 'useShownWindow.ts',
  'TimelineImages.vue',
  // The files an answer links (preview, download, ZIP) and the attachment chip module.
  'TimelineLinkedFiles.vue', 'attachmentLinks.ts',
  // The image of a file preview, pressed to open it large (linked files, file requests, attachment requests).
  'PreviewImage.vue',
  // The card kind choice marker and its button row under the latest AI answer.
  'kindChoice.ts', 'edgeAllow.ts', 'TimelineMessage.vue',
  // The hidden comments taken out of an AI answer before it is drawn.
  'hiddenMarkers.ts',
  // A message's menu (context checkpoint: from this message, from the next, clear).
  'TimelineMessageMenu.vue',
  // Voice input: the composer's mic and recording pill, its status line, the voice section, a voice message's player and the voice module.
  'ComposerVoiceBar.vue', 'ComposerVoiceNotice.vue', 'ComposerVoiceSettings.vue', 'TimelineAudio.vue',
  'voice/api.ts', 'voice/messages.ts', 'voice/recorder.ts', 'voice/useVoiceInput.ts', 'voice/voiceStore.ts',
  // The quick message row above the input and its module (API, composable, strings).
  'ComposerQuickMessages.vue',
  // The add and edit window of a quick message.
  'QuickMessageDialog.vue', 'quickMessages/api.ts', 'quickMessages/messages.ts', 'quickMessages/useQuickMessages.ts',
  'api.ts', 'changeDiff.ts',
  // The chat's own request failures kept in its history.
  'chatErrors.ts', 'chatStart.ts', 'composerImages.ts', 'conversationEvents.ts', 'conversationSession.ts', 'conversationSource.ts',
  'diffContext.ts', 'drafts.ts', 'imageResize.ts', 'index.ts', 'messageImages.ts', 'popover.ts', 'runAssessment.ts',
  'submissionTrace.ts', 'timeline.ts', 'types.ts',
  // The server adapter split by resource.
  'apiRequest.ts', 'chatActivityApi.ts', 'chatRunApi.ts', 'chatSettingsApi.ts', 'chatsApi.ts', 'turnsApi.ts',
  // The parts the conversation session is built from.
  'sessionActions.ts', 'sessionAiRun.ts', 'sessionChatCreate.ts', 'sessionChatList.ts', 'sessionContext.ts', 'sessionContract.ts',
  'sessionCore.ts', 'sessionFollowUps.ts', 'sessionHelpers.ts', 'sessionOutbox.ts', 'sessionProviders.ts', 'sessionReads.ts',
  'sessionResend.ts', 'sessionRunDisplay.ts', 'sessionSend.ts',
  // The styles moved out of the large Vue files.
  'conversationComposer.css', 'timelineActivity.css', 'timelineMessage.css',
  // The flow-wide chat activity marks, the waiting follow-up messages, a run's last message and the run restore checks.
  'flowChatActivity.ts', 'followUps.ts', 'dyingMessage.ts', 'runRestoreDiagnostics.ts', 'quickMessages/quickMarkup.ts',
]

const ALLOWED_IMPORTS = [
  /^vue$/,
  /^vue-i18n$/,
  /^\.\/[A-Za-z]+(\.vue)?$/,
  // The voice module's own files.
  /^\.\/voice\/[A-Za-z]+$/,
  // The quick message module's own files.
  /^\.\/quickMessages\/[A-Za-z]+$/,
  /^\.\.\/\.\.\/components\/ui\/[A-Za-z]+\.vue$/,
  /^\.\.\/\.\.\/core\/interaction\/clipboard$/,
  /^\.\.\/\.\.\/core\/markdown\/markdownRenderer$/,
  // The image viewer takes its stacking from the shared overlay counter, so it opens above the windows (the evidence window).
  /^@\/core\/overlay\/zIndex$/,
  // Whether the workspace tab the part is in is the shown one (its document listeners).
  /^@\/core\/overlay\/panes$/,
  /^@shared\/api$/,
  /^@shared\/utils\/uuid$/,
  // The shared connection helpers of the transport: the reconnecting signal of a re-sent read, the self-healing re-read of a
  // failed panel and the app-wide server unreachable state.
  /^@shared\/requestRecovery$/,
  /^@shared\/selfHeal$/,
  /^@shared\/connectionStatus$/,
  // The favorite AI pins and recent AI per signed-in person: the AI picker and the AI settings tab.
  /^@shared\/aiFavorites$/,
  // My repeat limit and title AI load and save logic, shared with the AI management settings.
  /^@shared\/myAiPreferences$/,
  /^@\/core\/auth\/currentUser$/,
  // The voice module's draft hand-off to the composer's draft store.
  /^\.\.\/drafts$/,
  // The permission notes of the panel and the quick message API.
  /^@shared\/permissions\/capabilities$/,
  // The AI picker re-reads providers when the AI management changes them.
  /^@shared\/aiProvidersChanged$/,
  // The default chat title words and the project change events a new chat follows.
  /^@\/app\/i18n\/defaultTitles$/,
  /^\.\.\/project\/projectEvents$/,
  /^@\/features\/project$/,
  // The voice settings show the speech engine's license.
  /^@\/features\/licenses$/,
  // The activity row opens the AI notification detail window (the single Designer exception).
  /^@\/features\/designer\/top\/notifications\/aiNotificationDetailWindow$/,
]

const SCREEN_FREE = ['types.ts', 'timeline.ts', 'api.ts', 'conversationSource.ts', 'conversationSession.ts', 'chatStart.ts', 'drafts.ts', 'changeDiff.ts', 'runAssessment.ts']

// The exact lines of the imports beyond the allowed list. An import that is not listed here is a new violation and fails the plain check.
const IMPORT_BUG = importBugLines({
  'ComposerSettings.vue': ['@/core/display/fontScale'],
  'ConversationComposer.vue': ['../../core/device'],
  'ConversationParticipants.vue': ['@/core/display/fontScale'],
  'TimelineActivity.vue': ['@/features/notifications/aiNotificationDetailWindow'],
}, NOT_ALLOWED)
const importLines = () => importViolations(everyFile(), { allowed: ALLOWED_IMPORTS })

describe('conversation part boundaries', () => {
  it.fails('product bug: ImageViewer.vue is in the conversation part but not in its file list', () => {
    expect(splitViolations(listDifference(filesUnder(srcRoot, FOLDER), PART_FILES), /^unexpected: ImageViewer\.vue$/).known).toEqual([])
  })

  it('holds every file of the conversation part list and no other file', () => {
    expect(splitViolations(listDifference(filesUnder(srcRoot, FOLDER), PART_FILES), /^unexpected: ImageViewer\.vue$/).rest).toEqual([])
  })

  it('reaches the server only through the api files and the shared transport', () => {
    const violations = importViolations(everyFile(), {
      forbidden: /^pinia$|^vue-router$|^axios$/,
      confined: [{ pattern: /^@shared\/api$|^axios$/, only: TRANSPORT_FILES }],
    })
    expect(violations).toEqual([])
  })

  it.fails('product bug: conversation files import core/display/fontScale, core/device and a notifications window beyond the allowed list', () => {
    expect(splitViolations(importLines(), IMPORT_BUG).known).toEqual([])
  })

  it('imports only the allowed modules in the conversation part, apart from the four known imports', () => {
    expect(splitViolations(importLines(), IMPORT_BUG).rest).toEqual([])
  })

  it('keeps the model, rules, source and session free of screens', () => {
    expect(importViolations(readFiles(srcRoot, SCREEN_FREE.map((name) => `${FOLDER}/${name}`)), { forbidden: /\.vue$/ })).toEqual([])
  })

  it('carries no tool panel container, palette, git or designer shell code', () => {
    const violations = importViolations(everyFile(), {
      // The settings window's tabs are the shared ui tab strip, not a tool panel; the activity row opens the AI notification
      // detail window. Only those two import lines are exempt.
      prepare: (path, text) => {
        if (path === 'ComposerSettings.vue') return text.replace(/^import Tabs, \{[^}]*\} from '\.\.\/\.\.\/components\/ui\/Tabs\.vue'$/m, '')
        if (path === 'TimelineActivity.vue') return text.replace(/^import \{ openAiNotificationDetail \} from '@\/features\/designer\/top\/notifications\/aiNotificationDetailWindow'$/m, '')
        return text
      },
      body: /features\/designer|DesignerToolPanel|PalettePanel|GitPanel|role="tab"|Tabs\.vue/,
    })
    expect(violations).toEqual([])
  })

  it('is assembled into the designer only by the right tool panel and the canvas activity marks', () => {
    expect(consumerViolations(srcRoot, {
      folder: 'features/designer',
      mention: /features\/conversation/,
      // The designer center reads only the flow-wide chat activity marks of the canvas cards.
      users: ['features/designer/center/DesignerCenter.vue', 'features/designer/shell/DesignerRightDock.vue'],
      imports: {
        'features/designer/center/DesignerCenter.vue': ['@/features/conversation/flowChatActivity'],
        'features/designer/shell/DesignerRightDock.vue': ['@/features/conversation'],
      },
    })).toEqual([])
  })
})
