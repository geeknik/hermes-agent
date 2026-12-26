// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'

afterEach(() => {
  window.localStorage.removeItem('theme')
  vi.resetModules()
})

it('discards queued reports and refuses collection after switching to a remote profile', async () => {
  // The renderer restriction is permanent. Give this test its own renderer in shared Vitest workers.
  vi.resetModules()
  const { $apiRequestScope } = await import('@/api/client')
  const { CONNECTION_METRICS_KEY } = await import('./desktop-connection-metrics')
  const {
    $desktopMetricsGate,
    bindDesktopMetrics,
    captureDesktopMetricsGate,
    DESKTOP_METRICS_STATE_KEY,
    disableDesktopMetrics,
    recordFeatureUse,
    tickDesktopMetrics
  } = await import('./desktop-metrics')
  const storage = window.localStorage
  const request = vi.fn()
  const oldReport = `${DESKTOP_METRICS_STATE_KEY}:previous:frames:report:day`

  storage.setItem(CONNECTION_METRICS_KEY, '{}')
  storage.setItem(oldReport, 'invalid')
  storage.setItem('theme', 'dark')
  disableDesktopMetrics()
  $apiRequestScope.set({ connectionId: 'remote', profile: 'other' })
  bindDesktopMetrics(request)
  const apply = await captureDesktopMetricsGate()

  expect(await apply('on')).toBe(false)
  recordFeatureUse('projects')
  tickDesktopMetrics()
  expect($desktopMetricsGate.get()).toBe('off')
  expect(request).not.toHaveBeenCalled()
  expect(storage.getItem(oldReport)).toBeNull()
  expect(storage.getItem(CONNECTION_METRICS_KEY)).toBeNull()
  expect(storage.getItem('theme')).toBe('dark')
})
