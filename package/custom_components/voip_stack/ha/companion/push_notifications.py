"""Standard Android/iOS Companion notifications for pending browser offers.

No media acquisition and no dependency on the experimental native call API.
The URI action opens the existing popup; it never answers SIP on its own.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
import logging
from uuid import uuid4

from homeassistant.core import callback
from homeassistant.exceptions import Unauthorized

from ..configuration.account_records import phone_subentry_by_endpoint_id
from ..configuration.const import CALL_EVENT
from ..configuration.push_settings import push_config, service_available
from ..web.authorization import POLICY_CONTROL, require_user_endpoint_permission
from ...pbx.call.route_selection import RouteChoice
from ...pbx.call.termination import TerminationInitiator
from ..services.terminal_inputs import command_termination

_LOGGER = logging.getLogger(__name__)
_ACTION = "LOKIO_SIP_DECLINE_"


def notification_payload(page, caller, tag, action):
    return {
        "title": "Входящий звонок",
        "message": caller or "Входящий звонок",
        "data": {
            "tag": tag, "url": page, "clickAction": page,
            "priority": "high", "ttl": 30,
            "push": {"sound": "default"},
            "actions": [
                {"action": "URI", "title": "Ответить", "uri": page,
                 "activationMode": "foreground"},
                {"action": action, "title": "Отклонить", "destructive": True},
            ],
        },
    }


@dataclass(eq=False)
class IncomingPush:
    call_id: str
    endpoint_id: str
    session: object
    dial: object
    config: tuple[str, str]
    token: str
    task: asyncio.Task | None = None

    @property
    def action(self):
        return _ACTION + self.token

    @property
    def tag(self):
        return "lokio-sip-" + self.token


class IncomingCallPush:
    def __init__(self, hass, entry, runtime):
        self.hass = hass
        self.entry = entry
        self.runtime = runtime
        self.active = {}
        self.closed = False
        self.unsub = []

    @callback
    def start(self):
        self.unsub = [
            self.hass.bus.async_listen(CALL_EVENT, self._call_event),
            self.hass.bus.async_listen("mobile_app_notification_action", self._action_event),
        ]

    def _config(self, endpoint_id):
        row = phone_subentry_by_endpoint_id(self.entry, endpoint_id)
        return push_config(row.data) if row is not None else None

    def _pending(self, session, dial, endpoint_id):
        """Fence to one current, unanswered account offer, not just a call ID."""
        registry = self.runtime.sip
        return bool(registry is not None and session.live
            and registry.get_session(session.call_id) is session
            and session.artifacts.dial_attempt is dial and dial.accepting
            and any(offer.leg.endpoint_id == endpoint_id and not offer.closed
                    and not offer.response.done()
                    and dial.offers.current(offer.leg)
                    for offer in dial.offers.pending.values()
                    if hasattr(offer, "response")))

    def _current(self, item):
        return (not self.closed and self._config(item.endpoint_id) == item.config
                and self._pending(item.session, item.dial, item.endpoint_id))

    @callback
    def _call_event(self, event):
        data = event.data
        if self.closed or data.get("event_type") != "account_offered":
            return
        endpoint_id = str(data.get("endpoint_id") or "")
        call_id = str(data.get("call_id") or "")
        registry = self.runtime.sip
        if not endpoint_id or not call_id or registry is None:
            return
        config = self._config(endpoint_id)
        if not service_available(self.hass, config):
            return
        session = registry.get_session(registry.resolve_session_id(call_id))
        dial = session.artifacts.dial_attempt if session is not None else None
        if dial is None or not self._pending(session, dial, endpoint_id):
            return
        if any(item.dial is dial and item.endpoint_id == endpoint_id for item in self.active.values()):
            return
        item = IncomingPush(session.call_id, endpoint_id, session, dial, config, uuid4().hex)
        self.active[item.action] = item
        caller = str(data.get("caller_name") or data.get("caller") or data.get("caller_number") or "")[:160]
        item.task = self.hass.async_create_task(self._notify(item, caller), "lokio-sip-incoming-push")

    async def _send(self, item, payload):
        try:
            async with asyncio.timeout(10):
                await self.hass.services.async_call("notify", item.config[0].split(".", 1)[1],
                    payload, blocking=True)
        except Exception:
            _LOGGER.warning("Lokio SIP notification action failed for account %s", item.endpoint_id)
            return False
        return True

    async def _notify(self, item, caller):
        attempted = False
        try:
            if not self._current(item):
                return
            attempted = True
            if await self._send(item, notification_payload(item.config[1], caller, item.tag, item.action)):
                while self._current(item):
                    await asyncio.sleep(0.5)
        finally:
            # Remove the control token before network I/O; no stale notification
            # can reject a later call. Use a unique tag even for the same account.
            self.active.pop(item.action, None)
            if attempted:
                await self._send(item, {"message": "clear_notification", "data": {"tag": item.tag}})

    async def _action_event(self, event):
        action = event.data.get("action")
        item = self.active.get(action) if isinstance(action, str) else None
        if item is None or not self._current(item):
            return
        # Companion webhooks carry the registration's HA user. Never grant
        # system-level control to an unauthenticated event or trust its call ID.
        user_id = event.context.user_id
        if not user_id:
            return
        user = await self.hass.auth.async_get_user(user_id)
        endpoint = self.runtime.endpoints.get(item.endpoint_id)
        try:
            require_user_endpoint_permission(self.hass, user, endpoint, POLICY_CONTROL)
        except Unauthorized:
            return
        if self.active.get(item.action) is not item or not self._current(item):
            return
        # Same account-offer command as the existing browser Decline service.
        # No await between the current-offer check and committing the rejection.
        intent = command_termination("declined", initiator=TerminationInitiator.LOCAL_USER,
            status=603, actor_endpoint_id=item.endpoint_id)
        if item.dial.offers.respond(RouteChoice(action="decline", endpoint_id=item.endpoint_id,
                status=603, reason="Decline", decline_reason=intent.reason.value, termination_intent=intent)):
            self.runtime.sip.record_route(item.call_id, action="decline", source=f"phone:{item.endpoint_id}")

    async def async_close(self):
        self.closed = True
        for unsub in self.unsub:
            unsub()
        self.unsub.clear()
        tasks = [item.task for item in self.active.values() if item.task is not None]
        if tasks:
            # Active sends have bounded duration and the closed flag stops polling.
            await asyncio.gather(*tasks, return_exceptions=True)
        self.active.clear()
