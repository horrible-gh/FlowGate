// the design card's own part in the documents tab. Design cards (DS · D · P · L ·
// DB) in every ownership, with or without a bound document; common actions, settings, AI and Q&A
// remain owned by their respective features.
// its lines are instruction · report like investigation · work (the "Awaiting explanation" note is gone).
import type { InspectorRegistration } from '../../inspectorRegistry'
import DesignSlots from './DesignSlots.vue'
import messages from './messages'

const registration: InspectorRegistration = {
  key: 'designCard',
  order: 404,
  cardKinds: ['design'],
  requiresDocument: false,
  tab: { key: 'documents', component: DesignSlots },
  messages,
}

export default registration
