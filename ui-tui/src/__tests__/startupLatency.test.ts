import { beforeEach, describe, expect, it, vi } from 'vitest'

import { createGatewayEventHandler } from '../app/createGatewayEventHandler.js'
import { resetOverlayState } from '../app/overlayStore.js'
import { resetTurnState } from '../app/turnStore.js'
import { resetUiState } from '../app/uiStore.js'

const ref = <T>(current: T) => ({ current })

const buildCtx = (request: ReturnType<typeof vi.fn>) =>
  ({
    composer: { dequeue: () => undefined, queueEditRef: ref(null), sendQueued: vi.fn(), setInput: vi.fn() },
    gateway: { gw: { request }, rpc: vi.fn(async () => null) },
    session: {
      STARTUP_RESUME_ID: '',
      colsRef: ref(80),
      newSession: vi.fn(),
      resetSession: vi.fn(),
      resumeById: vi.fn(),
      setCatalog: vi.fn()
    },
    submission: { submitRef: { current: vi.fn() } },
    system: { bellOnComplete: false, sys: vi.fn() },
    transcript: { appendMessage: vi.fn(), panel: vi.fn(), setHistoryItems: vi.fn() },
    voice: { setProcessing: vi.fn(), setRecording: vi.fn(), setVoiceEnabled: vi.fn() }
  }) as any

describe('startup latency metric', () => {
  beforeEach(() => {
    resetOverlayState()
    resetUiState()
    resetTurnState()
  })

  it('keeps launch data local across gateway connections and handler remounts', () => {
    const request = vi.fn(async (_method: string) => ({}))
    const ready = { payload: {}, type: 'gateway.ready' } as any
    const onEvent = createGatewayEventHandler(buildCtx(request))

    onEvent(ready)
    onEvent(ready)
    createGatewayEventHandler(buildCtx(request))(ready)

    expect(request.mock.calls.filter(([method]) => String(method).startsWith('shared_metrics.'))).toEqual([])
  })
})
