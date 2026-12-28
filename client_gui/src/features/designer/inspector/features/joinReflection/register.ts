// A join card's reflection line, right below its merge line. It says nothing on every other card.
import type { InspectorRegistration } from '../../inspectorRegistry'
import JoinReflection from './JoinReflection.vue'
import messages from './messages'
import { useJoinReflectionVisible } from './useJoinReflection'

const registration: InspectorRegistration = {
  key: 'joinReflection', order: 442, graphOnly: true, joinCard: true, requiresDocument: false,
  tab: { key: 'documents', component: JoinReflection, visible: useJoinReflectionVisible }, messages,
}

export default registration
