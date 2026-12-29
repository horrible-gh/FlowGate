<template>
  <MobileShell v-if="mobile" />
  <template v-else>
    <div class="gui-app-shell" :class="{ 'is-fullscreen': fullscreen }">
      <Topbar v-if="!fullscreen" />
      <div class="gui-app-body">
        <Sidebar v-if="!fullscreen" />
        <main class="gui-route-content">
          <WorkspaceFrame
            v-if="workspace.active.value"
            :workspace="workspace"
            :mobile-label="device.isTouchDevice.value ? shellText('view_mobile') : undefined"
            @close-designer="closeDesigner"
            @view-mobile="viewMobile"
          />
          <RouterView v-else />
        </main>
      </div>
    </div>
    <ProjectDialog @opened="openDesigner" />
    <PaneScope :pane="DESIGNER_PANE"><MergeWindows v-if="designerOpened" /></PaneScope>
    <button
      v-if="device.isTouchDevice.value && !workspace.active.value"
      type="button"
      class="gui-view-mobile"
      data-test="view-mobile"
      @click="device.setView('mobile')"
    >{{ shellText('view_mobile') }}</button>
  </template>
  <DocumentWindows />
  <QnaWindowHost fallback />
  <LicenseInfoWindow />
  <ToolLoginWindows v-if="toolsOpened" />
  <ConnectionBanner />
  <ForbiddenNotice />
</template>

<script setup lang="ts">
// The v0.2 App Shell: layout and route assembly only
// — Topbar, Sidebar, the routed screen, and the single Project Dialog mount. It owns
// no feature state or API calls of its own; each screen under RouterView brings its own,
// and ProjectDialog is reached only through features/project's public surface
// — this file never touches ProjectList/ProjectRow/ProjectCreateDialog or Dialog-local
// state. The GUI-generation switch stays in the Topbar.
//
// Opening the Designer starts the workspace (app/workspace): Topbar and Sidebar are not rendered and
// WorkspaceFrame draws the open tab screens and the taskbar on the whole viewport, until the address
// leaves its tabs. Every other route keeps the App chrome.
//
// a Project opened with the Dialog's "열기" goes straight to the Designer.
// features/project is router-free, so the move happens here, at the one Dialog mount both
// the Sidebar and the Dashboard open. If the move does not happen, the Dialog's one-shot
// explicit-open signal is dropped so it cannot reach a later, unrelated Designer entry.
//
// the Designer's File › Designer "닫기" leaves the Designer for the Dashboard.
// The Designer Shell is router-free as well, so it emits `close-designer` and the move happens
// here; that ends the workspace with all its tabs.
//
// the single mount of the document windows (features/documentWindow). They are
// teleported modeless panels over whatever screen is shown; openers reach them through the feature's
// public surface only.
//
// the single mount of the open-source license window (features/licenses); every opener calls
// `openLicenseWindow` from that feature's public surface.
//
// the single mount of the Claude and Codex login windows (features/settings), so a login goes on when the person leaves
// the Tool installation screen that started it.
//
// 0060: one connection banner for the whole app (ConnectionBanner) while the server cannot be reached.
//
// 0090: one "no permission" box for the whole app (ForbiddenNotice) for any 403 (shared/permissions/forbidden.ts).
//
// a phone or tablet gets the mobile frame (app/mobile, loaded only there) instead of this PC frame, unless the
// person chose the PC screen; the PC frame then offers the way back (in the workspace, at the end of its taskbar).
import { computed, defineAsyncComponent, onBeforeUnmount, ref, watch } from 'vue'
import { RouterView, useRoute, useRouter } from 'vue-router'
import { useDevice } from '@/core/device'
import { provideDesignerOpener } from '@/core/overlay/flowOpenPort'
import { DESIGNER_PANE, PaneScope } from '@/core/overlay/panes'
import { DocumentWindows } from '@/features/documentWindow'
import { LicenseInfoWindow } from '@/features/licenses'
import { ProjectDialog, useProjectStore } from '@/features/project'
import { QnaWindowHost } from '@/features/qna'
import ConnectionBanner from './components/ConnectionBanner.vue'
import ForbiddenNotice from './components/ForbiddenNotice.vue'
import Sidebar from './components/Sidebar.vue'
import Topbar from './components/Topbar.vue'
import { useMobileMessages } from './mobile/mobileMessages'
import { installWorkspace } from './workspace/workspace'
import WorkspaceFrame from './workspace/WorkspaceFrame.vue'

const MobileShell = defineAsyncComponent(() => import('./mobile/MobileShell.vue'))
const device = useDevice()
const mobile = computed(() => !device.isDesktop.value)
const shellText = useMobileMessages('shell', {
  ko: { view_mobile: '모바일 화면으로 보기' },
  en: { view_mobile: 'View mobile screen' },
  ja: { view_mobile: 'モバイル画面で表示' },
})

const route = useRoute()
const router = useRouter()
const projectStore = useProjectStore()
const workspace = installWorkspace(router)
const fullscreen = computed(() => workspace.active.value || !!route.meta.fullscreen)

// The merge windows open only from the Designer, so they load with it.
const MergeWindows = defineAsyncComponent(() => import('@/features/designer').then((m) => m.MergeWindows))
const designerOpened = ref(false)
// A login starts only on the Tool installation screen, so its windows load with that screen and stay from then on.
const ToolLoginWindows = defineAsyncComponent(() => import('@/features/settings').then((m) => m.ToolLoginWindows))
const toolsOpened = ref(false)
watch([() => route.name, workspace.active], ([name, open]) => {
  if (open || name === 'designer') designerOpened.value = true
  if (name === 'settings-system-tools') toolsOpened.value = true
}, { immediate: true })

// A blocked, aborted or redirected move (anything that does not end on the Designer) counts
// as "did not happen".
async function showDesigner(): Promise<boolean> {
  if (workspace.active.value) await workspace.openTab(DESIGNER_PANE)
  else {
    try {
      await router.push('/designer')
    } catch {
      // Same as any other move that did not end on the Designer, handled below.
    }
  }
  return router.currentRoute.value.name === 'designer'
}
onBeforeUnmount(provideDesignerOpener(showDesigner))

async function openDesigner(): Promise<void> {
  if (!(await showDesigner())) projectStore.takeExplicitOpen()
}

function closeDesigner(): void {
  void router.push('/')
}

// The mobile frame replaces the workspace without a move, so no route guard asks about unsaved edits.
async function viewMobile(): Promise<void> {
  if (await workspace.canLeave()) device.setView('mobile')
}
</script>

<style scoped>
/* Outer shell is one column: Topbar row over the body row (never reuse v0.1's
   shared two-column `.app-shell` grid, which trapped routed content in a sidebar-width
   cell). The sidebar/content split is the body's own grid below. */
.gui-app-shell {
  display: grid;
  grid-template-rows: var(--fg2-topbar-h) minmax(0, 1fr);
  grid-template-columns: minmax(0, 1fr);
  height: 100vh;
  overflow: hidden;
}

.gui-app-body {
  display: grid;
  grid-template-columns: var(--fg2-sidebar-w) minmax(0, 1fr);
  min-width: 0;
  min-height: 0;
}

.gui-route-content {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  overflow: hidden;
}

/* Mockup ≤1120px: the page scrolls as a whole instead of each pane scrolling. */
@media (max-width: 1120px) {
  .gui-app-shell {
    height: auto;
    min-height: 100vh;
    overflow: visible;
  }

  .gui-route-content {
    overflow: visible;
  }

  /* The full-screen workspace (Designer) is not a page: it stays pinned to the viewport at
     every width, so its Conversation timeline keeps its own scroll and the composer stays
     on screen. A too-narrow Body scrolls sideways inside DesignerBody instead. */
  .gui-app-shell.is-fullscreen {
    height: 100vh;
    min-height: 0;
    overflow: hidden;
  }

  .gui-app-shell.is-fullscreen .gui-route-content {
    overflow: hidden;
  }
}

@media (max-width: 760px) {
  .gui-app-body {
    grid-template-columns: minmax(0, 1fr);
    grid-template-rows: auto 1fr;
  }
}

.gui-view-mobile {
  position: fixed;
  left: calc(12px + var(--fg2-safe-left));
  bottom: calc(12px + var(--fg2-safe-bottom));
  z-index: var(--fg2-overlay-z);
  min-height: 36px;
  padding: 0 16px;
  border: 1px solid var(--fg2-line-strong);
  border-radius: var(--fg2-control-radius-pill);
  background: var(--fg2-panel);
  color: var(--fg2-text);
  font: inherit;
  font-size: var(--fg2-fs-body);
  box-shadow: var(--fg2-overlay-shadow);
  cursor: pointer;
}

/* shown on touch devices only — 36px pill, 44px touch area. */
.gui-view-mobile::after {
  content: '';
  position: absolute;
  inset: -5px; /* 1px border + 4px */
}

/* Full-screen workspace route: no Topbar row, no Sidebar column, at every width. */
.gui-app-shell.is-fullscreen {
  grid-template-rows: minmax(0, 1fr);
}

.gui-app-shell.is-fullscreen .gui-app-body {
  grid-template-columns: minmax(0, 1fr);
  grid-template-rows: minmax(0, 1fr);
}
</style>
