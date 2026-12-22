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
          :read-only="archivedNow"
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
              ref="moreButton"
              type="button"
              class="mconv-icon"
              :class="{ 'is-on': treeMenu.open.value }"
              :aria-label="t('more')"
              :title="t('more')"
              aria-haspopup="menu"
              :aria-expanded="treeMenu.open.value"
              :disabled="flowGone"
              data-test="mobile-conv-more"
              @click="toggleMenu"
            >
              <span aria-hidden="true">⋯</span>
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
          <template #header-after>
            <div v-if="archivedNow" class="mconv-archived" data-test="mobile-conv-archived">
              <span class="mconv-archived-text">{{ t('archived_bar') }}</span>
              <button
                type="button"
                class="mconv-archived-btn"
                :disabled="!!projectStore.archiveBusy[flow.flowId]"
                data-test="mobile-conv-restore"
                @click="restore"
              >
                {{ i18n.t('gui.designer.archive.restore') }}
              </button>
            </div>
          </template>
        </ConversationPanel>
      </div>
      <MobileActionSheet
        v-model:open="treeMenu.open.value"
        :items="treeMenu.items.value"
        :anchor="moreButton"
        :title="flow.flowName"
        :meta="t('current_flow')"
        @select="treeMenu.select"
      />
      <MobileTreeMenuHost :menu="treeMenu" />
      <MobileArchiveHost :archive="archive" />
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
import { computed, inject, ref, shallowReactive, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import type { ToastHostAction } from '@/components/ui/ToastHost.vue'
import AttachmentRequestBulkBar from '@/features/attachmentRequests/AttachmentRequestBulkBar.vue'
import AttachmentRequestItem from '@/features/attachmentRequests/AttachmentRequestItem.vue'
import EvidenceDeleteRequestBulkBar from '@/features/evidenceDeleteRequests/EvidenceDeleteRequestBulkBar.vue'
import EvidenceDeleteRequestItem from '@/features/evidenceDeleteRequests/EvidenceDeleteRequestItem.vue'
import { ConversationPanel } from '@/features/conversation'
import FlowAttachmentHost from '@/features/flowAttachments/FlowAttachmentHost.vue'
import { focusAttachment } from '@/features/flowAttachments/focus'
import { useFlowAttachmentPending } from '@/features/flowAttachments/pendingCount'
import { flowAttachmentUi } from '@/features/flowAttachments/state'
import { useProjectStore, type GroupTreeNode, type ProjectEventSubscription } from '@/features/project'
import MobileActionSheet from '../MobileActionSheet.vue'
import MobileArchiveHost from '../MobileArchiveHost.vue'
import MobileTreeMenuHost from '../MobileTreeMenuHost.vue'
import { MOBILE_TABLET_CHROME, useMobileContext } from '../mobileContext'
import { useMobileArchive } from '../useMobileArchive'
import { useMobileFlowLocks } from '../useMobileFlowLocks'
import { useMobileTreeMenu } from '../useMobileTreeMenu'
import { useMobileMessages } from '../mobileMessages'

const props = defineProps<{ active: boolean }>()

const t = useMobileMessages('chat', {
  ko: {
    no_flow: '플로우를 고르면 대화가 열립니다.',
    choose_flow: '플로우 고르기',
    switch_flow: '플로우 바꾸기',
    list_show: '목록 열기',
    list_hide: '목록 접기',
    tools_show: 'Git·소스 열기',
    tools_hide: 'Git·소스 닫기',
    more: '더보기',
    current_flow: '지금 보고 있는 플로우',
    archived_bar: '아카이브된 플로우 · 보기 전용',
  },
  en: {
    no_flow: 'Pick a flow to open its chat.',
    choose_flow: 'Choose a flow',
    switch_flow: 'Switch flow',
    list_show: 'Show list',
    list_hide: 'Hide list',
    tools_show: 'Open Git · Source',
    tools_hide: 'Close Git · Source',
    more: 'More',
    current_flow: 'The flow you are viewing',
    archived_bar: 'Archived flow · View only',
  },
  ja: {
    no_flow: 'フローを選ぶと会話が開きます。',
    choose_flow: 'フローを選ぶ',
    switch_flow: 'フローを切り替え',
    list_show: '一覧を開く',
    list_hide: '一覧を閉じる',
    tools_show: 'Git・ソースを開く',
    tools_hide: 'Git・ソースを閉じる',
    more: 'その他',
    current_flow: '表示中のフロー',
    archived_bar: 'アーカイブ済みのフロー・閲覧のみ',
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

const i18n = useI18n({ useScope: 'global' })
const archivedNow = computed(() => (flow.value ? locks.isArchived(flow.value.flowId) === true : false))

const archive = useMobileArchive({
  onChange: (change) => {
    // The server's answer to the archive / restore is the Flow's state now: the Conversation turns read-only (and the
    // 「복원」 row shows) the moment the archive is accepted, not after a second read that may lag or fail.
    if (change.kind === 'flow' && change.id === flow.value?.flowId) locks.applyArchive(change.id, change.archived)
  },
})

// The open Flow's ⋯: the same menu as its row in the tree.
const moreButton = ref<HTMLButtonElement | null>(null)
const treeMenu = useMobileTreeMenu({ archive, toastActions })

// The last full tree of each Project (the store drops its cache on every change) and each Flow such a tree has listed.
const fullTrees = shallowReactive(new Map<string, readonly GroupTreeNode[]>())
const listedFlows = new Set<string>()
watch(() => (flow.value ? projectStore.getCachedGroupTree(flow.value.projectId, true, true) : undefined), (nodes) => {
  if (!nodes || !flow.value) return
  for (const node of nodes) if (node.kind !== 'document' && !node.discarded) listedFlows.add(node.id)
  fullTrees.set(flow.value.projectId, nodes)
}, { immediate: true, flush: 'sync' })

/**
 * The Flow is known to be deleted: the full tree marks it so, or listed it once and does not any more. A Flow made a
 * moment ago, which no tree has listed yet, is not gone.
 */
function isGone(projectId: string, flowId: string): boolean {
  const tree = fullTrees.get(projectId)
  if (!tree) return false
  const node = tree.find((entry) => entry.id === flowId)
  return node ? !!node.discarded : listedFlows.has(flowId)
}
const flowGone = computed(() => !!flow.value && isGone(flow.value.projectId, flow.value.flowId))

function toggleMenu(): void {
  const current = flow.value
  if (!current) return
  if (treeMenu.open.value) {
    treeMenu.open.value = false
    return
  }
  const { projectId, moduleId, flowId, flowName } = current
  treeMenu.show({
    kind: 'flow',
    projectId,
    groupId: moduleId,
    flowId,
    name: flowName,
    archived: () => archivedNow.value,
    runStatus: () => locks.runStatus.value,
    alive: () => flow.value?.flowId === flowId && !isGone(projectId, flowId),
  })
}

function toastActions(): ToastHostAction[] {
  if (!chrome?.visible) return [{ label: archive.text('to_project'), run: () => ctx.showHome('flows') }]
  if (chrome.listShown) return []
  return [{ label: archive.text('open_list'), run: () => { if (!chrome.listShown) chrome.toggleList() } }]
}

function restore(): void {
  const current = flow.value
  if (current) void archive.restoreFlow({ projectId: current.projectId, flowId: current.flowId, name: current.flowName })
}

const subscribeChatEvents =(projectId: string, subscription: ProjectEventSubscription) =>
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

.mconv-icon:disabled {
  cursor: default;
  opacity: var(--fg2-control-disabled-opacity-strong);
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

.mconv-archived {
  flex: none;
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 4px 8px 4px 12px;
  border-bottom: 1px solid var(--fg2-line);
  background: var(--fg2-status-warning-bg);
  color: var(--fg2-status-warning-fg);
  font-size: var(--fg2-fs-sub);
}

.mconv-archived-text {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.mconv-archived-btn {
  flex: none;
  min-height: 44px;
  padding: 0 14px;
  border: 1px solid var(--fg2-line-strong);
  border-radius: var(--fg2-control-radius);
  background: var(--fg2-control-surface);
  color: var(--fg2-text);
  font: inherit;
  cursor: pointer;
}

.mconv-archived-btn:disabled {
  cursor: default;
  opacity: var(--fg2-control-disabled-opacity-strong);
}

.mconv-archived-btn:focus-visible {
  outline: 2px solid var(--fg2-focus);
  outline-offset: -2px;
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
