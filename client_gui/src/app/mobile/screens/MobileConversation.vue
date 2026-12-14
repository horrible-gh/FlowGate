<template>
  <div class="mconv" :class="{ 'is-tablet': chrome?.visible }" data-test="mobile-conversation">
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
        <!-- One head row: [Chat list] · Project › Flow ▾ · [New chat]. The Flow lock goes in as the PC's right Dock gives
             it (sourceLocked / flowRunning), so the source modes wait while the Flow's Graph run holds it. -->
        <ConversationPanel
          :project-id="flow.projectId"
          :group-id="flow.flowId"
          :source-locked="locks.sourceLocked.value"
          :flow-running="locks.flowRunning.value"
          :subscribe-events="subscribeChatEvents"
          :attachment-request-row="AttachmentRequestItem"
          :attachment-request-bulk="AttachmentRequestBulkBar"
          :evidence-delete-request-row="EvidenceDeleteRequestItem"
          :evidence-delete-request-bulk="EvidenceDeleteRequestBulkBar"
          :attachments-open="flowAttachmentUi.currentOpen"
          :attachments-pending="attachmentsPending"
          :focus-attachment="focusAttachment"
          :active="active"
          :chat-list-icon="chrome?.visible ? 'message' : 'menu'"
          @toggle-attachments="flowAttachmentUi.toggle?.()"
        >
          <template #header-title>
            <!-- Tablet only: ☰ shows / folds the list sidebar (upright: opens the drawer), ⑂ opens / closes Git · Files. -->
            <button
              v-if="chrome?.visible"
              type="button"
              class="mconv-icon"
              :class="{ 'is-on': chrome?.listShown }"
              :aria-label="chrome?.listShown ? t('list_hide') : t('list_show')"
              :title="chrome?.listShown ? t('list_hide') : t('list_show')"
              :aria-expanded="chrome?.listShown"
              data-test="mobile-conv-list"
              @click="chrome?.toggleList()"
            >
              <span aria-hidden="true">☰</span>
            </button>
            <button type="button" class="mconv-crumb" data-test="mobile-conv-crumb" :title="t('switch_flow')" @click="ctx.showHome('flows')">
              <span class="mconv-crumb-project">{{ projectName }}</span>
              <span class="mconv-crumb-sep" aria-hidden="true">›</span>
              <span class="mconv-crumb-flow">{{ flow?.flowName }}</span>
              <span class="mconv-crumb-arrow" aria-hidden="true">▾</span>
            </button>
            <button
              v-if="chrome?.visible"
              type="button"
              class="mconv-icon"
              :class="{ 'is-on': chrome?.toolOpen }"
              :aria-label="chrome?.toolOpen ? t('tools_hide') : t('tools_show')"
              :title="chrome?.toolOpen ? t('tools_hide') : t('tools_show')"
              :aria-expanded="chrome?.toolOpen"
              data-test="mobile-conv-tools"
              @click="chrome?.toggleTool()"
            >
              <span aria-hidden="true">⑂</span>
            </button>
          </template>
        </ConversationPanel>
      </div>
    </template>
    <template v-else>
      <!-- No Flow open: the tablet still gets its ☰ and ⑂ in a head row of the chat head's height. -->
      <div v-if="chrome?.visible" class="mconv-head" data-test="mobile-conv-empty-head">
        <button
          type="button"
          class="mconv-icon"
          :class="{ 'is-on': chrome?.listShown }"
          :aria-label="chrome?.listShown ? t('list_hide') : t('list_show')"
          :title="chrome?.listShown ? t('list_hide') : t('list_show')"
          :aria-expanded="chrome?.listShown"
          data-test="mobile-conv-list"
          @click="chrome?.toggleList()"
        >
          <span aria-hidden="true">☰</span>
        </button>
        <span class="mconv-head-gap" />
        <button
          type="button"
          class="mconv-icon"
          :class="{ 'is-on': chrome?.toolOpen }"
          :aria-label="chrome?.toolOpen ? t('tools_hide') : t('tools_show')"
          :title="chrome?.toolOpen ? t('tools_hide') : t('tools_show')"
          :aria-expanded="chrome?.toolOpen"
          data-test="mobile-conv-tools"
          @click="chrome?.toggleTool()"
        >
          <span aria-hidden="true">⑂</span>
        </button>
      </div>
      <div class="mconv-empty" data-test="mobile-conv-empty">
        <p>{{ t('no_flow') }}</p>
        <button type="button" class="mconv-empty-btn" @click="ctx.showHome(projectStore.currentProjectId ? 'flows' : 'projects')">
          {{ t('choose_flow') }}
        </button>
      </div>
    </template>
  </div>
</template>

<script setup lang="ts">
import { computed, inject } from 'vue'
import AttachmentRequestBulkBar from '@/features/attachmentRequests/AttachmentRequestBulkBar.vue'
import AttachmentRequestItem from '@/features/attachmentRequests/AttachmentRequestItem.vue'
import EvidenceDeleteRequestBulkBar from '@/features/evidenceDeleteRequests/EvidenceDeleteRequestBulkBar.vue'
import EvidenceDeleteRequestItem from '@/features/evidenceDeleteRequests/EvidenceDeleteRequestItem.vue'
import { ConversationPanel } from '@/features/conversation'
import FlowAttachmentHost from '@/features/flowAttachments/FlowAttachmentHost.vue'
import { focusAttachment } from '@/features/flowAttachments/focus'
import { useFlowAttachmentPending } from '@/features/flowAttachments/pendingCount'
import { flowAttachmentUi } from '@/features/flowAttachments/state'
import { useProjectStore, type ProjectEventSubscription } from '@/features/project'
import { MOBILE_TABLET_CHROME, useMobileContext } from '../mobileContext'
import { useMobileFlowLocks } from '../useMobileFlowLocks'
import { useMobileMessages } from '../mobileMessages'

const props = defineProps<{ active: boolean }>()

const t = useMobileMessages('chat', {
  ko: {
    no_flow: '플로우를 고르면 대화가 열립니다.',
    choose_flow: '플로우 고르기',
    switch_flow: '플로우 바꾸기',
    list_show: '목록 열기',
    list_hide: '목록 접기',
    tools_show: 'Git·파일 열기',
    tools_hide: 'Git·파일 닫기',
  },
  en: {
    no_flow: 'Pick a flow to open its chat.',
    choose_flow: 'Choose a flow',
    switch_flow: 'Switch flow',
    list_show: 'Show list',
    list_hide: 'Hide list',
    tools_show: 'Open Git · Files',
    tools_hide: 'Close Git · Files',
  },
  ja: {
    no_flow: 'フローを選ぶと会話が開きます。',
    choose_flow: 'フローを選ぶ',
    switch_flow: 'フローを切り替え',
    list_show: '一覧を開く',
    list_hide: '一覧を閉じる',
    tools_show: 'Git・ファイルを開く',
    tools_hide: 'Git・ファイルを閉じる',
  },
})

const ctx = useMobileContext()
const chrome = inject(MOBILE_TABLET_CHROME, null)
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

/* Tablet: a 44px head row, 32px boxes seen and 44px targets through a clear ::after (gap 12px, so targets never overlap). */
.mconv.is-tablet :deep(.conv-head),
.mconv-head {
  height: 44px;
  padding-top: 0;
  padding-bottom: 0;
  gap: 12px;
}

.mconv-head {
  flex: none;
  display: flex;
  align-items: center;
  padding: 0 7px;
  border-bottom: 1px solid var(--fg2-line);
  background: var(--fg2-control-surface-flat);
}

.mconv-head-gap {
  flex: 1;
}

.mconv.is-tablet :deep(.conv-head-btn) {
  position: relative;
  width: 32px;
  height: 32px;
}

.mconv.is-tablet .mconv-crumb {
  position: relative;
  min-height: 0;
  height: 32px;
}

.mconv.is-tablet :deep(.conv-head-btn::after),
.mconv-icon::after {
  content: '';
  position: absolute;
  inset: -6px;
}

.mconv.is-tablet .mconv-crumb::after {
  content: '';
  position: absolute;
  inset: -6px 0;
}

.mconv-icon {
  position: relative;
  flex: none;
  width: 32px;
  height: 32px;
  display: grid;
  place-items: center;
  padding: 0;
  border: 0;
  border-radius: var(--fg2-control-radius-sm);
  background: transparent;
  color: var(--fg2-text-2);
  font: inherit;
  font-size: 16px;
  cursor: pointer;
}

.mconv-icon.is-on {
  background: var(--fg2-status-info-bg);
  color: var(--fg2-status-info-fg);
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
.mconv-icon:focus-visible,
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
