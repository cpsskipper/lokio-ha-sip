"""Eligibility for receive-only early H.264 on directly authenticated SIP legs.

No endpoint numbers or site-specific addresses.  This module selects media
capability, not authorization to read it; the HA preview service separately
checks the actual call, pending offer, recipient and browser permissions.
"""
from ...core import sdp


def direct_h264_offer(invite) -> bool:
    if invite is None:
        return False
    fmt = getattr(invite, "recv_video_format", None)
    host = getattr(invite, "source_host", "")
    return bool(
        getattr(invite, "authenticated_username", "")
        and getattr(invite, "routing_target", "")
        and host
        and not getattr(invite, "received_via_trunk", False)
        and not getattr(invite, "replaces", None)
        and not getattr(invite, "remote_video_connection_held", True)
        and getattr(invite, "remote_video_rtp_host", "") == host
        and getattr(invite, "remote_video_rtp_port", 0) > 0
        and fmt is not None
        and str(fmt.encoding).upper() == "H264"
        and int(fmt.packetization_mode) == 1
        and sdp.remote_can_send(invite.video_format)
    )
