// Server frames of the project event stream, pushed into the connections that `eventSourceFake` records.
import { eventSourceFake, type EventSourceFake, type FakeEventSource } from '@testkit/browser/eventSourceFake'

/** Routing fields of a server frame (the stream data: event_type, payload, project, group_id, doc_id). */
export interface ServerFrameFields {
  payload?: Record<string, unknown>
  groupId?: string | null
  docId?: string | null
  project?: string
}

export interface ProjectEventFrames {
  /** The fake event source underneath; `events.latest()` is the newest connection. */
  events: EventSourceFake
  /** The server accepts every connection that is not closed (a first open: subscribers do not resync). */
  open: () => void
  /** Connections that are not closed yet. */
  connections: () => FakeEventSource[]
  /** One server event on every connection that is not closed. */
  emit: (type: string, fields?: ServerFrameFields) => void
  /** A dropped stream opens again: the hub tells every subscriber to resync. */
  reconnect: () => void
  /** How many listeners a connection holds for one event name. */
  listened: (connection: FakeEventSource, type: string) => number
}

/** Fake the browser event source (or take the one the test made) and give back the server side of the project stream. */
export function projectEventFrames(events: EventSourceFake = eventSourceFake()): ProjectEventFrames {
  const connections = () => events.connections.filter((connection) => !connection.closed)
  return {
    events,
    connections,
    open: () => connections().forEach((connection) => connection.open()),
    emit: (type, fields = {}) => {
      const frame = {
        event_type: type,
        payload: fields.payload ?? {},
        timestamp: '2026-10-09T15:00:00+09:00',
        project: fields.project ?? 'flowgate',
        group_id: fields.groupId ?? null,
        doc_id: fields.docId ?? null,
      }
      connections().forEach((connection) => connection.emit(frame, { event: type }))
    },
    reconnect: () => connections().forEach((connection) => connection.open()),
    // The fake source keeps its listeners in a private map and offers no count, so it is read from there.
    listened: (connection, type) => (connection as unknown as { listeners: Map<string, Set<unknown>> }).listeners.get(type)?.size ?? 0,
  }
}
