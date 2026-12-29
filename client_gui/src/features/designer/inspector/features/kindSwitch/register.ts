// the R↔B kind switch (order 610, header action): requirement / bug
// cards with a bound document on an unassigned or a Graph (confirmed, running) Flow. v01 and conflict
// Flows are refused by the server whatever the state (D#2 E1 / E2, §3.3), so the switch is not
// registered there (D#1 §5.3 rule 6). Whether it is usable now is kindSwitchModel's.
// stage 2: placed as the header kind badge (headerKind, the v7 kind badge ▾), not as
// a header action.
import type { InspectorRegistration } from '../../inspectorRegistry'
import KindSwitchAction from './KindSwitchAction.vue'
import messages from './messages'

const registration: InspectorRegistration = {
  key: 'kindSwitch',
  order: 610,
  cardKinds: ['requirement'],
  docTypes: ['R', 'B'],
  ownerships: ['unassigned', 'graph'],
  requiresDocument: true,
  headerKind: KindSwitchAction,
  messages,
}

export default registration
