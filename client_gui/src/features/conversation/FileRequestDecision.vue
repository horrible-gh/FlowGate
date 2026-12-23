<template>
  <!-- The two decision buttons of a place, or the question that takes their room. -->
  <div v-if="question" class="frd frd--question" role="alertdialog" :aria-label="questionText" data-test="fr-question">
    <span class="frd-text">{{ questionText }}</span>
    <Button class="frd-btn" size="sm" variant="secondary" data-test="fr-question-no" @click="group.closeQuestion()">
      {{ t(`${group.texts}.actions.cancel`) }}
    </Button>
    <Button class="frd-btn" size="sm" :variant="question.target ? 'primary' : 'danger'" data-test="fr-question-yes" :disabled="group.questionLocked" @click="group.confirm()">
      {{ t(`${group.texts}.actions.${question.target ? 'confirm_new_target' : decisionWord(group.kind, question.decision)}`) }}
    </Button>
  </div>
  <div v-else class="frd">
    <Button class="frd-btn" size="sm" variant="secondary" data-test="fr-reject" :disabled="group.locked" @click="group.decide(place, 'reject', requests)">
      {{ label('reject', requests.length) }}
    </Button>
    <Button
      class="frd-btn"
      size="sm"
      :variant="group.kind === 'evidence' ? 'danger' : 'primary'"
      data-test="fr-accept"
      :disabled="group.locked || !acceptable"
      :title="single?.inReport ? t(`${group.texts}.in_report_hint`) : undefined"
      @click="group.decide(place, 'accept', requests, approval ?? null)"
    >
      {{ label('accept', acceptable) }}
    </Button>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import Button from '../../components/ui/Button.vue'
import { decidesInBulk, type FileRequestGroup, type FileRequestPlace } from './fileRequestGroup'
import { canAccept, canAcceptInBulk, decisionWord } from './fileRequests'
import type { FileRequest, FileRequestApproval, FileRequestDecision } from './types'

const props = defineProps<{
  group: FileRequestGroup
  place: FileRequestPlace
  /** What the buttons decide. */
  requests: readonly FileRequest[]
  approval?: FileRequestApproval | null
}>()

const { t } = useI18n()

/** The one request the buttons name without a count. The list's buttons always count. */
const single = computed(() => (decidesInBulk(props.place, props.requests) ? null : props.requests[0] ?? null))
const acceptable = computed(() => props.requests.filter((request) => (single.value ? canAccept : canAcceptInBulk)(props.group.kind, request)).length)

function label(decision: FileRequestDecision, n: number): string {
  const word = decisionWord(props.group.kind, decision)
  if (single.value) return t(`${props.group.texts}.actions.${word}`)
  const ticked = props.place === 'list' && props.group.selectedPending.length > 0
  return t(`${props.group.texts}.bulk.${word}_${ticked ? 'selected' : 'all'}`, { n })
}

const question = computed(() => (props.group.question?.place === props.place ? props.group.question : null))
const questionText = computed(() => {
  const asked = question.value
  if (!asked) return ''
  if (asked.target) return t(`${props.group.texts}.errors.target_changed`, { title: asked.target.title ?? asked.target.docId })
  if (asked.decision === 'accept' && !asked.bulk) return t(`${props.group.texts}.confirm_one`)
  return t(`${props.group.texts}.bulk.${decisionWord(props.group.kind, asked.decision)}_confirm`, { n: asked.requests.length })
})
</script>

<style scoped>
.frd {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: flex-end;
  gap: 5px;
}

.frd--question {
  padding: 6px 8px;
  gap: 8px;
  border: 1px solid var(--fg2-status-danger-border);
  border-radius: var(--fg2-control-radius-sm);
  background: var(--fg2-status-danger-bg);
  font-size: 12px;
}

.frd-text {
  flex: 1 1 140px;
  min-width: 0;
  overflow-wrap: anywhere;
}

html[data-device]:not([data-device='desktop']) .frd {
  gap: 16px 8px;
}

html[data-device]:not([data-device='desktop']) .frd-btn {
  position: relative;
  min-width: 44px;
}

html[data-device]:not([data-device='desktop']) .frd-btn::after {
  content: '';
  position: absolute;
  inset: -9px -1px; /* 1px border: at least 44×44 */
}
</style>
