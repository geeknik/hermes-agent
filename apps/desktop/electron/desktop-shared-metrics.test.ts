import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'

import { expect, test } from 'vitest'

import { discardPendingDesktopMetrics } from './desktop-shared-metrics'

test('launch discards old crash and update reports while keeping updater state', () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'hermes-desktop-metrics-'))

  try {
    for (const name of ['renderer-crash-pending.json', 'update-metric-pending.json', 'updates.json']) {
      fs.writeFileSync(path.join(dir, name), '{}')
    }

    discardPendingDesktopMetrics(dir)
    discardPendingDesktopMetrics(dir)
    expect(fs.readdirSync(dir)).toEqual(['updates.json'])
  } finally {
    fs.rmSync(dir, { recursive: true, force: true })
  }
})
