// What the workspace draws of the Designer besides its screen. The router fills it when it loads the Designer, which is
// what starts a workspace, so the taskbar is on the page together with the screen (both read the person's settings as
// they mount, in one request).
import { shallowRef, type Component } from 'vue'

export const designerTaskbar = shallowRef<Component | null>(null)
