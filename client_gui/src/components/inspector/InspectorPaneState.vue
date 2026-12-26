<template>
  <!-- empty / loading / error state of an Inspector section (the earlier implementation
       parts). Display only: the caller decides the state and the message, and owns what a retry
       does (the `retry` event). Without a message the Frame's common wording is used.
       `loading`: draws nothing at all (no spinner, no wording, no reserved space) -- the section
       stays blank until the data arrives, so a short read never takes over the Inspector body.
       `error`: one red-framed line right under the section's own top row (F197 design 3): the
       common title and the caller's reason on the left, [Retry] at the right end.
       `disabled`: the item exists but its operation is not connected yet
       (shown as an inactive state, never removed and never a working-looking button). -->
  <div v-if="state !== 'loading'" class="inspector-pane-state" data-test="inspector-pane-state" :data-state="state">
    <EmptyState v-if="state === 'empty'" compact :title="message ?? t('gui.designer.inspector.pane.empty')" />
    <p v-else-if="state === 'disabled'" class="inspector-pane-disabled" role="note" aria-disabled="true">
      <span class="inspector-pane-disabled-mark" aria-hidden="true">⊘</span>
      <span>{{ message ?? t('gui.designer.inspector.pane.disabled') }}</span>
    </p>
    <div v-else class="inspector-pane-error" role="alert">
      <p class="inspector-pane-error-text">
        <span class="inspector-pane-error-title">{{ t('gui.designer.inspector.pane.error') }}</span>
        <span v-if="message" class="inspector-pane-error-reason">{{ message }}</span>
      </p>
      <Button
        v-if="retryable"
        class="inspector-pane-error-retry"
        size="sm"
        variant="secondary"
        data-test="inspector-pane-retry"
        @click="emit('retry')"
      >
        {{ t('gui.designer.inspector.pane.retry') }}
      </Button>
    </div>
  </div>
</template>

<script setup lang="ts">
import { useI18n } from 'vue-i18n'
import Button from '../ui/Button.vue'
import EmptyState from '../ui/EmptyState.vue'

withDefaults(
  defineProps<{
    /** `loading` renders nothing. */
    state: 'empty' | 'loading' | 'error' | 'disabled'
    /** Shown instead of the common wording (error: shown after the common title; unused while loading). */
    message?: string
    /** Error only: offer a retry button. */
    retryable?: boolean
  }>(),
  { message: undefined, retryable: false },
)

const emit = defineEmits<{ retry: [] }>()

const { t } = useI18n()
</script>

<style scoped>
.inspector-pane-state {
  min-width: 0;
}

/* F197 design 3: a single red-framed line, the wording on the left and [Retry] at the right end. */
.inspector-pane-error {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-top: 4px;
  padding: 8px 10px;
  border: 1px solid var(--fg2-theme-danger-line, #71313d);
  border-radius: var(--fg2-theme-r, 6px);
  background: var(--fg2-theme-danger-bg, #2a1419);
  color: var(--fg2-theme-danger, #ff9eae);
  font-size: 12px;
}

.inspector-pane-error-text {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 2px 8px;
  min-width: 0;
  margin: 0;
}

.inspector-pane-error-reason {
  min-width: 0;
  color: var(--fg2-muted);
  font-size: var(--fg2-theme-fs-sub, 11.5px);
  overflow-wrap: anywhere;
}

.inspector-pane-error .inspector-pane-error-retry {
  flex: none;
  height: auto;
  padding: 2px 8px;
  border: 1px solid var(--fg2-theme-line-strong, #2c4560);
  border-radius: var(--fg2-theme-r, 4px);
  background: var(--fg2-btn, #14243a);
  color: var(--fg2-theme-text, #d6e0ec);
  font-size: var(--fg2-theme-fs-sub, 11.5px);
  font-weight: 400;
}

/* v7 `.empty` box, dimmed: a dashed frame with one line that says the operation is not available. */
.inspector-pane-disabled {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  margin: 0;
  padding: 12px 14px;
  border: 1px var(--fg2-theme-solid, dashed) var(--fg2-theme-line-strong, #2b4562);
  border-radius: 8px;
  color: var(--fg2-theme-muted, #6f87a0);
  font-size: 12px;
  text-align: center;
}

.inspector-pane-disabled-mark {
  font-size: 13px;
  opacity: 0.8;
}
</style>
