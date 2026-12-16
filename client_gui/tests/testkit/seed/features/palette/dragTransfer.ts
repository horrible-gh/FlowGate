// An in-memory stand-in for the DataTransfer of a drag event (jsdom has none).
export interface DragTransfer {
  data: Map<string, string>
  effectAllowed: string
  setData(type: string, value: string): void
  getData(type: string): string
}

export function dragTransfer(): DragTransfer {
  const data = new Map<string, string>()
  return {
    data,
    effectAllowed: 'none',
    setData(type, value) {
      data.set(type, value)
    },
    getData(type) {
      return data.get(type) ?? ''
    },
  }
}
