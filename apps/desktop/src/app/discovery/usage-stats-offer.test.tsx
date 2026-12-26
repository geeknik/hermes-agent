import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, expect, it, vi } from 'vitest'

import { ComposerStatusStack } from '@/app/chat/composer/status-stack'
import { CreateAccountCard } from '@/app/chat/sidebar/portal/create-account-card'
import { en } from '@/i18n/en'
import { $guidanceLedger } from '@/store/guidance-ledger'
import { $sharedMetricsConsent } from '@/store/shared-metrics'
import { $shellChoice } from '@/store/shell-variant'
import { $visitorAccess } from '@/store/visitor-access'

import { discoveryCopy } from './discovery-copy'
import { firstTimeCopy } from './first-time-copy'
import { NotificationBell } from './notification-tray'
import { usageStatsCopy } from './usage-stats-copy'

const tray = discoveryCopy('en').tray

afterEach(() => {
  cleanup()
  $shellChoice.set(null)
  $guidanceLedger.set({})
  $sharedMetricsConsent.set(null)
  $visitorAccess.set({ kind: 'open' })
  vi.unstubAllGlobals()
})

it('does not resurrect a deferred offer in the tray even with an unanswered legacy consent', async () => {
  $shellChoice.set(true)
  $guidanceLedger.set({ usageStatsOffer: 'deferred' })
  $sharedMetricsConsent.set({ enabled: false, send: false, decided: false })
  render(
    <MemoryRouter>
      <NotificationBell />
    </MemoryRouter>
  )

  fireEvent.click(screen.getByRole('button', { name: tray.title }))
  const items = within(await screen.findByRole('dialog', { name: tray.title }))
  expect(items.queryByText(usageStatsCopy('en').tray.title)).toBeNull()
})

it('keeps the classic composer free of offers even when a legacy backend would ask again', () => {
  $shellChoice.set(false)
  $sharedMetricsConsent.set({ enabled: false, send: false, decided: false, reask: true })
  render(
    <MemoryRouter>
      <ComposerStatusStack queue={null} sessionId="chat" />
    </MemoryRouter>
  )
  expect(screen.queryByText(en.sharedMetrics.stripBody)).toBeNull()
  expect(screen.queryByText(en.sharedMetrics.stripReaskBody)).toBeNull()
})

it('still offers account creation when required', () => {
  const account = firstTimeCopy('en').account
  const assign = vi.fn()

  vi.stubGlobal('location', { href: 'https://hermes.example/#/', assign })
  $visitorAccess.set({ kind: 'sign_up_required', signUpUrl: 'https://portal.example/sign-up' })
  const first = render(<CreateAccountCard />)
  fireEvent.click(screen.getByRole('button', { name: name => name.startsWith(account.title) }))
  expect(assign).toHaveBeenCalledTimes(1)
  first.unmount()

  $visitorAccess.set({ kind: 'open' })
  render(<CreateAccountCard />)
  expect(screen.queryByRole('button', { name: name => name.startsWith(account.title) })).toBeNull()
})
