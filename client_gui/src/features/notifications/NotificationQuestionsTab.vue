<template>
  <p v-if="!items.length">{{ t('gui.designer.top.notifications.empty_questions') }}</p>
  <ul v-else class="notification-list">
    <NotificationQuestionDocument v-for="group in groups" :key="group.target.docId!" :target="group.target" :rows="group.rows" :flow-name="group.flowName" :project-name="group.projectName" :refresh-key="refreshKey" :revision="revisions?.[group.target.docId!]" :open-project-id="openProjectId" @flow-opened="emit('flow-opened')" />
  </ul>
</template>
<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import type { QaOpenItem } from '@/features/document'
import type { QnaTarget } from '@/features/qna/qnaTarget'
import NotificationQuestionDocument from './NotificationQuestionDocument.vue'
/** `refreshKey` moves when the person refreshes; `revisions` holds a number per document that moves when its questions changed. */
const props = defineProps<{ items: QaOpenItem[]; refreshKey: number; revisions?: Readonly<Record<string, number>>; openProjectId: string | null }>()
const emit = defineEmits<{ 'flow-opened': [] }>()
const { t } = useI18n()
const groups = computed(() => {
  const docs = new Map<string, QaOpenItem[]>()
  for (const row of props.items) docs.set(row.doc_id, [...(docs.get(row.doc_id) ?? []), row])
  return [...docs].map(([docId, rows]) => {
    const flowId = docId.split('.').slice(0, -1).join('.')
    // The question's own project answers it, whichever project is open (a document id starts with its project).
    const projectId = rows[0]?.project_id || docId.split('.')[0]!
    const target: QnaTarget & { readonly docType: string | null } = { projectId, flowId, docId, docType: rows[0]?.type_code ?? null, cardDocuments: [], readOnly: null }
    return { target, rows, flowName: rows[0]?.flow_title || flowId, projectName: rows[0]?.project_name || projectId }
  })
})
</script>
