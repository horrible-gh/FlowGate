<template>
  <!-- Flow Tabs strip. Stateless: shows the open tabs and
       raises activate / close requests. ui/Tabs cannot hold a close button per tab, so this
       follows the same tab pattern (tablist, aria-selected, roving tabindex, arrow keys with
       wrap-around and focus following) with [tab button][close button] side by side — never a
       button inside a button. Overflowing tabs scroll sideways inside the strip only.
       inside the Designer a right click on a tab (that tab's id — it is not activated) or on the
       strip's blank part goes to the Designer context menu (Close / Close other tabs / Close all).
       a tab dragged sideways (primary pointer, past a few px — a shorter press stays a click; the
       close button never starts a drag) or moved with Alt+←/→ raises `reorder` (its final index); a drop line shows
       where it lands; held near the strip's ends it keeps scrolling the strip (a requestAnimationFrame loop) until
       moved away. A tab whose Flow's run is running / paused / stopping shows that state's mark before its name.
       the strip never shows a scrollbar (it used to take its height out of the 36px and squash the
       tabs). The wheel scrolls it sideways, and only while the tabs overflow a list button (VS Code style) sits at the
       right end, outside the tablist: it opens every open Flow in tab order (ui/Dropdown); picking one activates it.
       an archived Flow's tab is dimmed like its Explorer row (0.5; 0.75 while active) with the
       archive icon before its name. A run that ended while its tab was not active leaves its result mark where the run
       mark was (the run band's tone: success ✓ / warning ! / danger ! / neutral ✓); a chat answer that ended so keeps the
       bubble with a blue dot (orange: failed). The parent clears those marks when the tab is activated; a tab hidden by
       the overflow that holds one puts a dot on the list button. A tab with a merge conflict
       shows the conflict glyph (Merge conflict), turning inside a ring while an AI resolves it (AI resolving · n/m); a hidden tab
       in either state puts the dot on the list button too, and the list shows the same mark.
       a double click on a tab (its button, not ×) folds that tab alone to Numbers only and back;
       the other tabs do not change (folded tabs are kept per flowId in this browser — flowTabCompact). A folded tab shows
       its marks and its number only (a Flow without a number: the first few letters of its name), also while it is the
       active tab (the active underline tells it apart), and × shows on it only while it is active or hovered. The full
       name stays in the tooltip and in the tab's accessible name.
       while the active Flow shows the inside of a subflow its tab reads `F21 Flow name › Subflow name`: the tab button
       (the Flow's number and name, folded or not) goes back to the main Canvas and takes cards dropped on it, and the
       double click that folds / unfolds the tab is on the subflow's name beside it. -->
  <div ref="barRef" class="flow-tab-bar" data-test="designer-flow-tab-bar">
  <div
    ref="stripRef"
    class="flow-tab-strip"
    :class="{ 'is-reordering': drag.active }"
    role="tablist"
    :aria-label="t('gui.designer.center.tabs_label')"
    data-test="designer-flow-tabs"
    @contextmenu="contextMenu?.tab($event, null)"
    @scroll.passive="updateOverflow"
    @wheel="onWheel"
  >
    <div
      v-for="tab in tabs"
      :key="tab.flowId"
      :ref="(el) => setTabRef(tab.flowId, el)"
      class="flow-tab"
      :class="{
        'is-active': tab.flowId === activeFlowId,
        'is-compact': isCompactTab(tab.flowId),
        'has-subflow': isInside(tab.flowId),
        'is-archived': isArchived(tab.flowId),
        'is-dragging': drag.active && drag.flowId === tab.flowId,
        'is-drop-before': dropMark?.flowId === tab.flowId && dropMark.side === 'before',
        'is-drop-after': dropMark?.flowId === tab.flowId && dropMark.side === 'after',
      }"
      role="presentation"
      data-test="designer-flow-tab"
      :data-flow-id="tab.flowId"
      @pointerdown="onPointerDown($event, tab.flowId)"
      @contextmenu="contextMenu?.tab($event, tab.flowId, buttonRefs.get(tab.flowId) ?? null)"
    >
      <button
        :ref="(el) => setButtonRef(tab.flowId, el)"
        type="button"
        role="tab"
        class="flow-tab-button"
        :aria-selected="tab.flowId === activeFlowId"
        :tabindex="tab.flowId === activeFlowId ? 0 : -1"
        :title="tabTitle(tab)"
        :data-subflow-drop="isInside(tab.flowId) ? '' : undefined"
        data-test="designer-flow-tab-button"
        @click="onClick($event, tab.flowId)"
        @dblclick="onDblClick(tab.flowId)"
        @keydown="onKeydown($event, tab.flowId)"
      >
        <span
          v-if="isArchived(tab.flowId)"
          class="flow-tab-archive"
          role="img"
          :aria-label="t('gui.designer.center.tab_archived')"
          :title="t('gui.designer.center.tab_archived')"
          data-test="designer-flow-tab-archived"
        ><LineIcon name="archive" /></span>
        <FlowRunMark
          v-if="runStateOf(tab.flowId)"
          class="flow-tab-run"
          :state="runStateOf(tab.flowId)!"
          data-test="designer-flow-tab-run"
          :data-run-status="runStateOf(tab.flowId)"
        />
        <span
          v-else-if="runEndOf(tab.flowId)"
          class="flow-tab-end"
          :class="`is-${runEndOf(tab.flowId)!.tone}`"
          role="img"
          :aria-label="runEndLabel(tab.flowId)"
          :title="runEndLabel(tab.flowId)"
          data-test="designer-flow-tab-run-end"
          :data-tone="runEndOf(tab.flowId)!.tone"
        ><svg v-if="isCheckTone(runEndOf(tab.flowId)!.tone)" viewBox="0 0 12 12" aria-hidden="true"><circle cx="6" cy="6" r="5.2" fill="none" stroke="currentColor" stroke-width="1.3" /><path d="M3.6 6.2l1.6 1.6 3.2-3.4" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" /></svg><svg v-else viewBox="0 0 12 12" aria-hidden="true"><circle cx="6" cy="6" r="5.6" fill="currentColor" /><path d="M6 3.2v3.4" stroke="var(--fg2-panel, #0d1a28)" stroke-width="1.5" stroke-linecap="round" /><circle cx="6" cy="8.7" r="0.85" fill="var(--fg2-panel, #0d1a28)" /></svg></span>
        <!-- merge conflict, or AI resolving (the same glyph inside a turning ring, same 14px box). -->
        <span v-if="conflictOf(tab.flowId)" class="flow-tab-conflict" :class="{ 'is-resolving': conflictOf(tab.flowId)!.state === 'resolving' }" role="img"
          :aria-label="conflictLabel(tab.flowId)" :title="conflictLabel(tab.flowId)" :data-conflict-state="conflictOf(tab.flowId)!.state"
          data-test="designer-flow-tab-conflict"><svg viewBox="0 0 24 24" aria-hidden="true"><path :d="HEADER_GLYPHS.conflict" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" /></svg></span>
        <!-- the Flow's Git run — the Git glyph in a turning ring while it goes on, then its result
             (done green / update skipped yellow / stopped red) until the tab is activated again. -->
        <span v-if="gitOf(tab.flowId)" class="flow-tab-git" :class="`is-${gitOf(tab.flowId)!.state}`" role="img"
          :aria-label="gitLabel(tab.flowId)" :title="gitLabel(tab.flowId)" :data-git-state="gitOf(tab.flowId)!.state"
          data-test="designer-flow-tab-git"><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="6" cy="5" r="2.3" fill="none" stroke="currentColor" stroke-width="2" /><circle cx="6" cy="19" r="2.3" fill="none" stroke="currentColor" stroke-width="2" /><circle cx="18" cy="7" r="2.3" fill="none" stroke="currentColor" stroke-width="2" /><path d="M6 7.3v9.4M18 9.3c0 4.8-6 4.2-11 7.4" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" /></svg></span>
        <!-- 0078: the Flow has an open terminal (the chat bubble's place; both show when both apply). -->
        <span v-if="terminalStates?.[tab.flowId]" class="flow-tab-terminal" role="img" :aria-label="terminalMark"
          :title="terminalMark" data-test="designer-flow-tab-terminal">&gt;_</span>
        <!-- the right dock's '대화' icon itself, at its 14px size, never rotating. -->
        <FlowChatMark v-if="chatStates?.[tab.flowId]" class="flow-tab-chat" data-test="designer-flow-tab-chat" />
        <span v-else-if="chatEndOf(tab.flowId)" class="flow-tab-chat" :class="`is-${chatEndOf(tab.flowId)}`" role="img"
          :aria-label="t(`gui.designer.center.tab_chat_end.${chatEndOf(tab.flowId)}`)" :title="t(`gui.designer.center.tab_chat_end.${chatEndOf(tab.flowId)}`)"
          data-test="designer-flow-tab-chat-end" :data-chat-end="chatEndOf(tab.flowId)"><ChatBubbleIcon :size="14" /></span><!--
          the Flow number before the name, dim (`F77 ID`); none for an id without a group number. -->
        <span v-if="flowLabel(tab.flowId)" class="flow-tab-no" data-test="designer-flow-tab-no">{{ flowLabel(tab.flowId) }}</span><span
          v-if="projectNamed.has(tab.flowId)" class="flow-tab-project" data-test="designer-flow-tab-project">{{ projectNameOf(tab) }}</span><template
          v-if="!isCompactTab(tab.flowId)">{{ tab.name }}</template><template v-else><!--
          Numbers-only mode: no number → the name's first letters on screen; the full name stays for screen readers. -->
          <span v-if="!flowLabel(tab.flowId)" class="flow-tab-short" aria-hidden="true" data-test="designer-flow-tab-short">{{ shortTabName(tab.name) }}</span><span
            class="flow-tab-name-hidden" data-test="designer-flow-tab-name-hidden">{{ tab.name }}</span></template>
      </button>
      <span v-if="isInside(tab.flowId)" class="flow-tab-subflow" :title="subflow!.title" data-test="designer-flow-tab-subflow" @dblclick="toggleCompact(tab.flowId)">
        <span class="flow-tab-subflow-sep" aria-hidden="true">›</span>
        <b class="flow-tab-subflow-name">{{ subflow!.title }}</b>
      </span>
      <IconButton
        class="flow-tab-close"
        size="sm"
        :label="t('gui.designer.center.close_tab', { name: tab.name })"
        :title="t('gui.designer.center.close_tab', { name: tab.name })"
        data-test="designer-flow-tab-close"
        @click="emit('close', tab.flowId)"
      >
        <svg viewBox="0 0 16 16" aria-hidden="true">
          <path d="M4.5 4.5l7 7M11.5 4.5l-7 7" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" />
        </svg>
      </IconButton>
    </div>
  </div>
  <div v-if="overflowing" class="flow-tab-list-slot">
    <Dropdown ref="listRef">
      <template #trigger="{ toggle, triggerAttrs }">
        <IconButton
          class="flow-tab-list-button"
          :class="{ 'has-mark': hiddenMark }"
          size="sm"
          :label="t(hiddenMark ? 'gui.designer.center.open_tabs_list_marked' : 'gui.designer.center.open_tabs_list')"
          :title="t(hiddenMark ? 'gui.designer.center.open_tabs_list_marked' : 'gui.designer.center.open_tabs_list')"
          v-bind="triggerAttrs"
          data-test="designer-flow-tab-list-button"
          :data-has-mark="hiddenMark ? 'true' : undefined"
          @click="toggle"
        >
          <svg viewBox="0 0 16 16" aria-hidden="true">
            <path d="M4 6.25l4 4 4-4" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" />
          </svg>
        </IconButton>
      </template>
      <template #default="{ close }">
        <div class="flow-tab-list" data-test="designer-flow-tab-list">
          <div class="flow-tab-list-head" aria-hidden="true">{{ t('gui.designer.center.open_tabs_count', { count: tabs.length }) }}</div>
          <div ref="listItemsRef" class="flow-tab-list-items" @keydown="onListKeydown">
            <button
              v-for="tab in tabs"
              :key="tab.flowId"
              type="button"
              role="menuitemradio"
              class="flow-tab-list-item"
              :class="{ 'is-active': tab.flowId === activeFlowId, 'is-archived': isArchived(tab.flowId) }"
              :aria-checked="tab.flowId === activeFlowId ? 'true' : 'false'"
              :title="tabTitle(tab)"
              data-test="designer-flow-tab-list-item"
              :data-flow-id="tab.flowId"
              @click="pickFromList(tab.flowId, close)"
            >
              <span class="flow-tab-list-check" aria-hidden="true">
                <svg v-if="tab.flowId === activeFlowId" viewBox="0 0 16 16"><path d="M3.5 8.5l3 3 6-7" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" /></svg>
              </span>
              <span v-if="isArchived(tab.flowId)" class="flow-tab-archive" role="img" :aria-label="t('gui.designer.center.tab_archived')"
                data-test="designer-flow-tab-list-archived"><LineIcon name="archive" /></span>
              <FlowRunMark v-if="runStateOf(tab.flowId)" class="flow-tab-run" :state="runStateOf(tab.flowId)!" :tooltip="false" />
              <span
                v-else-if="runEndOf(tab.flowId)"
                class="flow-tab-end"
                :class="`is-${runEndOf(tab.flowId)!.tone}`"
                role="img"
                :aria-label="runEndLabel(tab.flowId)"
                data-test="designer-flow-tab-list-run-end"
                :data-tone="runEndOf(tab.flowId)!.tone"
              ><svg v-if="isCheckTone(runEndOf(tab.flowId)!.tone)" viewBox="0 0 12 12" aria-hidden="true"><circle cx="6" cy="6" r="5.2" fill="none" stroke="currentColor" stroke-width="1.3" /><path d="M3.6 6.2l1.6 1.6 3.2-3.4" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" /></svg><svg v-else viewBox="0 0 12 12" aria-hidden="true"><circle cx="6" cy="6" r="5.6" fill="currentColor" /><path d="M6 3.2v3.4" stroke="var(--fg2-panel, #0d1a28)" stroke-width="1.5" stroke-linecap="round" /><circle cx="6" cy="8.7" r="0.85" fill="var(--fg2-panel, #0d1a28)" /></svg></span>
              <span v-if="terminalStates?.[tab.flowId]" class="flow-tab-terminal" role="img" :aria-label="terminalMark"
                data-test="designer-flow-tab-list-terminal">&gt;_</span>
              <FlowChatMark v-if="chatStates?.[tab.flowId]" class="flow-tab-chat" :tooltip="false" />
              <span v-else-if="chatEndOf(tab.flowId)" class="flow-tab-chat" :class="`is-${chatEndOf(tab.flowId)}`" role="img"
                :aria-label="t(`gui.designer.center.tab_chat_end.${chatEndOf(tab.flowId)}`)" data-test="designer-flow-tab-list-chat-end"
                :data-chat-end="chatEndOf(tab.flowId)"><ChatBubbleIcon :size="14" /></span>
              <span v-if="conflictOf(tab.flowId)" class="flow-tab-conflict" :class="{ 'is-resolving': conflictOf(tab.flowId)!.state === 'resolving' }" role="img"
          :aria-label="conflictLabel(tab.flowId)" :title="conflictLabel(tab.flowId)" :data-conflict-state="conflictOf(tab.flowId)!.state"
          data-test="designer-flow-tab-list-conflict"><svg viewBox="0 0 24 24" aria-hidden="true"><path :d="HEADER_GLYPHS.conflict" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" /></svg></span>
              <span v-if="gitOf(tab.flowId)" class="flow-tab-git" :class="`is-${gitOf(tab.flowId)!.state}`" role="img"
                :aria-label="gitLabel(tab.flowId)" :title="gitLabel(tab.flowId)" :data-git-state="gitOf(tab.flowId)!.state"
                data-test="designer-flow-tab-list-git"><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="6" cy="5" r="2.3" fill="none" stroke="currentColor" stroke-width="2" /><circle cx="6" cy="19" r="2.3" fill="none" stroke="currentColor" stroke-width="2" /><circle cx="18" cy="7" r="2.3" fill="none" stroke="currentColor" stroke-width="2" /><path d="M6 7.3v9.4M18 9.3c0 4.8-6 4.2-11 7.4" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" /></svg></span>
        <span class="flow-tab-list-name"><span v-if="flowLabel(tab.flowId)" class="flow-tab-no" data-test="designer-flow-tab-list-no">{{ flowLabel(tab.flowId) }}</span>{{ tab.name }}</span>
            </button>
          </div>
        </div>
      </template>
    </Dropdown>
  </div>
  </div>
</template>

<script setup lang="ts">
import { computed, getCurrentInstance, inject, nextTick, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import IconButton from '../../../components/ui/IconButton.vue'
import ChatBubbleIcon from '../../../components/ui/ChatBubbleIcon.vue'
import Dropdown from '../../../components/ui/Dropdown.vue'
import LineIcon from '../../../components/ui/LineIcon.vue'
import FlowChatMark from '../../../components/flow/FlowChatMark.vue'
import FlowRunMark, { type FlowRunState } from '../../../components/flow/FlowRunMark.vue'
import { HEADER_GLYPHS } from '@/features/palette/flowNodeKinds'
import type { FlowTabChatEnd, FlowTabRunEnd } from './flowTabMarks'
import type { FlowTabConflict } from './flowTabConflicts'
import { useProjectStore } from '@/features/project'
import { flowLabel } from '@/features/project/cardIds'
import { readCompactFlowIds, shortTabName, writeCompactFlowIds } from './flowTabCompact'
import { projectNamedFlowIds } from './flowTabs'
import type { GitTabActivity } from './gitTabActivity'
import { wordsFor as terminalWordsFor } from '../flowTerminal/words'
import { useFlowTabDrag } from './useFlowTabDrag'
import { useFlowTabMarks } from './useFlowTabMarks'
import { useFlowTabOverflow } from './useFlowTabOverflow'

export interface FlowTabStripItem {
  readonly flowId: string
  readonly name: string
  readonly projectId?: string
}

/** a tab's hover text — `F77 · ID`; with its project, `F12(ID) · ToolHub`. */
function tabTitle(tab: FlowTabStripItem): string {
  const label = flowLabel(tab.flowId)
  const project = projectNameOf(tab)
  if (!project) return label ? `${label} · ${tab.name}` : tab.name
  return `${label ? `${label}(${tab.name})` : tab.name} · ${project}`
}

// project names from the app's store (none when mounted without it).
const pinia = getCurrentInstance()?.appContext.config.globalProperties.$pinia
const projectStore = pinia ? useProjectStore(pinia) : null
function projectNameOf(tab: FlowTabStripItem): string | null {
  if (!tab.projectId) return null
  return projectStore?.projectNameOf(tab.projectId) || tab.projectId
}

/** the run states a tab marks (the run lock's statuses, each with its own mark). */
export type FlowTabRunState = FlowRunState

const props = withDefaults(
  defineProps<{
    tabs: readonly FlowTabStripItem[]
    activeFlowId: string | null
    /**
     * a tab's merge conflict by flow id: `true` / `{ state: 'conflict' }` = Merge conflict, `{ state: 'resolving', done, total }` =
     * AI resolving; absent / false = no mark.
     */
    conflicts?: Readonly<Record<string, boolean | FlowTabConflict | undefined>>
    chatStates?: Readonly<Record<string, boolean>>
    /** 0078: Flows with an open terminal window (`>_` before the name). Not a notice: the list button gets no dot. */
    terminalStates?: Readonly<Record<string, boolean>>
    /** a tab's run state by flow id; a tab not in it (or unknown) shows no mark. */
    runStates?: Readonly<Record<string, FlowTabRunState | undefined>>
    /** Flows shown as archived (dimmed, archive icon); absent / false = not archived. */
    archived?: Readonly<Record<string, boolean | undefined>>
    /** a run that ended while its tab was not active (shown while no run mark is). */
    runEnds?: Readonly<Record<string, FlowTabRunEnd | undefined>>
    /** a chat answer that ended while its tab was not active (shown while it is not answering). */
    chatEnds?: Readonly<Record<string, FlowTabChatEnd | undefined>>
    /** the Flow's Git run and its result, by flow id (gitTabActivity). */
    gitActivity?: Readonly<Record<string, GitTabActivity | undefined>>
    /** the subflow whose inside the active Flow shows; null / absent = its main Canvas. */
    subflow?: { readonly title: string } | null
  }>(),
  { runStates: () => ({}), archived: () => ({}), runEnds: () => ({}), chatEnds: () => ({}), subflow: null },
)

const emit = defineEmits<{
  activate: [flowId: string]
  close: [flowId: string]
  /** leave the open subflow for the Flow's main Canvas. */
  'open-main': [flowId: string]
  /** move the tab so that it ends at `toIndex` in screen order. */
  reorder: [flowId: string, toIndex: number]
}>()

const { t, locale } = useI18n()
const terminalMark = computed(() => terminalWordsFor(locale.value).tabMark)

/** the Designer context menu's tab side, provided by the Designer Shell; null elsewhere. */
interface TabContextMenu {
  tab(event: MouseEvent, flowId: string | null, fallback?: HTMLElement | null): boolean
}
const contextMenu = inject<TabContextMenu | null>(Symbol.for('flowgate.designer.contextMenu'), null)

const stripRef = ref<HTMLElement | null>(null)
const buttonRefs = new Map<string, HTMLButtonElement>()
const tabRefs = new Map<string, HTMLElement>()

function setButtonRef(flowId: string, el: unknown) {
  if (el) buttonRefs.set(flowId, el as HTMLButtonElement)
  else buttonRefs.delete(flowId)
}

function setTabRef(flowId: string, el: unknown) {
  if (el) tabRefs.set(flowId, el as HTMLElement)
  else tabRefs.delete(flowId)
}

// A tab dragged sideways or moved with Alt+←/→ raises `reorder` (useFlowTabDrag.ts for the drag).
const { drag, dropMark, onPointerDown, clickSuppressed } = useFlowTabDrag({
  tabs: () => props.tabs,
  stripRef,
  tabRefs,
  reorder: (flowId, toIndex) => emit('reorder', flowId, toIndex),
})

function runStateOf(flowId: string): FlowTabRunState | null {
  return props.runStates[flowId] ?? null
}

const { conflictOf, conflictLabel, isArchived, runEndOf, gitOf, gitLabel, chatEndOf, isCheckTone, runEndLabel, hasEndMark } = useFlowTabMarks(props)

// while the open tabs span two or more projects, every tab shows its project name after the Flow number.
const projectNamed = computed(() => projectNamedFlowIds(props.tabs))

function focusTab(flowId: string) {
  nextTick(() => buttonRefs.get(flowId)?.focus())
}

function onKeydown(event: KeyboardEvent, flowId: string) {
  if (event.key !== 'ArrowRight' && event.key !== 'ArrowLeft') return
  event.preventDefault()
  const count = props.tabs.length
  const index = props.tabs.findIndex((tab) => tab.flowId === flowId)
  if (index === -1 || count === 0) return
  const step = event.key === 'ArrowRight' ? 1 : -1
  // Alt+←/→ moves the tab itself one place (no wrap-around); focus stays on it.
  if (event.altKey) {
    const to = index + step
    if (to < 0 || to >= count) return
    emit('reorder', flowId, to)
    focusTab(flowId)
    return
  }
  const next = props.tabs[(index + step + count) % count]
  emit('activate', next.flowId)
  focusTab(next.flowId)
}

/** The Flow's tab shows the way into a subflow: it is the active one and the inside of a subflow is open. */
function isInside(flowId: string): boolean {
  return flowId === props.activeFlowId && props.subflow !== null
}

/** The latest press (its first click, when it goes on to a double click) left a subflow. */
let leftSubflow = false

function onClick(event: MouseEvent, flowId: string) {
  if (clickSuppressed()) return
  // The later clicks of a double click belong to the first one: they never leave a subflow that one has just shown.
  if (event.detail < 2) {
    leftSubflow = isInside(flowId)
    if (leftSubflow) {
      emit('open-main', flowId)
      return
    }
  }
  emit('activate', flowId)
}

/* ─────────── Numbers only per tab (double click folds that tab only, kept per flowId in this browser) ─────────── */

/** The flowIds of the tabs folded to their number. A flowId of a closed tab may stay: it folds again when reopened. */
const compactIds = ref<string[]>(readCompactFlowIds())

/** A tab drawn short: one the person folded with a double click — active or not. */
function isCompactTab(flowId: string): boolean {
  return compactIds.value.includes(flowId)
}

/** The double click's first click has already activated the tab (onClick); this folds / unfolds that tab only. The close
 *  button sits beside the tab button, so a double click on × never gets here. One whose first click left a subflow does
 *  only that. */
function onDblClick(flowId: string) {
  if (!leftSubflow) toggleCompact(flowId)
}

/** Folds / unfolds that tab only. A drag's release is not a click. */
function toggleCompact(flowId: string) {
  if (clickSuppressed() || drag.active) return
  compactIds.value = compactIds.value.includes(flowId)
    ? compactIds.value.filter((id) => id !== flowId)
    : [...compactIds.value, flowId]
  writeCompactFlowIds(compactIds.value)
  revealTab(flowId)
}

/** Scroll the whole tab (name button + ×) into the strip's view, not only its name button, so × never stays hidden behind
 *  the list button (▾). The strip's scroll-padding-inline keeps the end tab off the ▾ edge. */
function revealTab(flowId: string | null) {
  if (flowId === null) return
  nextTick(() => (tabRefs.get(flowId) ?? buttonRefs.get(flowId))?.scrollIntoView?.({ block: 'nearest', inline: 'nearest' }))
}

// A newly active tab is scrolled into view inside the strip.
watch(() => props.activeFlowId, revealTab)
// So is the active tab when a subflow's name makes it wider.
watch(() => props.subflow?.title, (title) => { if (title !== undefined) revealTab(props.activeFlowId) })

const { barRef, listRef, listItemsRef, overflowing, hiddenMark, updateOverflow, onWheel, onListKeydown, pickFromList } = useFlowTabOverflow({
  props,
  stripRef,
  tabRefs,
  compactIds,
  conflictOf,
  hasEndMark,
  gitOf,
  revealTab,
  focusTab,
  activate: (flowId) => emit('activate', flowId),
})
</script>

<style scoped>
/* the bar holds the height; the strip scrolls without a scrollbar, so the tabs keep it. */
.flow-tab-bar {
  display: flex;
  flex: none;
  align-items: stretch;
  min-width: 0;
  height: 36px;
  border-bottom: 1px solid var(--fg2-line);
  background: var(--fg2-bar, var(--fg2-panel));
}

.flow-tab-strip {
  display: flex;
  flex: 1 1 auto;
  align-items: stretch;
  gap: 2px;
  min-width: 0;
  padding: 0 6px;
  scroll-padding-inline: 6px;
  overflow-x: auto;
  overflow-y: hidden;
  scrollbar-width: none;
}

.flow-tab-strip::-webkit-scrollbar {
  display: none;
  width: 0;
  height: 0;
}

.flow-tab-list-slot {
  display: flex;
  flex: none;
  align-items: center;
  padding: 0 6px 0 2px;
  border-left: 1px solid var(--fg2-line);
}

.flow-tab-list-button {
  width: 24px;
  height: 24px;
}

.flow-tab-list-button {
  position: relative;
}

/* a hidden tab holds an ended run / chat mark. */
.flow-tab-list-button.has-mark::after {
  content: '';
  position: absolute;
  top: 3px;
  right: 3px;
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--fg2-blue);
  box-shadow: 0 0 0 1.5px var(--fg2-bar, var(--fg2-panel));
  pointer-events: none;
}

.flow-tab-list-button[aria-expanded='true'] {
  color: var(--fg2-text);
  background: var(--fg2-selected, rgba(75, 163, 255, 0.12));
}

/* The list is teleported into the ui/Dropdown menu (its 8px corners and strong surface). */
.flow-tab-list {
  display: flex;
  flex-direction: column;
  width: min(320px, 80vw);
  min-width: 220px;
}

.flow-tab-list-head {
  flex: none;
  padding: 4px 8px 6px;
  color: var(--fg2-muted);
  font-size: 11px;
  font-weight: 600;
}

.flow-tab-list-items {
  display: flex;
  flex-direction: column;
  gap: 1px;
  max-height: min(60vh, 360px);
  overflow-y: auto;
  overscroll-behavior: contain;
  /* The app-wide `*` scrollbar-width/color make Chromium ignore ::-webkit-scrollbar (arrowed track): undo them here. */
  scrollbar-width: auto;
  scrollbar-color: auto;
}
</style>

<style scoped src="./flowTabStripTabs.css"></style>

<style scoped>
/* an archived Flow's tab is dimmed like its Explorer row; the active one stays readable. */
.flow-tab.is-archived {
  opacity: 0.5;
}

.flow-tab.is-archived.is-active {
  opacity: 0.75;
}
</style>

<style scoped src="./flowTabStripMarks.css"></style>

<style scoped>
.flow-tab-conflict {
  position: relative;
  display: inline-flex;
  flex: none;
  width: 14px;
  height: 14px;
  margin-right: 6px;
  vertical-align: -3px;
  color: var(--fg2-status-warning-fg, #ffc072);
}
.flow-tab-conflict svg { width: 14px; height: 14px; }

/* AI resolving: the same glyph, smaller, inside a ring that turns like the run mark (same
   keyframes and speed). The box stays 14px, so the tab name does not move when the state changes; the ring keeps the
   conflict's orange so it is not taken for the blue run mark beside it. */
.flow-tab-conflict.is-resolving svg { transform: scale(0.62); }
.flow-tab-conflict.is-resolving::after {
  content: '';
  position: absolute;
  inset: 0;
  box-sizing: border-box;
  border: 1.6px solid rgba(255, 192, 114, 0.28);
  border-top-color: var(--fg2-status-warning-fg, #ffc072);
  border-radius: 50%;
  animation: flow-tab-spin 0.8s linear infinite;
}

/* the Flow's Git run: the Git glyph (14px, like the conflict mark). Running: smaller, inside a
   blue turning ring (the run mark's keyframes); ended: coloured by the result with a dot of the same colour. */
.flow-tab-git {
  position: relative;
  display: inline-flex;
  flex: none;
  width: 14px;
  height: 14px;
  margin-right: 6px;
  vertical-align: -3px;
  color: var(--fg2-blue, #8bb5ef);
}
.flow-tab-git svg { width: 14px; height: 14px; }
.flow-tab-git.is-running svg { transform: scale(0.62); }
.flow-tab-git.is-running::after {
  content: '';
  position: absolute;
  inset: 0;
  box-sizing: border-box;
  border: 1.6px solid color-mix(in srgb, var(--fg2-accent, #8bb5ef) 25%, transparent);
  border-top-color: var(--fg2-blue, #8bb5ef);
  border-radius: 50%;
  animation: flow-tab-spin 0.8s linear infinite;
}
.flow-tab-git.is-done { color: var(--fg2-status-success-fg, #4fe0d3); }
.flow-tab-git.is-skipped,
.flow-tab-git.is-remaining { color: var(--fg2-status-warning-fg, #ffc072); }
.flow-tab-git.is-failed { color: var(--fg2-status-danger-fg, #ff96a6); }
.flow-tab-git:not(.is-running)::after {
  content: '';
  position: absolute;
  right: -2px;
  bottom: -1px;
  width: 6px;
  height: 6px;
  border: 1.5px solid var(--fg2-bar, var(--fg2-panel, #0d1a28));
  border-radius: 50%;
  background: currentColor;
}

.flow-tab-archive {
  display: inline-flex;
  flex: none;
  width: 12px;
  height: 12px;
  margin-right: 6px;
  color: var(--fg2-muted);
  vertical-align: -2px;
}

.flow-tab-archive :deep(svg) {
  display: block;
  width: 12px;
  height: 12px;
}

/* the ended run's result in the run mark's place and size, coloured like the run band. */
.flow-tab-end {
  display: inline-flex;
  flex: none;
  width: 10px;
  height: 10px;
  margin-right: 6px;
  vertical-align: -1px;
}

.flow-tab-end svg {
  display: block;
  width: 10px;
  height: 10px;
}

.flow-tab-end.is-success { color: var(--fg2-status-success-fg, #4fe0d3); }
.flow-tab-end.is-warning { color: var(--fg2-status-warning-fg, #ffc072); }
.flow-tab-end.is-danger { color: var(--fg2-status-danger-fg, #ff96a6); }
.flow-tab-end.is-neutral { color: var(--fg2-muted); }

/* the run mark's look is FlowRunMark's; the tab keeps only its spacing. */
.flow-tab-run {
  margin-right: 6px;
}

@keyframes flow-tab-spin {
  to {
    transform: rotate(360deg);
  }
}

@media (prefers-reduced-motion: reduce) {
  .flow-tab-conflict.is-resolving::after {
    animation: none;
  }
}

.flow-tab-close {
  width: 22px;
  height: 22px;
}

/* Numbers only: an inactive tab is its marks and its number (about 40–50px); × only while hovered
   (or holding focus), so it takes no room otherwise. The active tab keeps its name and ×. */
.flow-tab-button {
  user-select: none;
}

.flow-tab.is-compact {
  padding: 0 3px;
}

.flow-tab.is-compact .flow-tab-button {
  padding: 0 2px;
}

/* an inactive tab's number is a bordered chip — same width per digit count, centred, bright (not dimmed). */
.flow-tab.is-compact .flow-tab-no {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 30px;
  height: 20px;
  margin: 0;
  padding: 0 6px;
  border: 1px solid rgba(154, 181, 210, 0.16);
  border-radius: 5px;
  background: var(--fg2-btn, rgba(154, 181, 210, 0.07));
  color: #c6d5e6;
  font: 600 11px/1 system-ui, 'Segoe UI', sans-serif;
  font-variant-numeric: tabular-nums;
  letter-spacing: 0.2px;
  vertical-align: middle;
}

/* hovered: the chip turns blue instead of the tab taking a background. */
.flow-tab.is-compact:hover {
  background-color: transparent;
}

.flow-tab.is-compact:hover .flow-tab-no {
  border-color: color-mix(in srgb, var(--fg2-accent, #4ba3ff) 45%, transparent);
  background: color-mix(in srgb, var(--fg2-accent, #4ba3ff) 18%, transparent);
  color: var(--fg2-text);
}

.flow-tab.is-compact .flow-tab-archive,
.flow-tab.is-compact .flow-tab-run,
.flow-tab.is-compact .flow-tab-end,
.flow-tab.is-compact .flow-tab-conflict,
.flow-tab.is-compact .flow-tab-git,
.flow-tab.is-compact .flow-tab-terminal,
.flow-tab.is-compact .flow-tab-chat {
  margin-right: 4px;
}

/* a folded tab keeps × while it is the active tab, like any active tab. */
.flow-tab.is-compact:not(.is-active):not(:hover):not(:focus-within) .flow-tab-close {
  display: none;
}

/* inside a subflow the tab is wider by the subflow's name; the Flow's name keeps the room it has without it. */
.flow-tab.has-subflow {
  max-width: none;
}

.flow-tab.has-subflow .flow-tab-button {
  max-width: 190px;
  height: 26px;
  border-radius: 6px;
  color: var(--fg2-status-info-fg);
  line-height: 26px;
}

.flow-tab.has-subflow .flow-tab-button:hover {
  background: rgba(75, 163, 255, 0.14);
}

/* Cards dragged over the Flow's name: it takes them out to the main Canvas, or it does not. */
.flow-tab.has-subflow .flow-tab-button[data-drop-state='ok'] {
  outline: 2px solid #b5d143;
  outline-offset: -2px;
  background: rgba(181, 209, 67, 0.14);
}

.flow-tab.has-subflow .flow-tab-button[data-drop-state='no'] {
  outline: 2px solid #ff6478;
  outline-offset: -2px;
}

.flow-tab-subflow {
  display: flex;
  flex: none;
  align-items: center;
  gap: 4px;
  font-size: 12px;
  user-select: none;
}

.flow-tab-subflow-sep {
  color: var(--fg2-muted);
}

.flow-tab-subflow-name {
  max-width: 160px;
  height: 22px;
  padding: 0 8px;
  overflow: hidden;
  border-radius: 6px;
  background: color-mix(in srgb, #b5d143 16%, transparent);
  color: #fff;
  font-weight: 600;
  line-height: 22px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* the name a compact tab does not show stays in its accessible name (visually hidden, not display:none). */
.flow-tab-name-hidden {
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

/* FlowGate theme (theme.css): a mark's ring takes the background it lies on. */
:where(:root[data-flowgate-theme]) .flow-tab-conflict.is-resolving::after { border-color: color-mix(in srgb, var(--fg2-status-warning-fg) 28%, transparent); border-top-color: var(--fg2-status-warning-fg); }
:where(:root[data-flowgate-theme]) .flow-tab.is-active .flow-tab-git:not(.is-running)::after { border-color: var(--fg2-selected); }
:where(:root[data-flowgate-theme]) .flow-tab.is-compact .flow-tab-no { border-color: var(--fg2-line-strong); border-radius: 8px; color: var(--fg2-text-2); }
</style>
