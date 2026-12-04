<template>
  <div class="mconv" data-test="mobile-conversation">
    <template v-if="flow">
      <!-- The attachment window follows the open Flow's archive state, as on the PC (DesignerShell): an archived Flow,
           or one whose state is not known yet, is read-only. -->
      <FlowAttachmentHost
        :key="projectStore.designerSessionOwner ?? ''"
        :flow-id="flow.flowId"
        :project-id="flow.projectId"
        :title="flow.flowName"
        :is-read-only="locks.isReadOnly"
        :is-archived="locks.isArchived"
      />
      <div class="mconv-panel">
        <!-- One head row: [채팅 목록] · 프로젝트 › 플로우 ▾ · [새 채팅]. The Flow lock goes in as the PC's right Dock gives
             it (sourceLocked / flowRunning), so the source modes wait while the Flow's Graph run holds it. -->
        <ConversationPanel
          :project-id="flow.projectId"
          :group-id="flow.flowId"
          :source-locked="locks.sourceLocked.value"
          :flow-running="locks.flowRunning.value"
          :subscribe-events="subscribeChatEvents"
          :attachment-request-row="AttachmentRequestItem"
          :attachment-request-bulk="AttachmentRequestBulkBar"
          :attachments-open="flowAttachmentUi.currentOpen"
          :attachments-pending="attachmentsPending"
          :focus-attachment="focusAttachment"
          :active="active"
          @toggle-attachments="flowAttachmentUi.toggle?.()"
        >
          <template #header-title>
            <button type="button" class="mconv-crumb" data-test="mobile-conv-crumb" :title="t('switch_flow')" @click="ctx.showHome('flows')">
              <span class="mconv-crumb-project">{{ projectName }}</span>
              <span class="mconv-crumb-sep" aria-hidden="true">›</span>
              <span class="mconv-crumb-flow">{{ flow?.flowName }}</span>
              <span class="mconv-crumb-arrow" aria-hidden="true">▾</span>
            </button>
          </template>
        </ConversationPanel>
      </div>
    </template>
    <div v-else class="mconv-empty" data-test="mobile-conv-empty">
      <p>{{ t('no_flow') }}</p>
      <button type="button" class="mconv-empty-btn" @click="ctx.showHome(projectStore.currentProjectId ? 'flows' : 'projects')">
        {{ t('choose_flow') }}
      </button>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import AttachmentRequestBulkBar from '@/features/attachmentRequests/AttachmentRequestBulkBar.vue'
import AttachmentRequestItem from '@/features/attachmentRequests/AttachmentRequestItem.vue'
import { ConversationPanel } from '@/features/conversation'
import FlowAttachmentHost from '@/features/flowAttachments/FlowAttachmentHost.vue'
import { focusAttachment } from '@/features/flowAttachments/focus'
import { useFlowAttachmentPending } from '@/features/flowAttachments/pendingCount'
import { flowAttachmentUi } from '@/features/flowAttachments/state'
import { useProjectStore, type ProjectEventSubscription } from '@/features/project'
import { useMobileContext } from '../mobileContext'
import { useMobileFlowLocks } from '../useMobileFlowLocks'
import { useMobileMessages } from '../mobileMessages'

const props = defineProps<{ active: boolean }>()

const t = useMobileMessages('chat', {
  ko: { no_flow: '플로우를 고르면 대화가 열립니다.', choose_flow: '플로우 고르기', switch_flow: '플로우 바꾸기' },
  en: { no_flow: 'Pick a flow to open its chat.', choose_flow: 'Choose a flow', switch_flow: 'Switch flow' },
  ja: { no_flow: 'フローを選ぶと会話が開きます。', choose_flow: 'フローを選ぶ', switch_flow: 'フローを切り替え' },
})

const ctx = useMobileContext()
const projectStore = useProjectStore()

const flow = computed(() => ctx.state.flow)
const projectName = computed(() => {
  const id = flow.value?.projectId
  return (
    projectStore.projects.find((p) => p.id === id)?.name ?? projectStore.recentProjects.find((p) => p.id === id)?.name ?? id ?? ''
  )
})

const locks = useMobileFlowLocks(() => (flow.value ? { projectId: flow.value.projectId, flowId: flow.value.flowId } : null))

const subscribeChatEvents = (projectId: string, subscription: ProjectEventSubscription) =>
  projectStore.subscribeProjectEvents(projectId, subscription)

const attachmentsPending = useFlowAttachmentPending(() =>
  props.active && flow.value ? { projectId: flow.value.projectId, flowId: flow.value.flowId } : null,
)
</script>

<style scoped>
.mconv {
  height: 100%;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

/* The middle of the Conversation's head row, between [채팅 목록] and [새 채팅]: it takes the room the title had. */
.mconv-crumb {
  flex: 1;
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 6px;
  min-height: 44px;
  padding: 0 8px;
  border: 1px solid transparent;
  border-radius: var(--fg2-control-radius-sm);
  background: transparent;
  color: var(--fg2-text);
  font: inherit;
  font-size: var(--fg2-fs-body);
  text-align: left;
  cursor: pointer;
}

.mconv-crumb-project {
  flex: none;
  max-width: 40%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--fg2-text-2);
}

.mconv-crumb-sep,
.mconv-crumb-arrow {
  flex: none;
  color: var(--fg2-text-3);
}

.mconv-crumb-flow {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-weight: 700;
}

.mconv-crumb:focus-visible,
.mconv-empty-btn:focus-visible {
  outline: 2px solid var(--fg2-focus);
  outline-offset: -2px;
}

.mconv-panel {
  flex: 1;
  min-height: 0;
}

.mconv-empty {
  display: grid;
  justify-items: center;
  gap: 12px;
  padding: 32px 16px;
  color: var(--fg2-text-2);
}

.mconv-empty-btn {
  min-height: 44px;
  padding: 0 16px;
  border: 1px solid var(--fg2-line-strong);
  border-radius: var(--fg2-control-radius);
  background: var(--fg2-control-surface);
  color: var(--fg2-text);
  font: inherit;
  cursor: pointer;
}
</style>
