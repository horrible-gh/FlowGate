// The policy tab's sub-items are listed on its left in this order; report and test add
// the report and test sections of the policy layer next to Question: one box (QuestionPolicyPanel) edits each, told which
// section by `props`. The Question entry keeps its key `question` (deep links and the tab's saved sub-item).
import { markRaw, type Component } from 'vue'
import QuestionPolicyPanel from './QuestionPolicyPanel.vue'
import type { PolicySectionKey } from './api'

export interface PolicySection {
  key: string
  /** Message key of the name shown in the list. */
  label: string
  component: Component
  /** Props of `component` for this sub-item. */
  props?: { section: PolicySectionKey }
}

export const POLICY_SECTIONS: readonly PolicySection[] = [
  { key: 'question', label: 'gui.aiManage.policy.question', component: markRaw(QuestionPolicyPanel), props: { section: 'qa' } },
  { key: 'report', label: 'gui.aiManage.policy.report', component: markRaw(QuestionPolicyPanel), props: { section: 'report' } },
  // The test section is a slot for now: its text reaches the work AI, nothing checks it yet (R 3.2).
  { key: 'test', label: 'gui.aiManage.policy.test', component: markRaw(QuestionPolicyPanel), props: { section: 'test' } },
]
