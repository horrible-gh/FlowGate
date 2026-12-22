<template>
  <div ref="rootEl" class="mflows" data-test="mobile-flows">
    <MobileHeader :title="t('title')" :back-label="t('back')" @back="ctx.showHome('home')">
      <div v-if="projectId" class="mflows-create">
        <button
          type="button"
          class="mflows-create-btn"
          :aria-expanded="menuOpen"
          aria-haspopup="menu"
          data-test="mobile-create"
          @click="menuOpen = !menuOpen"
        >{{ t('create') }}</button>
        <div v-if="menuOpen" class="mflows-menu" role="menu" data-test="mobile-create-menu">
          <button v-if="canCreateFlow" type="button" role="menuitem" class="mflows-menu-item" data-test="mobile-create-flow" @click="openDialog('flow')">
            <b>{{ t('new_flow') }}</b><small>{{ t('in_project') }}</small>
          </button>
          <button type="button" role="menuitem" class="mflows-menu-item" @click="openDialog('group')">
            <b>{{ t('new_group') }}</b><small>{{ t('in_project') }}</small>
          </button>
          <button v-if="canCreateProject" type="button" role="menuitem" class="mflows-menu-item" @click="openDialog('project')">
            <b>{{ t('new_project') }}</b>
          </button>
        </div>
      </div>
    </MobileHeader>

    <template v-if="projectId">
      <button type="button" class="mflows-switch" data-test="mobile-project-switch" @click="ctx.showHome('projects')">
        <span class="mflows-switch-name">{{ projectName }}</span>
        <span class="mflows-switch-action">{{ t('switch') }} <span aria-hidden="true">▾</span></span>
      </button>
      <div class="mflows-tree">
        <ProjectExplorer
          :project-id="projectId"
          :active-flow-id="ctx.state.flow?.flowId ?? null"
          :refresh-token="refreshToken"
          :card-search="false"
          activity-marks
          row-menu
          @select-flow="open"
          @activate-flow="open"
          @row-menu="openRowMenu"
        />
      </div>
      <MobileActionSheet
        v-model:open="treeMenu.open.value"
        :items="treeMenu.items.value"
        :anchor="rowMenu?.anchor ?? null"
        :title="rowMenuTitle"
        :meta="rowMenuMeta"
        @select="treeMenu.select"
      />
      <MobileTreeMenuHost :menu="treeMenu" />
      <MobileArchiveHost :archive="archive" :position="toastPosition" />
    </template>
    <div v-else class="mflows-empty">
      <p>{{ t('no_project') }}</p>
      <button type="button" class="mflows-empty-btn" @click="ctx.showHome('projects')">{{ t('choose_project') }}</button>
    </div>

    <GroupCreateDialog v-if="dialog === 'group'" :open="true" :project-id="dialogProjectId" @update:project-id="onDialogProject"
      @close="dialog = null" @created="onGroupCreated" />
    <!-- with-requirement as on the PC: the server names a Flow (its title too) only when it has its requirement card. -->
    <FlowCreateDialog v-if="dialog === 'flow'" :open="true" :project-id="dialogProjectId" :group-id="flowGroup" with-requirement
      keep-archived-group @update:project-id="onDialogProject" @close="dialog = null" @created="onFlowCreated" />
    <ProjectCreateDialog v-if="canCreateProject" :open="dialog === 'project'" @close="dialog = null" @created="dialog = null" />
  </div>
</template>

<script setup lang="ts">
import { computed, defineAsyncComponent, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useCurrentUser } from '@/core/auth/currentUser'
import { ProjectCreateDialog, useProjectStore } from '@/features/project'
import ProjectExplorer from '@/features/project/explorer/ProjectExplorer.vue'
import type { ExplorerFlow, ProjectExplorerFlowEvent, ProjectExplorerRowMenuEvent } from '@/features/project/explorer/projectExplorerTree'
import type { DesignerCreatedFlow } from '@/features/designer/fileMenu/DesignerFlowCreateDialog.vue'
import type { ToastHostPosition } from '@/components/ui/ToastHost.vue'
import { useI18n } from 'vue-i18n'
import MobileActionSheet from '../MobileActionSheet.vue'
import MobileArchiveHost from '../MobileArchiveHost.vue'
import MobileHeader from '../MobileHeader.vue'
import MobileTreeMenuHost from '../MobileTreeMenuHost.vue'
import { useMobileArchive } from '../useMobileArchive'
import { useMobileTreeMenu, type MobileTreeRow } from '../useMobileTreeMenu'
import { useMobileContext } from '../mobileContext'
import { useMobileMessages } from '../mobileMessages'

// The Group / Flow create dialogs are the Designer File menu's own; they load only when asked for, so the Designer
// itself never loads on a phone.
const GroupCreateDialog = defineAsyncComponent(() => import('@/features/designer/fileMenu/DesignerGroupCreateDialog.vue'))
const FlowCreateDialog = defineAsyncComponent(() => import('@/features/designer/fileMenu/DesignerFlowCreateDialog.vue'))

const t = useMobileMessages('flows', {
  ko: {
    title: '프로젝트',
    back: '홈으로',
    switch: '프로젝트 바꾸기',
    create: '＋ 만들기',
    new_flow: '새 플로우',
    new_group: '새 그룹',
    new_project: '새 프로젝트',
    in_project: '이 프로젝트에',
    no_project: '열린 프로젝트가 없습니다.',
    choose_project: '프로젝트 고르기',
    kind_project: '프로젝트',
    kind_flow: '플로우',
    kind_group: '그룹',
    flow_count: '플로우 {count}개',
  },
  en: {
    title: 'Project',
    back: 'Back to home',
    switch: 'Switch project',
    create: '＋ Create',
    new_flow: 'New flow',
    new_group: 'New group',
    new_project: 'New project',
    in_project: 'In this project',
    no_project: 'No project is open.',
    choose_project: 'Choose a project',
    kind_project: 'Project',
    kind_flow: 'Flow',
    kind_group: 'Group',
    flow_count: '{count} flows',
  },
  ja: {
    title: 'プロジェクト',
    back: 'ホームへ',
    switch: 'プロジェクトを切り替え',
    create: '＋ 作成',
    new_flow: '新規フロー',
    new_group: '新規グループ',
    new_project: '新規プロジェクト',
    in_project: 'このプロジェクトに',
    no_project: '開いているプロジェクトがありません。',
    choose_project: 'プロジェクトを選ぶ',
    kind_project: 'プロジェクト',
    kind_flow: 'フロー',
    kind_group: 'グループ',
    flow_count: 'フロー {count}件',
  },
})

const ctx = useMobileContext()
const projectStore = useProjectStore()
const { user } = useCurrentUser()

const projectId = computed(() => projectStore.currentProjectId)
const projectName = computed(
  () =>
    projectStore.projects.find((p) => p.id === projectId.value)?.name ??
    projectStore.recentProjects.find((p) => p.id === projectId.value)?.name ??
    projectId.value ??
    '',
)
// Who may create what, as the server decides it:
// - Group (POST /projects/{id}/modules): any signed-in person; a refusal shows in the dialog.
// - Flow (POST /groups): `project.group.manage`, which the server's permission set (workflow router
//   `_get_user_permissions`) gives administrators only — so the item shows only for an administrator (/auth/me).
//   A Group row's New flow shows to everyone, as on the PC; a refusal shows in the dialog.
// - Project: administrators, as on the PC.
const isAdmin = computed(() => user.value?.isAdmin === true)
const canCreateFlow = isAdmin
const canCreateProject = isAdmin

const menuOpen = ref(false)
const dialog = ref<'group' | 'flow' | 'project' | null>(null)
// a create or archive / restore here, or a tree change on the server (useMobileFlowTitles: a Flow named or renamed),
// reads the tree again. refreshToken is derived — bump createdToken, never refreshToken.
const createdToken = ref(0)
const refreshToken = computed(() => createdToken.value + ctx.state.treeRevision)
// the create dialogs' 「Project」 field — they create in the Project picked there (null = the current one).
const dialogProject = ref<string | null>(null)
const dialogProjectId = computed(() => dialogProject.value ?? projectId.value)
// the Group whose ⋯ asked for New flow (null = the dialog's own default).
const flowGroup = ref<string | null>(null)

watch(projectId, () => {
  menuOpen.value = false
  dialog.value = null
  treeMenu.open.value = false
})
watch(dialog, (next) => {
  dialogProject.value = null
  if (next !== 'flow') flowGroup.value = null
})

function openDialog(kind: 'group' | 'flow' | 'project'): void {
  menuOpen.value = false
  if ((kind === 'flow' && !canCreateFlow.value) || (kind === 'project' && !canCreateProject.value)) return
  dialog.value = kind
}

function onDialogProject(pid: string): void {
  if (pid === dialogProjectId.value) return
  dialogProject.value = pid
  flowGroup.value = null
}

function open(flow: ProjectExplorerFlowEvent): void {
  projectStore.recordRecentFlow({ id: flow.flowId, name: flow.flowName, projectId: flow.projectId, groupId: flow.groupId })
  ctx.openFlow({ projectId: flow.projectId, moduleId: flow.groupId, flowId: flow.flowId, flowName: flow.flowName })
}

function onGroupCreated(): void {
  dialog.value = null
  createdToken.value += 1
}

function onFlowCreated(flow: DesignerCreatedFlow): void {
  // the dialog's Project, read before closing it clears the field.
  const pid = dialogProjectId.value
  dialog.value = null
  createdToken.value += 1
  if (pid) open({ projectId: pid, groupId: flow.groupId, flowId: flow.id, flowName: flow.title })
}

// A row's ⋯: the Designer's own project tree menu. A change the server took reads the tree again.
const { t: gt } = useI18n({ useScope: 'global' })
const archive = useMobileArchive({ onChange: () => { createdToken.value += 1 } })
// An archive / restore from elsewhere (the Conversation header's ⋯ or its 「복원」 row, a toast's 「되돌리기」) reads the
// tree again too: this list stays mounted beside the Conversation (tablet sidebar, drawer) or behind it (phone). The
// same change from this list's own ⋯ bumps both, and the second forced read joins the first (fetchGroupTree).
watch(() => projectStore.archiveRevision, () => { createdToken.value += 1 })
const rowMenu = ref<ProjectExplorerRowMenuEvent | null>(null)
const treeMenu = useMobileTreeMenu({
  archive,
  newGroup: () => openDialog('group'),
  newFlow: (_projectId, groupId) => {
    flowGroup.value = groupId
    dialog.value = 'flow'
  },
})

const flowTitle = (flow: ExplorerFlow) => (flow.label ? `${flow.label} ${flow.name}` : flow.name)

const rowMenuTitle = computed(() => {
  const row = rowMenu.value
  if (!row) return ''
  if (row.kind === 'project') return row.project.name
  return row.kind === 'flow' ? flowTitle(row.flow) : row.group.name
})

const rowMenuMeta = computed(() => {
  const row = rowMenu.value
  if (!row) return ''
  if (row.kind === 'project') return t('kind_project')
  if (row.kind === 'group') {
    const group = row.now() ?? row.group
    return [t('kind_group'), t('flow_count', { count: group.flows.length }), ...(group.archived ? [gt('gui.designer.center.tab_archived')] : [])].join(' · ')
  }
  const mark = row.mark()
  const archived = archive.flowState(row.flow.id)?.archived ?? !!(row.now() ?? row.flow).archived
  return [
    t('kind_flow'),
    row.group.name,
    ...(mark?.run ? [gt(`gui.designer.center.tab_run.${mark.run}`)] : []),
    ...(mark?.chat ? [gt('gui.designer.center.tab_chat')] : []),
    ...(archived ? [gt('gui.designer.center.tab_archived')] : []),
  ].join(' · ')
})

function treeRow(row: ProjectExplorerRowMenuEvent): MobileTreeRow {
  const base = { projectId: row.projectId, alive: row.alive }
  if (row.kind === 'project') return { ...base, kind: 'project' }
  if (row.kind === 'group') return { ...base, kind: 'group', group: row.group, now: row.now }
  const { flow, group, now, mark } = row
  return {
    ...base,
    kind: 'flow',
    groupId: group.id,
    flowId: flow.id,
    name: flow.name,
    title: flowTitle(flow),
    archived: () => !!(now() ?? flow).archived,
    runStatus: () => mark()?.run ?? null,
  }
}

function openRowMenu(row: ProjectExplorerRowMenuEvent): void {
  rowMenu.value = row
  treeMenu.show(treeRow(row))
}

// The archive toasts: sideways tablet = the chat's bottom middle above its input line, upright tablet = the drawer's
// bottom above its foot row, phone = this pane's bottom.
const rootEl = ref<HTMLElement | null>(null)
const toastPosition = ref<ToastHostPosition | null>(null)

function placeToasts(): void {
  const root = rootEl.value
  if (!root || !archive.toasts.value.length) return
  const shell = root.closest<HTMLElement>('.mshell')
  const side = root.closest<HTMLElement>('.mshell-side')
  const chat = shell?.classList.contains('is-sidebar') ? shell.querySelector<HTMLElement>('.mshell-pane.is-chat') : null
  const drawer = shell?.classList.contains('is-drawer') ? side : null
  const box = (chat ?? drawer ?? root).getBoundingClientRect()
  if (!box.width) {
    toastPosition.value = null
    return
  }
  const foot = drawer?.querySelector<HTMLElement>('.mshell-side-foot')?.getBoundingClientRect()
  const above = chat ? box.bottom - 72 : (foot?.top ?? box.bottom) - 12
  toastPosition.value = { left: box.left + box.width / 2, bottom: window.innerHeight - above, maxWidth: box.width - 24 }
}
watch(() => archive.toasts.value.length, placeToasts)

function onDocumentPointer(event: PointerEvent): void {
  if (menuOpen.value && !(event.target instanceof Element && event.target.closest('.mflows-create'))) menuOpen.value = false
}
onMounted(() => {
  document.addEventListener('pointerdown', onDocumentPointer)
  window.addEventListener('resize', placeToasts)
})
onBeforeUnmount(() => {
  document.removeEventListener('pointerdown', onDocumentPointer)
  window.removeEventListener('resize', placeToasts)
})
</script>

<style scoped>
.mflows {
  height: 100%;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

.mflows-create {
  position: relative;
  flex: none;
}

/* PC-like visible sizes; the 44px touch areas are transparent ::after boxes. */
.mflows-create-btn,
.mflows-empty-btn {
  position: relative;
  min-height: 32px;
  padding: 0 14px;
  border: 1px solid var(--fg2-line-strong);
  border-radius: var(--fg2-control-radius);
  background: var(--fg2-control-surface);
  color: var(--fg2-text);
  font: inherit;
  font-size: var(--fg2-fs-body);
  cursor: pointer;
}

.mflows-create-btn::after,
.mflows-empty-btn::after {
  content: '';
  position: absolute;
  inset: -7px -1px; /* 1px border: 44px high */
}

.mflows-menu {
  position: absolute;
  right: 0;
  top: calc(100% + 4px);
  z-index: 20;
  min-width: 200px;
  padding: 4px;
  border: 1px solid var(--fg2-line-strong);
  border-radius: var(--fg2-control-radius-lg);
  background: var(--fg2-pop-surface);
  box-shadow: var(--fg2-pop-shadow);
}

.mflows-menu-item {
  width: 100%;
  min-height: 36px;
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  justify-content: center;
  gap: 2px;
  padding: 4px 12px;
  border: 0;
  border-radius: var(--fg2-control-radius);
  background: transparent;
  color: var(--fg2-text);
  font: inherit;
  text-align: left;
  cursor: pointer;
}

.mflows-menu-item small {
  font-size: var(--fg2-fs-xs);
  color: var(--fg2-text-3);
}

.mflows-switch {
  position: relative;
  flex: none;
  display: flex;
  align-items: center;
  gap: 8px;
  min-height: 36px;
  margin: 8px 12px 0;
  padding: 0 12px;
  border: 1px solid var(--fg2-line-strong);
  border-radius: var(--fg2-control-radius);
  background: var(--fg2-control-surface-flat);
  color: var(--fg2-text);
  font: inherit;
  text-align: left;
  cursor: pointer;
}

.mflows-switch::after {
  content: '';
  position: absolute;
  inset: -5px -1px; /* 1px border: 44px high */
}

.mflows-switch-name {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-weight: 700;
}

.mflows-switch-action {
  flex: none;
  font-size: var(--fg2-fs-sub);
  color: var(--fg2-text-2);
}

.mflows-tree {
  flex: 1;
  min-height: 0;
}

/* The PC tree for fingers: 44px rows (each row's ⋯ has its own 44px area), 44px search field, 32px icon buttons with
   44px ::after areas, every row's ⋯ in an always shown 32px cell. */
.mflows-tree :deep(.explorer-row) {
  min-height: 44px;
}

.mflows-tree :deep([data-test='project-explorer-project-menu']),
.mflows-tree :deep([data-test='project-explorer-group-menu']),
.mflows-tree :deep([data-test='project-explorer-flow-menu']) {
  position: relative;
  width: 32px;
  height: 32px;
  visibility: visible;
}

.mflows-tree :deep([data-test='project-explorer-project-menu']::after),
.mflows-tree :deep([data-test='project-explorer-group-menu']::after),
.mflows-tree :deep([data-test='project-explorer-flow-menu']::after) {
  content: '';
  position: absolute;
  inset: -6px;
}

.mflows-tree :deep(.project-explorer-search) {
  gap: 12px;
}

.mflows-tree :deep(.project-explorer-search .ui-input) {
  height: 44px;
}

.mflows-tree :deep(.project-explorer-search .ui-icon-btn) {
  min-width: 32px;
  min-height: 32px;
}

.mflows-tree :deep(.project-explorer-search > .ui-icon-btn) {
  position: relative;
}

.mflows-tree :deep(.project-explorer-search .ui-icon-btn::after) {
  content: '';
  position: absolute;
  inset: -7px; /* 1px border + 6px = 44×44 */
}

.mflows-tree :deep(.project-explorer-archive-filter) {
  min-height: 32px;
  font-size: var(--fg2-fs-sub);
}

.mflows-empty {
  display: grid;
  justify-items: center;
  gap: 12px;
  padding: 32px 16px;
  color: var(--fg2-text-2);
}

.mflows-create-btn:focus-visible,
.mflows-menu-item:focus-visible,
.mflows-switch:focus-visible,
.mflows-empty-btn:focus-visible {
  outline: 2px solid var(--fg2-focus);
  outline-offset: 2px;
}
</style>
