// Host intents: what an Inspector feature may ask of the
// Designer outside the Inspector. The Frame provides the host; a feature composable injects it
// and calls `request`. The intent travels Frame -> Bottom Dock -> Center column (-> Shell), so no
// feature ever touches the Shell or the Center session itself. New intents are not added by a
// feature set (D#1 §5.7 last rule).
// (B1): one way back with an answer — `saveTitle`, the card title save of the Inspector header,
// for the Flow and card the edit was opened on (not the selection at answer time). The Center column carries it to the
// session's saveNodeTitle; absent = titles are not saved here (no edit opens).
import { getCurrentInstance, inject, type InjectionKey, type Ref } from 'vue'
import type { NodeTitleSaveOutcome } from '../center/graph/nodeTitle'
import type { InspectorTarget } from './inspectorTarget'

export type InspectorHostIntent =
  /** Select another Node of the same Flow ("→ This card"). */
  | { readonly kind: 'select-node'; readonly nodeId: string }
  /**
   * Read a Flow's Canvas again quietly (after a change that sends no event): the given open Flow, or the
   * selected (active) Flow when none is given. An answer that comes after another
   * Flow tab was activated names the Flow it was asked for.
   */
  | {
      readonly kind: 'refresh-flow'
      readonly flowId?: string
      /**
       * The id the answered write named itself with (`x-canvas-client-id`); the Canvas event that write causes carries
       * it as `origin_client_id`, so the Flow is read once for the answer and that event (whichever comes first).
       */
      readonly originClientId?: string
    }
  /** Open the right Tool Panel on the given tool. */
  | { readonly kind: 'show-tool'; readonly tool: 'git' }

export interface InspectorHost {
  request(intent: InspectorHostIntent): void
  /** Save a card's own title (the raw text; the server normalizes and decides). Absent = no title is saved. */
  readonly saveTitle?: (flowId: string, nodeKey: string, raw: string) => Promise<NodeTitleSaveOutcome>
  /**
   * Whether a write to the Flow may go now, by its archive answer (the session's): a Flow shown open while that state is
   * read again waits for it. Absent = not checked here (the server still refuses an archived Flow).
   */
  readonly flowWritable?: InspectorFlowWritable
  /** The names of an open Flow and its project, null where not known. Absent = not known here. */
  readonly flowNames?: InspectorFlowNames
}

export type InspectorFlowNames = (projectId: string, flowId: string) => { readonly flowName: string | null; readonly projectName: string | null }

export const INSPECTOR_HOST: InjectionKey<InspectorHost> = Symbol('flowgate.inspectorHost')

/**
 * Whether a write to the Flow may go now; false = not sent (archived, or its archive answer did not come). A plain
 * `true` lets the caller send in the same tick (the Flow's "open" answer holds); a promise is the answer waited for.
 */
export type InspectorFlowWritable = (flowId: string) => boolean | Promise<boolean>

/** The archive check of a host, asked when the write goes (no host, or a host without one: it goes). */
export function flowWritableOf(host: () => InspectorHost | null | undefined): InspectorFlowWritable {
  return (flowId) => host()?.flowWritable?.(flowId) ?? true
}

/** The archive check of the host injected here (component setup); outside one there is none. */
export function injectFlowWritable(): InspectorFlowWritable {
  const host = getCurrentInstance() ? inject(INSPECTOR_HOST, null) : null
  return flowWritableOf(() => host)
}

// the tab Content element: the Frame also provides the element that shows the
// active tab's Content (the scrolling body, role=tabpanel), so a part that takes input over its whole tab
// listens there and not only on its own box: the free space under a short
// list and the body's padding belong to the tab as well. A part mounted outside the Frame gets none.
export interface InspectorBody {
  /** The tab Content element while tabs are shown, null before it is mounted. */
  readonly element: Readonly<Ref<HTMLElement | null>>
}

export const INSPECTOR_BODY: InjectionKey<InspectorBody> = Symbol('flowgate.inspectorBody')

// Selection: the Frame also provides the target it shows
// now, for a part whose state lives with the Inspector's selection of a card rather than with the part itself (a tab
// change unmounts the part while the card stays selected). Reactive; null while nothing is selected, the Designer has no
// work target, or the Frame is gone. A part mounted outside the Frame gets none.
export interface InspectorSelection {
  readonly target: InspectorTarget | null
}

export const INSPECTOR_SELECTION: InjectionKey<InspectorSelection> = Symbol('flowgate.inspectorSelection')
