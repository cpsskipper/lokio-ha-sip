"""Isolated test of the 183/packet path; upstream RTP/H264 assembly, mocked HA."""
import asyncio
import base64
import sys
import types
from pathlib import Path
from types import SimpleNamespace as N
import importlib.util
import unittest
from dataclasses import replace
from time import monotonic
import test_preview as shared

PKG=shared.PKG
for n in (PKG+".core",PKG+".drivers.sip"):
    m=types.ModuleType(n);m.__path__=[];sys.modules[n]=m

def load(name,path):
    spec=importlib.util.spec_from_file_location(name,path)
    module=importlib.util.module_from_spec(spec);sys.modules[name]=module
    spec.loader.exec_module(module)
    return module

shared.mod(PKG+".core.audio_capabilities",HA_AUDIO_CAPABILITIES=N())
shared.mod(PKG+".core.rtp_codecs",CODECS={},OCTETS_PER_SAMPLE={})
shared.mod(PKG+".core.sdp_types",RtpPcmFormat=object)
shared.mod(PKG+".core.sdp", remote_can_send=lambda fmt:fmt is not None and fmt.direction in ("sendrecv","sendonly"),
           build_answer_directional=lambda *a,**kw: (a,kw))
rtp=load(PKG+".core.rtp",Path(__file__).parent/"upstream/rtp.py")
video=load(PKG+".core.video_rtp",Path(__file__).parent/"upstream/video_rtp.py")
class Driver:
    client=None
    leg_id="wire"
    leg=N(sip_call_id="wire")
    def current(self):return True
    async def acquire_source(self):return N(invite=self.invite,audio_leg=N(local_port=40002))
    @property
    def advertise_address(self):return "192.0.2.6"
class Stream:
    def __init__(self):self.state={};self.local_port=40006;self.attachment=None
    async def start(self): pass
shared.mod(PKG+".drivers.sip.sip_participation_driver",SipLegDriver=Driver)
shared.mod(PKG+".ha.media.sip_bridge",acquire_leg_video=lambda h,c,l:h.stream)
ROOT=Path(__file__).parents[1]/"package/custom_components/voip_stack"
policy=load(PKG+".drivers.sip.early_video_policy",ROOT/"drivers/sip/early_video_policy.py")
preview=load(PKG+".ha.web.early_sip_video",ROOT/"ha/web/early_sip_video.py")

class Tests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.fmt=N(encoding="H264",packetization_mode=1,payload_type=96,profile_level_id="4d001f",direction="sendrecv")
        self.invite=N(authenticated_username="201",source_host="192.0.2.18",routing_target="104",
            received_via_trunk=False,remote_video_connection_held=False,remote_video_rtp_host="192.0.2.18",remote_video_rtp_port=9856,
            recv_video_format=self.fmt,video_format=self.fmt,call_id="wire",
            answer_video_format=self.fmt,send_format="PCMU",recv_format="PCMU",
            send_formats=(),recv_formats=(),audio_rtcp_min_interval=0,remote_sdp=b"offer",dtmf_direction=None)
        self.driver=Driver();self.driver.invite=self.invite;self.signals=[]
        self.driver.ports=N(send_response=lambda *a,**k:self.signals.append((a,k)) or True)
        self.session=N(call_id="call",live=True,answer_committed=False,generation=1,
            artifacts=N(pending_invite=self.invite),legs={"wire":N(driver=self.driver,phase="source",endpoint_id="")})
        self.slot=shared.m.Preview(object(),monotonic())
        self.h=N(stream=Stream())
        self.p=preview.SipPreview(self.h,self.session,self.invite,self.driver,self.slot,lambda:True)
        self.slot.probe=self.p
    async def test_passive_no_rtp_transmission(self):
        # Mock video stream has no send_rtp and audio leg has only a local port.
        # This verifies the preview can prepare and poll without either sender.
        await self.p.prepare()
        for _ in range(10):
            diag=self.p.diagnostics()
            self.assertTrue(diag["sip_183"])
            self.assertIn("1.0.0",diag["sip_status"])
            self.assertIn("passive",diag["sip_status"])
        self.assertEqual(len(self.signals),1)
        self.assertEqual(self.p.wire_packets,0)
        self.p.receive(self.pkt(1,90000,b"\x01",pt=99),("192.0.2.18",9856))
        self.assertEqual(self.p.wire_packets,1)
        self.assertEqual(self.p.other_payloads,1)
        self.assertEqual(self.p.packets,0)
    def pkt(self, seq, ts, payload, marker=True, pt=96):
        return rtp.build_packet(rtp.RtpPacket(pt,seq,ts,123,payload,marker))
    async def test_offer_and_h264(self):
        self.assertIsNotNone(preview.native_sip_source(self.session,"104"))
        self.assertIsNone(preview.native_sip_source(self.session,"100"))
        await self.p.prepare()
        self.assertEqual(self.signals[0][0],("wire",183,"Session Progress"))
        args,kw=self.signals[0][1]["answer_sdp"]
        self.assertEqual(args[2],40002);self.assertEqual(kw["video_port"],40006)
        self.assertEqual(args[:2],("192.0.2.6","192.0.2.6"))
        self.assertEqual(kw["video_direction"],"recvonly")
        self.assertIs(self.h.stream.state[preview._TAP],self.p)
        # SPS/PPS, IDR and P in successive RTP packets.
        seq=0
        for ts,payload,marker in [(90000,b"\x67\x4d\x00\x1f",False),(90000,b"\x68\x01",False),
                                  (90000,b"\x65\xaa",True),(93000,b"\x41\xbb",True)]:
            seq+=1;self.assertTrue(self.p.receive(self.pkt(seq,ts,payload,marker),("192.0.2.18",9856)))
        frames=list(self.slot.frames)
        self.assertEqual(len(frames),2)
        self.assertTrue(frames[0]["key"]);self.assertFalse(frames[1]["key"])
        self.assertEqual(frames[1]["timestamp"],33333)
        self.assertIn(b"\x00\x00\x00\x01\x67",base64.b64decode(frames[0]["data"]))
        self.assertEqual(self.p.diagnostics()["rtp_packets"],4)
        # Answer stops the tap and leaves the native RTP owner alone.
        self.session.answer_committed=True
        self.assertFalse(self.p.receive(self.pkt(5,96000,b"\x41\xcc"),("192.0.2.18",9856)))
        self.assertNotIn(preview._TAP,self.h.stream.state)
        self.assertEqual(len(self.slot.frames),0)
        self.assertEqual(len(self.signals),1)
    async def test_decline_and_wrong_peer(self):
        await self.p.prepare()
        self.assertTrue(self.p.receive(self.pkt(1,90000,b"\x65\xaa"),("192.0.2.99",9856)))
        self.assertEqual(self.p.packets,0)
        self.assertTrue(self.p.receive(self.pkt(2,90000,b"\x01",pt=99),("192.0.2.18",9856)))
        self.assertEqual(self.p.packets,0)
        self.p.close()
        self.assertFalse(self.p.receive(self.pkt(3,90000,b"\x65\xaa"),("192.0.2.18",9856)))
        self.assertEqual(self.signals[0][0][1],183)
    async def test_disallowed_no_signal(self):
        self.p.allowed=lambda:False
        await self.p.prepare()
        self.assertEqual(self.signals,[])
    async def test_arbitrary_authenticated_source_and_target(self):
        self.invite.authenticated_username="front-door-new"
        self.invite.source_host=self.invite.remote_video_rtp_host="192.168.42.17"
        self.invite.routing_target="kitchen"
        self.assertIsNotNone(preview.native_sip_source(self.session,"kitchen"))
        self.assertIsNone(preview.native_sip_source(self.session,"104"))
        await self.p.prepare()
        self.assertTrue(self.p.sent_183)
        self.p.receive(self.pkt(1,90000,b"\x65\xaa"),("192.0.2.18",9856))
        self.assertEqual(self.p.packets,0)
        self.p.receive(self.pkt(1,90000,b"\x65\xaa"),("192.168.42.17",9856))
        self.assertEqual(self.p.packets,1)
    async def test_refuse_unauthenticated_trunk_held_wrong_media(self):
        for attr,value in [("authenticated_username",""),("received_via_trunk",True),
                           ("remote_video_connection_held",True),("remote_video_rtp_host","192.0.2.1"),
                           ("remote_video_rtp_port",0),("replaces",object())]:
            old=getattr(self.invite,attr,None)
            setattr(self.invite,attr,value)
            self.assertIsNone(preview.native_sip_source(self.session,"104"),attr)
            setattr(self.invite,attr,old)
        self.fmt.packetization_mode=0
        self.assertIsNone(preview.native_sip_source(self.session,"104"))
        self.fmt.packetization_mode=1
        self.fmt.direction="recvonly"
        self.assertIsNone(preview.native_sip_source(self.session,"104"))
    async def test_native_websocket_routing(self):
        t=shared.Test();t.setUp()
        # A caller identified by a username, not a browser endpoint, and
        # any offered browser target. No native probe for another document.
        t.session.participants.source_endpoint_id=""
        t.session.artifacts.pending_invite=self.invite
        t.session.legs=self.session.legs
        self.invite.routing_target=t.target.endpoint_id
        self.invite.authenticated_username="new-door"
        self.assertIsNone(shared.m._direct_ringing_call(t.h,t.h.runtime,t.session.call_id))
        route=shared.m._sip_ringing_call(t.h,t.h.runtime,t.session.call_id,t.target.endpoint_id)
        self.assertIsNotNone(route)
        self.assertEqual(route[1:3],("new-door",t.target.endpoint_id))
        self.assertIsNone(shared.m._sip_ringing_call(t.h,t.h.runtime,t.session.call_id,t.other.endpoint_id))
        t.h.stream=Stream()
        tasks=[]
        t.h.async_create_task=lambda coro,**kwargs: tasks.append(asyncio.create_task(coro)) or tasks[-1]
        r=t.cmd(t.target,"receive")
        self.assertEqual(r["codec"],"h264")
        await asyncio.gather(*tasks)
        self.assertTrue(t.slot().probe.sent_183)
        self.assertFalse(t.cmd(t.sender,"ready")["ready"])
        t.session.answer_committed=True
        self.assertFalse(t.cmd(t.target,"receive")["ready"])
        t.cmd(t.target,"stop")
        self.assertTrue(t.h.stream.state=={})
    async def test_native_route_group_and_permission_denied(self):
        t=shared.Test();t.setUp()
        t.session.participants.source_endpoint_id=""
        t.session.artifacts.pending_invite=self.invite
        t.session.legs=self.session.legs
        self.invite.routing_target=t.target.endpoint_id
        t.session.participants.ring_endpoint_ids=(t.target.endpoint_id,t.other.endpoint_id)
        self.assertFalse(t.cmd(t.target,"receive")["ready"])
        t.session.participants.ring_endpoint_ids=(t.target.endpoint_id,)
        t.offer.closed=True
        self.assertIn("error",t.cmd(t.target,"receive"))
        t.offer.closed=False
        t.target.connection.allowed=False
        self.assertIn("error",t.cmd(t.target,"receive"))
if __name__=="__main__":unittest.main()
