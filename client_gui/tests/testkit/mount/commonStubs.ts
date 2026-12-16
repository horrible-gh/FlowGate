import { defineComponent, h } from 'vue'

const marker = (name: string) => defineComponent({
  name,
  inheritAttrs: false,
  setup(_props, { slots }) {
    return () => h('div', { 'data-stub': name }, slots.default?.())
  },
})

/**
 * Children that tests usually leave out: the Vue Flow connection points and overlays, and teleports (their content
 * stays where it is mounted). Pass it as `stubs` of `mountApp`.
 */
export const commonStubs = {
  teleport: true,
  Handle: marker('Handle'),
  NodeToolbar: marker('NodeToolbar'),
  NodeResizer: marker('NodeResizer'),
  EdgeLabelRenderer: marker('EdgeLabelRenderer'),
  BaseEdge: marker('BaseEdge'),
}
