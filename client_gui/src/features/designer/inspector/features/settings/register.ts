// Settings tab (order 900):
// the run settings of a v0.1 sequence step, on a v0.1 Flow only, on the work cards that are
// sequence steps (N/NR · T… · DS… · TS/TSR/V). R/B (AI delegation), AC and WP have none. A step that has not
// started has no document yet, and it is the only one whose settings can change, so the tab does not
// require a document. It does require a sequence slot: a Node without a sequence row (a free document
// on a v0.1 Flow) has no run settings, so it gets no tab (D#2 §2.4 rule 3, D#1 §5.3 rule 6).
// every card with run or test settings (inspectorSettingsKind): a Graph card in any
// ownership — Investigation · Work · Design · Custom · Test, just placed or done — and, as before, a v0.1 Flow's
// sequence step. No document is required (a card just placed has its own, a step not started none).
// and every Graph work plan (WP) card: the AI pre-instruction writing switch above the same run settings
// block (task AI · Restart | Review AI · Review count · Advanced ▾), kept by the card itself like the others.
import type { InspectorRegistration } from '../../inspectorRegistry'
import SettingsTab from './SettingsTab.vue'
import messages from './messages'

const registration: InspectorRegistration = {
  key: 'settings',
  order: 900,
  settingsKinds: ['run', 'test', 'plan'],
  requiresDocument: false,
  tab: { key: 'settings', component: SettingsTab },
  messages,
}

export default registration
