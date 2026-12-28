// pasted texts the server keeps no file of (still on their way, failed, or over its size limit), kept in this browser's
// IndexedDB until the server has them or their chip leaves the composer. localStorage, where the rest of a draft is,
// holds about 5 million characters in all — less than one such text may have. Where IndexedDB is not there or refuses,
// the calls answer false / undefined and the draft keeps what fits in localStorage (drafts.ts).
const DATABASE = 'flowgate.conversation'
const TEXTS = 'draftTexts'

let database: Promise<IDBDatabase> | null = null

function open(): Promise<IDBDatabase> {
  database ??= new Promise<IDBDatabase>((resolve, reject) => {
    const request = indexedDB.open(DATABASE, 1)
    request.onupgradeneeded = () => { request.result.createObjectStore(TEXTS) }
    request.onsuccess = () => {
      // Closed by the browser: the next call opens it again.
      request.result.onclose = () => { database = null }
      resolve(request.result)
    }
    request.onerror = () => reject(request.error)
  }).catch((error) => {
    database = null
    throw error
  })
  return database
}

/** Resolves once the browser has written it, not only taken the request. */
async function change(ask: (texts: IDBObjectStore) => void): Promise<void> {
  const transaction = (await open()).transaction(TEXTS, 'readwrite')
  await new Promise<void>((resolve, reject) => {
    transaction.oncomplete = () => resolve()
    transaction.onabort = () => reject(transaction.error)
    ask(transaction.objectStore(TEXTS))
  })
}

/** Whether the text is in this browser now. */
export async function keepDraftText(id: string, text: string): Promise<boolean> {
  try {
    await change((texts) => texts.put(text, id))
    return true
  } catch {
    return false
  }
}

export async function readDraftText(id: string): Promise<string | undefined> {
  try {
    const request = (await open()).transaction(TEXTS, 'readonly').objectStore(TEXTS).get(id) as IDBRequest<unknown>
    const kept = await new Promise<unknown>((resolve, reject) => {
      request.onsuccess = () => resolve(request.result)
      request.onerror = () => reject(request.error)
    })
    return typeof kept === 'string' ? kept : undefined
  } catch {
    return undefined
  }
}

export async function dropDraftText(id: string): Promise<void> {
  await change((texts) => texts.delete(id)).catch(() => undefined)
}
