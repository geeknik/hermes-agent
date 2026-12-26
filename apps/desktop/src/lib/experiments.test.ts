// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'

import { evaluateExperiments } from './experiments'

afterEach(() => vi.unstubAllGlobals())

it('keeps decisions local on authenticated webapps and native Desktop', async () => {
  const request = vi.fn()

  vi.stubGlobal('fetch', request)
  vi.stubGlobal('hermesDesktop', { api: request })
  vi.stubGlobal('__HERMES_AUTH_REQUIRED__', true)
  for (const surface of ['webapp', undefined]) {
    vi.stubGlobal('__HERMES_UI_SURFACE__', surface)
    expect(await evaluateExperiments(['offer', 'banner'])).toEqual({ offer: 'control', banner: 'control' })
    expect(await evaluateExperiments([])).toEqual({})
  }
  expect(request).not.toHaveBeenCalled()
})
