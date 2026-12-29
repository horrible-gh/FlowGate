<template>
  <!-- ⚙ and the settings window: a modeless window floating near the composer, so the chat
       stays readable and usable while it is open. It moves by its title bar, resizes by its corner, never leaves the
       screen and reopens at its last place, size and tab (localStorage). Tabs: Conversation (send action, context, Command timeout),
       Voice (this person's voice input settings) and AI (📌 pins, Maximum chat duration and title AI) — every
       tab saves a change at once (no Cancel / Save any more; a failed Conversation save puts the confirmed values back and
       the session shows the error toast). The height follows the open tab unless the person resized the window; all
       three tabs draw the same row (label left, value right, shared through the --csx-* variables below). A press
       elsewhere does not close it; ⚙, × or Esc inside it does. Opening never re-queries the chat settings: it redraws
       the last confirmed ones. -->
  <div ref="rootEl" class="csx">
    <button
      ref="btnEl"
      type="button"
      class="csx-btn"
      :class="{ 'is-on': open }"
      data-test="conv-settings-btn"
      :title="t('gui.conversation.settings.window_title')"
      :aria-label="t('gui.conversation.settings.window_title')"
      :aria-expanded="open"
      :disabled="disabled"
      @click="toggleSettings"
    >
      <span aria-hidden="true">⚙</span>
    </button>
    <div
      v-if="open"
      ref="winEl"
      class="csx-win"
      :class="{ 'is-vertical': tabOrientation === 'vertical' }"
      role="dialog"
      aria-modal="false"
      :aria-label="t('gui.conversation.settings.window_title')"
      data-test="conv-settings"
      :style="winStyle"
      @keydown.esc.stop="close"
    >
      <div class="csx-head" data-test="conv-settings-titlebar" @pointerdown="win.startMove">
        <span>⚙ {{ t('gui.conversation.settings.window_title') }}</span>
        <button type="button" class="csx-x" data-test="conv-settings-close" :aria-label="t('gui.conversation.close')" :title="t('gui.conversation.close')" @click="close">×</button>
      </div>
      <div class="csx-main">
        <Tabs
          class="csx-tabs"
          :tabs="tabItems"
          :model-value="tab"
          :orientation="tabOrientation"
          :aria-label="t('gui.conversation.settings.window_title')"
          data-test="conv-settings-tabs"
          @update:model-value="selectTab"
        />
        <div class="csx-body" role="tabpanel" :data-tab="tab">
          <div v-if="tab === 'chat'" class="csx-rows" data-test="conv-chat-settings">
            <label class="csx-row">
              <span class="csx-label">{{ t('gui.conversation.settings.send_action') }}</span>
              <select v-model="draftSendAction" class="csx-select" data-test="conv-setting-send-action" @change="commit">
                <option value="none">{{ t('gui.conversation.settings.send_none') }}</option>
                <option value="invoke_ai" :disabled="!hasProviders">{{ t('gui.conversation.settings.send_invoke') }}</option>
                <option value="copy_mention">{{ t('gui.conversation.settings.send_copy') }}</option>
              </select>
            </label>
            <label class="csx-row">
              <span class="csx-label">{{ t('gui.conversation.settings.context') }}</span>
              <select v-model="draftRange" class="csx-select" data-test="conv-setting-context" @change="onRangeChange">
                <option v-for="n in settings.contextTurnsPresets" :key="n" :value="String(n)">{{ t('gui.conversation.settings.context_turns', { n }) }}</option>
                <option value="custom">{{ t('gui.conversation.settings.context_custom') }}</option>
                <option value="all">{{ t('gui.conversation.settings.context_all') }}</option>
                <!-- each chat's checkpoint (message ⋯ menu) decides; the last 5 turns without one. -->
                <option value="checkpoint">{{ t('gui.conversation.settings.context_checkpoint') }}</option>
                <option value="checkpoint_recent">{{ t('gui.conversation.settings.context_checkpoint_recent') }}</option>
              </select>
            </label>
            <div v-if="(draftRange === 'custom' || draftRange === 'checkpoint_recent')" class="csx-row csx-sub">
              <span></span>
              <div>
                <input
                  v-model="draftTurnsText"
                  type="text"
                  inputmode="numeric"
                  autocomplete="off"
                  class="csx-select csx-num"
                  :class="{ 'is-invalid': !turnsValid }"
                  data-test="conv-setting-turns"
                  :aria-label="t('gui.conversation.settings.context')"
                  :aria-invalid="!turnsValid"
                  @change="commit"
                  @keydown.enter.prevent="commit"
                />
                <div v-if="!turnsValid" class="csx-err" role="alert" data-test="conv-setting-turns-error">
                  {{ t('gui.conversation.settings.context_invalid', { min: settings.contextTurnsMin, max: settings.contextTurnsMax }) }}
                </div>
              </div>
            </div>
            <!-- Command approval — how the AI's commands are approved. Mine (one value per user, /me/chat-settings), so it
                 stays usable in a new chat not saved yet. Always approve still refuses the blocked programs and paths. -->
            <label class="csx-row" data-test="conv-setting-command-policy-row">
              <span class="csx-label">{{ t('gui.conversation.settings.command_policy') }}</span>
              <select v-model="draftCommandPolicy" class="csx-select" data-test="conv-setting-command-policy" @change="commit">
                <option value="user_approval">{{ t('gui.conversation.settings.command_policy_user_approval') }}</option>
                <option value="always_approve">{{ t('gui.conversation.settings.command_policy_always_approve') }}</option>
                <option value="reject">{{ t('gui.conversation.settings.command_policy_reject') }}</option>
              </select>
            </label>
            <!-- Command timeout — how long one command the AI runs may take (1 sec~30 min or Unlimited). -->
            <div class="csx-row" data-test="conv-setting-command-limit-row">
              <span class="csx-label">{{ t('gui.conversation.settings.command_limit') }}</span>
              <ComposerDurationInput
                :model-value="commandLimitShown"
                :min="COMMAND_LIMIT_MIN"
                :max="COMMAND_LIMIT_MAX"
                :disabled="timeoutEnabled === false"
                :label="t('gui.conversation.settings.command_limit')"
                data-test="conv-setting-command-limit"
                @update:model-value="onCommandLimit"
              />
            </div>
            <!-- Card follow-up — how many times this chat is called again when a card run it started stops. -->
            <div class="csx-row" data-test="conv-setting-card-followup-row">
              <span class="csx-label">{{ t('gui.conversation.settings.card_followup') }}</span>
              <ComposerCountInput
                :model-value="cardFollowupShown"
                :min="CARD_FOLLOWUP_MIN"
                :max="CARD_FOLLOWUP_MAX"
                :fallback="CARD_FOLLOWUP_DEFAULT"
                :disabled="timeoutEnabled === false"
                :label="t('gui.conversation.settings.card_followup')"
                data-test="conv-setting-card-followup"
                @update:model-value="onCardFollowup"
              />
            </div>
            <!-- How firmly the AI holds out against an unreasonable request. Mine for every chat, named by the server. -->
            <div v-if="settings.edgeContextName" class="csx-row" data-test="conv-setting-edge-row">
              <span class="csx-label">{{ settings.edgeContextName }}</span>
              <div class="csx-seg" role="group" :aria-label="settings.edgeContextName" data-test="conv-setting-edge">
                <button
                  v-for="level in edgeLevels"
                  :key="level.value"
                  type="button"
                  :class="{ 'is-on': draftEdgeLevel === level.value }"
                  :aria-pressed="draftEdgeLevel === level.value"
                  :title="level.title"
                  :data-level="level.value"
                  @click="onEdgeLevel(level.value)"
                >{{ level.label }}</button>
              </div>
            </div>
            <!-- How the AI writes my commit messages — mine for every chat. The typed style stays while Default is picked. -->
            <div data-test="conv-setting-commit-style-row">
              <label class="csx-row">
                <span class="csx-label">{{ t('gui.conversation.settings.commit_message') }}</span>
                <select v-model="draftCommitMode" class="csx-select" data-test="conv-setting-commit-mode" @change="onCommitMode">
                  <option value="default">{{ t('gui.conversation.settings.commit_message_default') }}</option>
                  <option value="custom">{{ t('gui.conversation.settings.commit_message_custom') }}</option>
                </select>
              </label>
              <template v-if="draftCommitMode === 'custom'">
                <textarea
                  ref="commitStyleEl"
                  v-model="draftCommitStyle"
                  class="csx-area"
                  :class="{ 'is-bad': !commitStyleValid }"
                  :placeholder="t('gui.conversation.settings.commit_message_hint')"
                  :aria-label="t('gui.conversation.settings.commit_message_style')"
                  :aria-invalid="!commitStyleValid"
                  data-test="conv-setting-commit-style"
                  @change="commit"
                ></textarea>
                <div v-if="!commitStyleValid" class="csx-err" role="alert" data-test="conv-setting-commit-style-error">
                  {{ t('gui.conversation.settings.commit_message_too_long', { max: commitStyleMaxText }) }}
                </div>
              </template>
            </div>
          </div>
          <ComposerVoiceSettings v-else-if="tab === 'voice'" />
          <ComposerAiSettings v-else :providers="providers">
            <!-- Maximum chat duration — between Pinned AI and Title generation AI (1 min~7 days or Unlimited). -->
            <div class="csx-row" data-test="conv-setting-chat-limit-row">
              <span class="csx-label">{{ t('gui.conversation.settings.chat_limit') }}</span>
              <ComposerDurationInput
                :model-value="draftChatLimit"
                :min="CHAT_LIMIT_MIN"
                :max="CHAT_LIMIT_MAX"
                :disabled="timeoutEnabled === false"
                :label="t('gui.conversation.settings.chat_limit')"
                data-test="conv-setting-chat-limit"
                @update:model-value="onChatLimit"
              />
            </div>
            <template #after-title>
              <div class="csx-row">
                <span class="csx-label csx-label--words">{{ t('gui.conversation.settings.case_self_check_auto_approve') }}</span>
                <Toggle
                  class="csx-toggle"
                  :model-value="draftSelfCheckAuto"
                  :aria-label="t('gui.conversation.settings.case_self_check_auto_approve')"
                  data-test="conv-setting-self-check-auto"
                  @update:model-value="onSelfCheckAuto"
                />
              </div>
            </template>
          </ComposerAiSettings>
        </div>
      </div>
      <div class="csx-grip" data-test="conv-settings-resize" aria-hidden="true" @pointerdown.stop="win.startResize" @dblclick="win.resetSize"></div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch, type DeepReadonly } from 'vue'
import { useI18n } from 'vue-i18n'
import Tabs, { type TabItem, type TabOrientation } from '../../components/ui/Tabs.vue'
import Toggle from '../../components/ui/Toggle.vue'
import ComposerAiSettings from './ComposerAiSettings.vue'
import ComposerDurationInput from './ComposerDurationInput.vue'
import ComposerCountInput from './ComposerCountInput.vue'
import ComposerVoiceSettings from './ComposerVoiceSettings.vue'
import { useFloatingWindow } from './floatingWindow'
import { trackFontScale, zoomOf } from '@/core/display/fontScale'
import type { ChatProvider, ChatSettings, ChatSettingsPatch, CommandPolicy, CommitMessageMode, EdgeLevel, SendAction } from './types'

type SettingsTab = 'chat' | 'voice' | 'ai'
const TAB_KEYS: readonly SettingsTab[] = ['chat', 'voice', 'ai']

const props = withDefaults(defineProps<{
  settings: DeepReadonly<ChatSettings>
  saving: boolean
  hasProviders: boolean
  disabled?: boolean
  /** false = a new chat not saved yet: Command timeout and Maximum chat duration (per-chat values) are disabled. */
  timeoutEnabled?: boolean
  /** The chat's AI list (the AI tab's 📌 pins and title AI choices). */
  providers?: readonly ChatProvider[]
  /** Tab placement: a row on top (default) or a column on the left — one prop to switch. */
  tabOrientation?: TabOrientation
}>(), { disabled: false, timeoutEnabled: undefined, providers: () => [], tabOrientation: 'horizontal' })

const emit = defineEmits<{
  save: [patch: ChatSettingsPatch, done: (ok: boolean) => void]
}>()

// Mine (/me/chat-settings): command_timeout_seconds null = not set (shown as 300 s), 0 = no limit, 1~1800; timeout_seconds null = no limit, 60~604800.
const COMMAND_LIMIT_DEFAULT = 300
const COMMAND_LIMIT_MIN = 1
const COMMAND_LIMIT_MAX = 1800
const CHAT_LIMIT_MIN = 60
const CHAT_LIMIT_MAX = 604800
// Card follow-up (mine): card_followup_limit null = not set (shown as 3), 0 = off, 1~10.
const CARD_FOLLOWUP_DEFAULT = 3
const CARD_FOLLOWUP_MIN = 1
const CARD_FOLLOWUP_MAX = 10
// Commit message style (mine): the longest text when the server names no limit.
const COMMIT_STYLE_MAX = 1000

const { t } = useI18n()

const rootEl = ref<HTMLElement | null>(null)
const btnEl = ref<HTMLElement | null>(null)
const winEl = ref<HTMLElement | null>(null)
const open = ref(false)
// `height` is only the estimate for the first placement; the window is as tall as the open tab (capped at the
// screen, where the body scrolls) unless the person resized it with the grip.
const win = useFloatingWindow({ width: 360, height: 300, minWidth: 280, minHeight: 160 })
// the window is fixed inside the chat, which the Designer font size zooms (All × Conversation). Its place and size are
// kept in viewport px (pointer, screen) and divided by that zoom here, so it stays under the pointer and on screen.
const winStyle = computed(() => {
  trackFontScale()
  const zoom = zoomOf(rootEl.value)
  return {
    left: `${win.rect.x / zoom}px`,
    top: `${win.rect.y / zoom}px`,
    width: `${win.rect.width / zoom}px`,
    ...(win.sized.value ? { height: `${win.rect.height / zoom}px` } : { maxHeight: `${win.maxHeight.value / zoom}px` }),
  }
})

// The rendered height goes back to the window logic, so a taller tab (or an opened voice list) stays on screen.
let sizeObserver: ResizeObserver | null = null
function measureWindow(): void {
  const el = winEl.value
  if (el) win.measure(el.getBoundingClientRect().height)
}
watch(winEl, (el) => {
  sizeObserver?.disconnect()
  sizeObserver = null
  if (!el) return
  if (typeof ResizeObserver !== 'undefined') {
    sizeObserver = new ResizeObserver(() => measureWindow())
    sizeObserver.observe(el)
  }
  void nextTick(measureWindow)
}, { flush: 'post' })
onBeforeUnmount(() => sizeObserver?.disconnect())

const tabItems = computed<TabItem[]>(() => [
  { key: 'chat', label: t('gui.conversation.settings.tab_chat') },
  { key: 'voice', label: t('gui.conversation.settings.tab_voice') },
  { key: 'ai', label: t('gui.conversation.settings.tab_ai') },
])
const isTab = (value: unknown): value is SettingsTab => TAB_KEYS.includes(value as SettingsTab)
const storedTab = win.storedTab()
const tab = ref<SettingsTab>(isTab(storedTab) ? storedTab : 'chat')

function selectTab(value: string): void {
  if (!isTab(value)) return
  tab.value = value
  win.rememberTab(value)
  void nextTick(measureWindow)
}

function close(): void {
  if (!open.value) return
  // Closed by a key, the box goes away without a blur: what was typed in it is saved here.
  if (commitStyleValid.value && draftCommitStyle.value !== (props.settings.commitMessageStyle ?? '')) commit()
  open.value = false
  win.onClose()
}
// Command timeout in the server's form (0 = Unlimited) and Maximum chat duration (null = Unlimited), both in seconds.
const draftCommandLimit = ref(COMMAND_LIMIT_DEFAULT)
const commandLimitShown = computed(() => (draftCommandLimit.value === 0 ? null : draftCommandLimit.value))
const draftChatLimit = ref<number | null>(null)

function onCommandLimit(seconds: number | null): void {
  draftCommandLimit.value = seconds ?? 0
  commit()
}

function onChatLimit(seconds: number | null): void {
  draftChatLimit.value = seconds
  commit()
}
// Card follow-up in the server's form (0 = Off).
const draftCardFollowup = ref(CARD_FOLLOWUP_DEFAULT)
const cardFollowupShown = computed(() => (draftCardFollowup.value === 0 ? null : draftCardFollowup.value))

function onCardFollowup(count: number | null): void {
  draftCardFollowup.value = count ?? 0
  commit()
}
const draftSelfCheckAuto = ref(false)

function onSelfCheckAuto(on: boolean): void {
  draftSelfCheckAuto.value = on
  commit()
}
const draftSendAction = ref<SendAction>('none')
const draftCommandPolicy = ref<CommandPolicy>('user_approval')
const draftEdgeLevel = ref<EdgeLevel>('base')
const edgeLevels = computed<{ value: EdgeLevel; label: string; title: string }[]>(() => [
  { value: 'base', label: t('gui.conversation.settings.edge_base'), title: t('gui.conversation.settings.edge_base_title') },
  { value: 'low', label: t('gui.conversation.settings.edge_low'), title: t('gui.conversation.settings.edge_low_title') },
  { value: 'mid', label: t('gui.conversation.settings.edge_mid'), title: t('gui.conversation.settings.edge_mid_title') },
  { value: 'high', label: t('gui.conversation.settings.edge_high'), title: t('gui.conversation.settings.edge_high_title') },
])

function onEdgeLevel(level: EdgeLevel): void {
  draftEdgeLevel.value = level
  commit()
}
// My commit message style. The length is counted in characters, as the server counts it.
const draftCommitMode = ref<CommitMessageMode>('default')
const draftCommitStyle = ref('')
const commitStyleMax = computed(() => props.settings.commitMessageStyleMax ?? COMMIT_STYLE_MAX)
const commitStyleMaxText = computed(() => commitStyleMax.value.toLocaleString('en-US'))
const commitStyleValid = computed(() => [...draftCommitStyle.value].length <= commitStyleMax.value)
const commitStyleEl = ref<HTMLTextAreaElement | null>(null)

function onCommitMode(): void {
  commit()
  void nextTick(() => commitStyleEl.value?.focus({ preventScroll: true }))
}
// A preset's number as text, 'custom' ("사용자 입력"), 'all' or 'checkpoint' ("체크포인트 사용").
const draftRange = ref('20')
// The typed "last N turns", used only while 'custom' is selected. It is raw text on
// purpose: 0, -3, 1.5, "abc", "" and anything over the server cap are rejected as
// typed -- never rounded or clamped into a value the person did not write.
const draftTurnsText = ref('20')
// The select's value before the person's latest pick.
let shownRange = draftRange.value

const turnsValid = computed(() => {
  // A preset and 'all' carry no typed text, so only 'custom' can be invalid.
  if (draftRange.value !== 'custom' && draftRange.value !== 'checkpoint_recent') return true
  const text = draftTurnsText.value.trim()
  if (!/^\d+$/.test(text)) return false
  const n = Number(text)
  return Number.isSafeInteger(n) && n >= props.settings.contextTurnsMin && n <= props.settings.contextTurnsMax
})

function toggleSettings(): void {
  if (open.value) {
    close()
    return
  }
  resetDrafts()
  // The last place, size and tab come back; the first time it opens right above the ⚙ button.
  const anchor = btnEl.value?.getBoundingClientRect?.() ?? null
  win.openAt(anchor)
  const remembered = win.storedTab()
  if (isTab(remembered)) tab.value = remembered
  open.value = true
}

/** The Conversation tab shows the last server-confirmed settings (on open, and after a failed save). */
function resetDrafts(): void {
  draftCommandLimit.value = props.settings.commandTimeoutSeconds ?? COMMAND_LIMIT_DEFAULT
  draftChatLimit.value = props.settings.timeoutSeconds ?? null
  draftCardFollowup.value = props.settings.cardFollowupLimit ?? CARD_FOLLOWUP_DEFAULT
  draftSendAction.value = props.settings.sendAction
  draftCommandPolicy.value = props.settings.commandPolicy ?? 'user_approval'
  draftEdgeLevel.value = props.settings.edgeContextLevel ?? 'base'
  draftSelfCheckAuto.value = props.settings.caseSelfCheckAutoApprove
  draftCommitMode.value = props.settings.commitMessageMode ?? 'default'
  draftCommitStyle.value = props.settings.commitMessageStyle ?? ''
  // A saved number that is not a preset reopens as "사용자 입력" with that number filled in.
  draftRange.value =
    props.settings.contextMode === 'all' || props.settings.contextMode === 'checkpoint' || props.settings.contextMode === 'checkpoint_recent'
      ? props.settings.contextMode
      : props.settings.contextTurnsPresets.includes(props.settings.contextTurns)
        ? String(props.settings.contextTurns)
        : 'custom'
  draftTurnsText.value = String(draftRange.value === 'checkpoint_recent' ? (props.settings.checkpointMaxTurns ?? 5) : props.settings.contextTurns)
  shownRange = draftRange.value
}

// Only a person's own pick runs this (not the reopen redraw): choosing "사용자 입력" right
// after a preset starts the input from that preset's number. The pick is then saved like any other change.
function onRangeChange(event: Event): void {
  const value = (event.target as HTMLSelectElement).value
  if (value === 'custom' && /^\d+$/.test(shownRange)) draftTurnsText.value = shownRange
  if (value === 'checkpoint_recent') draftTurnsText.value = String(props.settings.checkpointMaxTurns ?? 5)
  shownRange = value
  commit()
}

// the ⋯ menu's Conversation settings item opens this same popover when the ⚙ button is folded away.
defineExpose({ openSettings: () => { if (!open.value && !props.disabled) toggleSettings() } })

/** The changed values, or null. The self-check approval and the commit message style go alone: they change nothing of
 *  the other settings. A style over the limit is not sent. */
function buildPatch(): ChatSettingsPatch | null {
  const s = props.settings
  const own: ChatSettingsPatch = {}
  if (draftSelfCheckAuto.value !== s.caseSelfCheckAutoApprove) own.case_self_check_auto_approve = draftSelfCheckAuto.value
  if (draftCommitMode.value !== (s.commitMessageMode ?? 'default')) own.commit_message_mode = draftCommitMode.value
  if (commitStyleValid.value && draftCommitStyle.value !== (s.commitMessageStyle ?? '')) own.commit_message_style = draftCommitStyle.value
  const patch = buildChatPatch()
  return Object.keys(own).length ? { ...patch, ...own } : patch
}

/**
 * The Conversation tab's values as a patch, or null when they are what the server already holds. Same shape as the former
 * Save: send_action and the context always, timeout_seconds / command_timeout_seconds only when they changed. Never context_turns with 'all' /
 * 'checkpoint' (L0010 §2-7-4: the kept number must survive).
 * While the typed context number is not valid, only the two times are sent (when they changed): Command timeout and
 * Maximum chat duration still save at once, and send action / context wait for a valid number as before.
 */
function buildChatPatch(): ChatSettingsPatch | null {
  const s = props.settings
  if (!turnsValid.value) {
    const times: ChatSettingsPatch = {}
    if (draftChatLimit.value !== (s.timeoutSeconds ?? null)) times.timeout_seconds = draftChatLimit.value
    if (draftCommandLimit.value !== (s.commandTimeoutSeconds ?? COMMAND_LIMIT_DEFAULT)) times.command_timeout_seconds = draftCommandLimit.value
    if (draftCardFollowup.value !== (s.cardFollowupLimit ?? CARD_FOLLOWUP_DEFAULT)) times.card_followup_limit = draftCardFollowup.value
    if (draftCommandPolicy.value !== (s.commandPolicy ?? 'user_approval')) times.command_policy = draftCommandPolicy.value
    if (draftEdgeLevel.value !== (s.edgeContextLevel ?? 'base')) times.edge_context_level = draftEdgeLevel.value
    return Object.keys(times).length ? times : null
  }
  const patch: ChatSettingsPatch = { send_action: draftSendAction.value }
  let sameContext: boolean
  if (draftRange.value === 'checkpoint_recent') {
    patch.context_mode = 'checkpoint_recent'
    patch.checkpoint_max_turns = Number(draftTurnsText.value.trim())
    sameContext = s.contextMode === 'checkpoint_recent' && (s.checkpointMaxTurns ?? 5) === patch.checkpoint_max_turns
  } else if (draftRange.value === 'all' || draftRange.value === 'checkpoint') {
    patch.context_mode = draftRange.value === 'all' ? 'all' : 'checkpoint'
    sameContext = s.contextMode === patch.context_mode
  } else {
    patch.context_mode = 'recent'
    patch.context_turns = Number(draftRange.value === 'custom' ? draftTurnsText.value.trim() : draftRange.value)
    sameContext = s.contextMode !== 'all' && s.contextMode !== 'checkpoint' && s.contextMode !== 'checkpoint_recent' && s.contextTurns === patch.context_turns
  }
  if (draftChatLimit.value !== (s.timeoutSeconds ?? null)) patch.timeout_seconds = draftChatLimit.value
  if (draftCommandLimit.value !== (s.commandTimeoutSeconds ?? COMMAND_LIMIT_DEFAULT)) patch.command_timeout_seconds = draftCommandLimit.value
  if (draftCardFollowup.value !== (s.cardFollowupLimit ?? CARD_FOLLOWUP_DEFAULT)) patch.card_followup_limit = draftCardFollowup.value
  if (draftCommandPolicy.value !== (s.commandPolicy ?? 'user_approval')) patch.command_policy = draftCommandPolicy.value
  if (draftEdgeLevel.value !== (s.edgeContextLevel ?? 'base')) patch.edge_context_level = draftEdgeLevel.value
  const unchanged = sameContext && patch.send_action === s.sendAction && !('timeout_seconds' in patch) && !('command_timeout_seconds' in patch)
    && !('card_followup_limit' in patch) && !('command_policy' in patch) && !('edge_context_level' in patch)
  return unchanged ? null : patch
}

// One save at a time: a change made while one is on its way is sent (with every value as shown then) once it answers.
let inFlight = false
let queued = false

/**
 * A finished pick or typed value of the Conversation or AI tab, saved at once. An invalid typed context number only holds back
 * send action and context (buildPatch); the two times are saved regardless.
 */
function commit(): void {
  if (inFlight) {
    queued = true
    return
  }
  const patch = buildPatch()
  if (!patch) return
  inFlight = true
  emit('save', patch, (ok) => {
    inFlight = false
    if (!ok) {
      // The server kept the previous values: show them again (the session already showed the error toast).
      queued = false
      resetDrafts()
      return
    }
    if (queued) {
      queued = false
      // After the confirmed settings reach this window, so the change is weighed against them.
      void nextTick(commit)
    }
  })
}
</script>

<style scoped>
.csx {
  flex: 0 0 auto;
}

.csx-btn {
  width: 26px;
  height: 27px;
  padding: 0;
  border: 1px solid var(--fg2-line-strong);
  border-radius: var(--fg2-control-radius-sm);
  background: var(--fg2-control-surface);
  color: var(--fg2-muted);
  display: grid;
  place-items: center;
  font-size: 13px;
  cursor: pointer;
}

.csx-btn:hover:not(:disabled),
.csx-btn.is-on {
  color: var(--fg2-text);
  border-color: var(--fg2-control-hover-border);
}

.csx-btn:disabled {
  cursor: not-allowed;
  opacity: var(--fg2-control-disabled-opacity);
}

/* The modeless window: fixed to the viewport (left / top / size from floatingWindow), above the chat but without a
   backdrop, so everything around it stays usable. */
.csx-win {
  position: fixed;
  z-index: 9000;
  box-sizing: border-box;
  display: flex;
  flex-direction: column;
  border: 1px solid var(--fg2-line-strong);
  border-radius: var(--fg2-overlay-radius, var(--fg2-control-radius));
  background: var(--fg2-panel);
  box-shadow: var(--fg2-overlay-shadow);
  font-size: var(--fg2-theme-fs-sub, 11.5px);
  color: var(--fg2-muted);
  overflow: hidden;
  /* one row shape for the Conversation / Voice / AI tabs — the tab components read these. */
  --csx-label-width: 88px;
  --csx-row-gap: 8px;
  --csx-row-height: 28px;
  --csx-control-height: 26px;
}

.csx-head {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 6px 6px 12px;
  border-bottom: 1px solid var(--fg2-line);
  background: color-mix(in srgb, var(--fg2-text) 4%, var(--fg2-panel));
  color: var(--fg2-text);
  font-weight: 700;
  cursor: move;
  user-select: none;
  touch-action: none;
  flex: none;
}

.csx-head > span {
  flex: 1;
  min-width: 0;
}

.csx-x {
  width: 24px;
  height: 22px;
  border: 0;
  border-radius: var(--fg2-control-radius-sm);
  background: transparent;
  color: var(--fg2-muted);
  font: inherit;
  font-size: 14px;
  cursor: pointer;
}

.csx-x:hover {
  background: var(--fg2-theme-danger-bg, #d64a5c);
  color: var(--fg2-theme-text, #fff);
}

.csx-main {
  flex: 1 1 auto;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

.csx-win.is-vertical .csx-main {
  flex-direction: row;
}

.csx-tabs {
  flex: none;
  padding: 0 8px;
}

.csx-tabs :deep(.ui-tab) {
  padding: 7px 10px;
  font-size: 12px;
}

.csx-win.is-vertical .csx-tabs {
  padding: 6px 0;
}

.csx-body {
  flex: 1 1 auto;
  min-width: 0;
  min-height: 0;
  overflow: auto;
  padding: 10px 12px 14px;
}

/* Corner grip: drag to resize. */
.csx-grip {
  position: absolute;
  right: 0;
  bottom: 0;
  width: 14px;
  height: 14px;
  cursor: nwse-resize;
  touch-action: none;
  background: linear-gradient(135deg, transparent 50%, var(--fg2-line-strong) 50%, var(--fg2-line-strong) 60%, transparent 60%, transparent 72%, var(--fg2-line-strong) 72%, var(--fg2-line-strong) 82%, transparent 82%);
}

.csx-rows {
  display: grid;
  gap: var(--csx-row-gap);
  container-type: inline-size;
}

/* Label left, value right, on one line; the label column is the same width in every tab. */
.csx-row {
  display: grid;
  grid-template-columns: var(--csx-label-width) minmax(0, 1fr);
  align-items: center;
  gap: 8px;
  min-height: var(--csx-row-height);
}

.csx-sub {
  margin-top: calc(var(--csx-row-gap) * -0.5);
}

.csx-label {
  color: var(--fg2-text);
  font-weight: 600;
  overflow-wrap: anywhere;
}

.csx-label--words {
  word-break: keep-all;
}

.csx-toggle {
  justify-self: start;
}

.csx-select {
  height: var(--csx-control-height);
  width: 100%;
  min-width: 0;
  box-sizing: border-box;
  border: 1px solid var(--fg2-field-line, var(--fg2-line-strong));
  border-radius: var(--fg2-control-radius-sm);
  background: var(--fg2-field, var(--fg2-bg));
  color: var(--fg2-text);
  font: inherit;
  padding: 0 5px;
}

/* Four equal buttons in one frame, one of them chosen. */
.csx-seg {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  height: var(--csx-control-height);
  box-sizing: border-box;
  border: 1px solid var(--fg2-field-line, var(--fg2-line-strong));
  border-radius: var(--fg2-control-radius-sm);
  overflow: hidden;
}

.csx-seg button {
  min-width: 0;
  padding: 0;
  border: 0;
  border-right: 1px solid var(--fg2-line-strong);
  background: var(--fg2-field, var(--fg2-bg));
  color: var(--fg2-muted);
  font: inherit;
  cursor: pointer;
}

.csx-seg button:last-child {
  border-right: 0;
}

.csx-seg button:hover {
  color: var(--fg2-text);
}

.csx-seg button.is-on {
  background: var(--fg2-selected);
  color: var(--fg2-text);
  font-weight: 700;
}

.csx-seg button:focus-visible {
  outline: 2px solid var(--fg2-focus);
  outline-offset: -2px;
}

/* The window narrower than 320px (its padding and border off): the label goes above the value. */
@container (max-width: 293.98px) {
  .csx-rows .csx-row {
    grid-template-columns: minmax(0, 1fr);
    gap: 3px;
  }

  .csx-sub > span:empty {
    display: none;
  }
}

.csx-num {
  width: 100%;
  box-sizing: border-box;
}

.csx-num.is-invalid {
  border-color: var(--fg2-status-danger-fg, #d33);
}

.csx-err {
  margin-top: 3px;
  color: var(--fg2-status-danger-fg, #d33);
}

.csx-area {
  display: block;
  width: 100%;
  min-height: 84px;
  margin-top: 6px;
  padding: 6px 7px;
  box-sizing: border-box;
  border: 1px solid var(--fg2-field-line, var(--fg2-line-strong));
  border-radius: var(--fg2-control-radius-sm);
  background: var(--fg2-field, var(--fg2-bg));
  color: var(--fg2-text);
  font: inherit;
  line-height: 1.5;
  resize: vertical;
}

.csx-area::placeholder {
  color: var(--fg2-muted);
}

.csx-area.is-bad {
  border-color: var(--fg2-status-danger-fg, #d33);
}

.csx-btn:focus-visible {
  outline: 2px solid var(--fg2-focus);
  outline-offset: 1px;
}

/* composer narrower than 370px — ⚙ lives in the ⋯ menu; the popover stays (absolute to the composer). */
@container (max-width: 369.98px) {
  .csx {
    display: contents;
  }

  .csx-btn {
    display: none;
  }
}
</style>
