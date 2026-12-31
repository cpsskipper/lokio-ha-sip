"""Receive-only H.264 early video for authenticated direct SIP calls.

The ordinary SIP leg owns the allocated RTP ports for its entire life.
An authenticated, offered browser document requests the preview; no audio
consumer or camera is opened here. The tap ends before normal media takes over.
"""
from __future__ import annotations

import asyncio
import base64
import logging
from time import monotonic

from ...core import rtp, sdp
from ...core.video_rtp import H264Depacketizer, RtpReorderBuffer, split_annex_b
from ...drivers.sip.sip_participation_driver import SipLegDriver
from ...drivers.sip.early_video_policy import direct_h264_offer
from ..media.sip_bridge import acquire_leg_video

_LOGGER = logging.getLogger(__name__)
_TAP = "lokio_sip_early_video"
_MAX_FRAME = 524288  # Base64; bounded independently from the VP8 upload limit.


def native_sip_source(session, target_id):
    """Match the actual offered direct SIP destination and native media owner."""
    invite = getattr(session.artifacts, "pending_invite", None)
    if not direct_h264_offer(invite) or str(invite.routing_target) != str(target_id):
        return None
    leg = session.legs.get(invite.call_id)
    driver = getattr(leg, "driver", None)
    if not isinstance(driver, SipLegDriver) or not driver.current() or driver.client is not None:
        return None
    return invite, driver


class SipPreview:
    def __init__(self, hass, session, invite, driver, slot, allowed):
        self.hass = hass
        self.session = session
        self.invite = invite
        self.driver = driver
        self.slot = slot
        self.allowed = allowed
        self.stream = None
        self.closed = False
        self.status = "preparing"
        self.error = ""
        self.sent_183 = False
        self.packets = self.units = self.keys = self.invalid = 0
        self.ssrc = None
        self.timestamp_base = None
        self.profile = str(invite.recv_video_format.profile_level_id or "4d001f").lower()
        if len(self.profile) != 6 or any(c not in "0123456789abcdef" for c in self.profile):
            self.profile = "4d001f"
        self.dep = H264Depacketizer()
        self.reorder = RtpReorderBuffer()
        self.task = None
        self.wire_packets = 0
        self.other_payloads = 0

    def current(self):
        return (not self.closed and self.session.live and not self.session.answer_committed
                and self.driver.current() and monotonic() - self.slot.recipient_at < 2.0
                and self.allowed())

    def start(self):
        self.task = self.hass.async_create_task(self.prepare(), name="lokio-sip-early-video")

    async def prepare(self):
        try:
            if not self.current():
                return
            source = await self.driver.acquire_source()
            if not self.current():
                return
            # Reserve via the native SIP media owner. Never bind a second RTP socket.
            self.stream = acquire_leg_video(self.hass, self.session.call_id, self.driver.leg_id)
            await self.stream.start()
            if not self.current():
                return
            if self.stream.attachment is not None or self.stream.state.get(_TAP) is not None:
                raise RuntimeError("video stream already has a consumer")
            contract = source.invite
            local_ip = self.driver.advertise_address
            answer = sdp.build_answer_directional(
                local_ip, local_ip, source.audio_leg.local_port,
                contract.send_format, contract.recv_format,
                recv_formats=contract.recv_formats, send_formats=contract.send_formats,
                audio_rtcp=contract.audio_rtcp_min_interval > 0,
                remote_sdp=contract.remote_sdp, dtmf_direction=contract.dtmf_direction,
                video_port=self.stream.local_port, video_format=contract.answer_video_format,
                video_direction="recvonly",
            )
            # Do not advertise a new or different port at final answer. The normal
            # native answer uses this exact owner, with Send Camera disabled.
            self.stream.state[_TAP] = self
            if not self.current():
                self.close()
                return
            self.sent_183 = bool(self.driver.ports.send_response(
                self.driver.leg.sip_call_id or self.driver.leg_id, 183, "Session Progress",
                answer_sdp=answer, media_contract=contract,
                expected_generation=self.session.generation,
            ))
            if not self.sent_183:
                raise RuntimeError("SIP server did not accept provisional SDP")
            self.status = "waiting_rtp"
            _LOGGER.info("Early Video 1.0: sent SIP 183, video RTP port %s", self.stream.local_port)
        except asyncio.CancelledError:
            self.close()
            raise
        except Exception as exc:
            self.error = str(exc)
            self.status = "error"
            self.detach()
            _LOGGER.warning("Early Video 1.0: SIP early video unavailable: %s", exc, exc_info=True)

    def detach(self):
        if self.stream is not None and self.stream.state.get(_TAP) is self:
            self.stream.state.pop(_TAP, None)

    def close(self):
        # The SIP leg, not the preview, owns the stream/lease. Leave it for
        # normal answer or the native terminal cleanup.
        self.closed = True
        self.detach()
        self.slot.clear_frames()
        if self.status != "error":
            self.status = "stopped"

    def receive(self, data, addr):
        """Return True only when this preview consumed an unowned RTP packet."""
        if not self.current():
            self.close()
            return False
        # Strict source address and negotiated payload; no audio or other peers.
        if addr[0] != self.invite.remote_video_rtp_host:
            return True
        self.wire_packets += 1
        try:
            p = rtp.parse_packet(data)
        except ValueError:
            self.invalid += 1
            return True
        if p.payload_type != self.invite.recv_video_format.payload_type or not p.payload:
            self.other_payloads += 1
            return True
        if self.ssrc is None:
            self.ssrc = p.ssrc
        elif p.ssrc != self.ssrc:
            self.ssrc = p.ssrc
            self.reorder.reset()
            self.dep.reset()
            self.slot.clear_frames()
            self.timestamp_base = None
        self.packets += 1
        self.status = "receiving_rtp"
        now = monotonic()
        for packet in self.reorder.push(p.sequence, p, now):
            unit = self.dep.push(packet)
            if unit is None:
                continue
            self.units += 1
            if unit.key_frame:
                self.keys += 1
                nals = split_annex_b(unit.data)
                sps = next((nal for nal in nals if len(nal) >= 4 and nal[0] & 31 == 7), None)
                pps = next((nal for nal in nals if nal and nal[0] & 31 == 8), None)
                if sps is None or pps is None:
                    self.slot.clear_frames()
                    continue
                actual_profile = sps[1:4].hex()
                if actual_profile != self.profile:
                    self.profile = actual_profile
                    self.slot.clear_frames()
            elif self.slot.need_keyframe:
                continue
            # Do not send standalone parameter-set units as coded delta frames.
            if not any(nal and 1 <= (nal[0] & 31) <= 5 for nal in split_annex_b(unit.data)):
                continue
            frame = base64.b64encode(unit.data).decode("ascii")
            if len(frame) > _MAX_FRAME:
                self.invalid += 1
                self.slot.clear_frames()
                continue
            if self.timestamp_base is None:
                self.timestamp_base = unit.timestamp
            timestamp = round(((unit.timestamp - self.timestamp_base) & 0xFFFFFFFF) * 1000000 / 90000)
            self.slot.seq += 1
            self.slot.frames.append({"seq": self.slot.seq, "key": unit.key_frame,
                 "timestamp": timestamp, "data": frame, "at": now})
            self.slot.queue_bytes += len(frame)
            self.slot.frame_at = now
            self.slot.need_keyframe = False
            self.slot.trim(now)
        return True

    def diagnostics(self):
        status = f"1.0.0 {self.status} | passive | UDP={self.wire_packets} other={self.other_payloads}"
        return {"sip_183": self.sent_183, "sip_status": status, "sip_error": self.error,
                "rtp_packets": self.packets, "access_units": self.units, "keyframes": self.keys,
                "invalid": self.invalid + self.dep.dropped_access_units,
                "decoder_codec": "avc1." + self.profile}
