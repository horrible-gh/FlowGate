import type { InspectorRegistration } from '../../inspectorRegistry'
import AiTab from './AiTab.vue'
import messages from './messages'
// the AI tab sits between document (500) and Q&A (700).
const registration: InspectorRegistration = {
  key: 'ai', order: 550, graphOnly: true, settingsKinds: ['run', 'test', 'plan'], requiresDocument: false,
  tab: { key: 'ai', component: AiTab }, messages,
}
export default registration
