<template>
  <!-- AI tab of the ⚙ settings window: the 📌 pins of Frequently Used AI (the same pins the AI
       picker and AI management use, card ①'s composable), the Maximum chat duration row the window puts in the default slot
       (a per-chat setting saved with the Conversation tab's values) and my own Title generation AI (the existing
       /me/ai-preferences API). Every change here is saved at once.
       the same one-line rows as the Conversation / Voice tabs (label left, value right, the window's --csx-* sizes).
       the title AI has no Automatic choice; Same AI that answered is the default. No "This conversation's AI" (the composer's
       AI picker does that) and no Max repeats (AI management › Other settings keeps it). -->
  <div class="cas" data-test="conv-ai-settings">
    <div class="cas-row is-top">
      <span class="cas-label">{{ t('gui.conversation.settings.ai_pinned') }}</span>
      <div class="cas-value">
        <ul v-if="pinnedRows.length" class="cas-pins" data-test="conv-setting-pins">
          <li v-for="row in pinnedRows" :key="row.id" class="cas-pin" :data-provider-id="row.id">
            <span aria-hidden="true">📌</span>
            <span class="cas-pin-name" :title="row.name">{{ row.name }}</span>
            <button
              type="button"
              class="cas-x"
              data-test="conv-setting-pin-remove"
              :aria-label="t('gui.conversation.settings.ai_pin_remove', { name: row.name })"
              :title="t('gui.conversation.settings.ai_pin_remove', { name: row.name })"
              @click="favorites.setPinned(row.id, false)"
            >×</button>
          </li>
        </ul>
        <select
          v-if="unpinned.length"
          class="cas-select"
          data-test="conv-setting-pin-add"
          value=""
          :aria-label="t('gui.conversation.settings.ai_pin_add')"
          @change="addPin($event)"
        >
          <option value="" disabled>＋ {{ t('gui.conversation.settings.ai_pin_add') }}</option>
          <option v-for="p in unpinned" :key="p.id" :value="p.id">{{ p.name }}</option>
        </select>
        <span v-else-if="!pinnedRows.length" class="cas-ref" data-test="conv-setting-pins-empty">{{ t('gui.conversation.settings.ai_pinned_empty') }}</span>
      </div>
    </div>

    <slot />

    <div v-if="prefsState === 'loading'" class="cas-note">{{ t('gui.conversation.settings.ai_prefs_loading') }}</div>
    <div v-else-if="prefsState === 'error'" class="cas-note is-error" role="alert" data-test="conv-setting-prefs-error">
      {{ t('gui.conversation.settings.ai_prefs_failed') }}
      <button type="button" class="cas-link" @click="loadPrefs">{{ t('gui.conversation.retry') }}</button>
    </div>
    <template v-else-if="prefs">
      <label class="cas-row">
        <span class="cas-label">{{ t('gui.conversation.settings.ai_title') }}</span>
        <select
          class="cas-select"
          data-test="conv-setting-title-ai"
          :value="prefs.title_provider"
          :title="t('gui.conversation.settings.ai_title_effective', { name: effectiveTitleName })"
          :disabled="saving"
          @change="chooseTitle(($event.target as HTMLSelectElement).value)"
        >
          <option v-for="o in titleOptions" :key="o.value" :value="o.value" :disabled="o.disabled">{{ o.label }}</option>
        </select>
      </label>
    </template>
    <slot name="after-title" />
    <div v-if="saveError" class="cas-note is-error" role="alert" data-test="conv-setting-prefs-save-error">{{ saveError }}</div>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { useCurrentUser } from '@/core/auth/currentUser'
import { useAiFavorites } from '@shared/aiFavorites'
import { TITLE_EXECUTOR, titleChoices, useMyAiPreferences, type TitleChoice } from '@shared/myAiPreferences'
import { fetchMyAiPrefs, saveMyAiPrefs } from './api'
import type { ChatProvider, MyAiPrefs } from './types'

const props = defineProps<{
  providers: readonly ChatProvider[]
}>()

const { t } = useI18n()
const { user } = useCurrentUser()
const favorites = useAiFavorites(() => user.value?.username)

const nameOf = (id: string) => props.providers.find((p) => p.id === id)?.name ?? id

// ── 📌 pins (shared with the AI picker and AI management) ─────────────────────────────────────
const pinnedRows = computed(() => favorites.pinned.value.map((id) => ({ id, name: nameOf(id) })))
const unpinned = computed(() => props.providers.filter((p) => !favorites.pinned.value.includes(p.id)))

function addPin(event: Event): void {
  const select = event.target as HTMLSelectElement
  const id = select.value
  select.value = ''
  if (id) favorites.setPinned(id, true)
}

// ── my title AI (/me/ai-preferences) ────────────────────────────────────────────────────
// the same load / save logic as AI management › Other settings (My values), from the shared composable.
const saveError = ref('')
const control = useMyAiPreferences<MyAiPrefs>({
  fetch: fetchMyAiPrefs,
  save: saveMyAiPrefs,
  onSaveError: (err) => {
    saveError.value = err instanceof Error && err.message ? err.message : t('gui.conversation.settings.ai_prefs_save_failed')
  },
})
const { prefs, state: prefsState, saving, load: loadPrefs } = control

// Each new change starts without the previous failure line.
const clearingError = <A extends unknown[]>(fn: (...args: A) => void) => (...args: A): void => {
  saveError.value = ''
  fn(...args)
}
const chooseTitle = clearingError(control.chooseTitle)

const fixedTitle = computed<TitleChoice[]>(() => [
  { value: TITLE_EXECUTOR, label: t('gui.conversation.settings.ai_title_executor') },
  { value: 'off', label: t('gui.conversation.settings.ai_title_off') },
])

// Same AI that answered (the default) / Off / separator / the AI this chat can use. No Automatic — a stored 'auto' arrives
// as 'executor' from the composable, so it shows as Same AI that answered.
const titleOptions = computed<TitleChoice[]>(() =>
  titleChoices(prefs.value?.title_provider, fixedTitle.value, props.providers.map((p) => ({ value: p.id, label: p.name }))))

function titleName(value: string): string {
  return fixedTitle.value.find((o) => o.value === value)?.label ?? nameOf(value)
}

/** The display name of a title choice, or '' when neither a fixed choice nor an AI of this chat has that id. */
function knownTitleName(value: string): string {
  return fixedTitle.value.find((o) => o.value === value)?.label ?? props.providers.find((p) => p.id === value)?.name ?? ''
}

const effectiveTitleName = computed(() => {
  const p = prefs.value
  if (!p) return ''
  return knownTitleName(p.title_provider_effective || p.title_provider) || titleName(TITLE_EXECUTOR)
})

onMounted(() => { void loadPrefs() })
onBeforeUnmount(control.dispose)
</script>

<style scoped>
/* the row shape shared with the Conversation / Voice tabs (sizes from the window's --csx-* variables). */
.cas {
  display: grid;
  gap: var(--csx-row-gap, 8px);
}

.cas-row {
  display: grid;
  grid-template-columns: var(--csx-label-width, 88px) minmax(0, 1fr);
  align-items: center;
  gap: 8px;
  min-height: var(--csx-row-height, 28px);
}

.cas-row.is-top {
  align-items: start;
}

.cas-row.is-top > .cas-label {
  line-height: var(--csx-control-height, 26px);
}

.cas-label {
  color: var(--fg2-text);
  font-weight: 600;
  overflow-wrap: anywhere;
}

.cas-value {
  display: grid;
  gap: 4px;
  min-width: 0;
}

.cas-ref {
  color: var(--fg2-muted);
  font-weight: 400;
  font-size: var(--fg2-theme-fs-xs, 10.5px);
}

.cas-note {
  color: var(--fg2-muted);
}

.cas-note.is-error {
  color: var(--fg2-status-danger-fg, #d33);
}

.cas-select {
  width: 100%;
  min-width: 0;
  box-sizing: border-box;
  height: var(--csx-control-height, 26px);
  border: 1px solid var(--fg2-field-line, var(--fg2-line-strong));
  border-radius: var(--fg2-control-radius-sm);
  background: var(--fg2-field, var(--fg2-bg));
  color: var(--fg2-text);
  font: inherit;
  padding: 0 5px;
}

.cas-pins {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.cas-pin {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  max-width: 100%;
  box-sizing: border-box;
  min-height: 22px;
  padding: 1px 2px 1px 6px;
  border: 1px solid var(--fg2-line);
  border-radius: var(--fg2-control-radius-sm);
  color: var(--fg2-text);
}

/* Long AI names wrap instead of being cut. */
.cas-pin-name {
  min-width: 0;
  overflow-wrap: anywhere;
}

.cas-x {
  width: 18px;
  height: 18px;
  padding: 0;
  border: 0;
  border-radius: var(--fg2-control-radius-sm);
  background: transparent;
  color: var(--fg2-muted);
  font: inherit;
  cursor: pointer;
}

.cas-x:hover {
  color: var(--fg2-text);
  background: var(--fg2-control-surface);
}

.cas-link {
  border: 0;
  background: transparent;
  color: var(--fg2-status-info-fg);
  font: inherit;
  padding: 0;
  cursor: pointer;
}
</style>
