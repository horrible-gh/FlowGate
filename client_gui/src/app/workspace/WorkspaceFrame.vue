<template>
  <div class="workspace-frame" data-test="workspace">
    <div class="workspace-panes">
      <WorkspacePane v-for="tab in workspace.tabs.value" :key="tab.key" v-slot="{ component }" :tab="tab" :workspace="workspace" :shown="tab.key === workspace.current.value">
        <component :is="component" @close-designer="emit('close-designer')" />
        <SettingsWindows v-if="tab.key === DESIGNER_PANE" />
      </WorkspacePane>
    </div>
    <!-- The bar and the windows it opens are the Designer's, and follow its font size, under every tab. -->
    <PaneScope :pane="DESIGNER_PANE">
      <div class="workspace-bar" data-workspace-bar :style="zoomStyle(uiZoom)">
        <component
          :is="designerTaskbar"
          v-if="designerTaskbar"
          :has-flow="designerTaskbarPort.hasFlow"
          :git-station-open="designerTaskbarPort.gitStationOpen"
          :tabs="barTabs"
          :screens="screens"
          :to-designer="toDesigner"
          :mobile-label="mobileLabel"
          @pin="onPin"
          @tab="onTab"
          @close-tab="onCloseTab"
          @view-mobile="emit('view-mobile')"
        />
      </div>
    </PaneScope>
  </div>
</template>

<script setup lang="ts">
// The workspace on screen: every open tab's screen, stacked with one shown, over the taskbar.
import { computed, defineAsyncComponent, onBeforeUnmount, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { uiZoom, zoomStyle } from '@/core/display/fontScale'
import { drawnModelessStyle } from '@/core/overlay/modelessRegistry'
import { DESIGNER_PANE, PaneScope, setPanes } from '@/core/overlay/panes'
import { designerTaskbarPort } from '@/core/overlay/taskbarPort'
import { designerTaskbar } from './designerParts'
import { isTabKey, tabDef, WORKSPACE_TABS } from './tabs'
import type { Workspace } from './workspace'
import WorkspacePane from './WorkspacePane.vue'

const props = defineProps<{
  workspace: Workspace
  /** Name of the button that goes to the mobile screen; without one the button is not drawn. */
  mobileLabel?: string
}>()
const emit = defineEmits<{ 'close-designer': []; 'view-mobile': [] }>()


const SettingsWindows = defineAsyncComponent(() => import('@/features/settings').then((m) => m.SettingsWindows))

const { t } = useI18n()
const barTabs = computed(() => props.workspace.tabs.value.map(({ key }) => {
  const def = tabDef(key)
  return {
    key,
    label: String(t(def.label)),
    icon: def.icon,
    current: key === props.workspace.current.value,
    closable: key !== DESIGNER_PANE,
    dirty: def.dirty?.() ?? false,
    count: def.count?.() ?? 0,
  }
}))

// What the menu can open, in the order of the tab list.
const screens = computed(() => WORKSPACE_TABS.map(({ key, label, icon }) => ({ key, label: String(t(label)), icon })))

const toDesigner = () => props.workspace.openTab(DESIGNER_PANE)

async function onTab(key: string): Promise<void> {
  if (!isTabKey(key)) return
  const { canOpen, instead } = tabDef(key)
  const open = props.workspace.tabs.value.some((tab) => tab.key === key)
  if (!open && instead && canOpen && !(await canOpen())) await onPin(instead)
  else await props.workspace.openTab(key)
}
function onCloseTab(key: string): void {
  if (isTabKey(key)) void props.workspace.closeTab(key)
}

// The pinned buttons and the menu's Git station act on the Designer, so it is shown first.
async function onPin(key: string): Promise<void> {
  if (await toDesigner()) designerTaskbarPort.pin?.(key)
}

props.workspace.publish()

// The FlowGate theme's colours (theme.css) are on only while this frame is on screen in that theme. On <html>, because
// windows and menus are teleported to <body>.
const THEME_MARK = 'data-flowgate-theme'
watch(() => drawnModelessStyle.value === 'flowgate', (on) => { document.documentElement.toggleAttribute(THEME_MARK, on) }, { immediate: true })

onBeforeUnmount(() => {
  setPanes(null)
  document.documentElement.removeAttribute(THEME_MARK)
})
</script>

<style scoped>
.workspace-frame {
  display: flex;
  flex-direction: column;
  flex: 1 1 auto;
  min-width: 0;
  min-height: 0;
  overflow: hidden;
  color: var(--fg2-text);
  font-family: var(--fg2-font);
}

.workspace-panes {
  position: relative;
  flex: 1 1 auto;
  min-width: 0;
  min-height: 0;
}

.workspace-bar {
  flex: none;
  min-width: 0;
}
</style>
