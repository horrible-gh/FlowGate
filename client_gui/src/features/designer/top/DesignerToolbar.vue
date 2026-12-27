<template>
  <!-- Designer Toolbar: undo / redo, alignment / layout ▾, the two run
       buttons, fit / zoom out / zoom in, the zoom value and the layout density. No select / add
       node / connect modes and no standing stop button: the run button that was
       used turns into ■ Stop in place and the other one is disabled until the run stops
      . Sort / Layout ▾ is the same entry as the Edit menu's Sort / Layout… and emits
       the same command. `disabled` (no work target yet) keeps every tool
       on screen but dimmed and unavailable, as the confirmed initial-state design draws it.
       [선택] is back for multi-selection only (no add
       node / connect mode): a toggle whose ON / OFF (`selectMode`, the Center session's) shows on the
       button; it emits `edit.select-mode` and the Shell switches the mode.
       sort / placement ▾ opens a drop-down of the same commands as
       the Edit menu's Sort / Layout submenu — six Sort and two Distribute evenly of the selected cards, then Auto-layout —
       each unavailable while too few cards are selected (`targets`, the Menu Bar's). A choice, Escape or a
       press outside closes it.
       the zoom is one control — it shows the Canvas zoom (also one that is no
       preset, e.g. 115%) and chooses a preset; the zoom is never shown twice. The density radios set the
       step a card drag moves in.
       runPhase controls the run buttons; runBusy disables commands while pending.
       the entire status area beside the run buttons is removed — but for the line while an AI holds a card's
       question ("실행 중 · Q 답변 중").
       Run state and command handling remain unchanged. -->
  <!-- `is-condensed` — the tools do not fit the toolbar's width (All 150% in a 1600px window): icons only, the
       label kept as the accessible name and shown as the tooltip, narrower buttons and gaps. Whenever they fit, as before. -->
  <div
    ref="toolbarRoot"
    class="designer-toolbar"
    :class="{ 'is-unavailable': disabled, 'is-condensed': condensed }"
    :data-condensed="condensed ? 'true' : undefined"
    role="toolbar"
    :aria-label="t('gui.designer.top.toolbar_label')"
    :aria-disabled="disabled ? 'true' : undefined"
    data-test="designer-toolbar"
  >
    <div class="designer-tool-group" data-test="designer-tool-group">
      <button type="button" class="designer-tool" data-test="designer-tool" data-command="edit.undo" :disabled="disabled || !canUndo" :title="condensed ? t('gui.designer.top.tools.undo') : undefined" @click="emit('command', 'edit.undo')">
        <svg viewBox="0 0 20 20" aria-hidden="true"><path d="M7 5L3 9l4 4" /><path d="M3 9h9a5 5 0 0 1 0 10h-2" /></svg>
        <span>{{ t('gui.designer.top.tools.undo') }}</span>
      </button>
      <button type="button" class="designer-tool" data-test="designer-tool" data-command="edit.redo" :disabled="disabled || !canRedo" :title="condensed ? t('gui.designer.top.tools.redo') : undefined" @click="emit('command', 'edit.redo')">
        <svg viewBox="0 0 20 20" aria-hidden="true"><path d="M13 5l4 4-4 4" /><path d="M17 9H8a5 5 0 0 0 0 10h2" /></svg>
        <span>{{ t('gui.designer.top.tools.redo') }}</span>
      </button>
    </div>

    <div class="designer-tool-group" data-test="designer-tool-group">
      <button
        type="button"
        class="designer-tool"
        :class="{ 'is-on': selectMode && !disabled }"
        data-test="designer-tool"
        data-command="edit.select-mode"
        :disabled="disabled"
        :aria-pressed="selectMode && !disabled ? 'true' : 'false'"
        :title="t(selectMode && !disabled ? 'gui.designer.top.tools.select_mode_on' : 'gui.designer.top.tools.select_mode_off')"
        @click="emit('command', 'edit.select-mode')"
      >
        <svg viewBox="0 0 20 20" aria-hidden="true"><path d="M3 3h4M3 3v4M17 3h-4M17 3v4M3 17h4M3 17v-4" /><path d="M10 9l7 3-3 1.2-1.2 3z" /></svg>
        <span>{{ t('gui.designer.top.tools.select_mode') }}</span>
      </button>
      <div ref="arrangeRoot" class="designer-tool-menu">
        <button
          ref="arrangeButton"
          type="button"
          class="designer-tool"
          :class="{ 'is-open': arrangeOpen }"
          data-test="designer-tool"
          data-tool="arrange"
          aria-haspopup="menu"
          :aria-expanded="arrangeOpen ? 'true' : 'false'"
          :disabled="disabled"
          :title="condensed ? t('gui.designer.top.tools.arrange') : undefined"
          @click="toggleArrange"
          @keydown.esc="arrangeOpen = false"
        >
          <svg viewBox="0 0 20 20" aria-hidden="true"><path d="M3 4h14M3 8h9M3 12h14M3 16h9" /></svg>
          <span>{{ t('gui.designer.top.tools.arrange') }}</span>
        </button>
        <div
          v-if="arrangeOpen && !disabled"
          class="designer-tool-pop"
          role="menu"
          :aria-label="t('gui.designer.top.items.arrange')"
          :style="arrangeStyle"
          data-test="designer-arrange-menu"
          @keydown.esc="closeArrange(true)"
        >
          <template v-for="(group, groupIndex) in ARRANGE_MENU" :key="`arrange-${groupIndex}`">
            <div v-if="groupIndex > 0" class="designer-tool-pop-sep" role="separator" />
            <button
              v-for="command in group"
              :key="command"
              type="button"
              role="menuitem"
              class="designer-tool-pop-item"
              :disabled="!isMenuCommandEnabled(command, runPhase, targets)"
              data-test="designer-arrange-item"
              :data-arrange="command"
              @click="chooseArrange(command)"
            >
              {{ autoLayoutDirectionOf(command) ? t(`gui.designer.top.items.auto_layout_${autoLayoutDirectionOf(command)}`) : t(`gui.designer.top.arrange.${command.slice(5)}`) }}
            </button>
          </template>
        </div>
      </div>
    </div>

    <div class="designer-tool-group" data-test="designer-tool-group">
      <button
        v-for="run in runButtons"
        :key="run.key"
        type="button"
        class="designer-tool"
        :class="{ 'is-running': run.key === 'stopping' }"
        :disabled="disabled || !run.enabled || (runRefused && run.command !== 'run.stop')"
        :title="runRefused && run.command !== 'run.stop' && runRefusedReason ? runRefusedReason : condensed ? t(`gui.designer.top.tools.${run.label}`) : undefined"
        data-test="designer-tool-run"
        :data-run="run.key"
        :data-command="run.command"
        @click="emit('command', run.command)"
      >
        <svg v-if="run.icon === 'stop'" class="is-stop" viewBox="0 0 20 20" aria-hidden="true"><rect x="5" y="5" width="10" height="10" rx="1" /></svg>
        <svg v-else-if="run.icon === 'pause'" class="is-stop" viewBox="0 0 20 20" aria-hidden="true"><rect x="5" y="4.5" width="3.5" height="11" rx="0.8" /><rect x="11.5" y="4.5" width="3.5" height="11" rx="0.8" /></svg>
        <svg v-else-if="run.icon === 'next'" class="is-run" viewBox="0 0 20 20" aria-hidden="true"><path d="M6 4l9 6-9 6z" /></svg>
        <svg v-else class="is-run" viewBox="0 0 20 20" aria-hidden="true"><path d="M2 4l8 6-8 6zM10 4l8 6-8 6z" /></svg>
        <span>{{ t(`gui.designer.top.tools.${run.label}`) }}</span>
      </button>
      <!-- the one run band line kept beside the run buttons — "실행 중 · Q 답변 중" while an AI
           holds a card's question (`runBand.qaResponding`, the server's `qa_responding`; an idle run whose question an AI
           holds included: its buttons are then Pause / Stop, `runButtonPhase`), so the run reads as working and a locked
           Resume says why. Nothing in any other state (the
           0083 status area stays removed); its tooltip names the cards ("<card name> · Q Answer"). -->
      <span
        v-if="runBand?.qaResponding && !disabled"
        class="designer-run-qa"
        role="status"
        :title="qaBandTitle"
        data-test="designer-run-qa-band"
      ><i class="designer-run-qa-dot" aria-hidden="true" />{{ t('gui.designer.top.run_qa_responding') }}</span>
    </div>

    <div class="designer-tool-group" data-test="designer-tool-group">
      <button type="button" class="designer-tool is-compact" data-test="designer-tool" data-command="view.fit" :disabled="disabled" :title="condensed ? t('gui.designer.top.tools.zoom_fit') : undefined" @click="emit('command', 'view.fit')">
        <svg viewBox="0 0 20 20" aria-hidden="true"><path d="M3 7V3h4M13 3h4v4M17 13v4h-4M7 17H3v-4" /></svg>
        <span>{{ t('gui.designer.top.tools.zoom_fit') }}</span>
      </button>
      <button type="button" class="designer-tool is-compact" data-test="designer-tool" data-command="view.zoom-out" :disabled="disabled" :title="condensed ? t('gui.designer.top.tools.zoom_out') : undefined" @click="emit('command', 'view.zoom-out')">
        <svg viewBox="0 0 20 20" aria-hidden="true"><circle cx="10" cy="10" r="7" /><path d="M7 10h6" /></svg>
        <span>{{ t('gui.designer.top.tools.zoom_out') }}</span>
      </button>
      <button type="button" class="designer-tool is-compact" data-test="designer-tool" data-command="view.zoom-in" :disabled="disabled" :title="condensed ? t('gui.designer.top.tools.zoom_in') : undefined" @click="emit('command', 'view.zoom-in')">
        <svg viewBox="0 0 20 20" aria-hidden="true"><circle cx="10" cy="10" r="7" /><path d="M7 10h6M10 7v6" /></svg>
        <span>{{ t('gui.designer.top.tools.zoom_in') }}</span>
      </button>
      <button type="button" class="designer-tool is-compact" data-test="designer-tool" data-command="view.zoom-reset" :disabled="disabled" :title="condensed ? t('gui.designer.top.tools.zoom_reset') : undefined" @click="emit('command', 'view.zoom-reset')">
        <svg viewBox="0 0 20 20" aria-hidden="true"><path d="M4 10a6 6 0 1 0 2-4.5M4 3.5v3.5h3.5" /></svg>
        <span>{{ t('gui.designer.top.tools.zoom_reset') }}</span>
      </button>
      <select
        class="designer-tool-zoom"
        :value="String(zoom)"
        :disabled="disabled"
        :aria-label="t('gui.designer.top.tools.zoom_value')"
        :title="t('gui.designer.top.tools.zoom_preset')"
        data-test="designer-tool-zoom"
        :data-zoom="zoom"
        @change="chooseZoom"
      >
        <option v-for="percent in zoomOptions" :key="percent" :value="String(percent)" :selected="percent === zoom">{{ percent }}%</option>
      </select>
      <div class="designer-tool-density" role="radiogroup" :aria-label="t('gui.designer.top.tools.density')" :title="t('gui.designer.top.tools.density')" data-test="designer-tool-density">
        <button
          v-for="(level, index) in DESIGNER_DENSITIES"
          :key="level"
          type="button"
          role="radio"
          :class="{ 'is-on': density === level }"
          :aria-checked="density === level ? 'true' : 'false'"
          :aria-label="t(`gui.designer.top.densities.${level}`)"
          :title="t(`gui.designer.top.densities.${level}`)"
          :data-density="level"
          :disabled="disabled"
          @click="emit('update:density', level)"
        >
          <span v-if="level === 'free'" class="designer-density-free" aria-hidden="true" />
          <span v-else class="designer-density-dots" :style="{ gap: `${4 - index}px` }" aria-hidden="true"><i v-for="dot in 9" :key="dot" /></span>
        </button>
      </div>
    </div>
    <div class="designer-tool-group" data-test="designer-tool-group">
      <button type="button" class="designer-tool designer-tool-archive" data-test="designer-tool-archive"
        :disabled="disabled || !canArchive || archiveBusy" :title="archiveReason || t('gui.designer.archive.action')"
        @click="emit('archive')">
        <svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="3" width="18" height="5" rx="1" /><path d="M5 8v12h14V8M10 12h4" /></svg>
        <span>{{ t('gui.designer.archive.action') }}</span>
      </button>
    </div>
    <div class="designer-tool-group">
      <button type="button" class="designer-tool designer-tool-attachment" :class="{ 'has-window': flowAttachmentUi.currentOpen }"
        :disabled="disabled" :title="attachmentWords.toolbarHint" data-test="flow-attachments-open" @click="emit('command', 'view.attachments')">
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M21 11.4 12.4 20a5.2 5.2 0 0 1-7.3-7.3l9-9A3.5 3.5 0 1 1 19 8.6l-9.2 9.2a1.8 1.8 0 0 1-2.5-2.5l8.3-8.3" /></svg>
        <span>{{ attachmentWords.title }}</span>
        <i v-if="flowAttachmentUi.currentOpen" class="designer-tool-attachment-dot" aria-hidden="true" />
      </button>
      <!-- 0078: [터미널] right after [첨부파일], in the same group (no separator), the same shape. Not an admin or the
           system setting off (for admins too): not drawn at all, no gap; lit with a dot while the open
           Flow's terminal is open (floating or filling the Designer — then pressing it gives that terminal the keyboard). -->
      <button v-if="terminalState !== 'hidden'" type="button" class="designer-tool designer-tool-attachment designer-tool-terminal"
        :class="{ 'has-window': terminalState === 'on' }"
        :disabled="disabled" :title="terminalWords.title"
        data-test="flow-terminal-open" :data-state="terminalState" @click="openTerminal">
        <svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="4.5" width="18" height="15" rx="2" /><path d="M7 9.5l3 2.5-3 2.5M12.5 15H17" /></svg>
        <span>{{ terminalWords.title }}</span>
        <i v-if="terminalState === 'on'" class="designer-tool-attachment-dot" data-test="flow-terminal-dot" aria-hidden="true" />
      </button>
      <!-- [소스] (the Flow's source tree; once [파일]) right after [터미널], the same shape. Anyone's while a Flow is open (no admin rule); lit with a dot
           while the File tool is open (a window or a right Dock tab). -->
      <button type="button" class="designer-tool designer-tool-attachment designer-tool-files"
        :class="{ 'has-window': rightDockTools.fileOpen }"
        :disabled="disabled" :title="t('gui.designer.shell.tool_file_hint')"
        data-test="flow-files-open" :data-state="rightDockTools.fileOpen ? 'on' : 'off'" @click="openFiles">
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 6.5a1 1 0 0 1 1-1h5l2 2h9a1 1 0 0 1 1 1V18a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1z M7.5 12h9 M7.5 15.5h6" /></svg>
        <span>{{ t('gui.designer.shell.tool_file') }}</span>
        <i v-if="rightDockTools.fileOpen" class="designer-tool-attachment-dot" data-test="flow-files-dot" aria-hidden="true" />
      </button>
      <!-- [테스트] (the Flow's test cases) right after [소스], the same shape; lit with a dot while its window is open. Pressed again it closes. -->
      <button type="button" class="designer-tool designer-tool-attachment" :class="{ 'has-window': testCasesOpen }"
        :disabled="disabled || testCasesBusy" :title="t('gui.designer.shell.tool_test_hint')"
        data-test="flow-test-cases-open" :data-state="testCasesOpen ? 'on' : 'off'" @click="emit('command', 'view.test-cases')">
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 3.5h16v17H4z M7.2 9l1.4 1.4L11 7.8 M13.5 9h3.5 M7.2 15.5l1.4 1.4L11 14.3 M13.5 15.5h3.5" /></svg>
        <span>{{ t('gui.designer.shell.tool_test') }}</span>
        <i v-if="testCasesOpen" class="designer-tool-attachment-dot" data-test="flow-test-cases-dot" aria-hidden="true" />
      </button>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, onUpdated, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { words } from '@/features/flowAttachments/words'
import { flowAttachmentUi } from '@/features/flowAttachments/state'
import { words as terminalWordSets } from '../flowTerminal/words'
import { flowTerminalUi, terminalButtonState } from '../flowTerminal/state'
import { rightDockTools } from '../shell/rightDockTools'
import { uiZoom, zoomOf } from '@/core/display/fontScale'
import { designerHidden } from '@/core/overlay/panes'
import {
  ALL_MENU_TARGETS,
  DESIGNER_LAYOUT_GROUPS,
  DESIGNER_DENSITIES,
  autoLayoutDirectionOf,
  isMenuCommandEnabled,
  type DesignerDensity,
  type DesignerMenuTargets,
  type DesignerRunBand,
  type DesignerRunPhase,
  type DesignerTopCommand,
} from './designerTop'

const props = withDefaults(
  defineProps<{
    /** the open Flow's run phase (which two run buttons show). */
    runPhase: DesignerRunPhase
    density: DesignerDensity
    /** The Canvas zoom, in percent: what the zoom control shows. */
    zoom: number
    /** True while the Designer has no work target: every tool is unavailable. */
    disabled?: boolean
    /** the open Flow's edited structure can be checked now. */
    canValidate?: boolean
    canArchive?: boolean
    archiveBusy?: boolean
    archiveReason?: string
    /** the open Flow's structure edits can be undone / redone (Edit menu follows the same). */
    canUndo?: boolean
    canRedo?: boolean
    /** the [선택] mode is on. */
    selectMode?: boolean
    /** what the alignment / layout ▾ commands act on (the Menu Bar's targets). */
    targets?: DesignerMenuTargets
    /** The open Flow's run band; the toolbar draws only its Q-answer line (`qaResponding`), no other status area. */
    runBand?: DesignerRunBand | null
    /** The open Flow's test case window is open. */
    testCasesOpen?: boolean
    /** That window is saving a case: its button is off until it is done. */
    testCasesBusy?: boolean
    /** The server refused this person `project.run` here: the run buttons (not ■ Stop) are off. */
    runRefused?: boolean
    /** Why (one sentence from the server's refusal), shown as the run buttons' tooltip. */
    runRefusedReason?: string
  }>(),
  { disabled: false, canValidate: false, canUndo: true, canRedo: true, selectMode: false, targets: () => ALL_MENU_TARGETS, runBand: null, runRefused: false, runRefusedReason: '' },
)

const emit = defineEmits<{
  archive: []
  command: [command: DesignerTopCommand]
  'update:density': [density: DesignerDensity]
  /** A zoom preset was chosen, in percent. */
  'update:zoom': [percent: number]
}>()

/** Zoom presets, in percent; the current value joins the list while it is none of them. */
const ZOOM_PRESETS: readonly number[] = [25, 50, 75, 100, 150, 200]
const zoomOptions = computed(() =>
  ZOOM_PRESETS.includes(props.zoom) ? ZOOM_PRESETS : [...ZOOM_PRESETS, props.zoom].sort((a, b) => a - b),
)

// a chosen preset goes to the Canvas; the control then shows the zoom the Canvas
// reports back (`zoom`), so it never keeps showing a choice the Canvas did not take.
function chooseZoom(event: Event) {
  const select = event.target as HTMLSelectElement
  emit('update:zoom', Number(select.value))
  void nextTick(() => {
    select.value = String(props.zoom)
  })
}

const { t, locale } = useI18n()
const attachmentWords = computed(() => words[locale.value as keyof typeof words] ?? words.en)
const terminalWords = computed(() => terminalWordSets[locale.value as keyof typeof terminalWordSets] ?? terminalWordSets.en)
// 0078: decided by GET /terminal/status of the open Flow (the terminal Host keeps it in flowTerminalUi).
const terminalState = computed(() => terminalButtonState(flowTerminalUi.status, flowTerminalUi.currentOpen))
function openTerminal() {
  if (props.disabled || terminalState.value === 'hidden') return
  emit('command', 'view.terminal')
}
// the File tool (rightDockTools); the Shell opens it, or brings it forward when it is already open.
function openFiles() {
  if (props.disabled) return
  emit('command', 'view.files')
}

// the Q-answer line's tooltip — the cards an AI answers for, else the line itself.
const qaBandTitle = computed(() => {
  const labels = props.runBand?.qaLabels ?? []
  return labels.length ? t('gui.designer.top.run_qa_responders', { cards: labels.join(', ') }) : t('gui.designer.top.run_qa_responding')
})

// Keep Pause visible but disabled while stopping; hide it once execution returns to idle.
type RunIcon = 'next' | 'all' | 'pause' | 'stop'
interface RunButton {
  readonly key: string
  readonly command: DesignerTopCommand
  readonly label: string
  readonly icon: RunIcon
}

const RUN_BUTTONS: Readonly<Record<DesignerRunPhase, readonly RunButton[]>> = {
  idle: [
    { key: 'next', command: 'run.next', label: 'run_next', icon: 'next' },
    { key: 'all', command: 'run.all', label: 'run_all', icon: 'all' },
  ],
  running: [
    { key: 'pause', command: 'run.pause', label: 'pause', icon: 'pause' },
    { key: 'stop', command: 'run.stop', label: 'stop', icon: 'stop' },
  ],
  paused: [
    { key: 'resume', command: 'run.resume', label: 'resume', icon: 'next' },
    { key: 'stop', command: 'run.stop', label: 'stop', icon: 'stop' },
  ],
  // an accepted Stop is progress, not a failed request.
  stopping: [
    { key: 'pause', command: 'run.pause', label: 'pause', icon: 'pause' },
    { key: 'stopping', command: 'run.stop', label: 'stopping', icon: 'stop' },
  ],
}

const runButtons = computed(() =>
  RUN_BUTTONS[props.runPhase].map((run) => ({
    ...run,
    label: run.command !== 'run.stop' ? run.label
      : props.targets.runStopping ? 'stopping'
      : props.targets.runStopRetry ? 'stop_retry' : run.label,
    enabled: isMenuCommandEnabled(run.command, props.runPhase, props.targets),
  })),
)

// alignment / layout ▾ — the Edit menu's alignment / layout commands, then auto-layout. The drop-down
// is placed under its button in the viewport (fixed), so the Toolbar's own scrolling never clips it.
// auto-layout is Horizontal auto-layout / Vertical auto-layout, one group after a separator.
const ARRANGE_MENU = DESIGNER_LAYOUT_GROUPS
const arrangeOpen = ref(false)
const arrangeRoot = ref<HTMLElement | null>(null)
const arrangeButton = ref<HTMLButtonElement | null>(null)
const arrangeStyle = ref<Record<string, string>>({})

function toggleArrange() {
  if (arrangeOpen.value) {
    arrangeOpen.value = false
    return
  }
  placeArrange()
  arrangeOpen.value = true
}

// Puts the drop-down under its button. Also while it is open, whenever the button may have moved — the toolbar
// switching between its full and condensed layouts, its width, tools or All changing (fitToolbar), the toolbar being
// scrolled. The style is only replaced when the place changed, so a re-render that calls this again settles.
function placeArrange(): void {
  const button = arrangeButton.value
  const rect = button?.getBoundingClientRect()
  // the drop-down is fixed inside the Designer, which the All font size zooms — viewport px / that zoom.
  const zoom = zoomOf(button)
  const next: Record<string, string> = rect ? { top: `${Math.round((rect.bottom + 4) / zoom)}px`, left: `${Math.round(rect.left / zoom)}px` } : {}
  const current = arrangeStyle.value
  if (next.top !== current.top || next.left !== current.left) arrangeStyle.value = next
}

function closeArrange(refocus = false) {
  arrangeOpen.value = false
  if (refocus) arrangeButton.value?.focus()
}

function chooseArrange(command: DesignerTopCommand) {
  closeArrange()
  emit('command', command)
}

function onDocumentPointerDown(event: Event) {
  if (arrangeOpen.value && !designerHidden() && arrangeRoot.value && !arrangeRoot.value.contains(event.target as Node)) closeArrange()
}

onMounted(() => document.addEventListener('pointerdown', onDocumentPointerDown))
onBeforeUnmount(() => document.removeEventListener('pointerdown', onDocumentPointerDown))

// the tool groups never shrink (`flex: none`), so at All 150% in a 1600px window (about 1067 CSS px) they ran past
// the toolbar's right edge — [터미널] cut off, a sideways scrollbar. When they do not fit, the toolbar is drawn condensed
// (`is-condensed`, styles below) instead. Whether they fit is always measured on the full layout, so the toolbar looks as
// it did whenever it fits, and goes back to the full layout as soon as the room is there again.
const toolbarRoot = ref<HTMLElement | null>(null)
const condensed = ref(false)

function fitToolbar(): void {
  const bar = toolbarRoot.value
  if (!bar) return
  // The full layout is measured with the condensed class off for one synchronous layout — it is put back before
  // anything is painted, and the class list ends as Vue's binding left it. Any overflow counts: scrollWidth beyond
  // clientWidth by even 1px is a toolbar that scrolls sideways in the full layout (no tolerance for rounding).
  const wasCondensed = bar.classList.contains('is-condensed')
  if (wasCondensed) bar.classList.remove('is-condensed')
  const overflows = bar.scrollWidth > bar.clientWidth
  if (wasCondensed) bar.classList.add('is-condensed')
  if (condensed.value !== overflows) condensed.value = overflows
  // An open Sort / Layout drop-down follows its button. When the layout switches here, the re-render that follows calls
  // this again (onUpdated) and places it on the new layout.
  if (arrangeOpen.value) placeArrange()
}

function onToolbarScroll(): void {
  if (arrangeOpen.value) placeArrange()
}

// Measured again when the toolbar's width changes (window), when its tools change (run phase, Q-answer line, [터미널],
// language — every re-render) and when All changes (the zoom may leave the width on screen as it was, which a
// ResizeObserver need not report, while the toolbar's own px change).
let toolbarObserver: ResizeObserver | null = null
onMounted(() => {
  fitToolbar()
  if (typeof ResizeObserver !== 'undefined' && toolbarRoot.value) {
    toolbarObserver = new ResizeObserver(() => fitToolbar())
    toolbarObserver.observe(toolbarRoot.value)
  }
  toolbarRoot.value?.addEventListener('scroll', onToolbarScroll, { passive: true })
})
onUpdated(fitToolbar)
watch(uiZoom, fitToolbar, { flush: 'post' })
onBeforeUnmount(() => {
  toolbarObserver?.disconnect?.()
  toolbarObserver = null
  toolbarRoot.value?.removeEventListener('scroll', onToolbarScroll)
})
</script>

<style scoped>
.designer-toolbar {
  display: flex;
  align-items: stretch;
  gap: 8px;
  height: 100%;
  min-width: 0;
  padding: 7px 14px;
  overflow-x: auto;
  overflow-y: hidden;
  box-sizing: border-box;
  border-bottom: 1px solid var(--fg2-line);
  background: var(--fg2-bar, #0d1b2e);
}

.designer-tool-group {
  display: flex;
  flex: none;
  align-items: center;
  gap: 4px;
  padding-right: 10px;
  border-right: 1px solid var(--fg2-line);
}

.designer-tool-group:last-child {
  border-right: 0;
}

.designer-tool {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 4px;
  min-width: 56px;
  height: 50px;
  padding: 0 6px;
  border: 1px solid transparent;
  border-radius: 6px;
  background: transparent;
  color: #aebfd2;
  font: inherit;
  font-size: 11px;
  white-space: nowrap;
  cursor: pointer;
}

.designer-tool.is-compact {
  min-width: 46px;
}

/* "실행 중 · Q 답변 중" beside the run buttons — the running (info) colour with a pulsing dot. */
.designer-run-qa {
  display: inline-flex;
  flex: none;
  align-items: center;
  gap: 6px;
  height: 26px;
  margin-left: 4px;
  padding: 0 10px;
  border: 1px solid color-mix(in srgb, var(--fg2-accent, #4ba3ff) 45%, transparent);
  border-radius: 13px;
  background: var(--fg2-status-info-bg);
  color: var(--fg2-status-info-fg);
  font-size: 11.5px;
  font-weight: 700;
  white-space: nowrap;
}

.designer-run-qa-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: currentColor;
  animation: designer-run-qa-pulse 1.4s ease-in-out infinite;
}

@keyframes designer-run-qa-pulse {
  50% { opacity: 0.35; }
}

@media (prefers-reduced-motion: reduce) {
  .designer-run-qa-dot { animation: none; }
}

.designer-tool svg {
  width: 19px;
  height: 19px;
  fill: none;
  stroke: currentColor;
  stroke-width: 1.6;
  stroke-linecap: round;
  stroke-linejoin: round;
}

.designer-tool-archive {
  box-sizing: border-box;
  width: 60px;
  min-width: 60px;
  height: 46px;
  border: 0;
  border-radius: 5px;
  color: #a4bed9;
  font-size: 10px;
  line-height: 12px;
  padding: 2px 0 0;
}

.designer-tool-archive svg {
  display: block;
  width: 20px;
  height: 20px;
  stroke-width: 1.7;
}

.designer-tool.designer-tool-archive:hover:not(:disabled) {
  background: var(--fg2-hover, #1d344f);
  color: #dceaff;
}

.designer-tool svg.is-run {
  fill: #2bddad;
  stroke: #2bddad;
}

.designer-tool svg.is-stop {
  fill: currentColor;
}

.designer-tool:hover:not(:disabled),
.designer-tool.is-running {
  border-color: var(--fg2-selected, #244a79);
  background: var(--fg2-selected, #173157);
  color: #fff;
}

/* alignment / layout ▾ and its drop-down (fixed under the button, over the work area). */
.designer-tool-menu {
  display: flex;
}

.designer-tool.is-open {
  border-color: var(--fg2-selected, #244a79);
  background: var(--fg2-selected, #173157);
  color: #fff;
}

.designer-tool-pop {
  position: fixed;
  z-index: 30;
  min-width: 190px;
  padding: 6px;
  box-sizing: border-box;
  border: 1px solid var(--fg2-field-line, #31516f);
  border-radius: 8px;
  background: #0c1a2b;
  box-shadow: 0 14px 34px rgba(0, 0, 0, 0.6);
}

.designer-tool-pop-item {
  display: flex;
  align-items: center;
  width: 100%;
  height: 30px;
  padding: 0 10px;
  border: 0;
  border-radius: 5px;
  background: transparent;
  color: #b9c9d9;
  font: inherit;
  font-size: 12px;
  text-align: left;
  white-space: nowrap;
  cursor: pointer;
}

.designer-tool-pop-item:hover:not(:disabled),
.designer-tool-pop-item:focus-visible {
  outline: 0;
  background: var(--fg2-hover, #15304d);
  color: #fff;
}

.designer-tool-pop-item:disabled {
  color: #50677e;
  cursor: default;
  opacity: 0.72;
}

.designer-tool-pop-sep {
  height: 1px;
  margin: 5px 3px;
  background: #20364e;
}

/* attachments (final mockup .tool-attachment) — blue clip; lit while the open Flow's window is open. */
.designer-tool-attachment {
  position: relative;
  color: #d8ebfa;
}

.designer-tool-attachment svg {
  stroke: var(--fg2-accent, #58bcff);
}

.designer-tool-attachment.has-window,
.designer-tool-attachment.has-window:hover:not(:disabled) {
  border-color: var(--fg2-selected, #3979b2);
  background: var(--fg2-selected, #153551);
}

.designer-tool-attachment-dot {
  position: absolute;
  top: 2px;
  right: 4px;
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: #39cfbd;
  box-shadow: 0 0 0 2px var(--fg2-bar, #102239);
}

/* [선택] ON stays lit until it is turned off. */
.designer-tool.is-on,
.designer-tool.is-on:hover:not(:disabled) {
  border-color: var(--fg2-selected, #58a6ff);
  background: var(--fg2-selected, #18437b);
  color: #fff;
}

.designer-tool.is-on svg {
  stroke: var(--fg2-accent, #58a6ff);
}

.designer-tool:disabled {
  cursor: not-allowed;
  opacity: var(--fg2-control-disabled-opacity-strong);
}

.designer-tool:focus-visible,
.designer-tool-density button:focus-visible {
  outline: 2px solid var(--fg2-focus);
  outline-offset: 1px;
}

/* No work target (confirmed design v7): the whole band dims once; the buttons inside
   do not dim a second time. */
.designer-toolbar.is-unavailable > .designer-tool-group {
  opacity: 0.38;
  filter: saturate(0.45);
  user-select: none;
}

.designer-toolbar.is-unavailable .designer-tool:disabled {
  opacity: 1;
  color: #66788d;
  cursor: default;
}

.designer-toolbar.is-unavailable .designer-tool svg.is-run {
  fill: #66788d;
  stroke: #66788d;
}

.designer-toolbar.is-unavailable .designer-tool-density button {
  cursor: default;
}

/* the one zoom control — the current zoom in a box, presets on opening it. */
.designer-tool-zoom {
  height: 36px;
  margin: auto 2px;
  padding: 0 6px 0 10px;
  box-sizing: border-box;
  border: 1px solid var(--fg2-field-line, var(--fg2-line-strong));
  border-radius: 6px;
  background: var(--fg2-field, #102139);
  color: var(--fg2-text);
  font: inherit;
  font-size: 12px;
  font-variant-numeric: tabular-nums;
  cursor: pointer;
}

.designer-tool-zoom option {
  background: var(--fg2-field, #0c1a2b);
  color: var(--fg2-text);
}

.designer-tool-zoom:hover:not(:disabled) {
  border-color: var(--fg2-field-line, #244a79);
  background: var(--fg2-hover, #173157);
}

.designer-tool-zoom:focus-visible {
  outline: 2px solid var(--fg2-focus);
  outline-offset: 1px;
}

.designer-tool-zoom:disabled {
  cursor: default;
}

.designer-tool-density {
  display: flex;
  height: 36px;
  margin: auto 0;
  overflow: hidden;
  box-sizing: border-box;
  border: 1px solid var(--fg2-field-line, var(--fg2-line-strong));
  border-radius: 6px;
}

.designer-tool-density button {
  display: grid;
  place-items: center;
  width: 39px;
  border: 0;
  border-right: 1px solid var(--fg2-line);
  background: var(--fg2-btn, #0f2036);
  color: #7e99b6;
  cursor: pointer;
}

.designer-tool-density button:last-child {
  border-right: 0;
}

.designer-tool-density button:hover:not(:disabled),
.designer-tool-density button.is-on {
  background: var(--fg2-selected, #18437b);
  color: var(--fg2-accent, #58a6ff);
}

.designer-density-dots {
  display: grid;
  grid-template-columns: repeat(3, 3px);
}

.designer-density-dots i {
  width: 3px;
  height: 3px;
  border-radius: 50%;
  background: currentColor;
}

.designer-density-free {
  display: block;
  width: 15px;
  height: 15px;
  box-sizing: border-box;
  border: 1.5px solid currentColor;
  border-radius: 3px;
}

/* the tools do not fit the toolbar's width — icons only, narrower buttons, gaps and density radios. The label
   stays in the button as its accessible name (only taken out of sight) and is the tooltip (`title`). Same heights, so
   the band and the drop-downs under the buttons stay where they are. */
.designer-toolbar.is-condensed {
  gap: 4px;
  padding-right: 8px;
  padding-left: 8px;
}

.designer-toolbar.is-condensed .designer-tool-group {
  gap: 2px;
  padding-right: 4px;
}

.designer-toolbar.is-condensed .designer-tool {
  position: relative;
  width: auto;
  min-width: 36px;
  padding: 0 4px;
}

.designer-toolbar.is-condensed .designer-tool > span {
  position: absolute;
  width: 1px;
  height: 1px;
  margin: -1px;
  padding: 0;
  overflow: hidden;
  clip: rect(0 0 0 0);
  clip-path: inset(50%);
  border: 0;
  white-space: nowrap;
}

.designer-toolbar.is-condensed .designer-tool-density button {
  width: 32px;
}

/* FlowGate theme (theme.css): its sizes, corners and the colours whose names every theme has. A pressed button has the
   selected background, one under the pointer the hover background; neither has a frame. */
:where(:root[data-flowgate-theme]) .designer-tool { border-radius: 8px; color: var(--fg2-text-2); }
:where(:root[data-flowgate-theme]) .designer-tool:hover:not(:disabled):not(:where(.is-running, .is-open, .has-window)) { border-color: transparent; background: var(--fg2-hover); }
:where(:root[data-flowgate-theme]) .designer-tool.is-running,
:where(:root[data-flowgate-theme]) .designer-tool.is-open,
:where(:root[data-flowgate-theme]) .designer-tool.is-on { color: var(--fg2-text); }
:where(:root[data-flowgate-theme]) .designer-run-qa { font-size: 11px; }
:where(:root[data-flowgate-theme]) .designer-tool-archive { font-size: 11px; }
:where(:root[data-flowgate-theme]) .designer-tool svg.is-run { fill: var(--fg2-status-success-fg); stroke: var(--fg2-status-success-fg); }
:where(:root[data-flowgate-theme]) .designer-tool-pop { border-radius: 12px; background: var(--fg2-panel); }
:where(:root[data-flowgate-theme]) .designer-tool-pop-item { border-radius: 8px; color: var(--fg2-text-2); }
:where(:root[data-flowgate-theme]) .designer-tool-pop-item:hover:not(:disabled),
:where(:root[data-flowgate-theme]) .designer-tool-pop-item:focus-visible { color: var(--fg2-text); }
:where(:root[data-flowgate-theme]) .designer-tool-pop-item:disabled { color: var(--fg2-muted); }
:where(:root[data-flowgate-theme]) .designer-tool-pop-sep { background: var(--fg2-line-strong); }
:where(:root[data-flowgate-theme]) .designer-tool-attachment-dot { background: var(--fg2-status-success-fg); }
:where(:root[data-flowgate-theme]) .designer-toolbar.is-unavailable .designer-tool:disabled { color: var(--fg2-muted); }
:where(:root[data-flowgate-theme]) .designer-toolbar.is-unavailable .designer-tool svg.is-run { fill: var(--fg2-muted); stroke: var(--fg2-muted); }
:where(:root[data-flowgate-theme]) .designer-tool-zoom,
:where(:root[data-flowgate-theme]) .designer-tool-density { border-radius: 8px; }
:where(:root[data-flowgate-theme]) .designer-tool-density button { color: var(--fg2-muted); }
:where(:root[data-flowgate-theme]) .designer-tool-density button:hover:not(:disabled):not(:where(.is-on)) { background: var(--fg2-hover); color: var(--fg2-text); }
</style>
