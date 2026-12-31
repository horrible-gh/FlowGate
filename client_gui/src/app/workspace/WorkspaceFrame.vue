<template>
  <div class="workspace-frame" data-test="workspace">
    <div class="workspace-panes">
      <WorkspacePane v-for="tab in workspace.tabs.value" :key="tab.key" v-slot="{ component }" :tab="tab" :workspace="workspace" :shown="tab.key === workspace.current.value">
        <GitStationScreen v-if="tab.key === GIT_TAB" :project-id="station.projectId.value" :start="station.pick.value" :start-base="station.base.value" :changed="onStationChanged" :reload="stationReload" @choose="station.choose($event)" @settings-changed="onStationSettings" @pick="station.pick.value = $event" @base="station.base.value = $event" @to-window="station.toWindow()" @open-flow="openFlow" />
        <component :is="component" v-else @close-designer="emit('close-designer')" @git-station="openStation" @open-help="onHelp" />
        <SettingsWindows v-if="tab.key === DESIGNER_PANE" />
      </WorkspacePane>
    </div>
    <!-- The bar and the windows it opens are the Designer's, and follow its font size, under every tab. -->
    <PaneScope :pane="DESIGNER_PANE">
      <GitStationWindow
        v-if="stationUsed"
        ref="stationWindow"
        :open="station.windowOpen.value"
        :project-id="station.projectId.value"
        :read-only="false"
        can-tab
        :start="station.pick.value"
        :start-base="station.base.value"
        :changed="onStationChanged"
        :reload="stationReload"
        @pick="station.pick.value = $event"
        @base="station.base.value = $event"
        @to-tab="workspace.openTab(GIT_TAB)"
        @close="station.closeWindow()"
      >
        <template #project>
          <StationProject v-if="station.projectId.value" :project-id="station.projectId.value" @choose="station.choose($event)" @changed="onStationSettings" />
        </template>
      </GitStationWindow>
      <div class="workspace-bar" data-workspace-bar :style="zoomStyle(uiZoom)">
        <component
          :is="designerTaskbar"
          v-if="designerTaskbar"
          :has-flow="designerTaskbarPort.hasFlow"
          :tabs="barTabs"
          :screens="screens"
          :to-designer="toDesigner"
          :mobile-label="mobileLabel"
          @pin="onPin"
          @tab="onTab"
          @close-tab="onCloseTab"
          @view-mobile="emit('view-mobile')"
          @help="help.open('home')"
        />
      </div>
      <AboutDialog :open="aboutOpen" @close="aboutOpen = false" @failed="help.tellFailed('version_failed')" />
    </PaneScope>
    <ToastHost :toasts="helpToasts" :dismiss-label="t('gui.common.close')" placement="top" @dismiss="help.dismissToast" />
  </div>
</template>

<script setup lang="ts">
// The workspace on screen: every open tab's screen, stacked with one shown, over the taskbar.
import { computed, defineAsyncComponent, onBeforeUnmount, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import ToastHost from '@/components/ui/ToastHost.vue'
import { uiZoom, zoomStyle } from '@/core/display/fontScale'
import { drawnModelessStyle } from '@/core/overlay/modelessRegistry'
import { DESIGNER_PANE, PaneScope, setPanes } from '@/core/overlay/panes'
import { designerTaskbarPort } from '@/core/overlay/taskbarPort'
import AboutDialog from '../help/AboutDialog.vue'
import { useHelpOpener } from '../help/useHelpOpener'
import { designerTaskbar } from './designerParts'
import { GIT_TAB, useGitStation } from './gitStation'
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
// The Git station comes with the Designer, not before it.
const GitStationWindow = defineAsyncComponent(() => import('@/features/git').then((m) => m.GitStationWindow))
const GitStationScreen = defineAsyncComponent(() => import('./GitStationScreen.vue'))
const StationProject = defineAsyncComponent(() => import('./StationProject.vue'))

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
const screens = computed(() => WORKSPACE_TABS.map(({ key, label, icon, disabled }) => ({
  key,
  label: String(t(label)),
  icon,
  open: key === GIT_TAB && station.windowOpen.value,
  disabled: !props.workspace.tabs.value.some((tab) => tab.key === key) && (disabled?.() ?? false),
})))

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

// The pinned buttons act on the Designer, so it is shown first.
async function onPin(key: string): Promise<void> {
  if (await toDesigner()) designerTaskbarPort.pin?.(key)
}

// The Designer's Help menu (two pages of the help site, and the version window) and the help line of the taskbar menu.
const help = useHelpOpener()
const helpToasts = help.toasts
const aboutOpen = ref(false)
function onHelp(item: 'shortcuts' | 'tutorial' | 'about'): void {
  if (item === 'about') aboutOpen.value = true
  else void help.open(item)
}

// The Git station: a window over the Designer or a tab, never both.
const station = useGitStation(props.workspace)
const stationWindow = ref<{ restore: () => void } | null>(null)
/** Made for the first opening; from then on the window keeps its place and size. */
const stationUsed = ref(false)
watch(station.windowOpen, (open) => { if (open) stationUsed.value = true }, { flush: 'sync' })
async function openStation(): Promise<void> {
  if (await station.open()) stationWindow.value?.restore()
}
const onStationChanged = () => designerTaskbarPort.gitChanged?.()
/** The Git settings were saved: the station starts over, as its branches may be those of another repository. */
const stationReload = ref(0)
function onStationSettings(): void {
  station.pick.value = null
  station.base.value = null
  stationReload.value += 1
  onStationChanged()
}
/** The tab's [Open in Designer]. */
async function openFlow(flow: { flowId: string; flowName: string }): Promise<void> {
  const projectId = station.projectId.value
  if (await toDesigner()) window.dispatchEvent(new CustomEvent('fg:open_flow', { detail: { ...flow, projectId } }))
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
