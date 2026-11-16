"""Pending tool approvals for the web UI (HITL)."""
from __future__ import annotations

import asyncio
import json
import uuid
from dataclasses import dataclass, field
from typing import Any

_lock = asyncio.Lock()
_pending: dict[str, "PendingToolApproval"] = {}


@dataclass
class PendingToolApproval:
    id: str
    tool_name: str
    args: dict[str, Any]
    in_plan: bool
    event: asyncio.Event = field(default_factory=asyncio.Event)
    approved: bool | None = None


def _truncate_args(args: dict[str, Any]) -> dict[str, Any]:
    try:
        text = json.dumps(args, default=str)
    except TypeError:
        text = str(args)
    if len(text) > 4000:
        return {"_truncated": text[:4000] + "…"}
    return args


async def request_tool_approval(
    tool_name: str, args: dict[str, Any], *, in_plan: bool = False
) -> bool:
    approval_id = uuid.uuid4().hex
    item = PendingToolApproval(
        id=approval_id,
        tool_name=tool_name,
        args=_truncate_args(args),
        in_plan=in_plan,
    )
    async with _lock:
        _pending[approval_id] = item
    await item.event.wait()
    return bool(item.approved)


async def list_pending_approvals() -> list[dict[str, Any]]:
    async with _lock:
        return [
            {
                "id": p.id,
                "tool_name": p.tool_name,
                "args": p.args,
                "in_plan": p.in_plan,
            }
            for p in _pending.values()
            if p.approved is None
        ]


async def respond_tool_approval(approval_id: str, approved: bool) -> bool:
    async with _lock:
        item = _pending.get(approval_id)
        if item is None or item.approved is not None:
            return False
        item.approved = approved
        item.event.set()
        _pending.pop(approval_id, None)
        return True