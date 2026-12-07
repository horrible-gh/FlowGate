<template>
  <!-- left navigation Dock. Assembles the real 0023
       Project Explorer and 0024 File Explorer behind a [프로젝트] [파일] switch, which is also
       the Dock's one header row (with the collapse button on its right).
       Mount policy: an Explorer is mounted the first time its mode is shown and is only
       hidden afterwards (mode switch or collapse), so its search / expansion / selection /
       loaded tree survive. The Dock element itself always stays; collapsing turns it into a
       rail that keeps the expand button and the current mode name.
       while the Designer has no work target (`unselected`) the mode
       switch, the collapse button and the Explorer refresh are unavailable as the confirmed
       initial-state design draws them, but the Project tree stays shown and clickable — a
       click there is how the user makes the first selection (0001-R §2). The Explorer search
       is available whenever a Project is open.
       flowgate.v02.0043: the Shell's Explorer state request (File menu: Group / Flow 열기,
       Group 닫기) and refresh token (a new Group / Flow) pass through to the Project Explorer.
       the File Explorer's refresh token (a context menu command changed the worktree) passes too.
       F148-5: the Project Explorer gets the open Projects (one root each); the File Explorer stays on the active tab's.
       열기 of an open Project brings the Project Explorer to the front (the Dock expanded). 새 그룹 from another
       Project's root opens the create window for that Project here. -->
  <aside
    class="designer-left-dock"
    :class="{ 'is-collapsed': collapsed, 'is-unselected': unselected }"
    :aria-label="t('gui.designer.shell.explorer_title')"
    data-test="designer-left-dock"
    :data-collapsed="collapsed ? 'true' : 'false'"
    :data-mode="mode"
    :data-unselected="unselected ? 'true' : 'false'"
  >
    <div v-if="collapsed" class="designer-left-rail" data-test="designer-left-rail">
      <IconButton
        size="sm"
        :label="t('gui.designer.shell.expand_left')"
        :title="t('gui.designer.shell.expand_left')"
        :disabled="modes.length === 0"
        data-test="designer-left-expand"
        @click="emit('expand')"
      >
        <svg viewBox="0 0 16 16" aria-hidden="true">
          <path d="M6 4l4 4-4 4" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" />
        </svg>
      </IconButton>
      <span v-if="modes.length" class="designer-left-rail-mode" data-test="designer-left-rail-mode">{{ t(`gui.designer.shell.mode_${mode}`) }}</span>
    </div>

    <ExplorerModeTabs
      v-show="!collapsed"
      :model-value="mode"
      :modes="modes"
      :disabled="unselected"
      @update:model-value="emit('update:mode', $event)"
      @collapse="emit('collapse')"
    />

    <!-- F160-3: the explorers are the 패널 area of the Designer font size (the mode tabs above follow 전체 only). -->
    <div v-show="!collapsed" class="designer-left-explorers" :style="areaZoomStyle('panel')" data-test="designer-left-explorers">
      <ProjectExplorer
        v-if="mountedModes.project"
        v-show="mode === 'project'"
        ref="projectExplorer"
        :project-id="projectId"
        :project-ids="projectStore.openProjectIds"
        :active-flow-id="activeFlow?.groupId ?? null"
        :tools-disabled="unselected"
        :request="explorerRequest"
        :root-refresh="explorerRootRefresh"
        :refresh-token="refreshToken"
        :restore-error="restoreError"
        @activate-flow="emit('activate-flow', $event)"
        @update:selection="emit('update:selection', $event)"
        @update:expanded="emit('update:expanded', $event)"
        @new-group="groupCreateProjectId = $event"
      />
      <DesignerFileExplorer
        v-if="mountedModes.file"
        v-show="mode === 'file'"
        :project-id="projectId"
        :flow="activeFlow"
        :refresh-token="fileRefreshToken"
      />
    </div>
    <DesignerGroupCreateDialog
      :open="groupCreateProjectId !== null"
      :project-id="groupCreateProjectId"
      @update:project-id="groupCreateProjectId = $event"
      @close="groupCreateProjectId = null"
      @created="onGroupCreated"
    />
  </aside>
</template>

<script setup lang="ts">
import { reactive, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useProjectStore, type CreatedGroup, type FlowRef } from '@/features/project'
import { DesignerFileExplorer } from '@/features/files'
import IconButton from '../../../components/ui/IconButton.vue'
import ProjectExplorer from '@/features/project/explorer/ProjectExplorer.vue'
import type {
  ExplorerRootRefresh, ExplorerSelection, ExplorerStateRequest, ProjectExplorerFlowEvent,
} from '@/features/project/explorer/projectExplorerTree'
import DesignerGroupCreateDialog from '../fileMenu/DesignerGroupCreateDialog.vue'
import ExplorerModeTabs from './ExplorerModeTabs.vue'
import { DESIGNER_LEFT_MODES, type DesignerLeftMode } from './designerLayout'
import { areaZoomStyle } from '@/core/display/fontScale'

const props = withDefaults(
  defineProps<{
    projectId: string | null
    activeFlow: FlowRef | null
    mode: DesignerLeftMode
    collapsed: boolean
    /** No work target yet: navigation chrome unavailable, tree still usable. */
    unselected?: boolean
    /** F160-4: the Explorer modes still shown (the others are turned off in the Preferences window); none = the Dock is folded for good. */
    modes?: readonly DesignerLeftMode[]
    /** What the Designer asks the Project Explorer to select / open / close (0043). */
    explorerRequest?: ExplorerStateRequest | null
    /** F150-2: one open root the Project Explorer reads again (a row menu changed another Project). */
    explorerRootRefresh?: ExplorerRootRefresh | null
    /** Bumped to make the Project Explorer re-read its tree (0043). */
    refreshToken?: number
    /** Bumped to make the File Explorer re-read the open Flow's worktree. */
    fileRefreshToken?: number
    /** the F5 restore's failed tree read, shown with the Project Explorer's retry. */
    restoreError?: string | null
  }>(),
  { unselected: false, modes: () => DESIGNER_LEFT_MODES, explorerRequest: null, explorerRootRefresh: null, refreshToken: 0, fileRefreshToken: 0, restoreError: null },
)

const emit = defineEmits<{
  'update:mode': [mode: DesignerLeftMode]
  collapse: []
  expand: []
  'activate-flow': [payload: ProjectExplorerFlowEvent]
  'update:selection': [selection: ExplorerSelection]
  'update:expanded': [groupIds: string[]]
}>()

const { t } = useI18n()
// F148-5: the Project Explorer draws one root per open Project.
const projectStore = useProjectStore()
const projectExplorer = ref<InstanceType<typeof ProjectExplorer> | null>(null)

// F148-5: 열기 of an open Project (the project window, File › Recent Project) shows its root in the Project Explorer.
watch(
  () => projectStore.explicitOpenProjectId,
  (opened) => {
    if (opened === null || !projectStore.openProjectIds.includes(opened)) return
    if (props.collapsed) emit('expand')
    if (props.mode !== 'project') emit('update:mode', 'project')
  },
  { flush: 'sync' },
)

// F148-5: 새 그룹 from the root of an open Project other than the active tab's.
const groupCreateProjectId = ref<string | null>(null)

function onGroupCreated(created: CreatedGroup) {
  const pid = groupCreateProjectId.value
  groupCreateProjectId.value = null
  if (!pid) return
  projectStore.recordRecentGroup({ id: created.id, name: created.title, projectId: pid })
  projectExplorer.value?.showCreatedGroup(pid, created.id)
}

// Which Explorers have been shown at least once. Rendering detail of this Dock, not layout
// state: it only grows, so nothing already mounted is ever torn down by a switch.
const mountedModes = reactive<Record<DesignerLeftMode, boolean>>({ project: false, file: false })

watch(
  () => props.mode,
  (mode) => {
    mountedModes[mode] = true
  },
  { immediate: true },
)
</script>

<style scoped>
.designer-left-dock {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  overflow: hidden;
  border-right: 1px solid var(--fg2-line-strong);
  background: var(--fg2-panel);
}

.designer-left-explorers {
  flex: 1 1 auto;
  min-height: 0;
  overflow: hidden;
}

.designer-left-rail {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 10px;
  padding: 6px 0;
  min-height: 0;
}

.designer-left-rail-mode {
  writing-mode: vertical-rl;
  font-size: 12px;
  font-weight: 600;
  letter-spacing: 0.08em;
  color: var(--fg2-muted);
}
</style>
