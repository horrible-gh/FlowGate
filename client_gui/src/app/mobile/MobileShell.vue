<template>
  <!-- Phone: one pane and the tabs. Tablet: the chat, with the list and Git · Files beside it (sideways) or over it (upright). -->
  <div
    class="mshell"
    :class="[`is-${layout}`, { 'is-keyboard': keyboardOpen }]"
    :style="viewportStyle"
    data-test="mobile-shell"
  >
    <main class="mshell-main">
      <!-- While a sheet or the drawer is open everything behind it is inert: no focus, no Tab stop, no click. -->
      <div
        v-show="shown.home"
        ref="sideEl"
        class="mshell-side"
        :inert="sideInert || undefined"
        :role="modal === 'drawer' ? 'dialog' : undefined"
        :aria-modal="modal === 'drawer' ? 'true' : undefined"
        :aria-label="layout === 'drawer' ? t('list') : undefined"
        :tabindex="modal === 'drawer' ? -1 : undefined"
        data-test="mobile-tablet-side"
      >
        <section class="mshell-pane is-home" data-test="mobile-pane-home">
          <MobileHome v-if="ctx.state.homeStep === 'home'" />
          <MobileProjectPicker v-else-if="ctx.state.homeStep === 'projects'" />
          <MobileFlowPicker v-else />
        </section>
        <div v-if="tablet" class="mshell-side-foot" data-test="mobile-tablet-side-foot">
          <button
            type="button"
            class="mshell-icon-btn"
            :aria-label="t('home')"
            :title="t('home')"
            data-test="mobile-tablet-home"
            @click="ctx.showHome('home')"
          >
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
              <path d="M4 11l8-7 8 7" /><path d="M6 9.5V20h12V9.5" />
            </svg>
          </button>
          <button
            type="button"
            class="mshell-icon-btn"
            :class="{ 'is-on': alertsOpen }"
            :aria-label="t('alerts')"
            :title="t('alerts')"
            :aria-expanded="alertsOpen"
            data-test="mobile-tablet-alerts"
            @click="openAlerts"
          >
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
              <path d="M6 16V11a6 6 0 0 1 12 0v5l1.5 2h-15z" /><path d="M10 20.5a2 2 0 0 0 4 0" />
            </svg>
          </button>
          <button
            type="button"
            class="mshell-icon-btn"
            :class="{ 'is-on': moreOpen }"
            :aria-label="t('more')"
            :title="t('more')"
            :aria-expanded="moreOpen"
            data-test="mobile-tablet-more"
            @click="ctx.showTab('more')"
          >
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true">
              <circle cx="5" cy="12" r="1.3" /><circle cx="12" cy="12" r="1.3" /><circle cx="19" cy="12" r="1.3" />
            </svg>
          </button>
          <span class="mshell-foot-gap" />
          <button
            v-if="layout === 'sidebar'"
            type="button"
            class="mshell-icon-btn"
            :aria-label="t('collapse')"
            :title="t('collapse')"
            data-test="mobile-tablet-collapse"
            @click="setSidebar(false)"
          >
            <span aria-hidden="true">⇤</span>
          </button>
          <button
            v-else
            type="button"
            class="mshell-icon-btn"
            :aria-label="t('close')"
            :title="t('close')"
            data-test="mobile-drawer-close"
            @click="closeDrawer"
          >
            <span aria-hidden="true">✕</span>
          </button>
        </div>
      </div>
      <section v-show="shown.chat" class="mshell-pane is-chat" :inert="modal !== null || undefined" data-test="mobile-pane-chat">
        <MobileConversation :active="shown.chat" />
      </section>
      <div
        v-show="shown.git || shown.files"
        ref="toolEl"
        class="mshell-tool"
        :inert="toolInert || undefined"
        :role="modal === 'sheet' ? 'dialog' : tablet ? 'region' : undefined"
        :aria-modal="modal === 'sheet' ? 'true' : undefined"
        :aria-label="tablet ? t('tools') : undefined"
        :tabindex="modal === 'sheet' ? -1 : undefined"
        data-test="mobile-tablet-tool"
      >
        <div v-if="tablet" class="mshell-tool-head">
          <div class="mshell-seg" role="tablist" :aria-label="t('tools')">
            <button
              v-for="tab in TOOL_TABS"
              :key="tab"
              type="button"
              role="tab"
              class="mshell-seg-tab"
              :class="{ 'is-on': tab === toolTab }"
              :aria-selected="tab === toolTab"
              :data-tab="tab"
              @click="toolTab = tab"
            ><span class="mshell-seg-label">{{ t(tab) }}</span></button>
          </div>
          <button
            ref="toolCloseBtn"
            type="button"
            class="mshell-icon-btn"
            :aria-label="t('close')"
            :title="t('close')"
            data-test="mobile-tool-close"
            @click="closeTool"
          >
            <span aria-hidden="true">✕</span>
          </button>
        </div>
        <section v-if="visited.git" v-show="shown.git" class="mshell-pane is-tool" data-test="mobile-pane-git">
          <MobileGitPane :active="shown.git" />
        </section>
        <section v-if="visited.files" v-show="shown.files" class="mshell-pane is-tool" data-test="mobile-pane-files">
          <MobileFilesPane :active="shown.files" />
        </section>
      </div>
      <section
        v-if="visited.more"
        v-show="shown.more"
        ref="sheetEl"
        class="mshell-pane is-more"
        :role="tablet ? 'dialog' : undefined"
        :aria-modal="tablet ? 'true' : undefined"
        :aria-label="tablet ? t('more') : undefined"
        :tabindex="tablet ? -1 : undefined"
        data-test="mobile-pane-more"
      >
        <div v-if="tablet" class="mshell-sheet-bar">
          <button
            ref="sheetCloseBtn"
            type="button"
            class="mshell-icon-btn"
            :aria-label="t('close')"
            :title="t('close')"
            data-test="mobile-more-close"
            @click="closeMore"
          >
            <span aria-hidden="true">✕</span>
          </button>
        </div>
        <MobileMorePane ref="morePane" :active="shown.more" />
      </section>
      <section
        v-if="alertsOpen"
        ref="alertsEl"
        class="mshell-pane is-more"
        role="dialog"
        aria-modal="true"
        :aria-label="t('alerts')"
        tabindex="-1"
        data-test="mobile-tablet-alerts-sheet"
      >
        <div class="mshell-sheet-bar">
          <h2 class="mshell-sheet-title">{{ t('alerts') }}</h2>
          <button
            ref="alertsCloseBtn"
            type="button"
            class="mshell-icon-btn"
            :aria-label="t('close')"
            :title="t('close')"
            data-test="mobile-alerts-close"
            @click="closeAlerts"
          >
            <span aria-hidden="true">✕</span>
          </button>
        </div>
        <MoreNotifications />
      </section>
    </main>
    <div v-if="modal" class="mshell-scrim" aria-hidden="true" data-test="mobile-scrim" @click="closeModal" />
    <MobileNav v-if="!tablet" class="mshell-nav" :layout="layout === 'rail' ? 'rail' : 'bottom'" :current="ctx.state.tab" @select="selectTab" />
  </div>
</template>

<script setup lang="ts">
import { computed, defineAsyncComponent, onBeforeUnmount, onMounted, provide, reactive, ref, watch } from 'vue'
import { PHONE_MAX_SHORT_SIDE, useDevice } from '@/core/device'
import MobileNav from './MobileNav.vue'
import { MOBILE_TABLET_CHROME, useMobileContext, type MobileTab, type MobileTabletChrome } from './mobileContext'
import { useMobileFlowTitles } from './useMobileFlowTitles'
import { useMobileMessages } from './mobileMessages'
import MobileFilesPane from './panes/MobileFilesPane.vue'
import MobileGitPane from './panes/MobileGitPane.vue'
import MobileMorePane from './panes/MobileMorePane.vue'
import MobileConversation from './screens/MobileConversation.vue'
import MobileFlowPicker from './screens/MobileFlowPicker.vue'
import MobileHome from './screens/MobileHome.vue'
import MobileProjectPicker from './screens/MobileProjectPicker.vue'

const MoreNotifications = defineAsyncComponent(() => import('./panes/more/MoreNotifications.vue'))

type Layout = 'bottom' | 'rail' | 'sidebar' | 'drawer'
type ToolTab = 'git' | 'files'
type Modal = 'more' | 'alerts' | 'drawer' | 'sheet'

const TOOL_TABS: readonly ToolTab[] = ['git', 'files']

const ctx = useMobileContext()
const device = useDevice()
// Flow names the server gives later (first replies, a PC rename) reach the tree and the open Flow's name.
useMobileFlowTitles()

const t = useMobileMessages('tablet', {
  ko: { list: '목록', tools: 'Git·소스', git: 'Git', files: '소스', home: '홈', alerts: '알림', more: '더보기', collapse: '목록 접기', close: '닫기' },
  en: { list: 'List', tools: 'Git · Source', git: 'Git', files: 'Source', home: 'Home', alerts: 'Notifications', more: 'More', collapse: 'Hide list', close: 'Close' },
  ja: { list: '一覧', tools: 'Git・ソース', git: 'Git', files: 'ソース', home: 'ホーム', alerts: '通知', more: 'その他', collapse: '一覧を閉じる', close: '閉じる' },
})

// The device kind follows the screen; a window narrower than a phone's short side gets the phone layout.
const SIDEBAR_MIN_WIDTH = 900
// Below this width opening the Git · Files panel folds the sidebar (1024px: chat 664px instead of 384px).
const AUTO_COLLAPSE_BELOW = 1180
const SIDEBAR_KEY = 'fg_mobile_sidebar_collapsed'
const windowWidth = ref(typeof window !== 'undefined' ? window.innerWidth : 0)

const layout = computed<Layout>(() => {
  const kind = device.kind.value
  if (kind === 'phone-landscape') return 'rail'
  if (kind === 'tablet-portrait' || kind === 'tablet-landscape') {
    if (windowWidth.value < PHONE_MAX_SHORT_SIDE) return 'bottom'
    return kind === 'tablet-landscape' && windowWidth.value >= SIDEBAR_MIN_WIDTH ? 'sidebar' : 'drawer'
  }
  return 'bottom'
})
const isTabletLayout = (value: Layout | undefined) => value === 'sidebar' || value === 'drawer'
const tablet = computed(() => isTabletLayout(layout.value))

const toolTab = ref<ToolTab>('git')
const toolOpen = ref(false)
const drawerOpen = ref(false)
const moreOpen = ref(false)
const alertsOpen = ref(false)
const sidebarCollapsed = ref(readSidebarCollapsed())
const sidebarAutoCollapsed = ref(false)
const sidebarShown = computed(() => !sidebarCollapsed.value && !sidebarAutoCollapsed.value)

function readSidebarCollapsed(): boolean {
  try {
    return localStorage.getItem(SIDEBAR_KEY) === '1'
  } catch {
    return false
  }
}

watch(sidebarCollapsed, (collapsed) => {
  try {
    localStorage.setItem(SIDEBAR_KEY, collapsed ? '1' : '0')
  } catch {
    // Storage off: the choice lasts until reload.
  }
})

/** The sheet or drawer that covers the chat (with the scrim), if any. */
const modal = computed<Modal | null>(() => {
  if (!tablet.value) return null
  if (moreOpen.value) return 'more'
  if (alertsOpen.value) return 'alerts'
  if (layout.value !== 'drawer') return null
  if (drawerOpen.value) return 'drawer'
  return toolOpen.value ? 'sheet' : null
})
const sideInert = computed(() => modal.value !== null && modal.value !== 'drawer')
const toolInert = computed(() => modal.value !== null && modal.value !== 'sheet')

// Tablet tab = what is in front ('more', 'home' for the drawer, else 'chat'); a pane asking for a tab opens that part.
function frontTab(): MobileTab {
  if (moreOpen.value) return 'more'
  if (layout.value === 'drawer' && drawerOpen.value) return 'home'
  return 'chat'
}

function syncTab(): void {
  const tab = frontTab()
  if (ctx.state.tab !== tab) ctx.showTab(tab)
}

function applyAutoCollapse(): void {
  if (layout.value !== 'sidebar' || !toolOpen.value || sidebarCollapsed.value) return
  if (windowWidth.value < AUTO_COLLAPSE_BELOW) sidebarAutoCollapsed.value = true
}

function setSidebar(show: boolean): void {
  sidebarCollapsed.value = !show
  sidebarAutoCollapsed.value = false
}

function openTool(tab?: ToolTab): void {
  if (tab) toolTab.value = tab
  drawerOpen.value = false
  if (toolOpen.value) return
  toolOpen.value = true
  applyAutoCollapse()
}

// Only a sidebar the panel folded comes back; one the user folded stays folded.
function closeTool(): void {
  toolOpen.value = false
  sidebarAutoCollapsed.value = false
}

function closeDrawer(): void {
  drawerOpen.value = false
  syncTab()
}

const morePane = ref<InstanceType<typeof MobileMorePane> | null>(null)

/** Leave More; with unsaved edits there it asks first, and stays when they are to be kept. */
function leaveMore(go: () => void): void {
  if (!morePane.value?.holds?.()) go()
  else void morePane.value.release().then((left) => { if (left) go() })
}

function closeMore(): void {
  leaveMore(() => {
    moreOpen.value = false
    syncTab()
  })
}

function selectTab(tab: MobileTab): void {
  if (ctx.state.tab === 'more' && tab !== 'more') leaveMore(() => ctx.showTab(tab))
  else ctx.showTab(tab)
}

function openAlerts(): void {
  moreOpen.value = false
  drawerOpen.value = false
  alertsOpen.value = true
  syncTab()
}

function closeAlerts(): void {
  alertsOpen.value = false
}

function closeModal(): void {
  if (modal.value === 'more') closeMore()
  else if (modal.value === 'alerts') closeAlerts()
  else if (modal.value === 'drawer') closeDrawer()
  else if (modal.value === 'sheet') closeTool()
}

function toggleList(): void {
  if (layout.value === 'sidebar') setSidebar(!sidebarShown.value)
  else if (layout.value === 'drawer') {
    drawerOpen.value = true
    syncTab()
  }
}

function toggleTool(): void {
  if (toolOpen.value) closeTool()
  else openTool()
  syncTab()
}

function handleTab(tab: MobileTab, entering = false): void {
  if (!tablet.value) return
  moreOpen.value = tab === 'more'
  if (tab !== 'chat') alertsOpen.value = false
  if (tab === 'more') drawerOpen.value = false
  else if (tab === 'home') {
    if (layout.value === 'drawer') drawerOpen.value = true
    else if (!entering) setSidebar(true)
  } else if (tab === 'git' || tab === 'files') openTool(tab)
  else drawerOpen.value = false
  syncTab()
}

watch(
  () => ctx.state.tab,
  (tab) => handleTab(tab),
)

// A Flow opened from the notifications sheet closes it.
watch(
  () => ctx.state.flow,
  () => {
    alertsOpen.value = false
  },
)

watch(
  layout,
  (now, before) => {
    // A drawer left open turns into the shown sidebar.
    const keepList = now === 'sidebar' && before === 'drawer' && drawerOpen.value
    if (now !== 'drawer') drawerOpen.value = false
    if (!isTabletLayout(now)) {
      alertsOpen.value = false
      return
    }
    if (keepList) setSidebar(true)
    else applyAutoCollapse()
    if (isTabletLayout(before)) syncTab()
    else handleTab(ctx.state.tab, true)
  },
  { immediate: true },
)

const chrome: MobileTabletChrome = reactive({
  visible: tablet,
  listShown: computed(() => (layout.value === 'drawer' ? drawerOpen.value : layout.value === 'sidebar' && sidebarShown.value)),
  toolOpen: computed(() => toolOpen.value),
  toggleList,
  toggleTool,
})
provide(MOBILE_TABLET_CHROME, chrome)

const shown = computed(() => {
  const tab = ctx.state.tab
  if (tablet.value) {
    return {
      home: layout.value === 'drawer' ? drawerOpen.value : sidebarShown.value,
      chat: true,
      git: toolOpen.value && toolTab.value === 'git',
      files: toolOpen.value && toolTab.value === 'files',
      more: moreOpen.value,
    }
  }
  return { home: tab === 'home', chat: tab === 'chat', git: tab === 'git', files: tab === 'files', more: tab === 'more' }
})

// A pane is mounted when it is first shown and then kept.
const visited = reactive({ git: false, files: false, more: false })
watch(
  shown,
  (now) => {
    for (const pane of ['git', 'files', 'more'] as const) if (now[pane]) visited[pane] = true
  },
  { immediate: true },
)

// Tablet: a newly opened Flow moves the list from Home on to that Flow's project tree.
watch(
  [tablet, () => ctx.state.flow?.flowId ?? null],
  ([isTablet, flowId]) => {
    if (!isTablet || flowId === null || ctx.state.homeStep !== 'home') return
    const tab = ctx.state.tab
    ctx.showHome('flows')
    ctx.showTab(tab)
  },
  { immediate: true },
)

// The sheets and the drawer are modal: focus moves into one when it opens and back to what opened it when it closes.
const sideEl = ref<HTMLElement | null>(null)
const toolEl = ref<HTMLElement | null>(null)
const toolCloseBtn = ref<HTMLButtonElement | null>(null)
const sheetEl = ref<HTMLElement | null>(null)
const sheetCloseBtn = ref<HTMLButtonElement | null>(null)
const alertsEl = ref<HTMLElement | null>(null)
const alertsCloseBtn = ref<HTMLButtonElement | null>(null)
let opener: HTMLElement | null = null

function modalEl(which: Modal): HTMLElement | null {
  if (which === 'more') return sheetEl.value
  if (which === 'alerts') return alertsEl.value
  return which === 'drawer' ? sideEl.value : toolEl.value
}

function focusTarget(which: Modal): HTMLElement | null {
  if (which === 'more') return sheetCloseBtn.value ?? sheetEl.value
  if (which === 'alerts') return alertsCloseBtn.value ?? alertsEl.value
  return which === 'drawer' ? sideEl.value : (toolCloseBtn.value ?? toolEl.value)
}

watch(modal, (now, before) => {
  if (now && !before) opener = document.activeElement instanceof HTMLElement ? document.activeElement : null
})

watch(
  modal,
  (now, before) => {
    if (now) {
      if (now !== before) focusTarget(now)?.focus()
      return
    }
    if (!before) return
    // Give focus back unless the user already put it somewhere else.
    const active = document.activeElement
    if (!active || active === document.body || modalEl(before)?.contains(active)) opener?.focus()
    opener = null
  },
  { flush: 'post' },
)

function onKeydown(event: KeyboardEvent): void {
  if (event.key === 'Escape' && !event.defaultPrevented && modal.value) closeModal()
}

// The on-screen keyboard shrinks the visual viewport, not the page: the shell follows the visual viewport so the
// chat input stays right above the keyboard.
const viewportHeight = ref<number | null>(null)
const viewportTop = ref(0)
const layoutHeight = ref(0)

function syncViewport(): void {
  const vv = window.visualViewport
  windowWidth.value = window.innerWidth
  layoutHeight.value = window.innerHeight
  if (!vv) return
  viewportHeight.value = vv.height
  viewportTop.value = vv.offsetTop
}

const keyboardOpen = computed(() => viewportHeight.value !== null && viewportHeight.value < layoutHeight.value * 0.8)
const viewportStyle = computed(() =>
  viewportHeight.value === null ? undefined : { height: `${viewportHeight.value}px`, top: `${viewportTop.value}px` },
)

onMounted(() => {
  syncViewport()
  window.visualViewport?.addEventListener('resize', syncViewport)
  window.visualViewport?.addEventListener('scroll', syncViewport)
  window.addEventListener('resize', syncViewport)
  window.addEventListener('keydown', onKeydown)
})

onBeforeUnmount(() => {
  window.visualViewport?.removeEventListener('resize', syncViewport)
  window.visualViewport?.removeEventListener('scroll', syncViewport)
  window.removeEventListener('resize', syncViewport)
  window.removeEventListener('keydown', onKeydown)
})
</script>

<style scoped>
.mshell {
  position: fixed;
  top: 0;
  left: 0;
  right: 0;
  height: 100vh;
  height: 100dvh;
  display: grid;
  overflow: hidden;
  color: var(--fg2-text);
  font-family: var(--fg2-font);
}

.mshell.is-bottom {
  grid-template-columns: minmax(0, 1fr);
  grid-template-rows: minmax(0, 1fr) auto;
}

.mshell.is-rail {
  grid-template-columns: auto minmax(0, 1fr);
  grid-template-rows: minmax(0, 1fr);
}

.mshell.is-rail .mshell-nav {
  grid-row: 1;
  grid-column: 1;
}

.mshell.is-rail .mshell-main {
  grid-column: 2;
}

/* With the keyboard up the bottom tabs give their room to the chat. */
.mshell.is-bottom.is-keyboard .mshell-nav {
  display: none;
}

.mshell-main {
  min-width: 0;
  min-height: 0;
  padding: var(--fg2-safe-top) var(--fg2-safe-right) 0 var(--fg2-safe-left);
}

.mshell.is-rail .mshell-main {
  padding-left: 0;
  padding-bottom: var(--fg2-safe-bottom);
}

.mshell-pane {
  height: 100%;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

/* The list and Git · Files holders: on a phone each is one full pane like the chat. */
.mshell-side,
.mshell-tool {
  height: 100%;
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.mshell-side > .mshell-pane,
.mshell-tool > .mshell-pane {
  flex: 1 1 auto;
  height: auto;
}

/* ── Tablet: the chat is the page. ── */
.mshell.is-sidebar,
.mshell.is-drawer {
  grid-template-columns: minmax(0, 1fr);
  grid-template-rows: minmax(0, 1fr);
}

.mshell.is-sidebar .mshell-main,
.mshell.is-drawer .mshell-main {
  display: grid;
  grid-template-rows: minmax(0, 1fr);
  padding-bottom: var(--fg2-safe-bottom);
}

.mshell.is-sidebar .mshell-pane.is-chat,
.mshell.is-drawer .mshell-pane.is-chat {
  grid-area: chat;
}

/* Sideways: [sidebar 280 | chat | Git · Files 360]; a hidden side takes no room. */
.mshell.is-sidebar .mshell-main {
  grid-template-columns: auto minmax(0, 1fr) auto;
  grid-template-areas: 'side chat tool';
}

.mshell.is-sidebar .mshell-side {
  grid-area: side;
  width: 280px;
  border-right: 1px solid var(--fg2-line-strong);
}

.mshell.is-sidebar .mshell-tool {
  grid-area: tool;
  width: 360px;
  border-left: 1px solid var(--fg2-line-strong);
}

/* Upright: the chat alone; the list is a drawer from the left, Git · Files a sheet from the right. */
.mshell.is-drawer .mshell-main {
  grid-template-columns: minmax(0, 1fr);
  grid-template-areas: 'chat';
}

.mshell.is-drawer .mshell-side,
.mshell.is-drawer .mshell-tool {
  position: fixed;
  top: 0;
  bottom: 0;
  z-index: 30;
  height: auto;
  background: var(--fg2-bg);
  box-shadow: var(--fg2-pop-shadow);
}

.mshell.is-drawer .mshell-side {
  left: 0;
  width: min(320px, 90vw);
  padding: var(--fg2-safe-top) 0 var(--fg2-safe-bottom) var(--fg2-safe-left);
  border-right: 1px solid var(--fg2-line-strong);
}

.mshell.is-drawer .mshell-tool {
  right: 0;
  width: min(420px, 90vw);
  padding: var(--fg2-safe-top) var(--fg2-safe-right) var(--fg2-safe-bottom) 0;
  border-left: 1px solid var(--fg2-line-strong);
}

.mshell-side:focus,
.mshell-tool:focus {
  outline: none;
}

.mshell-side-foot,
.mshell-tool-head,
.mshell-sheet-bar {
  flex: none;
  display: flex;
  align-items: center;
  height: 44px;
  padding: 0 8px;
  background: var(--fg2-panel);
}

.mshell-side-foot {
  gap: 12px;
  border-top: 1px solid var(--fg2-line);
}

.mshell-foot-gap {
  flex: 1;
}

.mshell-tool-head {
  gap: 12px;
  border-bottom: 1px solid var(--fg2-line);
}

.mshell-sheet-bar {
  justify-content: flex-end;
}

.mshell-sheet-title {
  flex: 1;
  min-width: 0;
  margin: 0 0 0 4px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: var(--fg2-fs-body);
  font-weight: 700;
}

.mshell-seg {
  flex: 1;
  min-width: 0;
  display: flex;
  gap: 2px;
  padding: 2px;
  border: 1px solid var(--fg2-line-strong);
  border-radius: var(--fg2-control-radius);
  background: var(--fg2-control-surface-flat);
}

.mshell-seg-tab {
  position: relative;
  flex: 1 1 0;
  min-width: 0;
  height: 30px;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 0 8px;
  border: 0;
  border-radius: var(--fg2-control-radius-sm);
  background: transparent;
  color: var(--fg2-muted);
  font: inherit;
  font-size: var(--fg2-fs-body);
  cursor: pointer;
}

/* The whole 44px row height is the tab's target; the label, not the button, clips. */
.mshell-seg-tab::after {
  content: '';
  position: absolute;
  inset: -7px 0;
}

.mshell-seg-label {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.mshell-seg-tab.is-on {
  background: var(--fg2-status-info-bg);
  color: var(--fg2-status-info-fg);
  font-weight: 700;
}

/* A 32px icon button; the clear ::after makes the 44px target. */
.mshell-icon-btn {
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
  color: var(--fg2-text);
  font: inherit;
  font-size: 16px;
  cursor: pointer;
}

.mshell-icon-btn::after {
  content: '';
  position: absolute;
  inset: -6px;
}

.mshell-icon-btn svg {
  width: 20px;
  height: 20px;
}

.mshell-icon-btn.is-on {
  color: var(--fg2-status-info-fg);
}

.mshell-scrim {
  position: fixed;
  inset: 0;
  z-index: 29;
  /* The theme background, 60% opaque: the scrim follows the theme like every other colour here. */
  background: color-mix(in srgb, var(--fg2-bg) 60%, transparent);
}

/* More, on a tablet: a sheet over the right edge. */
.mshell.is-sidebar .mshell-pane.is-more,
.mshell.is-drawer .mshell-pane.is-more {
  position: fixed;
  top: 0;
  right: 0;
  bottom: 0;
  z-index: 31;
  width: min(420px, 90vw);
  height: auto;
  padding: var(--fg2-safe-top) var(--fg2-safe-right) var(--fg2-safe-bottom) 0;
  border-left: 1px solid var(--fg2-line-strong);
  background: var(--fg2-bg);
  box-shadow: var(--fg2-pop-shadow);
}

.mshell-seg-tab:focus-visible,
.mshell-icon-btn:focus-visible {
  outline: 2px solid var(--fg2-focus);
  outline-offset: -2px;
}
</style>
