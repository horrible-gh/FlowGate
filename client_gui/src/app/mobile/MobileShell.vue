<template>
  <!-- The phone / tablet screen. Phone: one pane at a time and the five tabs (bottom bar, or a left rail on a phone held
       sideways). Tablet: two columns held upright ([프로젝트 · Git · 파일] | 대화), three held sideways (프로젝트 | 대화 |
       [Git · 파일]); More opens from the column head as a sheet. A tablet window too narrow for three columns (a split
       window) gets two, and one narrower than a phone's gets the phone layout. Every layout is the same tree with other
       grid areas, so turning the device or resizing the window keeps every pane and what was typed. -->
  <div
    class="mshell"
    :class="[`is-${layout}`, { 'is-keyboard': keyboardOpen }]"
    :style="viewportStyle"
    data-test="mobile-shell"
  >
    <main class="mshell-main">
      <div v-if="tablet" class="mshell-tabs" :inert="sheetOpen || undefined" data-test="mobile-tablet-tabs">
        <div class="mshell-seg" role="tablist" :aria-label="t('label')">
          <button
            v-for="tab in columnTabs"
            :key="tab"
            type="button"
            role="tab"
            class="mshell-seg-tab"
            :class="{ 'is-on': tab === columnTab }"
            :aria-selected="tab === columnTab"
            :data-tab="tab"
            @click="selectColumn(tab)"
          >{{ t(tab) }}</button>
        </div>
        <button
          ref="moreBtn"
          type="button"
          class="mshell-more-btn"
          :class="{ 'is-on': shown.more }"
          :aria-label="t('more')"
          :title="t('more')"
          :aria-expanded="shown.more"
          data-test="mobile-tablet-more"
          @click="ctx.showTab('more')"
        >
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true">
            <circle cx="5" cy="12" r="1.3" /><circle cx="12" cy="12" r="1.3" /><circle cx="19" cy="12" r="1.3" />
          </svg>
        </button>
      </div>
      <!-- While the More sheet is open everything behind it is inert: no focus, no Tab stop, no click. -->
      <section v-show="shown.home" class="mshell-pane is-home" :inert="sheetOpen || undefined" data-test="mobile-pane-home">
        <MobileHome v-if="ctx.state.homeStep === 'home'" />
        <MobileProjectPicker v-else-if="ctx.state.homeStep === 'projects'" />
        <MobileFlowPicker v-else />
      </section>
      <section v-show="shown.chat" class="mshell-pane is-chat" :inert="sheetOpen || undefined" data-test="mobile-pane-chat">
        <MobileConversation :active="shown.chat" />
      </section>
      <section
        v-if="visited.git"
        v-show="shown.git"
        class="mshell-pane is-tool"
        :inert="sheetOpen || undefined"
        data-test="mobile-pane-git"
      >
        <MobileGitPane :active="shown.git" />
      </section>
      <section
        v-if="visited.files"
        v-show="shown.files"
        class="mshell-pane is-tool"
        :inert="sheetOpen || undefined"
        data-test="mobile-pane-files"
      >
        <MobileFilesPane :active="shown.files" />
      </section>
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
            class="mshell-sheet-close"
            :aria-label="t('close')"
            :title="t('close')"
            data-test="mobile-more-close"
            @click="closeMore"
          >
            <span aria-hidden="true">✕</span>
          </button>
        </div>
        <MobileMorePane :active="shown.more" />
      </section>
    </main>
    <div v-if="tablet && shown.more" class="mshell-scrim" aria-hidden="true" @click="closeMore" />
    <MobileNav v-if="!tablet" class="mshell-nav" :layout="layout === 'rail' ? 'rail' : 'bottom'" :current="ctx.state.tab" @select="ctx.showTab" />
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { PHONE_MAX_SHORT_SIDE, useDevice } from '@/core/device'
import MobileNav from './MobileNav.vue'
import { useMobileContext } from './mobileContext'
import { useMobileMessages } from './mobileMessages'
import MobileFilesPane from './panes/MobileFilesPane.vue'
import MobileGitPane from './panes/MobileGitPane.vue'
import MobileMorePane from './panes/MobileMorePane.vue'
import MobileConversation from './screens/MobileConversation.vue'
import MobileFlowPicker from './screens/MobileFlowPicker.vue'
import MobileHome from './screens/MobileHome.vue'
import MobileProjectPicker from './screens/MobileProjectPicker.vue'

type ColumnTab = 'project' | 'git' | 'files'
type ToolTab = 'git' | 'files'

const ctx = useMobileContext()
const device = useDevice()

const t = useMobileMessages('tablet', {
  ko: { label: '칸 메뉴', project: '프로젝트', git: 'Git', files: '파일', more: '더보기', close: '닫기' },
  en: { label: 'Panel menu', project: 'Project', git: 'Git', files: 'Files', more: 'More', close: 'Close' },
  ja: { label: 'パネルメニュー', project: 'プロジェクト', git: 'Git', files: 'ファイル', more: 'その他', close: '閉じる' },
})

// The device kind follows the screen, not the window, so a tablet in a split window stays a tablet. The layout also
// looks at the window width: three columns need THREE_COLUMN_MIN_WIDTH, and a window narrower than a phone's short
// side (the phone / tablet line) gets the phone layout, so the chat and the tabs always keep a usable width.
const THREE_COLUMN_MIN_WIDTH = 900
const windowWidth = ref(typeof window !== 'undefined' ? window.innerWidth : 0)

const layout = computed<'bottom' | 'rail' | 'two' | 'three'>(() => {
  const kind = device.kind.value
  if (kind === 'phone-landscape') return 'rail'
  if (kind === 'tablet-portrait' || kind === 'tablet-landscape') {
    if (windowWidth.value < PHONE_MAX_SHORT_SIDE) return 'bottom'
    return kind === 'tablet-landscape' && windowWidth.value >= THREE_COLUMN_MIN_WIDTH ? 'three' : 'two'
  }
  return 'bottom'
})
/** Laid out in tablet columns (two or three). */
const tablet = computed(() => layout.value === 'two' || layout.value === 'three')

// Tablet columns. Upright, the left column shows one of 프로젝트 · Git · 파일; sideways, 프로젝트 gets its own column on the
// left and the tabbed column moves to the right with Git · 파일. The mobile context's tab drives both, so a pane
// that asks for a tab (Home → flows, a Flow opened, Git) works as on a phone.
const sideTab = ref<ColumnTab>('project')
const toolTab = ref<ToolTab>('git')
const moreOpen = ref(false)

watch(
  () => ctx.state.tab,
  (tab) => {
    if (tab === 'home') sideTab.value = 'project'
    else if (tab === 'git' || tab === 'files') sideTab.value = toolTab.value = tab
    moreOpen.value = tab === 'more'
  },
  { immediate: true },
)

const columnTabs = computed<ColumnTab[]>(() => (layout.value === 'three' ? ['git', 'files'] : ['project', 'git', 'files']))
const columnTab = computed<ColumnTab>(() => (layout.value === 'three' ? toolTab.value : sideTab.value))

function selectColumn(tab: ColumnTab): void {
  ctx.showTab(tab === 'project' ? 'home' : tab)
}

function closeMore(): void {
  moreOpen.value = false
  if (ctx.state.tab === 'more') ctx.showTab(sideTab.value === 'project' ? 'home' : sideTab.value)
}

const shown = computed(() => {
  const tab = ctx.state.tab
  switch (layout.value) {
    case 'two':
      return {
        home: sideTab.value === 'project',
        chat: true,
        git: sideTab.value === 'git',
        files: sideTab.value === 'files',
        more: moreOpen.value,
      }
    case 'three':
      return { home: true, chat: true, git: toolTab.value === 'git', files: toolTab.value === 'files', more: moreOpen.value }
    default:
      return { home: tab === 'home', chat: tab === 'chat', git: tab === 'git', files: tab === 'files', more: tab === 'more' }
  }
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

// Opening a Flow from the Home cards (이어서 하기) leaves the Home step on 'home'. On a tablet the project column stays
// beside the chat, so it moves on to the open Flow's project tree (the Flow's project is already current). Only a newly
// opened Flow moves it: right after sign-in no Flow is open and Home stays, and the tree's 홈으로 still goes back to
// Home. The phone keeps its Home tab as it was.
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

// The More sheet on a tablet is modal: the panes behind it are inert while it is open (see the template), focus moves
// to its close button when it opens and back to the ⋯ button when it closes.
const sheetOpen = computed(() => tablet.value && moreOpen.value)
const moreBtn = ref<HTMLButtonElement | null>(null)
const sheetEl = ref<HTMLElement | null>(null)
const sheetCloseBtn = ref<HTMLButtonElement | null>(null)

watch(
  sheetOpen,
  (open, wasOpen) => {
    if (open) {
      const target = sheetCloseBtn.value ?? sheetEl.value
      target?.focus()
      return
    }
    if (!wasOpen) return
    // Give focus back unless the user already put it somewhere else.
    const active = document.activeElement
    if (!active || active === document.body || sheetEl.value?.contains(active)) moreBtn.value?.focus()
  },
  { flush: 'post' },
)

function onKeydown(event: KeyboardEvent): void {
  if (event.key === 'Escape' && !event.defaultPrevented && sheetOpen.value) closeMore()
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

/* ── Tablet: two columns upright, three sideways. ── */
.mshell.is-two,
.mshell.is-three {
  grid-template-columns: minmax(0, 1fr);
  grid-template-rows: minmax(0, 1fr);
}

.mshell.is-two .mshell-main,
.mshell.is-three .mshell-main {
  display: grid;
  grid-template-rows: auto minmax(0, 1fr);
  padding-bottom: var(--fg2-safe-bottom);
}

.mshell.is-two .mshell-main {
  /* 40 : 60, the left column at least 300px for its three tabs but never more than half: the chat always keeps half
     of a narrow window, and the columns never add up to more than the window. */
  grid-template-columns: minmax(min(300px, 50%), 2fr) minmax(0, 3fr);
  grid-template-areas:
    'tabs chat'
    'side chat';
}

.mshell.is-three .mshell-main {
  /* 27 : 43 : 30 of the width, and only from THREE_COLUMN_MIN_WIDTH up (narrower windows get two columns), so at
     900px the columns are about 243 / 387 / 270px and none of them is squeezed out or cut off. */
  grid-template-columns: minmax(0, 27fr) minmax(0, 43fr) minmax(0, 30fr);
  grid-template-areas:
    'project chat tabs'
    'project chat side';
}

.mshell-tabs {
  grid-area: tabs;
  display: flex;
  align-items: center;
  gap: 6px;
  min-height: 52px;
  padding: 4px 8px;
  border-bottom: 1px solid var(--fg2-line);
  background: var(--fg2-panel);
}

.mshell.is-two .mshell-pane.is-home,
.mshell.is-two .mshell-pane.is-tool,
.mshell.is-three .mshell-pane.is-tool {
  grid-area: side;
}

.mshell.is-three .mshell-pane.is-home {
  grid-area: project;
  border-right: 1px solid var(--fg2-line-strong);
}

.mshell.is-two .mshell-pane.is-chat,
.mshell.is-three .mshell-pane.is-chat {
  grid-area: chat;
}

.mshell.is-two .mshell-pane.is-chat {
  border-left: 1px solid var(--fg2-line-strong);
}

.mshell.is-three .mshell-tabs,
.mshell.is-three .mshell-pane.is-tool {
  border-left: 1px solid var(--fg2-line-strong);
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
  flex: 1 1 0;
  min-width: 0;
  min-height: 44px;
  padding: 0 8px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  border: 0;
  border-radius: var(--fg2-control-radius-sm);
  background: transparent;
  color: var(--fg2-muted);
  font: inherit;
  font-size: var(--fg2-fs-body);
  cursor: pointer;
}

.mshell-seg-tab.is-on {
  background: var(--fg2-status-info-bg);
  color: var(--fg2-status-info-fg);
  font-weight: 700;
}

.mshell-more-btn,
.mshell-sheet-close {
  flex: none;
  width: 44px;
  height: 44px;
  display: grid;
  place-items: center;
  border: 0;
  border-radius: var(--fg2-control-radius);
  background: transparent;
  color: var(--fg2-text);
  font: inherit;
  cursor: pointer;
}

.mshell-more-btn svg {
  width: 22px;
  height: 22px;
}

.mshell-more-btn.is-on {
  color: var(--fg2-status-info-fg);
}

/* More, on a tablet: a sheet over the right edge. */
.mshell-scrim {
  position: fixed;
  inset: 0;
  z-index: 29;
  /* The theme background, 60% opaque: the scrim follows the theme like every other colour here. */
  background: color-mix(in srgb, var(--fg2-bg) 60%, transparent);
}

.mshell.is-two .mshell-pane.is-more,
.mshell.is-three .mshell-pane.is-more {
  position: fixed;
  top: 0;
  right: 0;
  bottom: 0;
  z-index: 30;
  width: min(420px, 90vw);
  height: auto;
  padding: var(--fg2-safe-top) var(--fg2-safe-right) var(--fg2-safe-bottom) 0;
  border-left: 1px solid var(--fg2-line-strong);
  background: var(--fg2-bg);
  box-shadow: var(--fg2-pop-shadow);
}

.mshell-sheet-bar {
  flex: none;
  display: flex;
  justify-content: flex-end;
  padding: 4px 8px 0;
  background: var(--fg2-panel);
}

.mshell-seg-tab:focus-visible,
.mshell-more-btn:focus-visible,
.mshell-sheet-close:focus-visible {
  outline: 2px solid var(--fg2-focus);
  outline-offset: -2px;
}
</style>
