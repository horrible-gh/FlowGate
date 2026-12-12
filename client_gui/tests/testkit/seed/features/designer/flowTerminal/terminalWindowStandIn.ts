// Stand-in for the floating terminal window: its props as attributes, and buttons that emit what the window emits.
import { defineComponent, h } from 'vue'

/** Flow ids of every `reveal` the stand-in received, oldest first. */
export const standInReveals: string[] = []

export const FlowTerminalWindowStandIn = defineComponent({
  name: 'FlowTerminalWindow',
  props: ['flowId', 'title', 'session', 'position', 'visible', 'focused', 'zIndex', 'designer', 'fillTarget'],
  emits: ['focus', 'close', 'reopen', 'designer'],
  setup(props, { emit, expose }) {
    expose({
      reveal: () => { standInReveals.push(props.flowId as string) },
      requestClose: () => emit('close'),
    })
    return () => h('div', {
      'data-test': 'terminal-standin',
      'data-flow-id': props.flowId as string,
      'data-visible': String(props.visible),
      'data-designer': String(!!props.designer),
      'data-session': (props.session as { session_id?: string } | undefined)?.session_id,
    }, [
      h('button', { 'data-test': 'standin-designer-on', onClick: () => emit('designer', true) }),
      h('button', { 'data-test': 'standin-designer-off', onClick: () => emit('designer', false) }),
      h('button', { 'data-test': 'standin-close', onClick: () => emit('close') }),
      h('button', { 'data-test': 'standin-reopen', onClick: () => emit('reopen') }),
    ])
  },
})
