import { act, cleanup, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'

import { I18nProvider } from '@/i18n/context'
import { en } from '@/i18n/en'
import { $gateway } from '@/store/gateway'
import {
  $backendUpdateApply,
  $updateApply,
  $updateOverlayOpen,
  $updateOverlayTarget,
  resetUpdateApplyState
} from '@/store/updates'

import { UpdatesOverlay } from './updates-overlay'

const originalGateway = $gateway.get()

afterEach((): void => {
  cleanup()
  $updateOverlayOpen.set(false)
  resetUpdateApplyState()
  $gateway.set(originalGateway)
  vi.restoreAllMocks()
})

it('a failed backend update keeps its output available locally without offering an upload', async () => {
  const request = vi.fn()
  $gateway.set({ request } as never)
  $updateOverlayTarget.set('backend')
  $updateOverlayOpen.set(true)
  $backendUpdateApply.set({
    applying: false,
    command: null,
    error: 'apply-failed',
    log: [
      { at: 1, message: 'Pulling origin/main', stage: 'pull' },
      { at: 2, message: 'error: venv rebuild failed (exit 3)', stage: 'pull' }
    ],
    message: 'Backend update failed.',
    percent: null,
    stage: 'error'
  })

  await act(async () => {
    render(
      <I18nProvider configClient={null} initialLocale="en">
        <UpdatesOverlay />
      </I18nProvider>
    )
  })

  // The updater output is readable in the box itself.
  expect(screen.getByText(/venv rebuild failed \(exit 3\)/)).toBeTruthy()

  expect(screen.queryByRole('button', { name: en.errors.sendDiagnostics })).toBeNull()
  expect(request).not.toHaveBeenCalled()
  expect(screen.getByText(en.updates.errorTitle)).toBeTruthy()
})

it('switching the update target drops the other failure message', async () => {
  $gateway.set({ request: vi.fn() } as never)
  $updateOverlayTarget.set('backend')
  $updateOverlayOpen.set(true)

  const failed = {
    applying: false,
    command: null,
    error: 'apply-failed',
    log: [{ at: 1, message: 'error: venv rebuild failed (exit 3)', stage: 'pull' as const }],
    message: 'Backend update failed.',
    percent: null,
    stage: 'error' as const
  }

  $backendUpdateApply.set(failed)
  $updateApply.set({ ...failed, message: 'Desktop update failed.' })

  await act(async () => {
    render(
      <I18nProvider configClient={null} initialLocale="en">
        <UpdatesOverlay />
      </I18nProvider>
    )
  })

  expect(screen.getByText('Backend update failed.')).toBeTruthy()
  await act(async () => $updateOverlayTarget.set('client'))
  expect(screen.queryByText('Backend update failed.')).toBeNull()
  expect(screen.getByText('Desktop update failed.')).toBeTruthy()
  expect(screen.queryByRole('button', { name: en.errors.sendDiagnostics })).toBeNull()
})
