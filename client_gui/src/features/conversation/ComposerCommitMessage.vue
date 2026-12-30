<template>
  <!-- Commit message row of the ⚙ window's Conversation tab: the default format or the style the AI writes this chat's
       project's commits in. One value per project, apart from my chat settings: its own read and its own save
       (./useProjectCommitMessage). Without project.settings.edit the values are only shown, without project.settings.read
       there is no row. The parent keys it by project. -->
  <div v-if="!readRefused" data-test="conv-setting-commit-style-row">
    <label class="ccm-row">
      <span class="ccm-label">{{ t('gui.conversation.settings.commit_message') }}</span>
      <select class="ccm-select" :value="saved ? mode : ''" :disabled="!saved || !canEdit" data-test="conv-setting-commit-mode" @change="onPick">
        <option value="default">{{ t('gui.conversation.settings.commit_message_default') }}</option>
        <option value="custom">{{ t('gui.conversation.settings.commit_message_custom') }}</option>
      </select>
    </label>
    <textarea
      v-if="saved && mode === 'custom'"
      ref="styleEl"
      class="ccm-area"
      :class="{ 'is-bad': canEdit && tooLong }"
      :value="style"
      :readonly="!canEdit"
      :placeholder="t('gui.conversation.settings.commit_message_hint')"
      :aria-label="t('gui.conversation.settings.commit_message_style')"
      :aria-invalid="canEdit && tooLong"
      data-test="conv-setting-commit-style"
      @input="type(($event.target as HTMLTextAreaElement).value)"
      @change="leaveBox"
      @blur="leaveBox"
    ></textarea>
    <div v-if="saved && mode === 'custom' && canEdit && tooLong" class="ccm-err" role="alert" data-test="conv-setting-commit-style-error">
      {{ t('gui.conversation.settings.commit_message_too_long', { max: COMMIT_STYLE_MAX.toLocaleString('en-US') }) }}
    </div>
    <div v-if="saveFailed" class="ccm-err" role="alert" data-test="conv-setting-commit-save-error">{{ t('gui.conversation.settings.commit_message_save_failed') }}</div>
    <div v-if="loadFailed" class="ccm-err" role="alert" data-test="conv-setting-commit-load-error">
      {{ t('gui.conversation.settings.commit_message_load_failed') }}
      <button type="button" class="ccm-link" data-test="conv-setting-commit-retry" @click="load">{{ t('gui.conversation.retry') }}</button>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useCapabilities } from '@shared/permissions/capabilities'
import type { CommitMessageMode } from './types'
import { COMMIT_STYLE_MAX, useProjectCommitMessage } from './useProjectCommitMessage'

const props = defineProps<{ projectId: string }>()

const { t } = useI18n()
// Off only on the server's "no"; it checks the read and the save again.
const caps = useCapabilities(() => props.projectId)
const readRefused = computed(() => caps.refusal('project.settings.read') !== null)
const canEdit = computed(() => caps.refusal('project.settings.edit') === null)
const { saved, loadFailed, saveFailed, mode, style, tooLong, load, pick, type, leaveBox } = useProjectCommitMessage(
  props.projectId, () => canEdit.value)

const styleEl = ref<HTMLTextAreaElement | null>(null)

function onPick(event: Event): void {
  pick((event.target as HTMLSelectElement).value as CommitMessageMode)
  void nextTick(() => styleEl.value?.focus({ preventScroll: true }))
}

watch(readRefused, (refused) => {
  if (!refused) void load()
}, { immediate: true })
</script>

<style scoped>
/* the row shape shared with the other rows of the tab (sizes from the window's --csx-* variables). */
.ccm-row {
  display: grid;
  grid-template-columns: var(--csx-label-width, 88px) minmax(0, 1fr);
  align-items: center;
  gap: 8px;
  min-height: var(--csx-row-height, 28px);
}

.ccm-label {
  color: var(--fg2-text);
  font-weight: 600;
  overflow-wrap: anywhere;
}

.ccm-select,
.ccm-area {
  width: 100%;
  min-width: 0;
  box-sizing: border-box;
  border: 1px solid var(--fg2-field-line, var(--fg2-line-strong));
  border-radius: var(--fg2-control-radius-sm);
  background: var(--fg2-field, var(--fg2-bg));
  color: var(--fg2-text);
  font: inherit;
}

.ccm-select {
  height: var(--csx-control-height, 26px);
  padding: 0 5px;
}

.ccm-area {
  display: block;
  min-height: 84px;
  margin-top: 6px;
  padding: 6px 7px;
  line-height: 1.5;
  resize: vertical;
}

.ccm-area::placeholder {
  color: var(--fg2-muted);
}

.ccm-area.is-bad {
  border-color: var(--fg2-status-danger-fg, #d33);
}

.ccm-err {
  margin-top: 3px;
  color: var(--fg2-status-danger-fg, #d33);
}

.ccm-link {
  border: 0;
  background: transparent;
  color: var(--fg2-status-info-fg);
  font: inherit;
  padding: 0;
  cursor: pointer;
}

/* The same narrow window as the other rows: the label goes above the value. */
@container (max-width: 293.98px) {
  .ccm-row {
    grid-template-columns: minmax(0, 1fr);
    gap: 3px;
  }
}
</style>
