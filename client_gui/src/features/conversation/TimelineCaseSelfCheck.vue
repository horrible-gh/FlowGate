<template>
  <!-- A chat AI asks to judge the test cases it fixed, and what became of the request. -->
  <div class="tsc" data-test="tl-self-check" :data-state="activity.status">
    <p class="tsc-head" data-test="tl-self-check-title">{{ title }}</p>
    <p v-if="pending" class="tsc-text" data-test="tl-self-check-text">{{ t('gui.conversation.case_self_check.body') }}</p>
    <p v-else-if="outcome" class="tsc-text" :class="{ 'tsc-auto': activity.status === 'approved' }" data-test="tl-self-check-outcome">{{ outcome }}</p>
    <ul class="tsc-cases">
      <li v-for="item in activity.cases" :key="item.caseId" data-test="tl-self-check-case">
        {{ item.label }}
        <b v-if="item.verdict" class="tsc-verdict" :class="`tsc-verdict--${item.verdict}`">{{ t(`gui.conversation.case_self_check.${item.verdict}`) }}</b>
      </li>
    </ul>
    <div v-if="pending && !forbidden" class="tsc-actions">
      <Button class="tsc-btn" size="sm" variant="primary" data-test="tl-self-check-approve" :disabled="blocked" @click="decide('approve')">
        {{ t('gui.conversation.case_self_check.approve') }}
      </Button>
      <Button class="tsc-btn" size="sm" variant="secondary" data-test="tl-self-check-reject" :disabled="blocked" @click="decide('reject')">
        {{ t('gui.conversation.case_self_check.reject') }}
      </Button>
    </div>
    <p v-if="pending && failure" class="tsc-failure" role="status" data-test="tl-self-check-failure">
      {{ t(`gui.conversation.message.failure.${failure.reason}`) }}
    </p>
  </div>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import Button from '../../components/ui/Button.vue'
import type { SendFailure } from './timeline'
import type { CaseSelfCheckActivity, CommandDecision } from './types'

const props = defineProps<{
  activity: CaseSelfCheckActivity
  readOnly?: boolean
}>()

const emit = defineEmits<{
  /** `done` tells how the call ended: null, or why it failed. */
  decide: [requestId: string, decision: CommandDecision, done: (failure: SendFailure | null) => void]
}>()

const { t } = useI18n()

const deciding = ref(false)
const failure = ref<SendFailure | null>(null)

const pending = computed(() => props.activity.status === 'pending')
const title = computed(() => {
  const name = t(`gui.conversation.case_self_check.${pending.value ? 'request_title' : 'title'}`)
  return props.activity.providerName ? `${name} · ${props.activity.providerName}` : name
})
/** How it ended when the verdicts do not say it: approved by the setting, rejected, or closed with its AI call. */
const outcome = computed(() => {
  const { status, autoApproved } = props.activity
  if (status === 'approved') return autoApproved ? t('gui.conversation.case_self_check.auto_approved') : ''
  return status === 'pending' ? '' : t(`gui.conversation.command.state.${status}`)
})
/** Not this person's request: it stays on screen without its buttons. */
const forbidden = computed(() => failure.value?.reason === 'forbidden')
const blocked = computed(() => deciding.value || !!props.readOnly)

function decide(decision: CommandDecision): void {
  if (blocked.value || !pending.value) return
  deciding.value = true
  failure.value = null
  emit('decide', props.activity.id, decision, (failed) => {
    deciding.value = false
    failure.value = failed
  })
}
</script>

<style scoped>
.tsc {
  flex-shrink: 0;
  margin: 0 4px;
  padding: 8px 10px;
  border: 1px solid var(--fg2-status-info-border);
  border-radius: var(--fg2-control-radius);
  background: var(--fg2-status-info-bg);
  color: var(--fg2-text);
  font-size: 12px;
  overflow-wrap: anywhere;
}

.tsc-head,
.tsc-text,
.tsc-failure {
  margin: 0;
}

.tsc-head {
  margin-bottom: 4px;
  color: var(--fg2-muted);
  font-size: 11px;
}

.tsc-auto {
  color: var(--fg2-status-success-fg);
  font-weight: 700;
}

.tsc-cases {
  margin: 4px 0 0;
  padding-left: 18px;
}

.tsc-verdict--pass {
  color: var(--fg2-purple, #9b72ff);
}

.tsc-verdict--fail,
.tsc-failure {
  color: var(--fg2-status-danger-fg);
}

.tsc-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 8px;
}

.tsc-failure {
  margin-top: 6px;
}

html[data-device]:not([data-device='desktop']) .tsc-btn {
  position: relative;
  min-width: 44px;
}

html[data-device]:not([data-device='desktop']) .tsc-btn::after {
  content: '';
  position: absolute;
  inset: -9px -1px; /* 1px border: at least 44×44 */
}
</style>
