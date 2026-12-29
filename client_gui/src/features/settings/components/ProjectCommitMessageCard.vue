<template>
  <div class="fgs-card" data-card="project-commit-message">
    <div class="fgs-card-h"><b>{{ t('gui.settings.projects.commit_message.title') }}</b></div>
    <ErrorState v-if="error" :title="t(`gui.settings.projects.errors.commit_message_${error.kind}`)" :message="error.message" data-testid="commit-message-error">
      <template #action>
        <Button variant="secondary" data-testid="commit-message-retry" @click="load">{{ t('gui.common.retry') }}</Button>
      </template>
    </ErrorState>
    <template v-else-if="saved">
      <div class="fgs-line">
        <div class="k">{{ t('gui.settings.projects.commit_message.format') }}</div>
        <div class="v commit-value">
          <select v-if="canEdit" class="fgs-input" :value="mode" :aria-label="t('gui.settings.projects.commit_message.format')" data-testid="commit-message-mode" @change="onPick">
            <option v-for="value in MODES" :key="value" :value="value">{{ t(`gui.settings.projects.commit_message.${value}`) }}</option>
          </select>
          <span v-else data-testid="commit-message-mode-text">{{ t(`gui.settings.projects.commit_message.${mode}`) }}</span>
        </div>
      </div>
      <div v-if="mode === 'custom'" class="fgs-line">
        <div class="k">{{ t('gui.settings.projects.commit_message.style') }}</div>
        <div class="v commit-value">
          <textarea
            v-if="canEdit"
            class="fgs-input commit-style"
            :class="{ 'is-bad': tooLong }"
            rows="4"
            :value="style"
            :placeholder="t('gui.settings.projects.commit_message.hint')"
            :aria-label="t('gui.settings.projects.commit_message.style')"
            :aria-invalid="tooLong"
            data-testid="commit-message-style"
            @input="type(($event.target as HTMLTextAreaElement).value)"
            @change="leaveBox"
            @blur="leaveBox"
          ></textarea>
          <span v-else-if="style" class="commit-text" data-testid="commit-message-style-text">{{ style }}</span>
          <span v-else class="fgs-muted" data-testid="commit-message-style-text">{{ t('gui.settings.projects.unset') }}</span>
          <span v-if="canEdit && tooLong" class="fgs-error" role="alert" data-testid="commit-message-too-long">
            {{ t('gui.settings.projects.commit_message.too_long', { max: COMMIT_STYLE_MAX.toLocaleString('en-US') }) }}
          </span>
        </div>
      </div>
    </template>
    <LoadingState v-else-if="loading" :label="t('gui.common.loading')" data-testid="commit-message-loading" />
    <ToastHost :toasts="toasts" :dismiss-label="t('gui.common.close')" placement="top" @dismiss="dismissToast" />
  </div>
</template>

<script setup lang="ts">
// Project › Git, the commit message card: the default format or the style this project's commits are written in. It
// reads and saves on its own (./useProjectCommitMessage), so it is there without a Git connection too. Without
// project.settings.edit it shows the values only. The parent keys it by project.
import { onMounted } from 'vue'
import { useI18n } from 'vue-i18n'
import Button from '@/components/ui/Button.vue'
import ErrorState from '@/components/ui/ErrorState.vue'
import LoadingState from '@/components/ui/LoadingState.vue'
import ToastHost from '@/components/ui/ToastHost.vue'
import type { CommitMessageMode } from '../types'
import { COMMIT_STYLE_MAX, useProjectCommitMessage } from './useProjectCommitMessage'
import { useSettingsToasts } from './useSettingsToasts'

const props = defineProps<{ projectId: string; canEdit: boolean }>()

const MODES: readonly CommitMessageMode[] = ['default', 'custom']

const { t } = useI18n()
const { toasts, pushToast, dismissToast } = useSettingsToasts()
const { saved, loading, error, mode, style, tooLong, load, pick, type, leaveBox } = useProjectCommitMessage(
  props.projectId, () => props.canEdit, (message) => pushToast(message, 'danger'))

function onPick(event: Event): void {
  pick((event.target as HTMLSelectElement).value as CommitMessageMode)
}

onMounted(load)
defineExpose({ load })
</script>

<style scoped>
/* The basis puts the value under its name when the two do not fit side by side. */
.commit-value {
  flex: 1 1 260px;
  flex-direction: column;
  flex-wrap: nowrap;
  align-items: stretch;
}

.commit-value .fgs-input {
  box-sizing: border-box;
}

.commit-style {
  line-height: 1.5;
  resize: vertical;
}

.commit-style.is-bad {
  border-color: var(--fg2-status-danger-fg, #ff8c94);
}

.commit-text {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
</style>
