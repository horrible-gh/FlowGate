<template>
  <!-- right Tool Panel: the final container for the right Dock
       now assembles the existing right parts behind one [팔레트] [대화] [Git] header row —
       0030 Palette, 0031/0032 Conversation and 0033 Git. Each part keeps its own content; this
       container owns only the tab row, the body that gives the part its height, and the mount
       policy. Mount policy (as the left Dock): a part is mounted the first time its tab is
       shown and is only hidden afterwards, so its session (chat, Git badge, Palette items)
       survives a tab switch. Part intents with no target screen yet (Palette select / drag,
       Conversation open-change, Git open-diff / confirm settings / windows / badge) are
       intentionally not handled here — later Feature groups wire them.
       with no work target (`unselected`) the tab row stays on screen
       dimmed and unavailable and the body is an empty frame — no part is shown or mounted
       until there is a target (confirmed initial-state design). A part mounted earlier stays
       mounted but gets no Project / Flow context while there is no target, so a Project switch
       back to the initial state does not read Git / Conversation data for the new Project.
       `sourceLocked` (the open Flow's Graph run is running / paused / stopping) goes to the
       Conversation, whose AI source access mode then cannot change.
       The Git panel displays diffs in its own modeless window, so its diff intents do not go to the Shell.
       the Conversation gets the project event stream (`subscribe-events`) and whether it is the
       part shown (`active`, as the Git part already did), so it follows the server's chat events and catches up when
       its tab is shown again.
       four tools (Conversation · Palette · Git · Files; state in rightDockTools.ts). A tab is dragged along the row to change
       the order, or dropped outside the row to put the tool out in a floating window (ModelessShell) where it was
       dropped; its small × closes it. A window's 「오른쪽 탭으로」 puts the tool back in its place in the order, ✕ closes it.
       Each part is made once: its content moves between its Dock pane and its window by a Teleport (the same DOM and
       component, so the chat stream, the text being typed and the scroll positions stay). The File tool is the File
       Explorer of the active Flow under one line `Project name › FNumber(Flow Name)` with 「To window」 (as a window that line is
       the window title). With no work target the File tool alone is still shown, with only its "open a Flow" line (as a
       tab it is then the tab shown, whichever tab was chosen).
       From the keyboard the focused tab closes with Delete (the × is the pointer's). -->
  <aside
    class="designer-right-dock"
    :class="{ 'is-unselected': unselected }"
    :aria-label="t('gui.designer.shell.tool_tabs_label')"
    data-test="designer-right-dock"
    :data-collapsed="collapsed ? 'true' : 'false'"
    :data-tool="shownTool"
    :data-unselected="unselected ? 'true' : 'false'"
  >
    <header
      v-show="!collapsed"
      ref="headerEl"
      class="designer-right-header"
      data-test="designer-right-header"
      :data-dragging="drag?.active ? drag.key : undefined"
      :data-drop-before="drag?.active && !drag.outside ? (drag.before ?? '') : undefined"
      :data-drop-end="drag?.active && !drag.outside && drag.before === null ? 'true' : undefined"
      @click.capture="onHeaderClickCapture"
    >
      <Tabs
        class="designer-right-tabs"
        :tabs="tabs"
        :model-value="shownTool"
        :aria-label="t('gui.designer.shell.tool_tabs_label')"
        data-test="designer-right-tool-tabs"
        aria-keyshortcuts="Delete"
        :aria-describedby="closeHintId"
        @update:model-value="onSelect"
        @pointerdown="onTabPointerDown"
        @keydown="onTabKeydown"
      >
        <template #tab="{ tab }">
          <!-- The tab's name, also its tooltip: in a narrow Dock the tabs not shown keep only their icon (style below). -->
          <span class="designer-right-tab-name" :title="tab.label">
            <!-- Original vector artwork: palette / chat; the existing Git geometry is retained. The chat bubble is
                 shared with the flow tab's "chat AI responding" mark. -->
            <ChatBubbleIcon v-if="tab.key === 'conversation'" class="designer-right-tab-icon is-conversation" :size="14" />
            <svg v-else class="designer-right-tab-icon" :class="'is-' + tab.key" viewBox="0 0 16 16" width="14" height="14" aria-hidden="true" focusable="false">
              <g v-if="tab.key === 'palette'">
                <path d="M8 1.25C4.2 1.25 1.25 4 1.25 7.5c0 4 3 7.25 6.5 7.25h1.1c1.2 0 1.9-1.3 1.2-2.3l-.4-.6c-.5-.7 0-1.6.9-1.6H12c1.7 0 2.75-1.2 2.75-2.9 0-3.4-3-6.1-6.75-6.1Z" fill="#ffe0a6" stroke="#d89b58" stroke-width="0.75" />
                <circle cx="4.3" cy="5.4" r="1.2" fill="#f15b68" />
                <circle cx="7.6" cy="3.8" r="1.2" fill="#5e9eff" />
                <circle cx="11.1" cy="5.1" r="1.2" fill="#55c98d" />
                <circle cx="4.2" cy="9" r="1.2" fill="#b584ef" />
                <circle cx="7.1" cy="11.9" r="1.1" fill="#efaa38" />
              </g>
              <!-- the File tool — a folder. -->
              <g v-else-if="tab.key === 'file'">
                <path d="M1.75 4.25c0-.7.55-1.25 1.25-1.25h3.1l1.4 1.5h5.5c.7 0 1.25.55 1.25 1.25v6.5c0 .7-.55 1.25-1.25 1.25H3c-.7 0-1.25-.55-1.25-1.25Z" fill="#8cc4ff" stroke="#4f8fd6" stroke-width="0.75" />
              </g>
              <g v-else fill="none" stroke="currentColor" stroke-width="1.3">
                <path d="M4 5v6m8-6v1a3 3 0 0 1-3 3H7a3 3 0 0 0-3 3" />
                <circle cx="4" cy="3" r="2" />
                <circle cx="12" cy="3" r="2" />
                <circle cx="4" cy="13" r="2" />
              </g>
            </svg>
            <span class="designer-right-tab-label">{{ tab.label }}</span>
          </span>
          <!-- the tab's small × (drawn by CSS so the tab's text stays its name). It stops its click, so it never
               selects the tab; unavailable with the tab row while there is no work target. It sits inside the tab's button,
               where a second control cannot take focus, so it is the pointer's way only (hidden from assistive technology,
               not part of the tab's name); from the keyboard the focused tab closes with Delete (WAI-ARIA tabs pattern),
               which the tab row announces (`aria-keyshortcuts`, the hint below). -->
          <span
            class="designer-right-tab-close"
            aria-hidden="true"
            :title="t('gui.designer.shell.tool_close', { tool: tab.label })"
            :data-disabled="unselected ? 'true' : undefined"
            data-test="designer-right-tab-close"
            :data-tool="tab.key"
            @pointerdown.stop
            @click.stop="onCloseTab(tab.key)"
          />
        </template>
      </Tabs>
      <span :id="closeHintId" class="designer-right-sr-only" data-test="designer-right-close-hint">{{ t('gui.designer.shell.tool_close_hint') }}</span>
    </header>

    <!-- each pane is its Designer font size area — Palette and Git Panel, the Conversation Conversation (the tab row
         above follows All only). a tool out in a window takes its content with it (the Teleport), and the window
         gives it the same area (`font-area`). -->
    <div v-show="!collapsed" class="designer-right-body" data-test="designer-right-body">
      <div v-if="mountedTools.palette" v-show="!unselected && shownTool === 'palette' && !inWindow('palette')" class="designer-right-pane" :style="areaZoomStyle('panel')" data-test="designer-right-pane-palette">
        <Teleport :to="windowTargets.palette ?? 'body'" :disabled="!teleported('palette')">
          <div :ref="toolRefs.palette" class="designer-right-tool" data-test="designer-right-tool-palette">
            <PalettePanel :selected-item-id="selectedPaletteId" :inside-subflow="insideSubflow" @select="emit('palette-select', $event)" @drag-start="emit('palette-drag-start')" />
          </div>
        </Teleport>
      </div>
      <div
        v-if="mountedTools.conversation"
        v-show="!unselected && shownTool === 'conversation' && !inWindow('conversation')"
        class="designer-right-pane is-fill"
        :style="areaZoomStyle('chat')"
        data-test="designer-right-pane-conversation"
      >
        <Teleport :to="windowTargets.conversation ?? 'body'" :disabled="!teleported('conversation')">
          <div :ref="toolRefs.conversation" class="designer-right-tool is-fill" data-test="designer-right-tool-conversation">
            <ConversationPanel
              :project-id="partProjectId"
              :group-id="partFlow?.groupId ?? null"
              :source-locked="sourceLocked"
              :flow-running="flowRunning"
              :subscribe-events="subscribeChatEvents"
              :file-request-services="fileRequestServices"
              :attachments-open="flowAttachmentUi.currentOpen"
              :attachments-pending="attachmentsPending"
              :focus-attachment="focusAttachment"
              :kind-choice="kindChoice"
              @toggle-attachments="flowAttachmentUi.toggle?.()"
              :active="partActive('conversation')"
            />
          </div>
        </Teleport>
      </div>
      <div v-if="mountedTools.git" v-show="!unselected && shownTool === 'git' && !inWindow('git')" class="designer-right-pane" :style="areaZoomStyle('panel')" data-test="designer-right-pane-git">
        <Teleport :to="windowTargets.git ?? 'body'" :disabled="!teleported('git')">
          <div :ref="toolRefs.git" class="designer-right-tool" data-test="designer-right-tool-git">
            <DesignerGitPanel
              :project-id="partProjectId"
              :flow="partFlow"
              :active="partActive('git')"
              :station-request="gitStationRequest"
              @git-activity="setGitTabActivity"
              @git-conflict-change="refreshFlowTabConflicts"
              @station-open="emit('git-station-open', $event)"
            />
          </div>
        </Teleport>
      </div>
      <!-- the File tool is the one part shown with no work target — it then reads nothing and only says to open a
           Flow. As a tab it is then the tab shown whichever tab was chosen (`shownTool`), so its line is always reached;
           it still cannot be dragged or closed while the tab row is unavailable. -->
      <div v-if="mountedTools.file" v-show="shownTool === 'file' && !inWindow('file')" class="designer-right-pane" :style="areaZoomStyle('panel')" data-test="designer-right-pane-file">
        <Teleport :to="windowTargets.file ?? 'body'" :disabled="!teleported('file')">
          <div :ref="toolRefs.file" class="designer-right-tool is-file" data-test="designer-right-tool-file">
            <!-- As a tab: the line that names the Flow, with 「창으로」. As a window the same words are its title. -->
            <div v-if="!inWindow('file')" class="designer-right-file-head" data-test="designer-right-file-head">
              <span class="designer-right-file-title" :title="fileTitle" data-test="designer-right-file-title">{{ fileTitle }}</span>
              <Button
                variant="ghost"
                size="sm"
                class="designer-right-file-to-window"
                :disabled="unselected"
                data-test="designer-right-file-to-window"
                @click="setFloating('file', true)"
              >{{ t('gui.designer.shell.tool_to_window') }}</Button>
            </div>
            <p v-if="!partFlow" class="designer-right-file-empty" role="status" data-test="designer-right-file-no-flow">{{ t('gui.designer.shell.file_no_flow') }}</p>
            <DesignerFileExplorer v-else class="designer-right-file-explorer" :project-id="partProjectId" :flow="partFlow" :refresh-token="fileRefreshToken" />
          </div>
        </Teleport>
      </div>
    </div>

    <!-- the tools out in a window. Each window is made when its tool goes out (at the place it was dropped) and
         gone when it comes back or closes; the window keeps no place or size of its own (not saved). Escape does not close
         it: closing a tool turns its 「탭 보이기」 switch off, which a key pressed while typing must not do. -->
    <ModelessShell
      v-for="key in windowTools"
      :key="key"
      :ref="shellRefs[key]"
      :open="true"
      :title="toolTitle(key)"
      :kind="key === 'git' ? 'git' : 'window'"
      :font-area="key === 'conversation' ? 'chat' : 'panel'"
      :initial-x="windowPlace[key].x"
      :initial-y="windowPlace[key].y"
      :initial-width="WINDOW_WIDTH"
      :initial-height="WINDOW_HEIGHT"
      :min-width="260"
      :min-height="220"
      :close-on-escape="false"
      :minimized="windowMinimized[key]"
      @update:minimized="windowMinimized[key] = $event"
      @close="closeTool(key)"
    >
      <template #actions>
        <Button
          variant="ghost"
          size="sm"
          class="designer-right-window-dock"
          :title="t('gui.designer.shell.tool_to_tab')"
          data-test="designer-right-window-dock"
          :data-tool="key"
          @mousedown.stop
          @click="setFloating(key, false)"
        >{{ t('gui.designer.shell.tool_to_tab') }}</Button>
      </template>
      <div :ref="targetRefs[key]" class="designer-right-window-body" data-test="designer-right-window" :data-tool="key" />
    </ModelessShell>

    <!-- what is being dragged, following the pointer; outside the tab row it reads as a window to be. -->
    <Teleport to="body">
      <div
        v-if="drag?.active"
        class="designer-right-drag-ghost"
        :class="{ 'is-outside': drag.outside }"
        :style="{ left: `${drag.x + 12}px`, top: `${drag.y + 10}px` }"
        aria-hidden="true"
        data-test="designer-right-drag-ghost"
      >{{ toolLabel(drag.key) }}</div>
    </Teleport>
  </aside>
</template>

<script setup lang="ts">
import { computed, getCurrentInstance, nextTick, onBeforeUnmount, onUpdated, reactive, ref, shallowReactive, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { attachmentFileRequests } from '@/features/attachmentRequests/fileRequests'
import { evidenceFileRequests } from '@/features/evidenceDeleteRequests/fileRequests'
import { ConversationPanel, type KindChoiceHost } from '@/features/conversation'
import { DesignerGitPanel } from '@/features/git'
import { DesignerFileExplorer } from '@/features/files'
import { useProjectStore, type FlowRef, type ProjectEventSubscription } from '@/features/project'
import { flowLabel } from '@/features/project/cardIds'
// the chat's file chips go to a file's row of the attachment window through this (the chat itself never
// imports the Designer).
import { focusAttachment } from '@/features/flowAttachments/focus'
import { useFlowAttachmentPending } from '@/features/flowAttachments/pendingCount'
import { flowAttachmentUi } from '@/features/flowAttachments/state'
import Tabs, { type TabItem } from '../../../components/ui/Tabs.vue'
import Button from '../../../components/ui/Button.vue'
import ModelessShell from '../../../components/ui/ModelessShell.vue'
import ChatBubbleIcon from '../../../components/ui/ChatBubbleIcon.vue'
import PalettePanel from '../palette/PalettePanel.vue'
import type { PaletteItemDefinition } from '@/features/palette/paletteCatalog'
import { DESIGNER_RIGHT_DOCK_TOOLS, DESIGNER_RIGHT_TOOLS, type DesignerRightDockTool } from './designerLayout'
import { closeTool, floatingTools, isToolOpen, moveTool, rightDockTools, setFloating } from './rightDockTools'
import { setGitTabActivity } from '../center/gitTabActivity'
import { refreshFlowTabConflicts } from '../center/flowTabConflicts'
import { areaZoomStyle } from '@/core/display/fontScale'

const props = withDefaults(
  defineProps<{
    projectId: string | null
    activeFlow: FlowRef | null
    tool: DesignerRightDockTool
    /**
     * the tools still shown (the others are turned off in the Preferences window); none = the Dock is folded for good.
     * the Dock's tabs in tab order — open tools that are not out in a window (rightDockTools `dockedTools`).
     */
    tools?: readonly DesignerRightDockTool[]
    collapsed: boolean
    selectedPaletteId?: string | null
    /** the inside of a subflow is shown (the Palette offers no subflow card there). */
    insideSubflow?: boolean
    /** No work target yet: tabs unavailable, no part shown. */
    unselected?: boolean
    /** the open Flow's Graph run locks the Conversation's source access mode. */
    sourceLocked?: boolean
    /** Confirmed Flow run activity, separate from archive / unknown edit locks. */
    flowRunning?: boolean
    /** Raised by one each time the Git station window is asked for (the taskbar menu); handed to the Git part, which is mounted for it. */
    gitStationRequest?: number
    /** the chat's card kind choice row host (the Shell makes it); handed to the Conversation. */
    kindChoice?: KindChoiceHost
    /** bumped to make the File tool re-read the open Flow's worktree (the same token as the left File Explorer's). */
    fileRefreshToken?: number
  }>(),
  {
    tools: () => DESIGNER_RIGHT_TOOLS, unselected: false, selectedPaletteId: null, insideSubflow: false, sourceLocked: false, flowRunning: false,
    gitStationRequest: 0, kindChoice: undefined, fileRefreshToken: 0,
  },
)

const fileRequestServices = { evidence: evidenceFileRequests, attachment: attachmentFileRequests }

const emit = defineEmits<{
  'update:tool': [tool: DesignerRightDockTool]
  /** a tool that is a tab was asked forward (rightDockTools `focusTool`): the Shell opens the Dock on that tab. */
  reveal: [tool: DesignerRightDockTool]
  'palette-select': [definition: PaletteItemDefinition]
  'palette-drag-start': []
  /** the Git station window opened or closed. */
  'git-station-open': [open: boolean]
}>()

const { t } = useI18n()

const toolLabel = (tool: DesignerRightDockTool) => t(`gui.designer.shell.tool_${tool}`)

/**
 * The tab the Dock shows: the chosen one (`tool`), except with no work target, when the File tool — the one part shown
 * then — is shown if it is a tab, so its "open a Flow" line is on screen even when another tab was chosen before the last
 * Flow closed. The choice itself is kept (nothing is emitted), so the chosen tab comes back with a work target.
 */
const shownTool = computed<DesignerRightDockTool>(() => (props.unselected && props.tools.includes('file') ? 'file' : props.tool))

// With no work target the tabs are unavailable — all but the File tab, which is then the tab shown (it stays focusable).
const tabs = computed<TabItem[]>(() =>
  props.tools.map((tool) => ({
    key: tool,
    label: toolLabel(tool),
    disabled: props.unselected && tool !== 'file',
  })),
)

function onSelect(key: string) {
  const tool = props.tools.find((k) => k === key)
  if (tool) emit('update:tool', tool)
}

// --- floating windows -------------------------------------------------------------------

/** A new window's size; its place is where the tab was dropped (or beside the right Dock when it opens by itself). */
const WINDOW_WIDTH = 360
const WINDOW_HEIGHT = 520

/** The tools out in a window on screen, in tab order. */
const windowTools = computed(() => floatingTools())
const inWindow = (tool: DesignerRightDockTool) => windowTools.value.includes(tool)

/** Where each tool's next window opens (viewport px). Not saved. */
const windowPlace = reactive(Object.fromEntries(DESIGNER_RIGHT_DOCK_TOOLS.map((tool, i) => [tool, defaultPlace(i)])) as Record<DesignerRightDockTool, { x: number; y: number }>)
function defaultPlace(index: number): { x: number; y: number } {
  const width = typeof window === 'undefined' ? 1280 : window.innerWidth
  return { x: Math.max(16, width - WINDOW_WIDTH - 340 - index * 28), y: 96 + index * 28 }
}
const windowMinimized = reactive<Record<DesignerRightDockTool, boolean>>({ conversation: false, palette: false, git: false, file: false })
// A window that goes away forgets it was minimized, so it comes back open.
watch(windowTools, (now, before) => {
  for (const tool of before ?? []) if (!now.includes(tool)) windowMinimized[tool] = false
})

// The element each window gives its tool, the windows themselves and each tool's content box. The refs are one function
// per tool for the Dock's life, so Vue does not clear and set them again on every render.
const windowTargets = shallowReactive<Record<DesignerRightDockTool, HTMLElement | null>>({ conversation: null, palette: null, git: null, file: null })
type ShellHandle = InstanceType<typeof ModelessShell>
const shells = new Map<DesignerRightDockTool, ShellHandle>()
const toolEls = new Map<DesignerRightDockTool, HTMLElement>()
function perTool<T>(make: (tool: DesignerRightDockTool) => T): Record<DesignerRightDockTool, T> {
  return Object.fromEntries(DESIGNER_RIGHT_DOCK_TOOLS.map((tool) => [tool, make(tool)])) as Record<DesignerRightDockTool, T>
}
const targetRefs = perTool((tool) => (el: unknown) => {
  const next = el instanceof HTMLElement ? el : null
  if (windowTargets[tool] !== next) windowTargets[tool] = next
})
const shellRefs = perTool((tool) => (el: unknown) => {
  if (el) shells.set(tool, el as ShellHandle)
  else shells.delete(tool)
})
// Each content box reports its scrolls (and its inner boxes', capture phase) to `noteScroll` — see the scroll marks below.
const scrollListeners = perTool((tool) => (event: Event) => {
  if (event.target instanceof Element) noteScroll(tool, event.target)
})
const toolRefs = perTool((tool) => (el: unknown) => {
  const before = toolEls.get(tool) ?? null
  const next = el instanceof HTMLElement ? el : null
  if (before === next) return
  before?.removeEventListener('scroll', scrollListeners[tool], true)
  if (next) {
    toolEls.set(tool, next)
    next.addEventListener('scroll', scrollListeners[tool], { capture: true, passive: true })
  } else {
    toolEls.delete(tool)
  }
})

/** The tool's content is in its window now (the window is up and has given its element). */
const teleported = (tool: DesignerRightDockTool) => inWindow(tool) && windowTargets[tool] !== null

/** The words that name the open Flow: `Project name › FNumber(Flow Name)` (the File tool's line and window title). */
const fileTitle = computed(() => {
  const flow = partFlow.value
  if (!flow) return toolLabel('file')
  const label = flowLabel(flow.groupId)
  const flowText = label ? `${label}(${flow.name})` : flow.name
  const project = partProjectId.value ? (projectStore?.projectNameOf(partProjectId.value) || partProjectId.value) : null
  return project ? `${project} › ${flowText}` : flowText
})
const toolTitle = (tool: DesignerRightDockTool) => (tool === 'file' ? fileTitle.value : toolLabel(tool))

/** Whether a part is the one on screen (the Conversation catches up, Git reads, while it is). */
function partActive(tool: DesignerRightDockTool): boolean {
  if (props.unselected) return false
  if (inWindow(tool)) return !windowMinimized[tool]
  return !props.collapsed && shownTool.value === tool
}

// A content box that moves between its pane and its window keeps its scroll positions (the Conversation's log above all).
// The browser drops them when the box loses its layout — its pane is hidden as the tool goes out, its window goes away as
// it comes back — or is taken out of the page by the Teleport, and a box with no layout reads 0 (CSSOM View), so they
// cannot be read once the move has begun. So they are kept while the box is laid out: on every scroll (the capture
// listener above), and once more synchronously the moment the tool's place changes, before Vue touches the DOM. They are
// put back as soon as the box is laid out in its new place (a window up, or its tab shown again).
const scrollMarks = new Map<DesignerRightDockTool, Map<Element, [number, number]>>()
const restorePending = new Set<DesignerRightDockTool>()
const laidOut = (el: Element) => el.isConnected && el.getClientRects().length > 0
function marksOf(tool: DesignerRightDockTool): Map<Element, [number, number]> {
  let marks = scrollMarks.get(tool)
  if (!marks) scrollMarks.set(tool, (marks = new Map()))
  return marks
}
function noteScroll(tool: DesignerRightDockTool, el: Element) {
  if (restorePending.has(tool) || !laidOut(el)) return
  marksOf(tool).set(el, [el.scrollTop, el.scrollLeft])
}
function noteAllScroll(tool: DesignerRightDockTool) {
  const root = toolEls.get(tool)
  if (!root || restorePending.has(tool) || !laidOut(root)) return
  const marks = marksOf(tool)
  marks.clear()
  for (const el of [root, ...root.querySelectorAll('*')]) if (el.scrollTop || el.scrollLeft) marks.set(el, [el.scrollTop, el.scrollLeft])
}
function restoreScroll() {
  for (const tool of [...restorePending]) {
    const root = toolEls.get(tool)
    if (root && !laidOut(root)) continue
    restorePending.delete(tool)
    const marks = scrollMarks.get(tool)
    if (!root || !marks) continue
    for (const [el, [top, left]] of marks) {
      if (!root.contains(el)) { marks.delete(el); continue }
      el.scrollTop = top
      el.scrollLeft = left
    }
  }
}
// The place changes (a window or a tab; opening / closing a tool out in a window counts): read now, while still laid out.
const placeKeys = () => DESIGNER_RIGHT_DOCK_TOOLS.map((tool) => inWindow(tool))
watch(placeKeys, (now, before) => {
  DESIGNER_RIGHT_DOCK_TOOLS.forEach((tool, i) => {
    if (now[i] === before?.[i]) return
    noteAllScroll(tool)
    restorePending.add(tool)
  })
}, { flush: 'sync' })
// After each render that can lay a moved box out again: the move itself, the tab shown, the Dock unfolded, a window restored.
const movedKeys = () => DESIGNER_RIGHT_DOCK_TOOLS.map((tool) => teleported(tool))
watch(
  [movedKeys, () => shownTool.value, () => props.collapsed, () => props.unselected, () => DESIGNER_RIGHT_DOCK_TOOLS.map((tool) => windowMinimized[tool])],
  () => { if (restorePending.size > 0) restoreScroll() },
  { flush: 'post' },
)
// The pane's v-show is applied after that watcher runs, so a box moved back to its tab is laid out only by now.
onUpdated(() => { if (restorePending.size > 0) restoreScroll() })

// rightDockTools `focusTool`: a window is restored and raised; a tab is selected (the Shell opens the Dock on it).
watch(() => rightDockTools.focus.seq, async () => {
  const tool = rightDockTools.focus.key
  if (!tool) return
  if (inWindow(tool)) {
    windowMinimized[tool] = false
    await nextTick()
    shells.get(tool)?.bringToFront()
  } else if (isToolOpen(tool)) {
    emit('reveal', tool)
  }
})

// --- the tab row: × and drag ------------------------------------------------------------

function onCloseTab(tool: string) {
  const key = props.tools.find((k) => k === tool)
  if (props.unselected || !key) return
  closeTool(key)
}

/** The tab's × from the keyboard: Delete on a focused tab closes it, and the focus goes to the tab shown next. */
async function onTabKeydown(event: KeyboardEvent) {
  if (event.key !== 'Delete' || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey || props.unselected) return
  const button = (event.target as Element | null)?.closest<HTMLElement>('[role="tab"][data-tab]')
  const key = props.tools.find((k) => k === button?.dataset.tab)
  if (!key) return
  event.preventDefault()
  onCloseTab(key)
  await nextTick()
  const header = headerEl.value
  const next = header?.querySelector<HTMLElement>('[role="tab"][aria-selected="true"]') ?? header?.querySelector<HTMLElement>('[role="tab"]')
  next?.focus()
}

// The keyboard hint the tab row points to (`aria-describedby`); one id per Dock (the component instance's uid).
const closeHintId = `designer-right-close-hint-${getCurrentInstance()?.uid ?? 0}`

interface TabDrag {
  key: DesignerRightDockTool
  pointerId: number
  startX: number
  startY: number
  x: number
  y: number
  /** Past the few px that tell a drag from a click. */
  active: boolean
  /** Outside the tab row: the drop puts the tool out in a window. */
  outside: boolean
  /** Inside the row: the tab the dragged one goes in front of (null = after the last one). */
  before: DesignerRightDockTool | null
}

/** How far the pointer moves before a press on a tab becomes a drag. */
const DRAG_THRESHOLD = 5

const headerEl = ref<HTMLElement | null>(null)
const drag = ref<TabDrag | null>(null)
let swallowClick = false

function onTabPointerDown(event: PointerEvent) {
  if (props.unselected || event.button !== 0 || drag.value) return
  const target = event.target as Element | null
  const button = target?.closest<HTMLElement>('[role="tab"][data-tab]')
  const key = props.tools.find((k) => k === button?.dataset.tab)
  if (!key) return
  drag.value = { key, pointerId: event.pointerId, startX: event.clientX, startY: event.clientY, x: event.clientX, y: event.clientY, active: false, outside: false, before: null }
  document.addEventListener('pointermove', onDragMove)
  document.addEventListener('pointerup', onDragEnd)
  document.addEventListener('pointercancel', stopDrag)
}

function onDragMove(event: PointerEvent) {
  const current = drag.value
  if (!current || event.pointerId !== current.pointerId) return
  current.x = event.clientX
  current.y = event.clientY
  if (!current.active && Math.hypot(event.clientX - current.startX, event.clientY - current.startY) < DRAG_THRESHOLD) return
  current.active = true
  current.outside = !inRow(event.clientX, event.clientY)
  current.before = current.outside ? null : dropBefore(current.key, event.clientX)
}

function onDragEnd(event: PointerEvent) {
  const current = drag.value
  if (!current || event.pointerId !== current.pointerId) return
  stopDrag()
  if (!current.active || props.unselected) return
  // The press ended a drag: the click that may follow on the tab does not select it.
  swallowClick = true
  setTimeout(() => { swallowClick = false }, 0)
  if (inRow(event.clientX, event.clientY)) {
    // A drop that leaves the tabs as they are on screen changes nothing — not even the places of the closed tools and the
    // tools out in a window, which come back by the full order.
    const before = dropBefore(current.key, event.clientX)
    if (sameOrder(rowAfterDrop(current.key, before), props.tools)) return
    moveTool(current.key, orderIndex(current.key, before))
  } else {
    windowPlace[current.key] = placeAt(event.clientX, event.clientY)
    setFloating(current.key, true)
  }
}

function stopDrag() {
  drag.value = null
  document.removeEventListener('pointermove', onDragMove)
  document.removeEventListener('pointerup', onDragEnd)
  document.removeEventListener('pointercancel', stopDrag)
}
onBeforeUnmount(stopDrag)

function onHeaderClickCapture(event: MouseEvent) {
  if (!swallowClick) return
  swallowClick = false
  event.stopPropagation()
  event.preventDefault()
}

/** Whether (x, y) is on the tab row itself — its box exactly, no margin: any drop off the row puts the tool in a window. */
function inRow(x: number, y: number): boolean {
  const rect = headerEl.value?.getBoundingClientRect()
  if (!rect || (rect.width === 0 && rect.height === 0)) return false
  return x >= rect.left && x <= rect.right && y >= rect.top && y <= rect.bottom
}

/** The tab (other than the dragged one) whose middle is right of `x`; null = after the last tab. */
function dropBefore(key: DesignerRightDockTool, x: number): DesignerRightDockTool | null {
  const buttons = [...(headerEl.value?.querySelectorAll<HTMLElement>('[role="tab"][data-tab]') ?? [])]
  for (const button of buttons) {
    const tool = props.tools.find((k) => k === button.dataset.tab)
    if (!tool || tool === key) continue
    const rect = button.getBoundingClientRect()
    if (x < rect.left + rect.width / 2) return tool
  }
  return null
}

/** The tab row as it would be after a drop in front of `before` (null = after the last tab). */
function rowAfterDrop(key: DesignerRightDockTool, before: DesignerRightDockTool | null): DesignerRightDockTool[] {
  const row = props.tools.filter((k) => k !== key)
  const at = before ? row.indexOf(before) : -1
  row.splice(at < 0 ? row.length : at, 0, key)
  return row
}

function sameOrder(a: readonly DesignerRightDockTool[], b: readonly DesignerRightDockTool[]): boolean {
  return a.length === b.length && a.every((k, i) => k === b[i])
}

/**
 * The place in the full tab order (closed and floating tools included) for a drop in front of `before`. With no other
 * tab to go after, the tool keeps its own place (a lone tab dropped on the row moves nothing).
 */
function orderIndex(key: DesignerRightDockTool, before: DesignerRightDockTool | null): number {
  const rest = rightDockTools.order.filter((k) => k !== key)
  if (before) return rest.indexOf(before)
  const last = [...props.tools].reverse().find((k) => k !== key)
  return last ? rest.indexOf(last) + 1 : rightDockTools.order.indexOf(key)
}

/** A new window's place for a drop at (x, y): its title bar under the pointer, kept on screen. */
function placeAt(x: number, y: number): { x: number; y: number } {
  const width = typeof window === 'undefined' ? 1280 : window.innerWidth
  const height = typeof window === 'undefined' ? 800 : window.innerHeight
  return {
    x: Math.round(Math.max(0, Math.min(width - WINDOW_WIDTH, x - 60))),
    y: Math.round(Math.max(0, Math.min(height - 80, y - 14))),
  }
}

// --- mounting and the parts' context -------------------------------------------------------------

// Which parts have been shown at least once. Rendering detail of this Dock, not layout state:
// it only grows, so nothing already mounted is ever torn down by a switch. A part is not
// mounted while there is no work target; it mounts once there is one. a tool in a window counts as shown. The
// File tool is the exception: with no work target it mounts too, to show its "open a Flow" line (its Explorer, which
// reads the Flow's files, is not made until there is a Flow).
const mountedTools = reactive<Record<DesignerRightDockTool, boolean>>({ palette: false, conversation: false, git: false, file: false })

watch(
  [() => shownTool.value, () => props.unselected, windowTools, () => props.tools],
  ([tool, unselected, floating]) => {
    const mount = (key: DesignerRightDockTool) => { if (!unselected || key === 'file') mountedTools[key] = true }
    if (props.tools.includes(tool)) mount(tool)
    for (const key of floating) mount(key)
  },
  { immediate: true },
)
// The Git station is the Git part's window, so asking for it mounts that part even when its tab was never shown.
watch(() => props.gitStationRequest, (count) => { if (count > 0 && !props.unselected) mountedTools.git = true })

// Context handed to the mounted parts: none while there is no work target. The parts
// reset to their empty state and read nothing; the target's context arrives with the first choice.
const partProjectId = computed(() => (props.unselected ? null : props.projectId))
const partFlow = computed(() => (props.unselected ? null : props.activeFlow))

// the 📎 badge counts the waiting AI attachment requests of the whole Flow (the server's Flow-level count, the same
// number as the band of the attachment window), so a chat switch does not change it. It is read once the Conversation
// has been shown, and again on every `attachment_request_updated` event of the Flow.
const attachmentsPending = useFlowAttachmentPending(() =>
  mountedTools.conversation && partProjectId.value && partFlow.value ? { projectId: partProjectId.value, flowId: partFlow.value.groupId } : null,
)

// the Conversation knows no store; it hears the project's shared event stream through this.
// A Dock mounted without the app's Pinia (a unit test) hands in nothing and the chat hears no event.
const pinia = getCurrentInstance()?.appContext.config.globalProperties.$pinia
const projectStore = pinia ? useProjectStore(pinia) : null
const subscribeChatEvents = projectStore
  ? (projectId: string, subscription: ProjectEventSubscription) => projectStore.subscribeProjectEvents(projectId, subscription)
  : undefined
</script>

<style scoped>
.designer-right-dock {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  overflow: hidden;
  border-left: 1px solid var(--fg2-line-strong);
  background: var(--fg2-side, var(--fg2-panel));
}

.designer-right-header {
  display: flex;
  flex: none;
  align-items: center;
  padding: 0 4px 0 6px;
  border-bottom: 1px solid var(--fg2-line);
  /* The tab row reads the Dock's width (the narrow layout at the end of the tab styles). */
  container-type: inline-size;
}

/* No work target (confirmed design v7): dimmed and unavailable. */
.designer-right-dock.is-unselected .designer-right-header {
  opacity: 0.46;
  filter: saturate(0.55);
  user-select: none;
}

/* NR §4.2: boxed choices; the shared Tabs default remains unchanged elsewhere. */
.designer-right-tabs {
  flex: 1 1 auto;
  min-width: 0;
  border-bottom: 0;
  gap: 6px;
  padding: 6px 0;
  flex-wrap: nowrap;
}

.designer-right-tabs :deep(.ui-tab) {
  /* Equal widths while the row has room; a tab is never narrower than its icon, name and × (no cut names). */
  flex: 1 1 0;
  box-sizing: border-box;
  min-width: max-content;
  position: relative;
  height: 32px;
  /* The × is pinned to the tab's right end (below), so its place is kept free on the right. */
  padding: 0 24px 0 4px;
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
  border: 1px solid var(--fg2-line-strong);
  border-radius: 6px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 4px;
  background: var(--fg2-control-surface-flat);
  font-size: 12px;
}

.designer-right-tabs :deep(.ui-tab.is-active) {
  background: var(--fg2-status-info-bg);
  border-color: var(--fg2-blue);
}

.designer-right-tab-icon {
  flex: none;
  width: 14px;
  height: 14px;
}

/* Warm Git accent preserves the branch shape; selection brightens every vector icon. */
.designer-right-tab-icon.is-git {
  color: #f7a278;
}

.designer-right-tabs :deep(.ui-tab.is-active) .designer-right-tab-icon {
  filter: saturate(1.15) drop-shadow(0 0 2px rgba(87, 167, 255, 0.38));
}

.designer-right-tabs :deep(.ui-tab.is-active) .designer-right-tab-icon.is-git {
  color: #ffd0a6;
}

.designer-right-tab-name {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 4px;
  min-width: 0;
  overflow: hidden;
}

.designer-right-tab-label {
  min-width: 0;
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
}

/* A narrow Dock (four names no longer fit side by side, e.g. 340px): the tab shown keeps its name and takes the rest of
   the row; the others keep only their icon and × (the name stays for assistive technology and as the tooltip). */
@container (max-width: 419.98px) {
  .designer-right-tabs :deep(.ui-tab) {
    flex: none;
    padding-left: 6px;
  }

  .designer-right-tabs :deep(.ui-tab.is-active) {
    flex: 1 1 auto;
    min-width: 0;
    padding-left: 4px;
  }

  .designer-right-tabs :deep(.ui-tab:not(.is-active)) .designer-right-tab-label {
    position: absolute;
    width: 1px;
    height: 1px;
    margin: -1px;
    overflow: hidden;
    clip: rect(0 0 0 0);
  }
}

.designer-right-body {
  flex: 1 1 auto;
  min-width: 0;
  min-height: 0;
  overflow: hidden;
}

/* Palette and Git flow to their natural height and scroll here; the Conversation fills the
   pane and scrolls its own timeline. */
.designer-right-pane {
  box-sizing: border-box;
  height: 100%;
  min-width: 0;
  min-height: 0;
  overflow: auto;
}

.designer-right-pane.is-fill {
  overflow: hidden;
}

/* the tab's small × — drawn here (no text, no image) so the tab's text stays its name. */
.designer-right-tab-close {
  position: absolute;
  top: 50%;
  right: 3px;
  width: 20px;
  height: 20px;
  transform: translateY(-50%);
  border-radius: 4px;
  color: var(--fg2-muted);
  cursor: pointer;
  opacity: 0.7;
}

/* The same two-stroke × as the Flow tab's close button (FlowTabStrip), drawn as two bars so the element stays empty. */
.designer-right-tab-close::before,
.designer-right-tab-close::after {
  content: '';
  position: absolute;
  top: 50%;
  left: 50%;
  width: 10px;
  height: 1.5px;
  margin: -0.75px 0 0 -5px;
  border-radius: 1px;
  background: currentColor;
  transform: rotate(45deg);
}

.designer-right-tab-close::after {
  transform: rotate(-45deg);
}

.designer-right-tab-close:hover {
  background: color-mix(in srgb, var(--fg2-text) 14%, transparent);
  color: var(--fg2-text);
  opacity: 1;
}

.designer-right-dock.is-unselected .designer-right-tab-close {
  cursor: not-allowed;
}

/* The tab row's keyboard hint: read by assistive technology, not drawn. */
.designer-right-sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  margin: -1px;
  padding: 0;
  overflow: hidden;
  clip: rect(0 0 0 0);
  white-space: nowrap;
  border: 0;
}

/* a tab being dragged, and where it will go (a bar on the left of the tab it goes in front of, or after the last). */
.designer-right-tabs :deep(.ui-tab) {
  touch-action: none;
}

.designer-right-header[data-dragging] {
  cursor: grabbing;
}

.designer-right-header[data-dragging='conversation'] :deep([data-tab='conversation']),
.designer-right-header[data-dragging='palette'] :deep([data-tab='palette']),
.designer-right-header[data-dragging='git'] :deep([data-tab='git']),
.designer-right-header[data-dragging='file'] :deep([data-tab='file']) {
  opacity: 0.45;
}

.designer-right-header[data-drop-before='conversation'] :deep([data-tab='conversation']),
.designer-right-header[data-drop-before='palette'] :deep([data-tab='palette']),
.designer-right-header[data-drop-before='git'] :deep([data-tab='git']),
.designer-right-header[data-drop-before='file'] :deep([data-tab='file']) {
  box-shadow: -4px 0 0 -1px var(--fg2-blue);
}

.designer-right-header[data-drop-end] :deep(.ui-tab:last-child) {
  box-shadow: 4px 0 0 -1px var(--fg2-blue);
}

/* a tool's content box — the same box in its pane and in its window; it scrolls its part (the Conversation
   scrolls its own timeline). */
.designer-right-tool {
  box-sizing: border-box;
  height: 100%;
  min-width: 0;
  min-height: 0;
  overflow: auto;
}

.designer-right-tool.is-fill {
  overflow: hidden;
}

.designer-right-tool.is-file {
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.designer-right-file-head {
  display: flex;
  flex: none;
  align-items: center;
  gap: 6px;
  min-height: 32px;
  padding: 2px 6px 2px 10px;
  border-bottom: 1px solid var(--fg2-line);
}

.designer-right-file-title {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
  font-size: 12px;
  font-weight: 600;
  color: var(--fg2-text);
}

.designer-right-file-to-window {
  flex: none;
  white-space: nowrap;
}

.designer-right-file-empty {
  margin: 0;
  padding: 16px 12px;
  color: var(--fg2-muted);
  font-size: 12px;
  line-height: 1.5;
}

.designer-right-file-explorer {
  flex: 1 1 auto;
  min-height: 0;
}

/* The window's body is padded for ordinary content; a tool fills the whole body instead. */
.designer-right-window-body {
  box-sizing: border-box;
  height: calc(100% + 24px);
  margin: -12px -14px;
  min-height: 0;
  overflow: hidden;
}

.designer-right-window-dock {
  white-space: nowrap;
}

/* Out of the Designer's zoom (it is on the page body), so its px are the pointer's. */
.designer-right-drag-ghost {
  position: fixed;
  z-index: 2147483000;
  padding: 4px 10px;
  border: 1px solid var(--fg2-blue);
  border-radius: 6px;
  background: var(--fg2-status-info-bg);
  color: var(--fg2-text);
  font-size: 12px;
  pointer-events: none;
  white-space: nowrap;
  box-shadow: 0 6px 18px rgba(0, 0, 0, 0.35);
}

.designer-right-drag-ghost.is-outside {
  padding: 10px 14px 28px;
  border-style: dashed;
  background: var(--fg2-panel);
}

/* FlowGate theme (theme.css): flat tabs as high as their row (44px, as before), the shown one with the selected background
   and a 2px line on its bottom edge (a background: the drop line is the box shadow). The gaps stay, so no tab moves sideways and the drop line keeps its place. */
:where(:root[data-flowgate-theme]) .designer-right-dock { border-left-color: var(--fg2-line); }
:where(:root[data-flowgate-theme]) .designer-right-header { background: var(--fg2-bar); }
:where(:root[data-flowgate-theme]) .designer-right-tabs { padding: 0; }
:where(:root[data-flowgate-theme]) .designer-right-tabs :deep(.ui-tab) { height: 44px; border-color: transparent; border-radius: 0; background: transparent; }
:where(:root[data-flowgate-theme]) .designer-right-tabs :deep(.ui-tab:hover:not(:disabled)) { background: var(--fg2-hover); }
:where(:root[data-flowgate-theme]) .designer-right-tabs :deep(.ui-tab.is-active),
:where(:root[data-flowgate-theme]) .designer-right-tabs :deep(.ui-tab.is-active:hover:not(:disabled)) { border-color: transparent; background: linear-gradient(var(--fg2-accent, #6eb4ff), var(--fg2-accent, #6eb4ff)) left bottom / 100% 2px no-repeat var(--fg2-selected); }
:where(:root[data-flowgate-theme]) .designer-right-tabs :deep(.ui-tab.is-active) .designer-right-tab-icon { filter: none; }
:where(:root[data-flowgate-theme]) .designer-right-tab-close { border-radius: 8px; }
:where(:root[data-flowgate-theme]) .designer-right-drag-ghost { border-radius: 8px; background: var(--fg2-panel); }
:where(:root[data-flowgate-theme]) .designer-right-drag-ghost.is-outside { border-style: solid; }
</style>
