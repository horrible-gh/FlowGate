// The Q&A tab mounted together with the window host the Inspector frame lays out beside it, so its windows open and stay open.
import { defineComponent, h, type PropType } from 'vue'
import type { InspectorTarget } from '@/features/designer/inspector/inspectorTarget'
import QnaTab from '@/features/designer/inspector/features/qna/QnaTab.vue'
import QnaWindowHost from '@/features/qna/QnaWindowHost.vue'

/**
 * The Q&A windows belong to the frame's window host, not to the tab, so a selection change never closes them. A spec that
 * mounts the tab alone mounts this instead. The windows are kept by the module, so close them between tests with
 * `closeAllQnaWindows` from `@/features/qna/useQnaWindows`.
 */
export const QnaTabWithWindows = defineComponent({
  props: {
    target: { type: Object as PropType<InspectorTarget>, required: true },
    history: { type: Boolean, default: false },
  },
  setup: (props) => () => h('div', [h(QnaTab, { target: props.target, history: props.history }), h(QnaWindowHost, { target: props.target })]),
})
