<template>
  <section class="workspace-pane" :class="{ 'is-hidden': !shown }" :inert="!shown || undefined" :data-pane="tab.key" data-test="workspace-pane">
    <RouterView :route="tab.route.value" v-slot="{ Component }">
      <slot :component="Component" />
    </RouterView>
  </section>
</template>

<script setup lang="ts">
// One tab screen of the workspace. The screens inside are the ordinary route screens; what they get from vue-router
// here is this tab's own: `useRoute()` and `RouterView` read the tab's address, not the address bar, and `useRouter()`
// moves the address bar only while the tab is shown (a screen in the background, e.g. one that finds its project gone,
// moves within its tab). Hidden, the screen keeps its layout and takes no input.
import { provide, shallowReactive } from 'vue'
import { RouterView, routeLocationKey, routerKey, START_LOCATION, useRouter, type RouteLocationNormalizedLoaded, type RouteLocationRaw, type Router } from 'vue-router'
import { providePane } from '@/core/overlay/panes'
import type { Workspace, WorkspaceTab } from './workspace'

const props = defineProps<{ tab: WorkspaceTab; workspace: Workspace; shown: boolean }>()

const router = useRouter()
// The frame keys a pane by its tab, so the tab of a mounted pane never changes.
const { key, route } = props.tab

providePane(key)

const paneRoute = {} as RouteLocationNormalizedLoaded
for (const field of Object.keys(START_LOCATION) as (keyof RouteLocationNormalizedLoaded)[]) {
  Object.defineProperty(paneRoute, field, { get: () => route.value[field], enumerable: true })
}
provide(routeLocationKey, shallowReactive(paneRoute))

const isShown = () => props.workspace.current.value === key
const paneRouter: Router = Object.create(router, {
  currentRoute: { value: route, enumerable: true },
  resolve: { value: (to: RouteLocationRaw, from?: RouteLocationNormalizedLoaded) => router.resolve(to, from ?? route.value) },
  push: { value: (to: RouteLocationRaw) => (isShown() ? router.push(to) : props.workspace.moveHidden(key, to)) },
  replace: { value: (to: RouteLocationRaw) => (isShown() ? router.replace(to) : props.workspace.moveHidden(key, to)) },
})
provide(routerKey, paneRouter)
</script>

<style scoped>
.workspace-pane {
  position: absolute;
  inset: 0;
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  overflow: auto;
}

/* The Designer keeps its canvas size, and every screen its scroll places, while another tab is shown. */
.workspace-pane.is-hidden {
  visibility: hidden;
  opacity: 0;
  pointer-events: none;
}

.workspace-pane[data-pane='designer'] {
  overflow: hidden;
}

/* A settings screen scrolls in its own frame. Its side drawers are `position: fixed`: the layout containment places them
   in the tab, so they end above the taskbar, and a closed one waiting beside the tab adds no sideways scroll. */
.workspace-pane[data-pane='settings'] {
  contain: layout;
  overflow: hidden;
  overflow: clip;
}
</style>
