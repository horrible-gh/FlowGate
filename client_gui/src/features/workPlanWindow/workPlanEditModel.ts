// the rules of the v0.2 work plan edit window, with no screen and no server call. New for
// v0.2 (the v0.1 WorkPlanEditor, client/src/main/components/WorkPlanEditor.vue, is the reference for what the editor
// does, not code taken over): the quantity boxes, the Steps drawn by card (a single Step, or a set's instruction with
// its result), the per-Step AI and one-line note, the plan default AI / note and [apply to all], and card moves.
//
// The server's plan body (wp_version 2) is the one source: the read answer's body is kept whole and goes back to
// `PUT …/work-plan` with only what the person changed — every field this window has no control for (provider
// candidates, top-level x_* extensions, a Step's review / pre-instruction) travels untouched. What the server
// checks is not decided here (quantities ⇔ Steps, card ids, providers, review counts — work_plan_service.validate);
// the window keeps the body in a shape the server takes (a quantity change edits that type's cards in place and
// renumbers keys / ordinals / pair keys by card order, like the server's expand_steps and _structure_errors expect).
//
// `defaults.provider_id` is only the value [apply to all] copies onto the Steps: it is never read as a Step's AI
// (the server's apply reads the Step's provider only — NR §2), so nothing here falls back to it.
//
// Rows are named by an identity that never changes while the window is open: the card's card_id, or a temporary
// id for a card the server has not named yet, plus the row's role (`main` | `result`). A Step's key (`the earlier implementation`) is
// renumbered whenever a card moves, so it never names a row. The Step window and the review popover
// edit a row through this identity (stepDraftOf / applyStepDraft, setStepReview).
//
// the window does not show the DS and T2 types (WORK_PLAN_HIDDEN_TYPES): no quantity box, no
// card, not in the shown totals. That is a filter of what is drawn only: their quantities, counted types and Steps stay
// in the body and go back whole, [apply to all] still reaches their unlocked Steps, and a card move among the shown
// cards leaves every hidden card in its slot (moveShownCard). A type's icon is the Designer Palette's (workPlanTypeIcon).
//
// a row's review is set in one place, the main window's review popover (setStepReview); the
// Step window edits the pre-instruction and its attachment only (WorkPlanStepDraft has no review), so neither can
// write over what the other set.
export {
  WORK_PLAN_SHEET_TYPES,
  WORK_PLAN_SET_TYPES,
  WORK_PLAN_PAIR,
  WORK_PLAN_LOCKED_TYPES,
  WORK_PLAN_COUNT_MIN,
  WORK_PLAN_COUNT_MAX,
  WORK_PLAN_HIDDEN_TYPES,
  typeShown,
  groupSteps,
  draftOf,
  cardType,
  pairedDesignBody,
  bodyOf,
  renumber,
  workPlanRowId,
  rowRoleOf,
  rowsOf,
  rowOf,
  stepHasValue,
  instructionEligible,
  stepHasInstruction,
  instructionModeEligible,
  instructionOmitted,
  stepOmitted,
  setInstructionMode,
  designInstructionStep,
  setStepProvider,
  setStepNote,
  setDefaultProvider,
  setDefaultNote,
  applyDefaults,
  setStepReview,
  reviewCountOptions,
  stepDraftOf,
  applyStepDraft,
  savedDraft,
} from './workPlanDraft'
export type {
  WorkPlanPairRole,
  WorkPlanEditStep,
  WorkPlanEditQuantity,
  WorkPlanEditBody,
  WorkPlanCard,
  WorkPlanDraft,
  WorkPlanRowRole,
  WorkPlanRowRef,
  WorkPlanStepDraft,
  WorkPlanStepApply,
} from './workPlanDraft'
export {
  unitOf,
  quantityBoxes,
  planQuantity,
  applyQuantity,
  lastStartedIndex,
  moveCard,
  canMoveCardBy,
  cardShown,
  shownCardsOf,
  hiddenRowIds,
  stepKeyShown,
  moveShownCard,
  canMoveShownCardBy,
  unassignedSteps,
  unassignedByShown,
  totalsOf,
} from './workPlanCards'
export type {
  WorkPlanQuantityBox,
  WorkPlanQuantityPlan,
  WorkPlanMoveResult,
  WorkPlanShownCard,
} from './workPlanCards'
export {
  workPlanTypeIcon,
  stepPlace,
  editBodyOf,
  toWorkPlanEditView,
  selectableProviders,
  providerName,
  providerOptions,
} from './workPlanEditView'
export type {
  WorkPlanTypeIcon,
  WorkPlanProvider,
  WorkPlanEditView,
} from './workPlanEditView'
export {
  WORK_PLAN_OMIT_TEXT,
  omitEligible,
  stepInstructionSet,
  workPlanOmitState,
  omitCardVerdict,
  workPlanLockReason,
  workPlanCardTarget,
  workPlanCardAiRunning,
  workPlanSubmitState,
  workPlanSubmitFailure,
  errorsByRow,
} from './workPlanEditState'
export type {
  WorkPlanOmitInput,
  WorkPlanOmitState,
  WorkPlanOmitDeployCard,
  WorkPlanOmitCardVerdict,
  WorkPlanLockReason,
  WorkPlanRefusal,
  WorkPlanLockInput,
  WorkPlanRunCard,
  WorkPlanCardTarget,
  WorkPlanSubmitInput,
  WorkPlanSubmitState,
  WorkPlanSubmitFailure,
} from './workPlanEditState'
