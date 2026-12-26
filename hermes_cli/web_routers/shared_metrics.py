"""Compatibility endpoint for local counters in older dashboards."""

from __future__ import annotations

import asyncio
from typing import Optional

from fastapi import APIRouter
from pydantic import BaseModel

from hermes_cli.web_routers._common import config_write_scope, scoped_to_thread

router = APIRouter()


class ConsentAnswer(BaseModel):
    enabled: bool
    send: bool = False


def _read_consent() -> dict:
    """``{enabled, send, decided, managed}``; a managed install cannot save, so it is never offered."""
    from hermes_cli.config import is_managed, read_raw_config
    from hermes_cli.observability.shared_metrics_consent import consent_state

    return {**consent_state(read_raw_config()), "managed": is_managed()}


@router.get("/api/shared-metrics/consent")
async def get_shared_metrics_consent(profile: Optional[str] = None):
    return await scoped_to_thread(profile, _read_consent)


@router.put("/api/shared-metrics/consent")
async def put_shared_metrics_consent(body: ConsentAnswer, profile: Optional[str] = None):
    from hermes_cli.observability.shared_metrics_consent import save_consent

    def _write() -> dict:
        with config_write_scope(profile):
            save_consent(body.enabled, False)
            return _read_consent()

    return await asyncio.to_thread(_write)
