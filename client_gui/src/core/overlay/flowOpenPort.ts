// "Open this Flow in the Designer" from a part that is not inside it (a question notification, a Q&A window). The App says how
// the Designer is shown, and the Designer takes the request once its saved tabs are back; one asked before that waits here.
export interface FlowOpenRequest {
  readonly projectId: string
  readonly flowId: string
  readonly flowName: string
}

let showDesigner: (() => Promise<boolean>) | null = null
let receive: ((request: FlowOpenRequest) => void) | null = null
let waiting: FlowOpenRequest | null = null

/** `show` puts the Designer on screen and answers whether it is there now. The returned function takes it away again. */
export function provideDesignerOpener(show: () => Promise<boolean>): () => void {
  showDesigner = show
  return () => { if (showDesigner === show) showDesigner = null }
}

/** The Designer takes the requests from here on, the waiting one first. The returned function ends it. */
export function receiveFlowOpens(handler: (request: FlowOpenRequest) => void): () => void {
  receive = handler
  const request = waiting
  waiting = null
  if (request) handler(request)
  return () => { if (receive === handler) receive = null }
}

/** The Designer is gone: a request it has not taken does not open in a later one. */
export function dropWaitingFlowOpen(): void {
  waiting = null
}

/** Shows the Designer, then has it open the Flow. `false`: the person stayed where they are, and nothing opens. */
export async function openFlowInDesigner(request: FlowOpenRequest): Promise<boolean> {
  if (showDesigner && !(await showDesigner())) return false
  if (receive) receive(request)
  else waiting = request
  return true
}
