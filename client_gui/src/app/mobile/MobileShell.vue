<template>
  <!-- The phone / tablet screen: one pane at a time and the five tabs (bottom bar, or a left rail on a phone held
       sideways). The same tree serves both layouts, so turning the phone keeps every pane and what was typed. -->
  <div
    class="mshell"
    :class="[`is-${layout}`, { 'is-keyboard': keyboardOpen }]"
    :style="viewportStyle"
    data-test="mobile-shell"
  >
    <main class="mshell-main">
      <section v-show="ctx.state.tab === 'home'" class="mshell-pane" data-test="mobile-pane-home">
        <MobileHome v-if="ctx.state.homeStep === 'home'" />
        <MobileProjectPicker v-else-if="ctx.state.homeStep === 'projects'" />
        <MobileFlowPicker v-else />
      </section>
      <section v-show="ctx.state.tab === 'chat'" class="mshell-pane" data-test="mobile-pane-chat">
        <MobileConversation :active="ctx.state.tab === 'chat'" />
      </section>
      <section v-if="visited.git" v-show="ctx.state.tab === 'git'" class="mshell-pane" data-test="mobile-pane-git">
        <MobileGitPane :active="ctx.state.tab === 'git'" />
      </section>
      <section v-if="visited.files" v-show="ctx.state.tab === 'files'" class="mshell-pane" data-test="mobile-pane-files">
        <MobileFilesPane :active="ctx.state.tab === 'files'" />
      </section>
      <section v-if="visited.more" v-show="ctx.state.tab === 'more'" class="mshell-pane" data-test="mobile-pane-more">
        <MobileMorePane :active="ctx.state.tab === 'more'" />
      </section>
    </main>
    <MobileNav class="mshell-nav" :layout="layout" :current="ctx.state.tab" @select="ctx.showTab" />
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useDevice } from '@/core/device'
import MobileNav from './MobileNav.vue'
import { useMobileContext } from './mobileContext'
import MobileFilesPane from './panes/MobileFilesPane.vue'
import MobileGitPane from './panes/MobileGitPane.vue'
import MobileMorePane from './panes/MobileMorePane.vue'
import MobileConversation from './screens/MobileConversation.vue'
import MobileFlowPicker from './screens/MobileFlowPicker.vue'
import MobileHome from './screens/MobileHome.vue'
import MobileProjectPicker from './screens/MobileProjectPicker.vue'

const ctx = useMobileContext()
const device = useDevice()

// Tablets keep the phone portrait frame for now; only a phone held sideways moves the tabs to the left.
const layout = computed<'bottom' | 'rail'>(() => (device.kind.value === 'phone-landscape' ? 'rail' : 'bottom'))

// A pane is mounted when it is first shown and then kept.
const visited = reactive({ git: false, files: false, more: false })
watch(
  () => ctx.state.tab,
  (tab) => {
    if (tab === 'git' || tab === 'files' || tab === 'more') visited[tab] = true
  },
  { immediate: true },
)

// The on-screen keyboard shrinks the visual viewport, not the page: the shell follows the visual viewport so the
// chat input stays right above the keyboard.
const viewportHeight = ref<number | null>(null)
const viewportTop = ref(0)
const layoutHeight = ref(0)

function syncViewport(): void {
  const vv = window.visualViewport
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
})

onBeforeUnmount(() => {
  window.visualViewport?.removeEventListener('resize', syncViewport)
  window.visualViewport?.removeEventListener('scroll', syncViewport)
  window.removeEventListener('resize', syncViewport)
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
</style>
