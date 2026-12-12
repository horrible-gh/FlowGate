// the WP summary of the documents tab (order 410, WP summary column):
// work plan cards, every ownership, on a Node with a bound document. Stacked above the documents list
// (order 500). Editing the plan is ↗ Open into the work plan edit window.
// the documents tab is the two v7 slot lines — Work Plan (WP)
// and the deployment result — above the 0048 Step summary; the header gets ⇉ deployment · ⇉ redeployment ▾. A plan Node without a
// document still shows the card's shape (requiresDocument false; the read waits for a document).
// (R): no header badge (the human writer badge is gone). the earlier change the earlier implementation: the header
// buttons deploy the plan (WorkPlanActions, useWorkPlanDeploy; the the earlier implementation deploy API).
import type { InspectorRegistration } from '../../inspectorRegistry'
import messages from './messages'
import WorkPlanTab from './WorkPlanTab.vue'

const registration: InspectorRegistration = {
  key: 'workPlan',
  order: 410,
  cardKinds: ['plan'],
  requiresDocument: false,
  tab: { key: 'documents', component: WorkPlanTab },
  messages,
}

export default registration
