// The command card (Graph node type `exec`, shown as Run) in the Inspector. Its header and tabs are those of any
// other card; where a document card lists its documents it lists two lines — Command (how many commands it holds) and
// Run log (how its last run ended). The lines only summarize: commands are added and edited, and run records read,
// in the detail windows the lines open (CommandCardWindows, the Frame's windows host). Every other card draws nothing.
import type { InspectorRegistration } from '../../inspectorRegistry'
import CommandCardSlots from './CommandCardSlots.vue'
import CommandCardWindows from './CommandCardWindows.vue'
import messages from './messages'

const registration: InspectorRegistration = {
  key: 'commandCard',
  order: 406,
  cardKinds: ['other'],
  ownerships: ['unassigned', 'graph', 'conflict'],
  requiresDocument: false,
  tab: { key: 'documents', component: CommandCardSlots },
  windows: CommandCardWindows,
  messages,
}

export default registration
