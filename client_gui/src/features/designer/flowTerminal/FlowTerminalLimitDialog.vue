<template>
  <ModalShell open size="sm" @close="emit('cancel')">
    <template #header="{ titleId }">
      <h2 :id="titleId" class="ft-limit-title">{{ w.limitTitle(max) }}</h2>
    </template>
    <ul class="ft-limit-list" data-test="flow-terminal-limit">
      <li v-for="item in sessions" :key="item.session_id" class="ft-limit-row" :class="{ 'is-ended': ended.has(item.session_id) }"
        data-test="flow-terminal-limit-row" :data-session-id="item.session_id">
        <strong :title="item.flow_name">{{ item.flow_name }}</strong>
        <span>{{ usedText(item) }}</span>
        <Button variant="secondary" size="sm" :disabled="ending.has(item.session_id) || ended.has(item.session_id)"
          :aria-label="`${item.flow_name} ${ended.has(item.session_id) ? w.endedRow : w.end}`" data-test="flow-terminal-limit-end"
          @click="end(item.session_id)">{{ ended.has(item.session_id) ? w.endedRow : w.end }}</Button>
      </li>
    </ul>
    <template #footer>
      <div class="ft-limit-actions">
        <Button variant="secondary" size="sm" data-modal-autofocus data-test="flow-terminal-limit-cancel" @click="emit('cancel')">{{ w.cancel }}</Button>
        <Button variant="primary" size="sm" :disabled="!canOpen" data-test="flow-terminal-limit-open" @click="emit('open')">{{ w.openTerminal }}</Button>
      </div>
    </template>
  </ModalShell>
</template>

<script setup lang="ts">
// Shown instead of a new terminal when the person already has as many shells as the server allows: their live shells,
// each with [End]. [Open terminal] is available once there is room.
import { computed, reactive } from 'vue'
import { useI18n } from 'vue-i18n'
import Button from '@/components/ui/Button.vue'
import ModalShell from '@/components/ui/ModalShell.vue'
import { relativeNotificationTime } from '@/features/notifications/notificationAiModel'
import { closeTerminalSession, type TerminalSessionSummary } from './api'
import { wordsFor } from './words'

const props = defineProps<{ max: number; sessions: TerminalSessionSummary[] }>()
const emit = defineEmits<{ cancel: []; open: [] }>()
const { locale } = useI18n()
const w = computed(() => wordsFor(locale.value))

const ending = reactive(new Set<string>())
const ended = reactive(new Set<string>())
// A shell may have ended by itself before the list was read: then there is room already.
const canOpen = computed(() => ended.size > 0 || props.sessions.length < props.max)

function usedText(item: TerminalSessionSummary): string {
  if (item.busy) return w.value.running
  const ago = relativeNotificationTime(item.last_used_at, locale.value)
  return ago ? w.value.used(ago) : ''
}
async function end(sessionId: string) {
  if (ending.has(sessionId)) return
  ending.add(sessionId)
  try {
    await closeTerminalSession(sessionId)
    ended.add(sessionId)
  } catch {
    // The shell is still there: its [End] can be pressed again.
  } finally {
    ending.delete(sessionId)
  }
}
</script>

<style scoped>
.ft-limit-title { margin: 0; padding: 14px 24px; border-bottom: 1px solid var(--fg2-line-strong); font-size: var(--fg2-theme-fs-body, 14px); font-weight: 700; color: var(--fg2-text); }
.ft-limit-list { margin: 0; padding: 0; list-style: none; }
.ft-limit-row { display: flex; align-items: center; gap: 12px; padding: 11px 0; font-size: 13px; color: var(--fg2-text); }
.ft-limit-row + .ft-limit-row { border-top: 1px solid var(--fg2-line-strong); }
.ft-limit-row strong { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-weight: 650; }
.ft-limit-row span { flex: 1 0 auto; color: var(--fg2-text-2); font-size: 12px; }
.ft-limit-row.is-ended strong, .ft-limit-row.is-ended span { opacity: .45; }
.ft-limit-actions { display: flex; justify-content: flex-end; gap: 8px; padding: 12px 24px; border-top: 1px solid var(--fg2-line-strong); }
</style>
