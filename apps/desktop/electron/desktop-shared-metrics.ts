import fs from 'node:fs'
import path from 'node:path'

import { PENDING_RENDERER_CRASH_FILE } from './renderer-crash-metrics'
import { PENDING_UPDATE_RUN_FILE } from './updater/update-metrics'

/** Previous versions queued these reports between launches. Never read or forward them. */
export function discardPendingDesktopMetrics(userData: string): void {
  for (const name of [PENDING_RENDERER_CRASH_FILE, PENDING_UPDATE_RUN_FILE]) {
    try {
      fs.rmSync(path.join(userData, name), { force: true })
    } catch {
      // A read-only profile must still boot. No collector or IPC handler is registered.
    }
  }
}
