// the requirement / bug card's own part (0035 v7 req.*): the one document
// slot line in the documents tab. Requirement cards (R / B) in every ownership, with or without a bound
// document. The kind badge ▾ is the kindSwitch feature's, ✓ Approve the actions feature's, and the AI delegation
// settings the requirementSettings feature's.
import type { InspectorRegistration } from '../../inspectorRegistry'
import messages from './messages'
import RequirementSlots from './RequirementSlots.vue'

const registration: InspectorRegistration = {
  key: 'requirementCard',
  order: 401,
  cardKinds: ['requirement'],
  requiresDocument: false,
  tab: { key: 'documents', component: RequirementSlots },
  messages,
}

export default registration
