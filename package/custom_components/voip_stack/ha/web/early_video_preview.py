"""Authenticated, bounded early video for direct calls to HA browser phones.

VP8 from browser callers; H.264 from compatible native SIP callers.
No microphone attachment, call acceptance or recording.
"""
from __future__ import annotations

import base64
import binascii
from collections import deque
from dataclasses import dataclass, field
from time import monotonic
from uuid import uuid4

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.core import callback
from homeassistant.exceptions import Unauthorized

from ...drivers.ws.browser_media_descriptor import browser_media_descriptor
from ...pbx.call.phases import LegPhase
from ..directory.phone_selectors import browser_endpoint
from ..media.document import HADocumentServices
from ..runtime.entry import require_runtime_data
from .authorization import require_websocket_endpoint_control, require_websocket_authenticated
from .phone_views import phone_views

_PREFIX = "voip_stack_early_video"
_TTL = 2.0
_MAX_SESSIONS = 16
_MAX_FRAME = 131072
_MIN_FRAME_INTERVAL = 0.020
_MAX_QUEUE = 24
_MAX_QUEUE_BYTES = 524288
_MAX_BATCH = 12
_FRAME_TTL = 1.5
_UPLOAD_BATCH = 4
_UPLOAD_BYTES = 262144
_UPLOAD_RATE = 40.0
_UPLOAD_BURST = 8.0


@dataclass
class Preview:
    recipient: object
    recipient_at: float
    source: object = None
    stream_id: str = field(default_factory=lambda: uuid4().hex)
    frames: deque = field(default_factory=deque)
    frame_at: float = 0.0
    seq: int = 0
    need_keyframe: bool = True
    queue_bytes: int = 0
    upload_tokens: float = _UPLOAD_BURST
    upload_at: float = field(default_factory=monotonic)
    probe: object = None

    def clear_frames(self):
        self.frames.clear()
        self.queue_bytes = 0
        self.need_keyframe = True

    def trim(self, now):
        while self.frames and (len(self.frames) > _MAX_QUEUE or
                self.queue_bytes > (2097152 if self.probe is not None else _MAX_QUEUE_BYTES) or now - self.frames[0]["at"] > _FRAME_TTL):
            self.queue_bytes -= len(self.frames.popleft()["data"])
        if not self.frames:
            self.need_keyframe = True


def _contact(runtime, connection, endpoint_id, document_id, user_id):
    return next((d for d in runtime.browser_documents.documents_for(endpoint_id)
                 if d.document_id == document_id and d.user_id == user_id
                 and d.connection is connection and runtime.browser_documents.is_current(d)), None)


def _allowed(hass, runtime, doc):
    if doc is None or not runtime.browser_documents.is_current(doc):
        return False
    try:
        user_id = require_websocket_authenticated(doc.connection)
        endpoint = browser_endpoint(hass, doc.endpoint_id)
        if user_id != doc.user_id or endpoint is None or not endpoint.supports_ha_client:
            return False
        require_websocket_endpoint_control(hass, doc.connection, endpoint)
        return True
    except Unauthorized:
        return False


def _direct_ringing_call(hass, runtime, call_id):
    registry = runtime.sip
    if registry is None:
        return None
    session = registry.get_session(registry.resolve_session_id(call_id))
    if (session is None or not session.live or session.answer_committed or session.call_id != call_id
            or getattr(session.artifacts, "pending_invite", None) is not None):
        return None
    dial = session.artifacts.dial_attempt
    if dial is None or not dial.accepting:
        return None
    source_id = session.participants.source_endpoint_id
    target_ids = {leg.endpoint_id for leg in session.legs.values()
                  if leg.phase is LegPhase.RINGING and leg.endpoint_id and leg.endpoint_id != source_id}
    ring_ids = set(session.participants.ring_endpoint_ids) - {source_id, ""}
    # Browser offers can be pending before a physical ringing leg is created.
    target_ids |= ring_ids
    if not source_id or len(target_ids) != 1:
        return None
    target_id = next(iter(target_ids))
    # Refuse ring groups, SIP-only endpoints, forwarded concurrent legs and unbound sources.
    source = browser_endpoint(hass, source_id)
    target = browser_endpoint(hass, target_id)
    if not (source and target and source.supports_ha_client and target.supports_ha_client):
        return None
    source_view = phone_views(hass).account_state(source_id)
    target_view = phone_views(hass).account_state(target_id)
    if (source_view.get("call_id") != call_id or source_view.get("direction") != "outgoing"
            or source_view.get("state") not in {"calling", "remote_ringing", "connecting"}
            or target_view.get("call_id") != call_id or target_view.get("direction") != "incoming"
            or target_view.get("state") not in {"ringing", "incoming"}):
        return None
    if not (HADocumentServices(hass, runtime).video_permissions(source_id)[1]
            and HADocumentServices(hass, runtime).video_permissions(target_id)[0]):
        return None
    return (session, source_id, target_id, dial.operation.operation_id)


def _sip_ringing_call(hass, runtime, call_id, endpoint_id):
    """Select a single offered browser recipient, independent of extension."""
    registry = runtime.sip
    if registry is None:
        return None
    session = registry.get_session(registry.resolve_session_id(call_id))
    if (session is None or not session.live or session.answer_committed
            or session.call_id != call_id
            or getattr(session.artifacts, "pending_invite", None) is None):
        return None
    dial = session.artifacts.dial_attempt
    if dial is None or not dial.accepting:
        return None
    source_id = session.participants.source_endpoint_id
    target_ids = {leg.endpoint_id for leg in session.legs.values()
                  if leg.phase is LegPhase.RINGING and leg.endpoint_id and leg.endpoint_id != source_id}
    target_ids |= set(session.participants.ring_endpoint_ids) - {source_id, ""}
    if target_ids != {endpoint_id}:
        return None
    target = browser_endpoint(hass, endpoint_id)
    if not target or not target.supports_ha_client:
        return None
    view = phone_views(hass).account_state(endpoint_id)
    if (view.get("call_id") != call_id or view.get("direction") != "incoming"
            or view.get("state") not in {"ringing", "incoming"}
            or not HADocumentServices(hass, runtime).video_permissions(endpoint_id)[0]):
        return None
    from .early_sip_video import native_sip_source
    source = native_sip_source(session, endpoint_id)
    if source is None:
        return None
    invite, _driver = source
    # Incoming external legs may not have a PBX source endpoint ID. Use the
    # authenticated SIP identity as their stable per-call source key.
    return (session, source_id or invite.authenticated_username, endpoint_id,
            dial.operation.operation_id, source)


def _remove_slot(slots, key):
    slot = slots.pop(key, None)
    if slot is not None and slot.probe is not None:
        slot.probe.close()


def _sender_authorized(hass, runtime, session, source_id, doc):
    if doc is None or doc.endpoint_id != source_id or not _allowed(hass, runtime, doc):
        return False
    descriptor = browser_media_descriptor(runtime.sip, session.call_id, source_id,
                                          document_id=doc.document_id)
    return bool(descriptor and descriptor.get("media_client_id") == doc.document_id
                and descriptor.get("camera_send_authorized") is True)


def _same_document(a, b):
    return a is not None and b is not None and a.token is b.token


def _recipient_offered(session, doc):
    dial = session.artifacts.dial_attempt
    if dial is None or not dial.accepting or not session.live or session.answer_committed:
        return False
    offer = dial.offers.pending.get(f"browser:{doc.endpoint_id}:{doc.document_id}")
    return offer is not None and not offer.closed and offer.choice is None


def _valid_vp8(encoded, keyframe):
    """Validate bounded VP8 frame header; decoder still handles codec errors."""
    if not isinstance(encoded, str) or not 4 <= len(encoded) <= _MAX_FRAME:
        return False
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error):
        return False
    if len(raw) < 3 or (not bool(raw[0] & 1)) != keyframe:
        return False
    if keyframe:
        return (len(raw) >= 10 and raw[3:6] == b"\x9d\x01\x2a"
                and int.from_bytes(raw[6:8], "little") & 0x3fff == 640
                and int.from_bytes(raw[8:10], "little") & 0x3fff == 360)
    return True


def _batch(slot, last_seq, stream_id, request_keyframe):
    # Reconnects or a missing delta need a new independently decodable start.
    if request_keyframe:
        slot.clear_frames()
    if not slot.frames:
        return [], True
    reset = stream_id != slot.stream_id or last_seq == 0 or last_seq > slot.seq
    if not reset and last_seq < slot.frames[0]["seq"] - 1:
        reset = True
    frames = list(slot.frames)
    if reset:
        key_index = next((i for i in range(len(frames) - 1, -1, -1)
                          if frames[i]["key"]), None)
        if key_index is None:
            slot.need_keyframe = True
            return [], True
        frames = frames[key_index:]
    else:
        frames = [f for f in frames if f["seq"] > last_seq]
    return [{k: v for k, v in f.items() if k != "at"} for f in frames[:_MAX_BATCH]], reset


def _expire(hass, slots, key, slot):
    if slots.get(key) is not slot:
        return
    now = monotonic()
    if now - slot.recipient_at >= _TTL or (slot.probe is not None and not slot.probe.current()):
        _remove_slot(slots, key)
        return
    slot.trim(now)
    hass.loop.call_later(_TTL, _expire, hass, slots, key, slot)


@websocket_api.websocket_command({
    vol.Required("type"): "voip_stack/early_video_beta",
    vol.Required("op"): vol.In(("receive", "ready", "send", "send_batch", "stop")),
    vol.Required("endpoint_id"): vol.All(str, vol.Length(min=1, max=200)),
    vol.Required("document_id"): vol.All(str, vol.Length(min=16, max=128)),
    vol.Required("call_id"): vol.All(str, vol.Length(min=1, max=200)),
    vol.Optional("stream_id", default=""): vol.All(str, vol.Length(max=32)),
    vol.Optional("last_seq", default=0): vol.All(int, vol.Range(min=0, max=2147483647)),
    vol.Optional("timestamp", default=0): vol.All(int, vol.Range(min=0, max=9007199254740991)),
    vol.Optional("keyframe", default=False): bool,
    vol.Optional("request_keyframe", default=False): bool,
    vol.Optional("frame", default=""): vol.All(str, vol.Length(max=_MAX_FRAME)),
    vol.Optional("frames", default=list): vol.All([{
        vol.Required("data"): vol.All(str, vol.Length(max=_MAX_FRAME)),
        vol.Required("key"): bool,
        vol.Required("timestamp"): vol.All(int, vol.Range(min=0, max=9007199254740991)),
    }], vol.Length(max=_UPLOAD_BATCH)),
})
@callback
def websocket_early_video(hass, connection, msg):
    """Only the calling document can upload; only the ringing document can read."""
    user = require_websocket_authenticated(connection)
    runtime = require_runtime_data(hass)
    endpoint_id, call_id = msg["endpoint_id"], msg["call_id"]
    doc = _contact(runtime, connection, endpoint_id, msg["document_id"], user)
    if not _allowed(hass, runtime, doc):
        connection.send_error(msg["id"], "early_video_denied", "No authorized live document")
        return
    slots = hass.data.setdefault(_PREFIX, {})
    now = monotonic()
    for key, slot in list(slots.items()):
        if now - slot.recipient_at >= _TTL:
            _remove_slot(slots, key)
    if msg["op"] == "stop":
        for key, slot in list(slots.items()):
            # A stale document cannot clear another document's frame.
            if key[0] == call_id and (_same_document(slot.source, doc) or _same_document(slot.recipient, doc)):
                _remove_slot(slots, key)
        connection.send_result(msg["id"], {"ready": False})
        return
    physical = _sip_ringing_call(hass, runtime, call_id, endpoint_id) if msg["op"] == "receive" else None
    current = physical[:4] if physical is not None else _direct_ringing_call(hass, runtime, call_id)
    if current is None:
        connection.send_result(msg["id"], {"ready": False})
        return
    session, source_id, target_id, dial_id = current
    key = (call_id, session.generation, dial_id, source_id, target_id, id(runtime), bool(physical))
    slot = slots.get(key)
    if msg["op"] == "receive":
        if endpoint_id != target_id or not _recipient_offered(session, doc):
            connection.send_error(msg["id"], "early_video_denied", "Not the ringing recipient")
            return
        if slot is not None and not _same_document(slot.recipient, doc):
            # One receiver only. No competing answers or controller grants are affected.
            connection.send_result(msg["id"], {"ready": False})
            return
        if slot is None:
            if len(slots) >= _MAX_SESSIONS:
                connection.send_result(msg["id"], {"ready": False})
                return
            slot = slots[key] = Preview(doc, now)
            hass.loop.call_later(_TTL, _expire, hass, slots, key, slot)
        slot.recipient = doc
        slot.recipient_at = now
        slot.trim(now)
        if physical is not None:
            from .early_sip_video import SipPreview
            if slot.probe is None:
                invite, driver = physical[4]
                slot.probe = SipPreview(hass, session, invite, driver, slot,
                    lambda: (_allowed(hass, runtime, slot.recipient)
                             and bool(session.artifacts.dial_attempt)
                             and _recipient_offered(session, slot.recipient)))
                slot.probe.start()
            # Hikvision rejected SIP fast-update in the capture; wait for its
            # natural IDR. Never send proprietary requests or clear every poll.
            last_seq = 0 if msg.get("request_keyframe") else msg.get("last_seq", 0)
            frames, reset = _batch(slot, last_seq, msg.get("stream_id", ""), False)
            connection.send_result(msg["id"], {"ready": True, "codec": "h264",
                "stream_id": slot.stream_id, "frames": frames, "reset": reset,
                **slot.probe.diagnostics()})
            return
        if not _sender_authorized(hass, runtime, session, source_id, slot.source):
            slot.clear_frames()
        frames, reset = _batch(slot, msg.get("last_seq", 0), msg.get("stream_id", ""),
                               msg.get("request_keyframe", False))
        connection.send_result(msg["id"], {"ready": True, "codec": "vp8",
            "stream_id": slot.stream_id, "frames": frames, "reset": reset})
        return
    if endpoint_id != source_id or not _sender_authorized(hass, runtime, session, source_id, doc):
        connection.send_result(msg["id"], {"ready": False})
        return
    if (slot is None or not _allowed(hass, runtime, slot.recipient)
            or not _recipient_offered(session, slot.recipient)):
        connection.send_result(msg["id"], {"ready": False})
        return
    slot.trim(now)
    if msg["op"] == "send_batch":
        incoming = msg.get("frames", [])
        valid = (1 <= len(incoming) <= _UPLOAD_BATCH
                 and sum(len(f["data"]) for f in incoming) <= _UPLOAD_BYTES
                 and all(_valid_vp8(f["data"], f["key"]) for f in incoming)
                 and all(a["timestamp"] < b["timestamp"] for a, b in zip(incoming, incoming[1:])))
        if not valid:
            slot.clear_frames()
            connection.send_error(msg["id"], "early_video_invalid_frame", "Invalid VP8 batch")
            return
        if slot.source is not None and not _same_document(slot.source, doc):
            slot.clear_frames()
        slot.upload_tokens = min(_UPLOAD_BURST, slot.upload_tokens + max(0, now - slot.upload_at) * _UPLOAD_RATE)
        slot.upload_at = now
        if len(incoming) > slot.upload_tokens or (slot.need_keyframe and not incoming[0]["key"]):
            slot.need_keyframe = True
            connection.send_result(msg["id"], {"ready": True, "codec": "vp8",
                "batch": True, "accepted_count": 0, "need_keyframe": True})
            return
        slot.upload_tokens -= len(incoming)
        slot.source = doc
        for frame in incoming:
            slot.seq += 1
            slot.frames.append({"seq": slot.seq, "key": frame["key"],
                "timestamp": frame["timestamp"], "data": frame["data"], "at": now})
            slot.queue_bytes += len(frame["data"])
            slot.frame_at = now
            if frame["key"]:
                slot.need_keyframe = False
        slot.trim(now)
        connection.send_result(msg["id"], {"ready": True, "codec": "vp8",
            "batch": True, "accepted_count": len(incoming), "need_keyframe": slot.need_keyframe})
        return
    accepted = False
    if msg["op"] == "send":
        keyframe = msg.get("keyframe", False)
        if not _valid_vp8(msg["frame"], keyframe):
            slot.clear_frames()
            connection.send_error(msg["id"], "early_video_invalid_frame", "Invalid VP8 frame")
            return
        if slot.source is not None and not _same_document(slot.source, doc):
            slot.clear_frames()
        # A dropped encoded delta invalidates dependent frames. Do not retain
        # any subsequent delta until an independent keyframe is uploaded.
        if now - slot.frame_at < _MIN_FRAME_INTERVAL:
            slot.need_keyframe = True
        elif keyframe or not slot.need_keyframe:
            slot.source = doc
            slot.seq += 1
            slot.frames.append({"seq": slot.seq, "key": keyframe,
                "timestamp": msg.get("timestamp", 0), "data": msg["frame"], "at": now})
            slot.queue_bytes += len(msg["frame"])
            slot.frame_at = now
            if keyframe:
                slot.need_keyframe = False
            slot.trim(now)
            accepted = True
    connection.send_result(msg["id"], {"ready": True, "codec": "vp8",
        "batch": True, "accepted": accepted, "need_keyframe": slot.need_keyframe})
