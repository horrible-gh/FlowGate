import { getRequest } from '@shared/api'

export interface ServerVersion {
  app_version: string
  build_id: string
}

/** The version and build of the running server; every signed-in person may read them. */
export const readServerVersion = async (): Promise<ServerVersion> =>
  (await getRequest<ServerVersion>('/api/v1/system/version')).data
