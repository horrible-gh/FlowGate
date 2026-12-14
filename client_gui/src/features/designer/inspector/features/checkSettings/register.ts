// the check card's settings tab (0035 v7 confirmSettings: purpose · Git apply).
// 0048 registered no settings for AC; v7 puts purpose (under discussion) and the Git apply card here.
// every card with check settings (inspectorSettingsKind): a Graph gate (check) card in
// any ownership keeps its values; a v0.1 Flow's check (AC) Node is drawn without a store.
import type { InspectorRegistration } from '../../inspectorRegistry'
import CheckSettings from './CheckSettings.vue'
import messages from './messages'

const registration: InspectorRegistration = {
  key: 'checkSettings',
  order: 903,
  settingsKinds: ['check'],
  requiresDocument: false,
  tab: { key: 'settings', component: CheckSettings },
  messages,
}

export default registration
