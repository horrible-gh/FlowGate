import type { ComputedRef, Ref, ShallowRef } from 'vue'
import type { WorkPlanCapabilityFinding, WorkPlanDeployStatus, WorkPlanErrorKind, WorkPlanSaveFailure } from '@/features/document'
import type { WpFieldError } from '@shared/workPlanErrors'
import type { SelectOption } from '@/components/ui/Select.vue'
import type {
  WorkPlanCardTarget,
  WorkPlanDraft,
  WorkPlanEditView,
  WorkPlanLockReason,
  WorkPlanOmitState,
  WorkPlanPairRole,
  WorkPlanRefusal,
  WorkPlanRunCard,
  WorkPlanStepDraft,
  WorkPlanSubmitState,
} from './workPlanEditModel'
import type { WorkPlanJsonIssue } from './workPlanJson'

export type WorkPlanEditorPhase = 'loading' | 'ready' | 'unreadable' | 'error'

/** A short line the window shows after an action (what happened, or why nothing did). */
export interface WorkPlanEditorNotice {
  readonly key:
    | 'saved'
    | 'saved_unassigned'
    | 'applied_defaults'
    | 'quantity_blocked_started'
    | 'quantity_unsupported'
    | 'move_started'
    | 'move_before_started'
    | 'imported'
    | 'imported_unchanged'
    | 'omitted'
    | 'omit_kept'
    | 'omit_mismatch'
    | 'omit_duplicate'
    | 'omit_unregistered'
    | 'omit_unconfirmed'
    | 'omit_no_change'
    | 'omit_deploy_failed'
    | 'submitted'
    | 'submit_failed'
  readonly params?: Readonly<Record<string, string | number>>
  readonly tone: 'success' | 'warning'
  /** A second message key (this window's) said after the first, e.g. why a deploy failed. */
  readonly detail?: string
}

/**
 * How a 「지시 생략」 ended: deployed (its card's instruction line written), the line kept as it was (instruction_kept),
 * the card of another type (kept_type_mismatch), placed more than once (kept_duplicate) or of an unregistered type
 * (skipped_type), the answer not showing the card (unconfirmed, 「전개 재시도」 offered), nothing to deploy, the save
 * refused (the row back as it was), saved but not deployed (「전개 재시도」 offered), or not started (off now).
 */
export type WorkPlanOmitOutcome =
  | 'omitted'
  | 'kept'
  | 'mismatch'
  | 'duplicate'
  | 'unregistered'
  | 'unconfirmed'
  | 'no_change'
  | 'save_failed'
  | 'deploy_failed'
  | 'blocked'

/** What a JSON import did: taken (dirty), the same plan, refused for the lock or a Step window, or invalid. */
export type WorkPlanJsonImportResult =
  | { readonly status: 'imported' | 'unchanged' | 'locked' | 'step_pending' }
  | { readonly status: 'invalid'; readonly issues: readonly WorkPlanJsonIssue[] }

/** A quantity decrease waiting for its confirmation (it removes Steps that carry values). */
export interface WorkPlanPendingQuantity {
  readonly type: string
  readonly count: number
  readonly valueSteps: number
}

/** The row a Step window edits, as it is now. */
export interface WorkPlanStepEditTarget {
  readonly docId: string
  /** The row's identity (card id | role); follows a new card's id after a save. */
  readonly rowId: string
  /** The Step key now (renumbered by card moves; for the upload API and tests — never shown to a person). */
  readonly stepKey: string
  /** 1-based position among the shown rows (the main window's row number; the whole plan's for a hidden row). */
  readonly stepNo: number
  readonly type: string
  readonly pairRole: WorkPlanPairRole
  /** The card the row is on, as the main window names it: its head type, unit and ordinal (작업 1, 기본 설계 1). */
  readonly cardType: string
  readonly cardUnit: 'sheet' | 'set'
  readonly cardOrdinal: number
}

export type WorkPlanStepApplyStatus = 'applied' | 'gone' | 'locked' | 'not_eligible'

/** What the parent window gives a Step window for one row. Read at call time. */
export interface WorkPlanStepEditSession {
  /** The row now, or null when it is gone (its card removed, the plan read again without it, the window closed). */
  target(): WorkPlanStepEditTarget | null
  /** A copy of the row's pre-instruction values, or null (gone / locked Step). */
  snapshot(): WorkPlanStepDraft | null
  /** Puts the values on this row only; the parent becomes dirty (when they differ) and saves them with its [저장]. */
  apply(values: WorkPlanStepDraft): WorkPlanStepApplyStatus
  /** The parent cannot be changed now (any lock reason, a save running, a capability confirmation pending). */
  locked(): boolean
  lockReason(): WorkPlanLockReason | null
  /** The parent window is still open. */
  alive(): boolean
  preInstructionMaxChars(): number
  attachmentMaxBytes(): number
  /** The stored Step key accepted by the upload API; null until a new card is saved by its parent. */
  attachmentStepKey(): string | null
  /** Refresh after an upload refusal without discarding either editor's draft. */
  refreshLocks(refusal?: WorkPlanRefusal): void
}

export interface WorkPlanEditorOptions {
  docId(): string
  /** The document's Flow (v0.1 group id) whose AI run locks the plan, or null. */
  groupId(): string | null
  /** The opener's verdict: read only (ownership conflict / revision view) or the Flow's run lock; null = none. */
  external(): 'read_only' | 'run_locked' | null
  /** flowgate.v02test.0090: the server's sentence for refusing the change (the plan locks with it), or null. */
  refusal?(): string | null
  /** Child drafts / in-flight reserved uploads must survive refresh and must precede a parent PUT. */
  stepPending?(): boolean
  /** Told after every successful save. */
  saved?(revisionNo: number): void
  /** The row's Step window is open (its 「지시 생략」 waits for it). */
  stepOpen?(rowId: string): boolean
  /** the plan's WP card as the Designer knows it now (the opener's reader); null / absent: none. */
  card?(): WorkPlanRunCard | null
  /** flowgate.v02.0083 T#3: told after a [제출] (the opener reads its Flow again). */
  submitted?(): void
}

export interface WorkPlanEditor {
  readonly phase: Readonly<Ref<WorkPlanEditorPhase>>
  readonly loadError: Readonly<Ref<WorkPlanErrorKind | null>>
  /** The stored text of a plan the server cannot read as a table (409 wp_unreadable), when it sent it. */
  readonly unreadableRaw: Readonly<Ref<string | null>>
  readonly view: Readonly<ShallowRef<WorkPlanEditView | null>>
  readonly draft: Readonly<ShallowRef<WorkPlanDraft | null>>
  readonly dirty: Readonly<Ref<boolean>>
  readonly saving: Readonly<Ref<boolean>>
  /** A read again over the shown plan is on its way (every input waits for it). */
  readonly reloading: Readonly<Ref<boolean>>
  readonly lockReason: ComputedRef<WorkPlanLockReason | null>
  /** The server's sentence behind a `permission` lock. */
  readonly refusalText: ComputedRef<string | null>
  /** the plan is its run card's own (write / revise), or null. */
  readonly cardTarget: ComputedRef<WorkPlanCardTarget | null>
  /** flowgate.v02.0083 T#3: [제출] shown, usable now, and why not. */
  readonly submitState: ComputedRef<WorkPlanSubmitState>
  /** flowgate.v02.0083 T#3: a [제출] is on its way. */
  readonly submitting: Readonly<Ref<boolean>>
  /** No control may change the plan now (lock, save running, read again running, capability confirmation pending, not ready). */
  readonly inputsLocked: ComputedRef<boolean>
  readonly canSave: ComputedRef<boolean>
  /** The last save's failure (not the capability confirmation), until the next save or read. */
  readonly failure: Readonly<ShallowRef<WorkPlanSaveFailure | null>>
  readonly rowErrors: Readonly<ShallowRef<Readonly<Record<string, readonly WpFieldError[]>>>>
  readonly topErrors: Readonly<ShallowRef<readonly WpFieldError[]>>
  readonly capability: Readonly<ShallowRef<readonly WorkPlanCapabilityFinding[] | null>>
  /** A newer revision stored elsewhere while this window holds unsaved edits, or null. */
  readonly externalRevision: Readonly<Ref<number | null>>
  readonly pendingQuantity: Readonly<ShallowRef<WorkPlanPendingQuantity | null>>
  readonly notice: Readonly<ShallowRef<WorkPlanEditorNotice | null>>
  readonly unassigned: ComputedRef<number>
  /** First read, or a read again that drops unsaved edits (the caller asked first). */
  load(): Promise<boolean>
  /** An external change signal: a clean window reads the plan again; a dirty one only learns the new revision. */
  refresh(): Promise<void>
  /** Reads the Flow's live AI run again (the lock follows it). */
  refreshActivity(): void
  save(): Promise<'saved' | 'capability' | 'failed' | 'blocked'>
  confirmCapability(): Promise<'saved' | 'capability' | 'failed' | 'blocked'>
  /** flowgate.v02.0083 T#3: [제출] — the card line write of the open card, or mark_revised of a rejected plan. */
  submit(): Promise<'submitted' | 'failed' | 'blocked'>
  cancelCapability(): void
  setQuantity(type: string, next: number): void
  confirmQuantity(): void
  cancelQuantity(): void
  /** `from` / `to` are positions among the shown cards (the screen's), not draft.cards indexes. */
  moveCard(from: number, to: number): void
  moveCardBy(position: number, delta: number): void
  canMoveCardBy(position: number, delta: number): boolean
  cardStarted(cardId: string): boolean
  setStepProvider(rowId: string, providerId: string | null): void
  setStepNote(rowId: string, note: string): void
  setInstructionMode(rowId: string, omitted: boolean): void
  /** The review popover: a count the server offers (or the row's own), and a reviewer (null = project default). */
  setStepReview(rowId: string, reviewCount: number, reviewerProviderId: string | null): void
  /** The review counts the server takes (GET review_count_choices). */
  reviewCountChoices(): readonly number[]
  /** The reviewer picker's options (empty = the project's default reviewer at run time). */
  reviewerOptions(emptyLabel: string, unavailable: (name: string) => string): SelectOption[]
  setDefaultProvider(providerId: string | null): void
  setDefaultNote(note: string): void
  applyDefaults(): void
  providerOptions(used: readonly (string | null)[], emptyLabel: string, unavailable: (name: string) => string): SelectOption[]
  providerName(providerId: string, snapshot?: string | null): string
  stepTarget(rowId: string): WorkPlanStepEditTarget | null
  stepSession(rowId: string): WorkPlanStepEditSession
  /** The draft as JSON (the body the save would send, unsaved edits included), or null before a plan is read. */
  exportJson(): string | null
  /** Puts a JSON plan in the draft's place (checked first); the window becomes dirty, [저장] sends it. */
  importJson(text: string): WorkPlanJsonImportResult
  /** The plan's deploy status read (when the plan is read and after a save), or null (not read, or it failed). */
  readonly deployStatus: Readonly<ShallowRef<WorkPlanDeployStatus | null>>
  /** The row whose 「지시 생략」 is on its way, or null. */
  readonly omitting: Readonly<Ref<string | null>>
  /** Whether the row offers 「지시 생략」 (or 「전개 재시도」) now, and why not. */
  omitState(rowId: string): WorkPlanOmitState
  /** 「지시 생략」 of the row (or its 「전개 재시도」): write, save once, deploy. */
  omitStep(rowId: string): Promise<WorkPlanOmitOutcome>
  dismissNotice(): void
  /** The window is closing: sessions report not alive, late answers are dropped. */
  dispose(): void
}
