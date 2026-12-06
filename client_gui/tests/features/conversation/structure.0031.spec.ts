import { readdirSync, readFileSync, statSync } from 'node:fs'
import { join, relative, resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import * as ConversationFeature from '@/features/conversation'
import { APP_MESSAGES } from '@/app/i18n'

// source-level guards for the Conversation part that a DOM test cannot see.
const ROOT = resolve(__dirname, '../../..')
const SRC = join(ROOT, 'src')
const CONV = join(SRC, 'features/conversation')

function filesUnder(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const full = join(dir, name)
    return statSync(full).isDirectory() ? filesUnder(full) : [full]
  })
}

const rel = (file: string) => relative(CONV, file).replace(/\\/g, '/')
const read = (file: string) => readFileSync(file, 'utf8')
const importsOf = (src: string) => [...src.matchAll(/^\s*import\s[^'"]*['"]([^'"]+)['"]/gm)].map((m) => m[1])
const FILES = filesUnder(CONV)

function keysOf(obj: unknown, prefix = ''): string[] {
  if (!obj || typeof obj !== 'object') return [prefix]
  return Object.entries(obj as Record<string, unknown>).flatMap(([k, v]) => keysOf(v, prefix ? `${prefix}.${k}` : k))
}

describe('features/conversation structure (flowgate.v02.0031)', () => {
  it('holds the Conversation part files', () => {
    expect(FILES.map(rel).sort()).toEqual(
      [
        // message images — the composer's thumbnails, the message's thumbnails with the original view,
        // the composer's image state, the browser-side shrink and the limits / refusal wording.
        'ComposerImageStrip.vue',
        'ComposerModelPicker.vue',
        'ComposerSettings.vue',
        // flowgate.v02test.0096 ④: the ⚙ settings window's AI tab and the window's place / size / tab memory.
        'ComposerAiSettings.vue',
        // flowgate.v02test.0108 F108-6: the [숫자][단위▾] time input of 명령 실행 제한 / 채팅 최대 시간.
        'ComposerDurationInput.vue',
        // F95: the [3][회까지 ▾ / 안 함] count input of 카드 후속 처리.
        'ComposerCountInput.vue',
        'floatingWindow.ts',
        'ComposerSourceModes.vue',
        'ComposerToolsMenu.vue',
        'ConversationComposer.vue',
        'ConversationHeader.vue',
        'ConversationPanel.vue',
        'ConversationParticipants.vue',
        'ConversationTimeline.vue',
        'RunChangeDiff.vue',
        'RunChangeWindow.vue',
        'TimelineActivity.vue',
        // flowgate.v02test.0126: the per-run fold state of a change card with more than 5 files.
        'changeFold.ts',
        // the AI attachment request block of a run (rows drawn by the container's component).
        'TimelineAttachments.vue',
        'TimelineImages.vue',
        // v02test.0074: the files an answer links (preview / download / ZIP) and the fg-attachment chip module.
        'TimelineLinkedFiles.vue',
        'attachmentLinks.ts',
        // flowgate.v02test.0157 F157-4: the card kind choice marker and its button row under the latest AI answer.
        'kindChoice.ts',
        'TimelineMessage.vue',
        // a message's ⋯ menu (context checkpoint: from this message / from the next / clear).
        'TimelineMessageMenu.vue',
        // Voice input: the composer's mic and recording pill, its status line, the ⚙ voice
        // section, a voice message's player, and the voice module (API, recorder, shared state, composable, strings).
        'ComposerVoiceBar.vue',
        'ComposerVoiceNotice.vue',
        'ComposerVoiceSettings.vue',
        'TimelineAudio.vue',
        'voice/api.ts',
        'voice/messages.ts',
        'voice/recorder.ts',
        'voice/useVoiceInput.ts',
        'voice/voiceStore.ts',
        // flowgate.v02test.0072: the quick message row above the input and its module (API, composable, strings).
        'ComposerQuickMessages.vue',
        // card 3: the add / edit window of a quick message.
        'QuickMessageDialog.vue',
        'quickMessages/api.ts',
        'quickMessages/messages.ts',
        'quickMessages/useQuickMessages.ts',
        'api.ts',
        'changeDiff.ts',
        // B: the chat's own request failures kept in its history.
        'chatErrors.ts',
        'chatStart.ts',
        'composerImages.ts',
        'conversationEvents.ts',
        'conversationSession.ts',
        'conversationSource.ts',
        'diffContext.ts',
        'drafts.ts',
        'imageResize.ts',
        'index.ts',
        'messageImages.ts',
        'popover.ts',
        'runAssessment.ts',
        'submissionTrace.ts',
        'timeline.ts',
        'types.ts',
        // flowgate.v02test.0115: the server adapter split by resource.
        'apiRequest.ts',
        'chatActivityApi.ts',
        'chatRunApi.ts',
        'chatSettingsApi.ts',
        'chatsApi.ts',
        'turnsApi.ts',
        // flowgate.v02test.0115: the parts conversationSession.ts is built from.
        'sessionActions.ts',
        'sessionAiRun.ts',
        'sessionChatCreate.ts',
        'sessionChatList.ts',
        'sessionContext.ts',
        'sessionContract.ts',
        'sessionCore.ts',
        'sessionFollowUps.ts',
        'sessionHelpers.ts',
        'sessionOutbox.ts',
        'sessionProviders.ts',
        'sessionReads.ts',
        'sessionRunDisplay.ts',
        'sessionSend.ts',
        // the styles moved out of the large Vue files (`<style scoped src>`).
        'conversationComposer.css',
        'timelineActivity.css',
        'timelineMessage.css',
        // the Flow-wide chat activity marks, the waiting follow-up messages, a run's last message and the run restore checks.
        'flowChatActivity.ts',
        'followUps.ts',
        'dyingMessage.ts',
        'runRestoreDiagnostics.ts',
        'quickMessages/quickMarkup.ts',
      ].sort(),
    )
  })

  // plus the pure line comparison the Git tab's Center Diff reuses.
  it('exposes only the panel and the pure line comparison at runtime', () => {
    expect(Object.keys(ConversationFeature).sort()).toEqual(['ConversationPanel', 'diffLines'])
  })

  it('reaches the server only through api.ts and the shared transport', () => {
    for (const file of FILES) {
      for (const spec of importsOf(read(file))) {
        // flowgate.v02test.0115: api.ts is split by resource; flowChatActivity.ts reads the Flow-wide chat activity itself.
        const transportFiles = [
          'api.ts', 'voice/api.ts', 'quickMessages/api.ts',
          'apiRequest.ts', 'chatActivityApi.ts', 'chatRunApi.ts', 'chatSettingsApi.ts', 'chatsApi.ts', 'turnsApi.ts',
          'flowChatActivity.ts',
        ]
        if (/^@shared\/api$|^axios$/.test(spec)) expect(transportFiles, spec).toContain(rel(file))
        expect(spec, rel(file)).not.toMatch(/^pinia$|^vue-router$|^axios$/)
      }
    }
  })

  // plus the shared Markdown renderer the AI messages are drawn with.
  it('imports only vue / vue-i18n, its own files, ui primitives, the clipboard helper, the Markdown renderer and (api.ts) the shared transport', () => {
    const allowed = [
      /^vue$/,
      /^vue-i18n$/,
      /^\.\/[A-Za-z]+(\.vue)?$/,
      // The voice module's own files.
      /^\.\/voice\/[A-Za-z]+$/,
      // The quick message module's own files (flowgate.v02test.0072).
      /^\.\/quickMessages\/[A-Za-z]+$/,
      /^\.\.\/\.\.\/components\/ui\/[A-Za-z]+\.vue$/,
      /^\.\.\/\.\.\/core\/interaction\/clipboard$/,
      /^\.\.\/\.\.\/core\/markdown\/markdownRenderer$/,
      /^@shared\/api$/,
      /^@shared\/utils\/uuid$/,
      // The shared connection helpers of the transport: the "reconnecting…" signal of a re-sent GET, 0060's self-healing
      // re-read of a failed panel and the app-wide "server unreachable" state.
      /^@shared\/requestRecovery$/,
      /^@shared\/selfHeal$/,
      /^@shared\/connectionStatus$/,
      // flowgate.v02test.0096: 자주 쓰는 AI (📌 pins / recent AI) per signed-in person — the AI picker and the ⚙ AI tab.
      /^@shared\/aiFavorites$/,
      // flowgate.v02test.0096 F96-5: my repeat limit / title AI load-save logic shared with AI 관리 › 기타 설정.
      /^@shared\/myAiPreferences$/,
      /^@\/core\/auth\/currentUser$/,
      // the voice module's draft hand-off to the composer's draft store.
      /^\.\.\/drafts$/,
      // the permission notes of the panel and the quick message API.
      /^@shared\/permissions\/capabilities$/,
      // the AI picker re-reads providers when AI 관리 changes them.
      /^@shared\/aiProvidersChanged$/,
      // the default chat title words and the project change events a new chat follows.
      /^@\/app\/i18n\/defaultTitles$/,
      /^\.\.\/project\/projectEvents$/,
      /^@\/features\/project$/,
      // the voice settings show the speech engine's license.
      /^@\/features\/licenses$/,
      // the activity row opens the AI notification detail window (the single Designer exception, see R0001 §10 below).
      /^@\/features\/designer\/top\/notifications\/aiNotificationDetailWindow$/,
    ]
    for (const file of FILES) {
      for (const spec of importsOf(read(file))) expect(allowed.some((re) => re.test(spec)), `${rel(file)}: ${spec}`).toBe(true)
    }
  })

  it('keeps the model, rules, source and session free of screens', () => {
    for (const name of ['types.ts', 'timeline.ts', 'api.ts', 'conversationSource.ts', 'conversationSession.ts', 'chatStart.ts', 'drafts.ts', 'changeDiff.ts', 'runAssessment.ts']) {
      for (const spec of importsOf(read(join(CONV, name)))) expect(spec, name).not.toMatch(/\.vue$/)
    }
  })

  it('carries no Tool Panel Container, Palette, Git or Designer Shell code (R0001 §10)', () => {
    for (const file of FILES) {
      // flowgate.v02test.0096 ④: the ⚙ settings window's 대화 / 음성 / AI tabs are the shared ui Tabs strip, not a Tool Panel.
      // TimelineActivity.vue opens the AI notification detail window; only that one import line is exempt.
      const src = rel(file) === 'ComposerSettings.vue'
        ? read(file).replace(/^import Tabs, \{[^}]*\} from '\.\.\/\.\.\/components\/ui\/Tabs\.vue'$/m, '')
        : rel(file) === 'TimelineActivity.vue'
          ? read(file).replace(/^import \{ openAiNotificationDetail \} from '@\/features\/designer\/top\/notifications\/aiNotificationDetailWindow'$/m, '')
          : read(file)
      expect(src, rel(file)).not.toMatch(/features\/designer|DesignerToolPanel|PalettePanel|GitPanel|role="tab"|Tabs\.vue/)
    }
  })

  // the Designer right Tool Panel assembles the part through the public
  // surface, and only there.
  it('is assembled into the Designer only by the right Tool Panel, through the public surface', () => {
    const users = filesUnder(join(SRC, 'features/designer'))
      .filter((file) => /features\/conversation/.test(read(file)))
      .map((file) => relative(SRC, file).replace(/\\/g, '/'))
    // DesignerCenter.vue reads only the Flow-wide chat activity marks of the canvas cards.
    expect(users.sort()).toEqual(['features/designer/center/DesignerCenter.vue', 'features/designer/shell/DesignerRightDock.vue'])
    const center = read(join(SRC, 'features/designer/center/DesignerCenter.vue'))
    expect(importsOf(center).filter((spec) => /features\/conversation/.test(spec))).toEqual(['@/features/conversation/flowChatActivity'])
    const dock = read(join(SRC, 'features/designer/shell/DesignerRightDock.vue'))
    expect(importsOf(dock).filter((spec) => /features\/conversation/.test(spec))).toEqual(['@/features/conversation'])
  })

  it('has the same conversation message keys in every locale', () => {
    const ko = keysOf(APP_MESSAGES.ko.conversation).sort()
    expect(ko.length).toBeGreaterThan(50)
    expect(keysOf(APP_MESSAGES.en.conversation).sort()).toEqual(ko)
    expect(keysOf(APP_MESSAGES.ja.conversation).sort()).toEqual(ko)
  })

  it('every gui.conversation key used in the part exists', () => {
    const ko = new Set(keysOf(APP_MESSAGES.ko.conversation).map((k) => `gui.conversation.${k}`))
    for (const file of FILES) {
      for (const m of read(file).matchAll(/['`](gui\.conversation\.[a-z_.]+)['`]/g)) {
        expect(ko.has(m[1]), `${rel(file)}: ${m[1]}`).toBe(true)
      }
    }
  })
})

