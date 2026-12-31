<template>
  <div ref="root" class="designer-taskbar" :class="{ 'is-compact': compact, 'tabs-icon-only': tabsIconOnly, 'has-mobile': !!mobileLabel, 'is-waiting': !drawnModelessStyle }" :data-taskbar-style="drawnModelessStyle" data-test="designer-taskbar" :aria-label="t('gui.taskbar.label')">
    <div class="taskbar-group">
    <button ref="menuTrigger" class="taskbar-item menu-trigger" type="button" :aria-expanded="popup === 'menu'" aria-haspopup="menu" :aria-label="t('gui.taskbar.menu')" :title="iconOnly || compact ? undefined : t('gui.taskbar.menu')" v-on="iconOnly || compact ? tipFor(t('gui.taskbar.menu')) : {}" @click="toggle('menu')"><svg v-if="modelessStyle === 'modern'" class="node-menu-mark" viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="9" width="6" height="6" rx="1.5"/><rect x="15" y="3" width="6" height="6" rx="1.5"/><rect x="15" y="15" width="6" height="6" rx="1.5"/><path d="M9 12h3m0 0V6h3m-3 6v6h3"/></svg><svg v-else viewBox="0 0 24 24" aria-hidden="true"><path :d="modelessStyle === 'flowgate' ? MENU_LINES_ICON : MENU_ICON" /></svg><span class="item-label">{{ t('gui.taskbar.menu') }}</span></button>
    <span v-if="modelessStyle === 'flowgate'" class="taskbar-separator" aria-hidden="true" />
    <!-- Pinned buttons: icon-only in every style, the name shows at once above the button on hover or focus. -->
    <button v-for="pin in pins" :key="pin.key" type="button" class="taskbar-item pin-item" :class="{ 'is-on': pin.on }" data-test="taskbar-pin" :data-pin="pin.key" :aria-label="pin.label" :aria-disabled="pin.disabled ? 'true' : undefined" v-on="tipFor(pin.label)" @click="pressPin(pin)"><svg class="item-glyph" viewBox="0 0 24 24" aria-hidden="true"><path :d="PIN_ICONS[pin.key]" /></svg><i v-if="pin.on" class="pin-dot" aria-hidden="true" /></button>
    <!-- The workspace tabs, in opening order; every one but the Designer closes with ×. -->
    <template v-if="tabsShown">
      <span class="taskbar-separator pins-separator" aria-hidden="true" />
      <span v-for="tab in tabItems" :key="tab.key" class="tab-slot" :class="{ 'is-closable': tab.closable }" data-pane-switch>
        <button type="button" class="taskbar-item tab-item" :class="{ 'is-current': tab.current }" data-test="taskbar-tab" :data-tab="tab.key" :aria-pressed="tab.current" :aria-label="tab.label" :title="tabsIconOnly ? undefined : tab.label" v-on="tabsIconOnly ? tipFor(tab.label) : {}" @click="pressTab(tab.key)"><span class="item-icon"><svg class="item-glyph" viewBox="0 0 24 24" aria-hidden="true"><path :d="tab.icon" /></svg><em v-if="tab.count" class="tab-count">{{ tab.count }}</em><u v-if="tab.dirty" class="tab-dirty" aria-hidden="true" /></span><span class="item-text"><b>{{ tab.label }}</b></span></button>
        <button v-if="tab.closable" type="button" class="tab-close" data-test="taskbar-tab-close" :data-tab="tab.key" :aria-label="t('gui.taskbar.close_tab', { name: tab.label })" @click="closeTab(tab.key)"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12 M18 6L6 18" /></svg></button>
      </span>
    </template>
    <span v-if="minimized.length" class="taskbar-separator" role="separator" />
    <button v-for="entry in visible" :key="entry.id" type="button" class="taskbar-item minimized-item" :data-kind="kindOf(entry)" :style="{ '--kind-color': entry.color }" :aria-label="entry.title" :title="iconOnly ? undefined : entry.title" v-on="iconOnly ? tipFor(entry.title) : {}" @click="restore(entry)"><span class="item-icon"><svg class="item-glyph" viewBox="0 0 24 24" aria-hidden="true"><path :d="KIND_ICONS[kindOf(entry)]" /></svg><em v-if="badges.get(entry.id)" class="item-badge" data-test="taskbar-badge" aria-hidden="true">{{ badges.get(entry.id) }}</em></span><span class="item-text"><b>{{ entry.title }}</b></span></button>
    <button v-if="overflow.length" ref="overflowTrigger" type="button" class="taskbar-item overflow-trigger" :aria-expanded="popup === 'overflow'" aria-haspopup="menu" :aria-label="t('gui.taskbar.more', { count: overflow.length })" @click="toggle('overflow')">▾ +{{ overflow.length }}</button>
    </div>
    <!-- Outside the group: on a narrow bar the group scrolls sideways and this button keeps its place. -->
    <button v-if="mobileLabel" type="button" class="taskbar-item pin-item mobile-item" data-test="view-mobile" :aria-label="mobileLabel" v-on="tipFor(mobileLabel)" @click="pressMobile"><svg class="item-glyph" viewBox="0 0 24 24" aria-hidden="true"><path d="M7 3h10v18H7z M11 18h2" /></svg></button>
    <!-- Dock: the [Menu] blurs (or, without transparency, dims) the whole page above the dock; pressing it closes the menu.
         The blur fades in and out. -->
    <Transition name="dock-fade"><div v-if="dockGrid" class="dock-backdrop" :class="{ 'is-lite': liteBackdrop }" data-test="dock-backdrop" aria-hidden="true" @pointerdown="close()" /></Transition>
    <span v-if="tip && !popup" ref="tipEl" class="taskbar-tip" role="tooltip" data-test="taskbar-tip" :style="{ left: `${tip.left}px` }">{{ tip.text }}</span>
    <!-- Dock: the panel grows in from small and its icons rise one after another; it shrinks away on close. -->
    <Transition :name="modelessStyle === 'dock' ? 'dock-pop' : 'taskbar-pop-none'">
    <div v-if="popup" ref="popupRoot" role="menu" class="taskbar-popup" :class="{ 'menu-list': popup === 'menu' && modelessStyle === 'flowgate', 'start-box': popup === 'menu' && modelessStyle === 'modern', 'start-classic': popup === 'menu' && modelessStyle === 'classic', 'dock-grid': dockGrid, 'overflow-list': popup === 'overflow' }" :aria-label="dockGrid ? t('gui.taskbar.menu') : undefined" @keydown="menuKey">
      <template v-if="dockGrid">
        <!-- Dock: icons straight on the blurred page in a fixed five-column grid; each group starts a new row under its small name. -->
        <div class="dock-grid-tiles">
          <template v-for="group in menuGroups" :key="group.key">
            <div class="dock-grid-label">{{ group.name }}</div>
            <div class="dock-grid-row" role="group" :aria-label="group.name">
              <button v-for="item in group.items" :key="item.key" v-bind="itemAttrs(item)" class="dock-tile"><span class="dock-tile-icon" aria-hidden="true"><svg class="menu-glyph" viewBox="0 0 24 24"><path :d="item.icon" /></svg></span><span class="dock-tile-name">{{ item.name }}</span><i v-if="item.state !== 'closed'" class="menu-card-dot" data-test="menu-card-dot" aria-hidden="true" /></button>
            </div>
          </template>
          <div class="dock-grid-row dock-help">
            <button v-bind="itemAttrs(helpItem)" class="dock-tile"><span class="dock-tile-icon" aria-hidden="true"><svg class="menu-glyph" viewBox="0 0 24 24"><path :d="helpItem.icon" /></svg></span><span class="dock-tile-name">{{ helpItem.name }}<svg class="menu-ext" viewBox="0 0 24 24" aria-hidden="true"><path :d="NEW_TAB_ICON" /></svg></span></button>
          </div>
        </div>
      </template>
      <template v-else-if="popup === 'menu' && modelessStyle === 'modern'">
        <template v-for="group in menuGroups" :key="group.key">
          <div class="start-group-label">{{ group.name }}</div>
          <div class="start-group-row" role="group" :aria-label="group.name">
            <button v-for="item in group.items" :key="item.key" v-bind="itemAttrs(item)" class="start-tile"><span class="start-tile-icon" aria-hidden="true"><svg class="menu-glyph" viewBox="0 0 24 24"><path :d="item.icon" /></svg></span><span class="start-tile-name">{{ item.name }}</span><i v-if="item.state !== 'closed'" class="menu-card-dot" data-test="menu-card-dot" aria-hidden="true" /></button>
          </div>
        </template>
        <div class="start-foot">
          <button v-bind="itemAttrs(helpItem)" class="start-help"><span class="start-tile-icon" aria-hidden="true"><svg class="menu-glyph" viewBox="0 0 24 24"><path :d="helpItem.icon" /></svg></span><span class="start-tile-name">{{ helpItem.name }}</span><svg class="menu-ext" viewBox="0 0 24 24" aria-hidden="true"><path :d="NEW_TAB_ICON" /></svg></button>
        </div>
      </template>
      <template v-else-if="popup === 'menu' && modelessStyle === 'classic'">
        <!-- A two-level menu: the user's name on top, then one "group ▸" line per group; pointing at or pressing a line
             opens that group's items in a sub-menu beside it. -->
        <div v-if="user" class="start-classic-side"><span class="classic-avatar" aria-hidden="true">{{ user.username.charAt(0).toUpperCase() }}</span><b>{{ user.username }}</b></div>
        <div class="start-classic-list">
          <button v-for="group in menuGroups" :key="group.key" :ref="(el) => setGroupRef(group.key, el)" type="button" role="menuitem" class="classic-group" :class="{ active: classicGroup === group.key }" :style="{ '--card-color': group.color }" aria-haspopup="menu" :aria-expanded="classicGroup === group.key" :data-group="group.key" @pointerenter="hoverGroup(group.key)" @pointerleave="cancelHover" @click="openGroup(group.key)"><span class="classic-group-icon" aria-hidden="true"><svg class="menu-glyph" viewBox="0 0 24 24"><path :d="group.icon" /></svg></span><b>{{ group.name }}</b><i v-if="group.items.some(item => item.state !== 'closed')" class="menu-card-dot" data-test="menu-card-dot" aria-hidden="true" /><span class="classic-group-arrow" aria-hidden="true">▸</span></button>
          <div class="classic-rule" role="separator" />
          <button :ref="(el) => setGroupRef(helpItem.key, el)" v-bind="itemAttrs(helpItem)" class="classic-group classic-help" @pointerenter="hoverHelp" @pointerleave="cancelHover"><span class="classic-group-icon" aria-hidden="true"><svg class="menu-glyph" viewBox="0 0 24 24"><path :d="helpItem.icon" /></svg></span><b>{{ helpItem.name }}</b><svg class="menu-ext" viewBox="0 0 24 24" aria-hidden="true"><path :d="NEW_TAB_ICON" /></svg></button>
        </div>
        <div v-if="classicSub" ref="classicSubRoot" class="start-classic-sub" role="menu" :aria-label="classicSub.name" :data-group="classicSub.key" :style="classicSubPos" @pointerenter="cancelHover">
          <button v-for="item in classicSub.items" :key="item.key" v-bind="itemAttrs(item)" class="classic-card"><span class="classic-card-icon" aria-hidden="true"><svg class="menu-glyph" viewBox="0 0 24 24"><path :d="item.icon" /></svg></span><b class="classic-card-name">{{ item.name }}</b><i v-if="item.state !== 'closed'" class="menu-card-dot" data-test="menu-card-dot" aria-hidden="true" /></button>
        </div>
      </template>
      <template v-else-if="popup === 'menu'">
        <template v-for="(group, index) in menuGroups" :key="group.key">
          <div v-if="index" class="menu-separator" role="separator" />
          <div role="group" :aria-label="group.name">
            <button v-for="item in group.items" :key="item.key" v-bind="itemAttrs(item)" class="menu-row"><svg class="menu-glyph" viewBox="0 0 24 24" aria-hidden="true"><path :d="item.icon" /></svg><span class="menu-row-name">{{ item.name }}</span><i v-if="item.state !== 'closed'" class="menu-card-dot" data-test="menu-card-dot" aria-hidden="true" /></button>
          </div>
        </template>
        <div class="menu-separator" role="separator" />
        <button v-bind="itemAttrs(helpItem)" class="menu-row"><svg class="menu-glyph" viewBox="0 0 24 24" aria-hidden="true"><path :d="helpItem.icon" /></svg><span class="menu-row-name">{{ helpItem.name }}</span><svg class="menu-ext" viewBox="0 0 24 24" aria-hidden="true"><path :d="NEW_TAB_ICON" /></svg></button>
      </template>
      <button v-for="entry in popup === 'overflow' ? overflow : []" :key="entry.id" type="button" role="menuitem" :title="entry.title" :style="{ '--kind-color': entry.color }" @click="restore(entry)"><svg v-if="modelessStyle === 'flowgate'" class="menu-glyph" viewBox="0 0 24 24" aria-hidden="true"><path :d="KIND_ICONS[kindOf(entry)]" /></svg>{{ entry.title }}</button>
    </div>
    </Transition>
    <AiManageWindow ref="aiWindowRef" v-model:tab="aiTab" :open="aiWindow.open" v-model:minimized="aiWindow.minimized" @close="aiWindow.open = false" />
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { getRequest } from '@shared/api'
import { UI_SETTINGS_PATH, type UiSettingsResponse } from '@shared/aiFinishedCardRetention'
import { useCurrentUser } from '@/core/auth/currentUser'
import { AiManageWindow, installAiManageMessages, type AiWindowTab } from '@/features/ai'
import { modelessWindows, modelessStyle, modelessStyleReady, drawnModelessStyle, modelessKindOf, normalizeTaskbarStyle, TASKBAR_STYLE_FIELD, TASKBAR_COMPACT_WIDTH, setModelessTaskbar, removeModelessTaskbar, taskbarCapacity, taskbarTabsIconOnly, type ModelessEntry } from '@/core/overlay/modelessRegistry'
import { designerHidden, DESIGNER_PANE } from '@/core/overlay/panes'
import { flowAttachmentUi } from '@/features/flowAttachments/state'
import { flowTerminalUi, terminalButtonState } from '../flowTerminal/state'
import { projectWindowUi } from '@/features/project/windowState'
import { rightDockTools } from './rightDockTools'
import { CANVAS_ICON, KIND_ICONS, MENU_CARD_ICONS, MENU_ICON, MENU_LINES_ICON, NEW_TAB_ICON, PIN_ICONS, TASKBAR_PINS, type TaskbarPin } from './taskbarIcons'
import { uiZoom, zoomOf } from '@/core/display/fontScale'
import {
  cardManageWindowUi, meWindowsUi, openCardManageWindow, openMeWindow, openPreferencesWindow, preferencesWindowUi,
} from '@/core/overlay/settingsWindows'

interface TaskbarTab { key: string; label: string; icon: string; current: boolean; closable: boolean; dirty?: boolean; count?: number }
interface TaskbarScreen { key: string; label: string; icon: string; open?: boolean; disabled?: boolean }
// hasFlow: a Flow is open, so the Flow buttons (attachments, terminal, files) can act. The Shell runs the pinned buttons (`pin`).
// tabs: the workspace's tabs (app/workspace); without them the bar shows the Designer alone. screens: every tab the menu can
// open, in menu order; `open`: it is open as a window instead, `disabled`: it cannot be opened now.
// toDesigner: shows the Designer, over which the menu's windows open. mobileLabel: names the button that goes to the mobile
// screen, drawn only with a name. `help`: the Shell opens the help site; it is emitted within the click itself, so the
// new tab is not blocked as a pop-up.
const props = withDefaults(defineProps<{ hasFlow?: boolean; tabs?: readonly TaskbarTab[]; screens?: readonly TaskbarScreen[]; toDesigner?: () => Promise<boolean>; mobileLabel?: string }>(), {
  hasFlow: false, tabs: undefined, screens: undefined, toDesigner: undefined, mobileLabel: undefined,
})
const emit = defineEmits<{ pin: [key: TaskbarPin]; tab: [key: string]; 'close-tab': [key: string]; 'view-mobile': []; help: [] }>()
const { t } = useI18n()
installAiManageMessages(useI18n({ useScope: 'global' }))
const { user } = useCurrentUser()
const root = ref<HTMLElement | null>(null)
const menuTrigger = ref<HTMLButtonElement | null>(null)
const overflowTrigger = ref<HTMLButtonElement | null>(null)
const popupRoot = ref<HTMLElement | null>(null)
const width = ref(0)
const popup = ref<'menu' | 'overflow' | null>(null)
const id = Symbol('taskbar')
const minimized = computed(() => modelessWindows.value.filter(entry => entry.minimized && !entry.hidden))
// Modern and dock show icons only; under the compact width the [Menu] shows its icon only and a lone designer item goes.
const iconOnly = computed(() => modelessStyle.value === 'modern' || modelessStyle.value === 'dock')
const compact = computed(() => width.value > 0 && width.value < TASKBAR_COMPACT_WIDTH)
const tabItems = computed<readonly TaskbarTab[]>(() => props.tabs ?? [{ key: DESIGNER_PANE, label: String(t('gui.nav.designer.title')), icon: CANVAS_ICON, current: true, closable: false }])
const tabsShown = computed(() => !compact.value || tabItems.value.length > 1)
const tabsIconOnly = computed(() => iconOnly.value || (width.value > 0 && taskbarTabsIconOnly(width.value, modelessStyle.value)))
// [Terminal] follows the toolbar's rule: not drawn for someone who may not use it (no gap either).
const terminalState = computed(() => terminalButtonState(flowTerminalUi.status, flowTerminalUi.currentOpen))
const pins = computed(() => TASKBAR_PINS.filter(key => key !== 'terminal' || terminalState.value !== 'hidden').map(key => ({
  key,
  label: String(t(`gui.taskbar.pin_${key}`)),
  // [Files] is anyone's while a Flow is open (no admin rule), lit while the File tool is open (window or tab).
  disabled: (key === 'attachments' || key === 'terminal' || key === 'files') && !props.hasFlow,
  on: key === 'project' ? projectWindowUi.open
    : key === 'attachments' ? flowAttachmentUi.currentOpen
    : key === 'files' ? rightDockTools.fileOpen
    : key === 'terminal' && terminalState.value === 'on',
})))
const capacity = computed(() => taskbarCapacity(width.value, minimized.value.length, modelessStyle.value, pins.value.length + (props.mobileLabel ? 1 : 0), tabItems.value.length))
const visible = computed(() => minimized.value.slice(0, capacity.value))
const overflow = computed(() => minimized.value.slice(capacity.value))
watch(overflow, (entries) => { if (!entries.length && popup.value === 'overflow') close() })
// Windows of one kind share an icon; when two or more are minimized each gets a small mark: its own (a document
// number) or its place among them.
function kindOf(entry: ModelessEntry) { return modelessKindOf(entry) }
const badges = computed(() => {
  const byKind = new Map<string, ModelessEntry[]>()
  for (const entry of minimized.value) {
    const kind = modelessKindOf(entry)
    byKind.set(kind, [...(byKind.get(kind) ?? []), entry])
  }
  const marks = new Map<symbol, string>()
  for (const list of byKind.values()) if (list.length > 1) list.forEach((entry, index) => marks.set(entry.id, entry.badge || String(index + 1)))
  return marks
})
// The name tip: shown at once above the pointed or focused item (the browser's own title waits and is easy to miss).
const tip = ref<{ text: string; left: number } | null>(null)
const tipEl = ref<HTMLElement | null>(null)
async function showTip(target: EventTarget | null, text: string) {
  const bar = root.value
  if (!(target instanceof HTMLElement) || !bar || !text) return
  const rect = target.getBoundingClientRect()
  const barRect = bar.getBoundingClientRect()
  // the taskbar is inside the Designer, which the All font size zooms — viewport px / that zoom are its px.
  const zoom = zoomOf(bar)
  tip.value = { text, left: (rect.left + rect.width / 2 - barRect.left) / zoom }
  await nextTick()
  const half = (tipEl.value?.offsetWidth ?? 0) / 2
  if (tip.value && half) tip.value.left = Math.max(half + 4, Math.min(tip.value.left, barRect.width / zoom - half - 4))
}
function hideTip() { tip.value = null }
function tipFor(text: string) {
  return { pointerenter: (event: Event) => { void showTip(event.currentTarget, text) }, pointerleave: hideTip, focus: (event: Event) => { void showTip(event.currentTarget, text) }, blur: hideTip }
}
function pressPin(pin: { key: TaskbarPin; disabled: boolean }) {
  hideTip()
  close()
  if (pin.disabled) return
  emit('pin', pin.key)
}
function pressTab(key: string) { hideTip(); close(); emit('tab', key) }
function closeTab(key: string) { hideTip(); close(); emit('close-tab', key) }
function pressMobile() { hideTip(); close(); emit('view-mobile') }
// Dock opens the menu as a grid of icon tiles over the blurred page.
const dockGrid = computed(() => popup.value === 'menu' && modelessStyle.value === 'dock')
// A slow computer (two cores or fewer, or little memory) gets the dimmed page without the blur.
const liteBackdrop = (() => {
  if (typeof navigator === 'undefined') return false
  const cores = navigator.hardwareConcurrency
  const memory = (navigator as Navigator & { deviceMemory?: number }).deviceMemory
  return (!!cores && cores <= 2) || (!!memory && memory <= 2)
})()

function close(focus = false) {
  const trigger = popup.value === 'menu' ? menuTrigger.value : overflowTrigger.value
  popup.value = null
  if (focus) trigger?.focus()
}
async function toggle(which: 'menu' | 'overflow') {
  hideTip()
  if (popup.value === which) { close(true); return }
  popup.value = which
  await nextTick()
  popupRoot.value?.querySelector<HTMLButtonElement>('button')?.focus()
}
function restore(entry: ModelessEntry) { hideTip(); close(); entry.restore() }
// The menu: ten items in two groups, the same in every style, and the help line under them. 「Screens」 show a workspace tab
// (opening it if needed); 「Windows」 open a small window over the Designer. An item whose window is already open (or minimized)
// brings that window back rather than opening a second one. The help line stands outside the groups: it opens a new browser tab.
type ItemState = 'closed' | 'open' | 'minimized'
interface MenuItem { key: string; name: string; icon: string; color: string; state: ItemState; disabled?: boolean; open: () => void | Promise<void> }
interface MenuGroup { key: string; name: string; icon: string; color: string; items: MenuItem[] }
const SCREEN_COLORS: Record<string, string> = { designer: '#4ba3ff', project: '#4ba3ff', git: '#f0a27a', ai: '#a78bfa' }
const aiWindow = reactive({ open: false, minimized: false })
const aiTab = ref<AiWindowTab>('ai')
const aiWindowRef = ref<InstanceType<typeof AiManageWindow> | null>(null)
function stateOf(win: { open: boolean; minimized: boolean }): ItemState { return !win.open ? 'closed' : win.minimized ? 'minimized' : 'open' }
function openMyAi() {
  aiTab.value = 'ai'
  if (!aiWindow.open) { aiWindow.open = true; return }
  aiWindow.minimized = false
  aiWindowRef.value?.bringToFront()
}
// The windows are the Designer's, so its tab is shown first.
function overDesigner(open: () => void) {
  return async () => { if (!designerHidden() || !props.toDesigner || await props.toDesigner()) open() }
}
const screenItems = computed<MenuItem[]>(() => (props.screens ?? tabItems.value as readonly TaskbarScreen[]).map(({ key, label, icon, open, disabled }) => ({
  key, name: label, icon, color: SCREEN_COLORS[key] ?? '#94a3b8',
  state: open || tabItems.value.some(tab => tab.key === key) ? 'open' : 'closed',
  disabled,
  open: () => emit('tab', key),
})))
const windowItems = computed<MenuItem[]>(() => [
  { key: 'theme', name: t('gui.taskbar.theme'), icon: MENU_CARD_ICONS.theme, color: '#94a3b8', state: stateOf(meWindowsUi.theme), open: overDesigner(() => openMeWindow('theme')) },
  { key: 'my-ai', name: t('gui.taskbar.my_ai'), icon: MENU_CARD_ICONS['my-ai'], color: '#a78bfa', state: stateOf(aiWindow), open: overDesigner(openMyAi) },
  { key: 'agents', name: t('gui.taskbar.agents'), icon: MENU_CARD_ICONS.agents, color: '#94a3b8', state: stateOf(meWindowsUi.agents), open: overDesigner(() => openMeWindow('agents')) },
  // Opens on the tab it was last on.
  { key: 'cards', name: t('gui.taskbar.group_cards'), icon: MENU_CARD_ICONS.cards, color: '#f0a23a', state: stateOf(cardManageWindowUi), open: overDesigner(() => openCardManageWindow(cardManageWindowUi.tab)) },
  { key: 'preferences', name: t('gui.taskbar.preferences'), icon: MENU_CARD_ICONS.preferences, color: '#94a3b8', state: stateOf(preferencesWindowUi), open: overDesigner(() => openPreferencesWindow()) },
])
const menuGroups = computed<MenuGroup[]>(() => [
  { key: 'screens', name: t('gui.taskbar.group_screens'), icon: KIND_ICONS.window, color: '#4ba3ff', items: screenItems.value },
  { key: 'windows', name: t('gui.taskbar.group_windows'), icon: MENU_CARD_ICONS.cards, color: '#f0a23a', items: windowItems.value },
])
const helpItem = computed<MenuItem>(() => ({ key: 'help', name: t('gui.taskbar.help'), icon: MENU_CARD_ICONS.help, color: '#4fb8a8', state: 'closed', open: () => emit('help') }))
// Left-to-right place of each dock tile, so the icons can rise one after another when the menu opens.
const tileOrder = computed(() => new Map([...menuGroups.value.flatMap(group => group.items), helpItem.value].map((item, index) => [item.key, index])))
function pressItem(item: MenuItem) {
  if (item.disabled) return
  close()
  void item.open()
}
/** What an item's button carries in every style. An item that cannot act keeps its place in the arrow-key order. */
function itemAttrs(item: MenuItem) {
  return {
    type: 'button' as const,
    role: 'menuitem',
    title: item.name,
    style: { '--card-color': item.color, '--i': tileOrder.value.get(item.key) ?? 0 },
    'data-card': item.key,
    'data-card-state': item.state,
    'aria-disabled': item.disabled ? ('true' as const) : undefined,
    onClick: () => pressItem(item),
  }
}
function outside(event: Event) {
  if (event.target instanceof Node && !root.value?.contains(event.target) && !popupRoot.value?.contains(event.target)) close()
}
function escape(event: KeyboardEvent) {
  if (!popup.value || event.key !== 'Escape') return
  event.preventDefault(); event.stopPropagation()
  // Esc steps back one level: an open classic sub-menu closes first, then the menu itself.
  if (classicGroup.value) closeGroup(true)
  else close(true)
}
function menuKey(event: KeyboardEvent) {
  if (popup.value === 'menu' && modelessStyle.value === 'classic') { classicKey(event); return }
  const buttons = [...(popupRoot.value?.querySelectorAll<HTMLButtonElement>('button') ?? [])]
  const current = buttons.indexOf(document.activeElement as HTMLButtonElement)
  let index: number
  // The dock grid is read left to right, so ← → step through its tiles as well; ↑ ↓ go to the row above or below.
  const next = event.key === 'ArrowDown' || (dockGrid.value && event.key === 'ArrowRight')
  const prev = event.key === 'ArrowUp' || (dockGrid.value && event.key === 'ArrowLeft')
  if (dockGrid.value && (event.key === 'ArrowDown' || event.key === 'ArrowUp')) index = dockRowStep(buttons, current, event.key === 'ArrowDown' ? 1 : -1)
  else if (next) index = (current + 1) % buttons.length
  else if (prev) index = (current - 1 + buttons.length) % buttons.length
  else if (event.key === 'Home') index = 0
  else if (event.key === 'End') index = buttons.length - 1
  else return
  event.preventDefault()
  buttons[index]?.focus()
}
// Dock ↑ ↓: rows come from the layout; keep the column, or take that row's last icon when the column is empty there.
function dockRowStep(buttons: HTMLButtonElement[], current: number, step: 1 | -1) {
  const rows: number[][] = []
  buttons.forEach((button, index) => {
    const row = rows[rows.length - 1]
    if (row && buttons[row[0]].offsetTop === button.offsetTop) row.push(index)
    else rows.push([index])
  })
  const from = rows.findIndex(row => row.includes(current))
  if (from < 0) return 0
  const to = rows[(from + step + rows.length) % rows.length]
  return to[Math.min(rows[from].indexOf(current), to.length - 1)]
}
// Classic sub-menus: which group's cards are open beside the first-level line, and where.
const classicGroup = ref<string | null>(null)
const classicSub = computed(() => menuGroups.value.find(group => group.key === classicGroup.value) ?? null)
const classicSubRoot = ref<HTMLElement | null>(null)
const classicSubPos = ref<Record<string, string>>({})
const groupRefs: Record<string, HTMLButtonElement | null> = {}
function setGroupRef(key: string, el: unknown) { groupRefs[key] = el as HTMLButtonElement | null }
let hoverTimer: ReturnType<typeof setTimeout> | undefined
function cancelHover() { clearTimeout(hoverTimer); hoverTimer = undefined }
// A short pause before following the pointer, so crossing the other line on the way to a sub-menu does not swap it.
function hoverGroup(key: string) { cancelHover(); if (classicGroup.value !== key) hoverTimer = setTimeout(() => { void openGroup(key) }, 150) }
// The help line has no sub-menu: pointing at it closes the one that is open, after the same pause.
function hoverHelp() { cancelHover(); hoverTimer = setTimeout(() => closeGroup(), 150) }
async function openGroup(key: string, focusFirst = false) {
  cancelHover()
  classicGroup.value = key
  classicSubPos.value = { visibility: 'hidden' }
  await nextTick()
  placeSub()
  // Wait for the placed (now visible) sub-menu to render: a hidden button cannot take focus.
  await nextTick()
  if (focusFirst && classicGroup.value === key) classicSubRoot.value?.querySelector<HTMLButtonElement>('button')?.focus()
}
function closeGroup(focusLine = false) {
  const line = classicGroup.value ? groupRefs[classicGroup.value] : null
  cancelHover()
  classicGroup.value = null
  if (focusLine) line?.focus()
}
// The sub-menu opens to the right of its line with its top level with the line. It moves up when it would run past
// the taskbar, moves left when the screen is too narrow, and scrolls on its own when it is taller than the screen.
function placeSub() {
  const line = classicGroup.value ? groupRefs[classicGroup.value] : null
  const pane = popupRoot.value
  const sub = classicSubRoot.value
  if (!line || !pane || !sub) return
  const paneRect = pane.getBoundingClientRect()
  const lineRect = line.getBoundingClientRect()
  const listRect = (line.parentElement ?? line).getBoundingClientRect()
  const barTop = root.value?.getBoundingClientRect().top ?? window.innerHeight
  // measured in viewport px; the sub-menu's own sizes and its place are px of the zoomed Designer.
  const zoom = zoomOf(pane)
  const gap = 8
  const maxHeight = Math.max(120, barTop - gap * 2)
  const width = sub.offsetWidth * zoom
  // Full content height plus borders, even if an earlier placement capped it.
  const height = Math.min((sub.scrollHeight + sub.offsetHeight - sub.clientHeight) * zoom, maxHeight)
  const left = Math.max(gap, Math.min(listRect.right - 2, window.innerWidth - width - gap))
  const top = Math.max(gap, Math.min(lineRect.top - 1, barTop - height))
  classicSubPos.value = { left: `${(left - paneRect.left) / zoom}px`, top: `${(top - paneRect.top) / zoom}px`, maxHeight: `${maxHeight / zoom}px` }
}
function classicKey(event: KeyboardEvent) {
  const active = document.activeElement as HTMLElement | null
  const inSub = !!(active && classicSubRoot.value?.contains(active))
  const lines = [...menuGroups.value.map(group => group.key), helpItem.value.key].map(key => groupRefs[key]).filter((el): el is HTMLButtonElement => !!el)
  const buttons = inSub ? [...(classicSubRoot.value?.querySelectorAll<HTMLButtonElement>('button') ?? [])] : lines
  const current = buttons.indexOf(active as HTMLButtonElement)
  const line = !inSub ? lines[current] : null
  const lineKey = line?.dataset.group
  if (event.key === 'ArrowRight' && lineKey) { event.preventDefault(); void openGroup(lineKey, true); return }
  if ((event.key === 'Enter' || event.key === ' ') && lineKey) { event.preventDefault(); void openGroup(lineKey, true); return }
  if (event.key === 'ArrowLeft' && inSub) { event.preventDefault(); closeGroup(true); return }
  let index: number
  if (event.key === 'ArrowDown') index = (current + 1) % buttons.length
  else if (event.key === 'ArrowUp') index = (current - 1 + buttons.length) % buttons.length
  else if (event.key === 'Home') index = 0
  else if (event.key === 'End') index = buttons.length - 1
  else return
  event.preventDefault()
  buttons[index]?.focus()
}
watch(popup, (value) => { if (value !== 'menu') closeGroup() })
watch(modelessStyle, () => closeGroup())
// All changes the bar's height on screen without changing its own px (no resize is observed).
watch(uiZoom, () => { void nextTick(measure) })

let observer: ResizeObserver | null = null
function measure() {
  width.value = root.value?.clientWidth ?? 0
  setModelessTaskbar(id, root.value?.getBoundingClientRect().height || 50)
}
let readSeq = 0
// Until the saved style is known the bar only keeps its place, so FlowGate never shows before another saved style. The wait
// is the Designer body's (useDockSizes): a failed or slow read draws the default, and a late answer is still applied.
const STYLE_WAIT_MS = 1500
let styleWait: ReturnType<typeof setTimeout> | undefined
function drawStyle() { clearTimeout(styleWait); styleWait = undefined; modelessStyleReady.value = true }
// Watch the person's name, not the user object: the /auth/me answer is read again after requests (permission refresh) and each
// answer used to arrive as a new object, so this re-ran, reset the style to 'flowgate' and fired another request —
// a loop that made the taskbar flicker between the saved style and the default. The style goes back to the default
// only on sign-out or an account switch; a first read keeps what is shown until the saved style arrives.
watch(() => user.value?.username ?? null, async (name, previous) => {
  const seq = ++readSeq
  if (previous !== undefined && previous !== name) { modelessStyle.value = 'flowgate'; modelessStyleReady.value = false }
  clearTimeout(styleWait)
  if (!modelessStyleReady.value) styleWait = setTimeout(drawStyle, STYLE_WAIT_MS)
  const before = modelessStyle.value
  try {
    const { data } = await getRequest<UiSettingsResponse>(UI_SETTINGS_PATH)
    // A theme picked while the answer was on its way stays.
    if (seq === readSeq && modelessStyle.value === before) modelessStyle.value = normalizeTaskbarStyle(data.settings?.[TASKBAR_STYLE_FIELD])
  } catch { /* The taskbar remains usable with the default if the settings read fails. */ }
  if (seq === readSeq) drawStyle()
}, { immediate: true })
onMounted(() => {
  measure()
  if (typeof ResizeObserver !== 'undefined') { observer = new ResizeObserver(measure); observer.observe(root.value!) }
  window.addEventListener('resize', measure)
  window.addEventListener('resize', placeSub)
  document.addEventListener('pointerdown', outside)
  document.addEventListener('focusin', outside)
  document.addEventListener('keydown', escape, true)
})
onBeforeUnmount(() => {
  readSeq++
  clearTimeout(styleWait)
  cancelHover()
  observer?.disconnect()
  removeModelessTaskbar(id)
  window.removeEventListener('resize', measure)
  window.removeEventListener('resize', placeSub)
  document.removeEventListener('pointerdown', outside)
  document.removeEventListener('focusin', outside)
  document.removeEventListener('keydown', escape, true)
})
</script>

<style scoped>
/* Shared by the four styles: places, sizes and states. How a style looks is in its own block below; a value here is one
   that at least two styles use, so changing it changes them all. */
.designer-taskbar { position: relative; display: flex; align-items: center; gap: 6px; height: 50px; flex: 0 0 50px; box-sizing: border-box; padding: 6px 10px; border-top: 1px solid transparent; color: var(--fg2-text); }
/* The saved style is still being read: the bar keeps its place and draws nothing. */
.designer-taskbar.is-waiting { visibility: hidden; }
.taskbar-item { height: 40px; flex: none; box-sizing: border-box; color: inherit; padding: 0 12px; font: inherit; font-size: 12px; cursor: pointer; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; text-align: left; }
.taskbar-popup button:hover { background: var(--fg2-bg); }
button:focus-visible { outline: 2px solid var(--fg2-accent, #6478dc); outline-offset: 2px; }
.menu-trigger { display: flex; align-items: center; gap: 7px; }
.menu-trigger svg { width: 16px; height: 16px; fill: none; stroke: currentColor; stroke-width: 1.8; stroke-linecap: round; stroke-linejoin: round; flex: none; }
/* A workspace tab. Names give way (…) before anything runs over; the shown one is lit. */
.tab-slot { position: relative; display: flex; align-items: center; flex: 0 1 auto; min-width: 44px; }
.tab-item { display: flex; align-items: center; gap: 8px; flex: 0 1 auto; min-width: 0; }
.is-closable .tab-item { gap: 6px; padding: 0 28px 0 8px; }
.tab-close { position: absolute; right: 5px; top: 50%; display: grid; place-items: center; width: 20px; height: 20px; margin-top: -10px; padding: 0; border: 0; border-radius: 4px; background: none; color: inherit; opacity: .7; cursor: pointer; }
.tab-close svg { width: 11px; height: 11px; fill: none; stroke: currentColor; stroke-width: 2.4; stroke-linecap: round; }
.tab-close:hover, .tab-close:focus-visible { opacity: 1; background: color-mix(in srgb, currentColor 16%, transparent); }
.tab-count { position: absolute; right: -6px; bottom: -5px; min-width: 15px; height: 15px; box-sizing: border-box; padding: 0 3px; border-radius: 8px; font-size: 10px; font-style: normal; font-weight: 700; line-height: 15px; text-align: center; color: #fff; background: #b3404c; box-shadow: 0 0 0 1.5px var(--fg2-panel); }
.tab-dirty { position: absolute; right: -3px; top: -3px; width: 8px; height: 8px; border-radius: 50%; background: #f0a23a; box-shadow: 0 0 0 1.5px var(--fg2-panel); }
/* Icons only: the name is the tip, and × is a small round mark at the corner on hover or focus. */
.tabs-icon-only .tab-slot { flex: none; min-width: 0; }
.tabs-icon-only .tab-item { width: 40px; padding: 0; justify-content: center; }
.tabs-icon-only .tab-item .item-text { display: none; }
.tabs-icon-only .tab-close { right: -3px; top: -5px; z-index: 3; width: 18px; height: 18px; margin: 0; border: 1px solid #4a6078; border-radius: 50%; background: #22344a; color: #fff; opacity: 0; pointer-events: none; }
.tabs-icon-only .tab-close svg { width: 9px; height: 9px; }
.tabs-icon-only .tab-slot:is(:hover, :has(:focus-visible)) .tab-close { opacity: 1; pointer-events: auto; }
.tabs-icon-only .tab-close:hover { border-color: #a14450; background: #7a2b35; }
.taskbar-separator { width: 1px; height: 24px; background: var(--fg2-line-strong); margin: 0 4px; flex: none; }
.minimized-item { display: flex; align-items: center; gap: 8px; }
.item-icon { flex: none; display: grid; place-items: center; width: 22px; height: 22px; border-radius: 50%; background: color-mix(in srgb, var(--kind-color, #4ba3ff) 20%, var(--fg2-panel)); color: var(--kind-color, #4ba3ff); }
.item-text { display: flex; flex-direction: column; min-width: 0; line-height: 1.2; }
.item-text b { font-size: 12px; font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.overflow-trigger { width: 74px; }
.taskbar-popup { position: absolute; bottom: calc(100% + 8px); z-index: 100000; padding: 14px; border: 1px solid var(--fg2-line-strong); border-radius: 10px; background-color: var(--fg2-panel); box-shadow: var(--fg2-overlay-shadow); }
.taskbar-popup button { display: block; padding: 12px 16px; border: 1px solid var(--fg2-line-strong); border-left: 4px solid var(--kind-color, #6478dc); border-radius: 6px; background: var(--fg2-panel); color: var(--fg2-text); font: inherit; font-size: 12px; cursor: pointer; text-align: left; }
.taskbar-popup [role="menuitem"][aria-disabled="true"] { cursor: default; }
.taskbar-popup [role="menuitem"][aria-disabled="true"]:hover { border-color: transparent; background: transparent; }
.taskbar-popup [role="menuitem"][aria-disabled="true"] > * { opacity: .42; }
/* An open tab, or a window that is open or minimized, shows as one dot on its item, with no status wording. */
.menu-card-dot { width: 6px; height: 6px; margin-left: auto; border-radius: 50%; background: #28b878; box-shadow: 0 0 6px #28b878; flex: none; }
.overflow-list { right: 10px; width: min(360px, calc(100vw - 48px)); max-height: min(400px, 60vh); overflow: auto; }
.overflow-list button { width: 100%; margin: 4px 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }

/* FlowGate: a low flat bar. The shown tab has the selected background and a 2px line on its top edge; nothing is dashed,
   striped or glowing. The colours are the theme's own (theme.css). */
.designer-taskbar[data-taskbar-style="flowgate"] { align-items: stretch; gap: 2px; height: 46px; flex-basis: 46px; padding: 0 8px; border-top-color: var(--fg2-line-strong); background: var(--fg2-bar); }
[data-taskbar-style="flowgate"] .taskbar-item { border: 0; border-radius: 8px; color: var(--fg2-text-2); background: transparent; font-size: 13px; }
[data-taskbar-style="flowgate"] .taskbar-item:hover { color: var(--fg2-text); background: var(--fg2-hover); }
[data-taskbar-style="flowgate"] :is(.taskbar-item, .tab-close):focus-visible { outline-offset: -2px; }
/* [Menu], the pinned buttons and +n: 34px high in the middle of the bar. [Menu] is an outlined button with its name, and its
   outline is brighter than the theme's field line, so it does not read as one more pinned icon. */
[data-taskbar-style="flowgate"] :is(.menu-trigger, .pin-item, .overflow-trigger) { align-self: center; height: 34px; }
[data-taskbar-style="flowgate"] .menu-trigger { padding: 0 13px 0 10px; border: 1px solid #54789c; color: var(--fg2-text); background: var(--fg2-btn); font-weight: 700; }
[data-taskbar-style="flowgate"] .menu-trigger:hover, [data-taskbar-style="flowgate"] .menu-trigger[aria-expanded="true"] { border-color: var(--fg2-accent, #6eb4ff); background: var(--fg2-selected); }
[data-taskbar-style="flowgate"] .menu-trigger svg { width: 18px; height: 18px; stroke-width: 2.2; }
[data-taskbar-style="flowgate"] .taskbar-item.pin-item { width: 34px; border: 0; border-radius: 8px; }
[data-taskbar-style="flowgate"] .overflow-trigger[aria-expanded="true"], [data-taskbar-style="flowgate"] .pin-item.is-on { color: var(--fg2-text); background: var(--fg2-selected); }
[data-taskbar-style="flowgate"] .overflow-trigger { text-align: center; }
[data-taskbar-style="flowgate"] .taskbar-separator { height: auto; margin: 11px 6px; }
/* Tabs and minimized windows fill the bar's height. */
[data-taskbar-style="flowgate"] .tab-slot { align-items: stretch; }
[data-taskbar-style="flowgate"] :is(.tab-item, .minimized-item) { height: auto; border-radius: 0 0 8px 8px; }
[data-taskbar-style="flowgate"]:not(.tabs-icon-only) .tab-item { padding: 0 15px; }
[data-taskbar-style="flowgate"]:not(.tabs-icon-only) .is-closable .tab-item { gap: 8px; padding-right: 34px; }
[data-taskbar-style="flowgate"] .tab-item.is-current { color: var(--fg2-text); background: var(--fg2-selected); box-shadow: inset 0 2px 0 var(--fg2-accent, #6eb4ff); font-weight: 650; }
[data-taskbar-style="flowgate"] .minimized-item { width: 220px; }
[data-taskbar-style="flowgate"] .item-text b { font-size: 13px; font-weight: inherit; }
[data-taskbar-style="flowgate"] .item-icon { width: 18px; height: 18px; border-radius: 0; color: inherit; background: none; }
[data-taskbar-style="flowgate"] .item-icon .item-glyph { width: 18px; height: 18px; }
[data-taskbar-style="flowgate"] .minimized-item .item-icon { color: var(--kind-color, var(--fg2-accent, #6eb4ff)); }
[data-taskbar-style="flowgate"]:not(.tabs-icon-only) .tab-close { right: 8px; width: 22px; height: 22px; margin-top: -11px; border-radius: 8px; }
[data-taskbar-style="flowgate"].tabs-icon-only .tab-close { top: 2px; right: -1px; }
[data-taskbar-style="flowgate"] .tab-count { font-size: 11px; box-shadow: 0 0 0 1.5px var(--fg2-bar); }
[data-taskbar-style="flowgate"] .tab-dirty { background: var(--fg2-status-warning-fg); box-shadow: 0 0 0 1.5px var(--fg2-bar); }
[data-taskbar-style="flowgate"] :is(.pin-dot, .menu-card-dot) { background: var(--fg2-status-success-fg); box-shadow: none; }
/* The menu is a plain list, an icon and a name per line, with a rule between the two groups; +n opens the same list. */
[data-taskbar-style="flowgate"] .taskbar-popup { bottom: calc(100% + 6px); padding: 6px; border-radius: 12px; }
[data-taskbar-style="flowgate"] .taskbar-popup button { min-height: 33px; box-sizing: border-box; padding: 0 10px; border: 0; border-radius: 8px; background: transparent; font-size: 13px; }
[data-taskbar-style="flowgate"] .taskbar-popup button:hover { background: var(--fg2-hover); }
[data-taskbar-style="flowgate"] .taskbar-popup button:focus-visible { outline-offset: -2px; }
[data-taskbar-style="flowgate"] .taskbar-popup .menu-glyph { width: 18px; height: 18px; color: var(--fg2-text-2); }
.menu-list { left: 8px; width: 252px; max-width: calc(100vw - 16px); max-height: calc(100vh - 70px); overflow-y: auto; box-sizing: border-box; }
.menu-separator { height: 1px; margin: 5px 4px; background: var(--fg2-line-strong); }
.taskbar-popup .menu-row { display: flex; align-items: center; gap: 10px; width: 100%; }
.menu-row-name { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.menu-ext { width: 14px; height: 14px; margin-left: auto; flex: none; fill: none; stroke: var(--fg2-muted, #91a6bb); stroke-width: 2; stroke-linecap: round; stroke-linejoin: round; }
[data-taskbar-style="flowgate"] .overflow-list { right: 8px; }
[data-taskbar-style="flowgate"] .overflow-list button { margin: 0; }
[data-taskbar-style="flowgate"] .overflow-list .menu-glyph { margin-right: 10px; vertical-align: -4px; color: var(--kind-color, var(--fg2-accent, #6eb4ff)); }

/* Modern: a flat bar whose icon-only items gather in the middle; names show on hover (title). */
.designer-taskbar[data-taskbar-style="modern"] { justify-content: center; gap: 4px; background: color-mix(in srgb, var(--fg2-panel) 88%, var(--fg2-bg)); border-top-color: var(--fg2-line); }
[data-taskbar-style="modern"] .taskbar-item { position: relative; width: 44px; height: 40px; padding: 0; display: grid; place-items: center; border: 1px solid transparent; border-radius: 8px; background: transparent; box-shadow: none; text-align: center; }
[data-taskbar-style="modern"] .taskbar-item:hover { background: color-mix(in srgb, var(--fg2-text) 8%, transparent); }
[data-taskbar-style="modern"] .item-text, [data-taskbar-style="modern"] .item-label { display: none; }
[data-taskbar-style="modern"] .menu-trigger svg { width: 20px; height: 20px; stroke: var(--fg2-text); }
[data-taskbar-style="modern"] .menu-trigger[aria-expanded="true"] { background: color-mix(in srgb, var(--fg2-text) 10%, transparent); }
[data-taskbar-style="modern"] .item-icon { width: 24px; height: 24px; border-radius: 6px; font-size: 14px; }
[data-taskbar-style="modern"] .tab-item.is-current { background: color-mix(in srgb, var(--fg2-text) 8%, transparent); }
[data-taskbar-style="modern"] .tab-item.is-current::after { content: ''; position: absolute; left: 50%; bottom: 2px; width: 16px; height: 3px; margin-left: -8px; border-radius: 2px; background: var(--fg2-accent, #3b82f6); }
[data-taskbar-style="modern"] .minimized-item::after { content: ''; position: absolute; left: 50%; bottom: 3px; width: 6px; height: 3px; margin-left: -3px; border-radius: 2px; background: var(--fg2-muted, #94a3b8); }
[data-taskbar-style="modern"] .overflow-trigger { width: 48px; font-size: 11px; }
[data-taskbar-style="modern"] .taskbar-separator { height: 20px; margin: 0 2px; }
[data-taskbar-style="modern"] .taskbar-popup { border-radius: 12px; }
[data-taskbar-style="modern"] .overflow-list { right: auto; left: 50%; transform: translateX(-50%); }
/* Dock: a floating rounded group in the middle with large icon tiles; open windows get a dot below.
   Pointing at an item makes its icon grow and rise, its next neighbours grow a little; pressing dips it once. */
.taskbar-group { display: contents; }
.designer-taskbar[data-taskbar-style="dock"] { justify-content: center; height: 54px; flex-basis: 54px; padding: 3px 10px; background: transparent; border-top-color: var(--fg2-line); }
[data-taskbar-style="dock"] .taskbar-group { display: flex; align-items: center; gap: 4px; min-width: 0; height: 48px; padding: 0 8px; box-sizing: border-box; border: 1px solid color-mix(in srgb, var(--fg2-text) 14%, transparent); border-radius: 14px; background: color-mix(in srgb, var(--fg2-panel) 72%, transparent); backdrop-filter: blur(20px); box-shadow: 0 6px 18px #0003; }
[data-taskbar-style="dock"] .taskbar-item { position: relative; width: 44px; height: 42px; padding: 0; display: grid; place-items: center; border: 0; border-radius: 9px; background: transparent; box-shadow: none; text-align: center; overflow: visible; }
[data-taskbar-style="dock"] .taskbar-item:hover, [data-taskbar-style="dock"] .menu-trigger[aria-expanded="true"] { background: color-mix(in srgb, var(--fg2-text) 10%, transparent); }
[data-taskbar-style="dock"] .item-text, [data-taskbar-style="dock"] .item-label { display: none; }
[data-taskbar-style="dock"] .menu-trigger svg { width: 32px; height: 32px; box-sizing: border-box; padding: 7px; border-radius: 8px; color: #fff; background: linear-gradient(160deg, #5b6b82, #2d3a4f); box-shadow: 0 2px 6px #0006; }
[data-taskbar-style="dock"] .item-icon { width: 32px; height: 32px; border-radius: 8px; font-size: 15px; box-shadow: 0 2px 6px #0006; }
[data-taskbar-style="dock"] .tab-close { right: -5px; top: -14px; }
[data-taskbar-style="dock"] .tab-item .item-icon { color: #fff; background: linear-gradient(160deg, #2b5ea8, #163a6e); }
[data-taskbar-style="dock"] .minimized-item .item-icon { color: #fff; background: linear-gradient(160deg, color-mix(in srgb, var(--kind-color, #4ba3ff) 85%, #fff), color-mix(in srgb, var(--kind-color, #4ba3ff) 70%, #0a1a33)); }
[data-taskbar-style="dock"] .minimized-item { opacity: .85; }
[data-taskbar-style="dock"] .tab-item.is-current::after { content: ''; position: absolute; left: 50%; bottom: 0; width: 4px; height: 4px; margin-left: -2px; border-radius: 50%; background: var(--fg2-text); }
[data-taskbar-style="dock"] .taskbar-separator { height: 30px; margin: 0 6px; background: color-mix(in srgb, var(--fg2-text) 22%, transparent); }
[data-taskbar-style="dock"] .overflow-trigger { width: 48px; height: 38px; border-radius: 10px; font-size: 11px; background: color-mix(in srgb, var(--fg2-text) 8%, transparent); }
[data-taskbar-style="dock"] .taskbar-popup { border-radius: 14px; }
[data-taskbar-style="dock"] .overflow-list { right: auto; left: 50%; transform: translateX(-50%); }
@media (prefers-reduced-transparency: reduce) { [data-taskbar-style="dock"] .taskbar-group { backdrop-filter: none; background: var(--fg2-panel); } }
/* The dock menu: the page above the dock is blurred, and the icons sit straight on it in a five-column grid, grouped by row. */
/* The blur is strong enough that the page text under it cannot be read; without blur the page is covered almost fully. */
.dock-backdrop { position: absolute; left: 0; right: 0; bottom: 100%; z-index: 99999; height: 100vh; background: rgba(8, 14, 26, .5); backdrop-filter: blur(32px) saturate(1.3); -webkit-backdrop-filter: blur(32px) saturate(1.3); }
.dock-backdrop.is-lite { backdrop-filter: none; -webkit-backdrop-filter: none; background: rgba(8, 14, 26, .86); }
@media (prefers-reduced-transparency: reduce) { .dock-backdrop { backdrop-filter: none; -webkit-backdrop-filter: none; background: rgba(8, 14, 26, .86); } }
.dock-fade-enter-active { transition: opacity .26s ease-out; }
.dock-fade-leave-active { transition: opacity .2s ease-in; }
.dock-fade-enter-from, .dock-fade-leave-to { opacity: 0; }
/* The menu panel grows from small (the `scale` property keeps the panel's own centring transform). */
.dock-pop-enter-active { transition: opacity .2s ease-out, scale .32s cubic-bezier(.2, .9, .3, 1.25); }
.dock-pop-leave-active { transition: opacity .16s ease-in, scale .18s ease-in; }
.dock-pop-enter-from { opacity: 0; scale: .82; }
.dock-pop-leave-to { opacity: 0; scale: .9; }
.dock-pop-enter-active .dock-tile { animation: dock-tile-rise .38s cubic-bezier(.2, .9, .3, 1.3) both; animation-delay: calc(60ms + var(--i, 0) * 40ms); }
@keyframes dock-tile-rise { from { opacity: 0; transform: translateY(14px) scale(.7); } to { opacity: 1; transform: none; } }
.taskbar-popup.dock-grid { left: 50%; bottom: calc((100vh - 54px) / 2); transform: translate(-50%, 50%); width: max-content; max-width: calc(100vw - 24px); max-height: calc(100vh - 140px); overflow-x: hidden; overflow-y: auto; box-sizing: border-box; padding: 8px; border: 0; border-radius: 0; background: none; box-shadow: none; color: #e6eefb; }
.dock-grid-tiles { --dock-cols: 5; }
.dock-grid-label { margin: 26px 4px 6px 18px; font-size: 13px; font-weight: 700; letter-spacing: .02em; color: #9fb2cc; }
.dock-grid-label:first-child { margin-top: 0; }
.dock-grid-row { display: grid; grid-template-columns: repeat(var(--dock-cols), minmax(0, 128px)); gap: 8px; }
.taskbar-popup .dock-tile { position: relative; display: flex; flex-direction: column; align-items: center; gap: 10px; width: 100%; min-width: 0; box-sizing: border-box; padding: 8px 4px; border: 0; border-radius: 14px; background: transparent; color: inherit; text-align: center; }
.taskbar-popup .dock-tile:hover { background: rgba(255, 255, 255, .1); }
.dock-tile-icon { display: grid; place-items: center; width: 72px; height: 72px; border-radius: 18px; font-size: 30px; color: #fff; background: linear-gradient(160deg, color-mix(in srgb, var(--card-color, #94a3b8) 85%, #fff), color-mix(in srgb, var(--card-color, #94a3b8) 70%, #0a1a33)); box-shadow: 0 3px 8px #0005; transition: transform .22s cubic-bezier(.2, .9, .3, 1.4), box-shadow .22s ease; }
.dock-tile:hover .dock-tile-icon, .dock-tile:focus-visible .dock-tile-icon { transform: translateY(-4px) scale(1.14); box-shadow: 0 8px 18px #0006; }
.dock-tile:active .dock-tile-icon { transform: translateY(-1px) scale(.94); transition-duration: .08s; }
.dock-tile[aria-disabled="true"] .dock-tile-icon { transform: none; box-shadow: 0 3px 8px #0005; }
.dock-tile-name { max-width: 100%; font-size: 14px; line-height: 1.25; text-shadow: 0 1px 2px #000a; overflow: hidden; display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2; word-break: keep-all; overflow-wrap: break-word; }
.dock-tile .menu-card-dot { position: absolute; top: 6px; right: 20px; margin: 0; }
.dock-help { margin-top: 26px; }
.dock-tile-name .menu-ext { display: inline-block; width: 12px; height: 12px; margin: 0 0 -1px 5px; stroke: #9fb2cc; }
@media (max-width: 720px) { .dock-grid-tiles { --dock-cols: 4; } }
@media (max-width: 580px) { .dock-grid-tiles { --dock-cols: 3; } }
/* Dock bar icons: grow and rise on hover, neighbours grow a little, a press dips the icon and lets it spring back. */
[data-taskbar-style="dock"] .taskbar-item > :is(svg, .item-icon) { transform-origin: 50% 100%; transition: transform .2s cubic-bezier(.2, .9, .3, 1.4); }
[data-taskbar-style="dock"] .taskbar-item:is(:hover, :focus-visible) > :is(svg, .item-icon) { transform: translateY(-5px) scale(1.32); }
[data-taskbar-style="dock"] .taskbar-item:hover + .taskbar-item > :is(svg, .item-icon),
[data-taskbar-style="dock"] .taskbar-item:has(+ .taskbar-item:hover) > :is(svg, .item-icon),
[data-taskbar-style="dock"] .tab-slot:has(.tab-item:hover) + .tab-slot .item-icon,
[data-taskbar-style="dock"] .tab-slot:has(+ .tab-slot .tab-item:hover) .item-icon { transform: translateY(-2px) scale(1.12); }
[data-taskbar-style="dock"] .taskbar-item:active > :is(svg, .item-icon) { transform: translateY(-1px) scale(.9); transition-duration: .08s; }
[data-taskbar-style="dock"] .taskbar-item:hover, [data-taskbar-style="dock"] .menu-trigger[aria-expanded="true"] { z-index: 1; }
/* The name tip sits higher so the grown icon does not cover it. */
[data-taskbar-style="dock"] .taskbar-tip { bottom: calc(100% + 16px); }
/* With reduced motion the dock keeps the blur and the strong cover but drops every movement. */
@media (prefers-reduced-motion: reduce) {
  .dock-fade-enter-active, .dock-fade-leave-active, .dock-pop-enter-active, .dock-pop-leave-active { transition: none; }
  .dock-pop-enter-active .dock-tile { animation: none; }
  .dock-tile-icon, [data-taskbar-style="dock"] .taskbar-item > :is(svg, .item-icon) { transition: none; }
  .dock-tile:hover .dock-tile-icon, .dock-tile:focus-visible .dock-tile-icon, .dock-tile:active .dock-tile-icon,
  [data-taskbar-style="dock"] .taskbar-item > :is(svg, .item-icon) { transform: none !important; }
}
.start-box { left: 50%; transform: translateX(-50%); width: 540px; max-width: calc(100vw - 48px); max-height: calc(100vh - 140px); overflow-y: auto; box-sizing: border-box; padding: 18px 22px; }
.start-group-label { margin: 14px 4px 8px; font-size: 12px; font-weight: 700; color: var(--fg2-text); }
.start-group-label:first-child { margin-top: 0; }
.start-group-row { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 6px; }
.taskbar-popup .start-tile { position: relative; display: flex; flex-direction: column; align-items: center; gap: 6px; padding: 10px 4px 8px; border: 1px solid transparent; border-radius: 8px; background: transparent; text-align: center; }
.taskbar-popup .start-tile:hover { background: color-mix(in srgb, var(--fg2-text) 8%, transparent); }
.start-tile-icon { display: grid; place-items: center; width: 36px; height: 36px; border-radius: 9px; font-size: 18px; color: var(--card-color, #94a3b8); background: color-mix(in srgb, var(--card-color, #94a3b8) 18%, var(--fg2-panel)); }
.start-tile-name { max-width: 100%; font-size: 11.5px; line-height: 1.25; word-break: keep-all; overflow-wrap: break-word; }
.start-tile .menu-card-dot { position: absolute; top: 8px; right: 12px; margin: 0; }
.start-foot { margin-top: 14px; padding-top: 10px; border-top: 1px solid var(--fg2-line-strong); }
.taskbar-popup .start-help { display: flex; align-items: center; gap: 10px; width: 100%; padding: 6px 10px 6px 14px; border: 1px solid transparent; border-radius: 8px; background: transparent; }
.taskbar-popup .start-help:hover { background: color-mix(in srgb, var(--fg2-text) 8%, transparent); }
/* Classic: a deep navy bar where the [Menu] button and every item keep their names, aligned left. Plain gradients only. */
.designer-taskbar[data-taskbar-style="classic"] { height: 44px; flex-basis: 44px; padding: 4px 8px; gap: 6px; border-top: 1px solid #3a5680; color: #e6eefb; background: linear-gradient(180deg, #24395a, #142338); }
[data-taskbar-style="classic"] .taskbar-item { height: 36px; border: 1px solid rgba(150, 180, 220, .28); border-radius: 5px; color: #e6eefb; background: rgba(255, 255, 255, .06); }
[data-taskbar-style="classic"] .taskbar-item:hover { background: rgba(255, 255, 255, .14); }
[data-taskbar-style="classic"] .menu-trigger, [data-taskbar-style="classic"] .menu-trigger:hover { width: auto; padding: 0 14px 0 10px; gap: 7px; border: 1px solid #4f86c9; border-radius: 6px; color: #fff; font-size: 12.5px; font-weight: 700; background: #2c64a8; }
[data-taskbar-style="classic"] .menu-trigger:hover, [data-taskbar-style="classic"] .menu-trigger[aria-expanded="true"] { background: #3673bd; }
[data-taskbar-style="classic"]:not(.tabs-icon-only) .tab-item { width: auto; padding: 0 14px 0 9px; }
[data-taskbar-style="classic"]:not(.tabs-icon-only) .is-closable .tab-item { gap: 8px; padding-right: 30px; }
[data-taskbar-style="classic"] .tab-item.is-current { border-color: #5d8fd0; background: rgba(93, 143, 208, .24); box-shadow: inset 0 -2px 0 #5d8fd0; }
[data-taskbar-style="classic"] .item-icon { width: 20px; height: 20px; border-radius: 4px; font-size: 12px; }
[data-taskbar-style="classic"] .tab-item .item-icon { color: #b3d2ff; background: #1b3354; }
[data-taskbar-style="classic"] .minimized-item { width: 180px; opacity: .72; }
[data-taskbar-style="classic"] .minimized-item:hover { opacity: 1; }
[data-taskbar-style="classic"] .minimized-item .item-icon { color: #fff; background: color-mix(in srgb, var(--kind-color, #4ba3ff) 70%, #0b1626); }
[data-taskbar-style="classic"] .taskbar-separator { height: 26px; background: rgba(255, 255, 255, .2); }
[data-taskbar-style="classic"] .overflow-trigger { text-align: center; }
[data-taskbar-style="classic"] .overflow-list { border-radius: 6px; }
/* The classic [Menu] opens one dark pane right on the bar: the user's name on top, then one line per group. */
.taskbar-popup.start-classic { left: 4px; bottom: 100%; display: flex; flex-direction: column; gap: 6px; width: min(300px, calc(100vw - 16px)); max-height: calc(100vh - 120px); box-sizing: border-box; padding: 8px; border: 1px solid #3a5680; border-radius: 8px 8px 0 0; color: #e6eefb; background: #182a43; box-shadow: 0 -10px 30px rgba(0, 0, 0, .5); }
.start-classic-list { min-width: 0; display: flex; flex-direction: column; gap: 2px; overflow-y: auto; }
.taskbar-popup .classic-group { display: flex; align-items: center; gap: 10px; width: 100%; min-height: 44px; box-sizing: border-box; padding: 4px 8px 4px 10px; border: 1px solid transparent; border-radius: 5px; color: #e6eefb; background: transparent; }
.taskbar-popup .classic-group:hover, .taskbar-popup .classic-group:focus-visible, .taskbar-popup .classic-group.active { border-color: #4f86c9; background: rgba(79, 134, 201, .22); }
.classic-group-icon { flex: none; display: grid; place-items: center; width: 30px; height: 30px; border-radius: 6px; font-size: 15px; color: #fff; background: color-mix(in srgb, var(--card-color, #94a3b8) 75%, #0b1626); }
.classic-group b { min-width: 0; font-size: 13px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.classic-group .menu-card-dot { margin-left: auto; }
.classic-group-arrow { flex: none; margin-left: auto; padding-left: 8px; font-size: 11px; color: #9db6d8; }
.classic-group .menu-card-dot + .classic-group-arrow { margin-left: 0; }
.classic-rule { flex: none; height: 1px; margin: 4px 2px; background: rgba(255, 255, 255, .12); }
.classic-group .menu-ext { stroke: #9db6d8; }
.start-classic-sub { position: absolute; z-index: 1; display: flex; flex-direction: column; gap: 2px; width: min(290px, calc(100vw - 16px)); overflow-y: auto; box-sizing: border-box; padding: 6px; border: 1px solid #3a5680; border-radius: 6px; color: #e6eefb; background: #1d3150; box-shadow: 2px 4px 16px rgba(0, 0, 0, .45); }
.taskbar-popup .classic-card { position: relative; display: flex; align-items: center; gap: 12px; width: 100%; min-height: 52px; box-sizing: border-box; padding: 6px 12px; border: 1px solid transparent; border-radius: 5px; color: #e6eefb; background: transparent; }
.taskbar-popup .classic-card:hover, .taskbar-popup .classic-card:focus-visible { border-color: #4f86c9; background: rgba(79, 134, 201, .22); }
.classic-card-icon { flex: none; display: grid; place-items: center; width: 36px; height: 36px; border-radius: 7px; font-size: 17px; color: #fff; background: color-mix(in srgb, var(--card-color, #94a3b8) 75%, #0b1626); }
.classic-card-name { min-width: 0; font-size: 13px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.classic-card .menu-card-dot { margin-left: auto; }
.start-classic-side { flex: none; min-width: 0; display: flex; align-items: center; gap: 10px; padding: 4px 6px 8px; border-bottom: 1px solid rgba(255, 255, 255, .12); }
.classic-avatar { flex: none; display: grid; place-items: center; width: 32px; height: 32px; border-radius: 50%; font-size: 14px; font-weight: 800; color: #fff; background: #2c64a8; }
.start-classic-side b { min-width: 0; font-size: 13px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
/* Window-kind and pinned-button line icons (modelessRegistry.ts, taskbarIcons.ts): strokes only, in the item's own colour. */
.menu-glyph { width: 1em; height: 1em; fill: none; stroke: currentColor; stroke-width: 1.8; stroke-linecap: round; stroke-linejoin: round; flex: none; }
.item-glyph { width: 14px; height: 14px; fill: none; stroke: currentColor; stroke-width: 1.9; stroke-linecap: round; stroke-linejoin: round; flex: none; }
.item-icon { position: relative; }
/* Pinned buttons: one square icon button each, after [Menu]; a lit button (its window is open) gets a dot. */
.taskbar-item.pin-item { position: relative; width: 40px; padding: 0; display: grid; place-items: center; border: 1px solid var(--fg2-line-strong); border-radius: 6px; background: transparent; text-align: center; overflow: visible; }
.pin-item .item-glyph { width: 18px; height: 18px; }
.pin-item.is-on { border-color: var(--fg2-accent, #3b82f6); color: var(--fg2-accent, #3b82f6); }
.pin-item[aria-disabled="true"] { opacity: .4; cursor: default; }
.taskbar-item.pin-item[aria-disabled="true"]:hover { background: transparent; }
/* The way to the mobile screen, at the very end of the bar. */
.mobile-item { margin-left: auto; }
[data-taskbar-style="modern"] .mobile-item, [data-taskbar-style="dock"] .mobile-item { margin-left: 0; }
.designer-taskbar.is-compact.has-mobile .taskbar-group { display: flex; flex: 0 1 auto; align-items: inherit; gap: inherit; min-width: 0; overflow: auto hidden; scrollbar-width: none; }
.designer-taskbar.is-compact.has-mobile .taskbar-group::-webkit-scrollbar { display: none; }
/* The group clips what stands out of it, so × stays inside. */
.designer-taskbar.is-compact.has-mobile .tab-close { top: 0; right: 0; }
.pin-dot { position: absolute; top: 4px; right: 4px; width: 6px; height: 6px; border-radius: 50%; background: #28b878; }
/* Same-kind windows: a small mark at the icon's corner (icon-only styles; the others show the name). */
.item-badge { display: none; position: absolute; right: -6px; bottom: -5px; min-width: 14px; height: 14px; box-sizing: border-box; padding: 0 3px; border-radius: 7px; font: inherit; font-size: 9.5px; font-style: normal; font-weight: 700; line-height: 14px; text-align: center; color: #fff; background: #3b4a61; box-shadow: 0 0 0 1.5px var(--fg2-panel); }
[data-taskbar-style="modern"] .item-badge, [data-taskbar-style="dock"] .item-badge { display: block; }
/* The name tip above an item. */
.taskbar-tip { position: absolute; bottom: calc(100% + 6px); z-index: 100001; transform: translateX(-50%); max-width: min(320px, calc(100vw - 16px)); box-sizing: border-box; padding: 4px 9px; border-radius: 6px; font-size: 12px; line-height: 1.35; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; pointer-events: none; color: var(--fg2-panel); background: var(--fg2-text); box-shadow: 0 4px 12px #0004; }
/* Narrow bars: [Menu] keeps its icon only, tabs show icons, and the designer item alone is not drawn (taskbarCapacity uses the same width). */
.designer-taskbar.is-compact .menu-trigger { width: 44px; padding: 0; justify-content: center; }
.designer-taskbar.is-compact .item-label { display: none; }
[data-taskbar-style="modern"] .taskbar-item.pin-item { width: 44px; border-color: transparent; color: var(--fg2-text); }
[data-taskbar-style="modern"] .minimized-item .item-glyph { width: 16px; height: 16px; }
[data-taskbar-style="dock"] .taskbar-item.pin-item { width: 44px; border: 0; }
[data-taskbar-style="dock"] .pin-item .item-glyph { width: 32px; height: 32px; box-sizing: border-box; padding: 7px; border-radius: 8px; background: color-mix(in srgb, var(--fg2-text) 10%, transparent); box-shadow: 0 2px 6px #0003; }
[data-taskbar-style="dock"] .minimized-item .item-glyph { width: 18px; height: 18px; }
[data-taskbar-style="classic"] .taskbar-item.pin-item { width: 36px; border: 1px solid rgba(150, 180, 220, .28); border-radius: 5px; background: rgba(255, 255, 255, .06); }
[data-taskbar-style="classic"] .taskbar-item.pin-item:hover:not([aria-disabled="true"]) { background: rgba(255, 255, 255, .14); }
[data-taskbar-style="classic"] .pin-item.is-on { border-color: #5d8fd0; color: #b3d2ff; }
</style>


