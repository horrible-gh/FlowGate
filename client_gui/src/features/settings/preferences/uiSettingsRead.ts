// One GET /api/v1/me/ui-settings at a time for the Preferences state (F160-4). The Designer reads the saved font sizes
// (fontScaleSettings.ts) and the saved tab visibility / start density (designerViewSettings.ts) the moment it opens, and
// both want the same envelope — callers that ask while a read is on its way share it instead of sending a second one.
// A caller that must have the answer for the person logged in now (F163-5: another person logged in on this screen while
// the earlier person's read was still out) asks for a `fresh` read: a new GET, which later callers then share.
import { getRequest } from '@shared/api'
import { UI_SETTINGS_PATH, type UiSettingsResponse } from '@shared/aiFinishedCardRetention'

let reading: Promise<unknown> | null = null

/** The settings envelope (`undefined` when the answer carried no body). A failed request rejects, for every sharer. */
export function readUiSettings<T extends UiSettingsResponse = UiSettingsResponse>(options: { fresh?: boolean } = {}): Promise<T | undefined> {
  if (!reading || options.fresh === true) {
    const read = (async () => (await getRequest<T>(UI_SETTINGS_PATH))?.data)()
    reading = read
    const done = () => { if (reading === read) reading = null }
    read.then(done, done)
  }
  return reading as Promise<T | undefined>
}
