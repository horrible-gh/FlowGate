// A promise the test settles later.
export interface Deferred<T = void> {
  promise: Promise<T>
  resolve: (value: T | PromiseLike<T>) => void
  reject: (reason?: unknown) => void
  readonly settled: boolean
}

export function deferred<T = void>(): Deferred<T> {
  let resolve!: (value: T | PromiseLike<T>) => void
  let reject!: (reason?: unknown) => void
  let settled = false
  const promise = new Promise<T>((res, rej) => {
    resolve = (value) => { settled = true; res(value) }
    reject = (reason) => { settled = true; rej(reason) }
  })
  return { promise, resolve, reject, get settled() { return settled } }
}
