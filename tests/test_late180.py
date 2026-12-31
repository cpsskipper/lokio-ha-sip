"""Isolated test of the actual patched listener methods (mocked signaling)."""
import ast
import asyncio
import logging
import unittest
from pathlib import Path
from types import SimpleNamespace as N

class SipInvite(N):
    pass
class Sdp:
    @staticmethod
    def remote_can_send(fmt):
        return fmt.direction in ("sendrecv","sendonly")
    @staticmethod
    def rewrite_sdp_origin(sdp, sid, ver):
        return sdp
class Sip:
    @staticmethod
    def supports_option(req, option):
        return getattr(req,"reliable",False)
    @staticmethod
    def option_tags(req, header):
        return set()

# Extract the methods without running the HA package imports.
tree=ast.parse((Path(__file__).parents[1]/"package/custom_components/voip_stack/drivers/sip/sip_listener.py").read_text())
cls=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=="SipUdpEndpoint")
wanted={"_early_video_yate_peer","_send_pending_progress","_send_pending_progress_now"}
methods=[n for n in cls.body if isinstance(n,ast.FunctionDef) and n.name in wanted]
async def fast_sleep(seconds): await asyncio.sleep(seconds / 100)
namespace=dict(SipInvite=SipInvite,sdp=Sdp,sip=Sip,asyncio=N(sleep=fast_sleep),_LOGGER=logging.getLogger(__name__))
policy_tree=ast.parse((Path(__file__).parents[1]/"package/custom_components/voip_stack/drivers/sip/early_video_policy.py").read_text())
methods=[n for n in policy_tree.body if isinstance(n,ast.FunctionDef)]+methods
code=ast.Module(body=methods,type_ignores=[])
exec(compile(code,"sip_listener.py","exec"),namespace)
class Listener:
    def __init__(self):
        self._stopping=False
        self.pending_invites={}
        self._reliable_provisionals={}
        self.tasks=[]
        self.sent=[]
    def _start_maintenance(self, work, *, name):
        task=asyncio.create_task(work,name=name)
        self.tasks.append(task)
        return task
    def _arm_pending_expiry(self, call_id,p):
        p.expiry_task=True
    def _send_response(self,req,addr,status,reason,**kw):
        self.sent.append((status,kw.get("body")))
        return True
for name in wanted:
    setattr(Listener,name,namespace[name])

class Tests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.l=Listener()
        self.id=SipInvite(authenticated_username="201",source_host="192.0.2.18",
            routing_target="104",received_via_trunk=False,
            remote_video_connection_held=False,remote_video_rtp_host="192.0.2.18",
            remote_video_rtp_port=1234,video_format=N(direction="sendrecv"),
            recv_video_format=N(encoding="H264",packetization_mode=1))
        self.p=N(status=100,reason="Trying",answer_sdp="",expiry_task=None,
            identity=self.id,addr=("192.0.2.18",5060),request=N(header=lambda _: "YATE/5.5.0"),
            to_tag="a",cancelled=False,local_sdp_session_id=1,local_sdp_session_version=0)
        self.l.pending_invites["c"]=self.p
    def progress(self,status=180,sdp=""):
        return self.l._send_pending_progress("c",self.p,status,
            "Ringing" if status==180 else "Session Progress",answer_sdp=sdp)
    async def asyncTearDown(self):
        for task in self.l.tasks:task.cancel()
        await asyncio.gather(*self.l.tasks,return_exceptions=True)
    async def test_first_183(self):
        self.assertTrue(self.progress())
        self.assertEqual(self.l.sent,[])
        self.assertEqual(self.p.status,100)
        self.progress()
        self.assertEqual(len(self.l.tasks),1)
        self.assertTrue(self.progress(183,"v=0"))
        self.assertEqual(self.l.sent,[(183,b"v=0")])
        self.assertTrue(self.progress())
        self.assertEqual(self.l.sent,[(183,b"v=0")])
    async def test_other_target_and_source_supported(self):
        self.id.routing_target="kitchen"
        self.id.authenticated_username="new-door"
        self.id.source_host=self.id.remote_video_rtp_host="192.168.42.17"
        self.p.addr=("192.168.42.17",5060)
        self.progress()
        self.assertEqual(self.l.sent,[])
        self.progress(183,"v=0")
        await asyncio.sleep(.075)
        self.assertEqual(self.l.sent,[(183,b"v=0"),(180,b"v=0")])
    async def test_wrong_auth_unmodified(self):
        self.id.authenticated_username=""
        self.progress()
        self.assertEqual(self.l.sent,[(180,b"")])
    async def test_other_agent_unmodified(self):
        self.p.request.header=lambda _:"Other/1.0"
        self.progress()
        self.assertEqual(self.l.sent,[(180,b"")])
    async def test_reliable_unmodified(self):
        self.p.request.reliable=True
        # Check selection without mocking upstream reliable transport.
        self.assertFalse(self.l._early_video_yate_peer(self.p))
    async def test_wrong_media_or_address_unmodified(self):
        self.id.remote_video_rtp_host="192.0.2.1"
        self.progress()
        self.assertEqual(self.l.sent,[(180,b"")])
    async def test_180_with_sdp_unmodified(self):
        self.progress(180,"v=0")
        self.assertEqual(self.l.sent,[(180,b"v=0")])
    async def test_fallback(self):
        self.progress()
        await asyncio.sleep(.055)
        self.assertEqual(self.l.sent,[(180,b"")])
        self.assertEqual(self.p.status,180)
    async def test_fallback_after_answer_does_not_send(self):
        self.progress()
        self.p.status=200
        await asyncio.sleep(.055)
        self.assertEqual(self.l.sent,[])
    async def test_cancelled_fallback_does_not_send(self):
        self.progress()
        self.p.cancelled=True
        await asyncio.sleep(.055)
        self.assertEqual(self.l.sent,[])
    async def test_fallback_after_first183_does_not_send(self):
        self.progress()
        self.progress(183,"v=0")
        await asyncio.sleep(.055)
        self.assertEqual(self.l.sent,[(183,b"v=0")])
    async def test_late_180_same_sdp(self):
        self.progress()
        self.progress(183,"v=0")
        await asyncio.sleep(.075)
        self.assertEqual(self.l.sent,[(183,b"v=0"),(180,b"v=0")])
        self.assertEqual(self.p.status,180)
        self.progress()
        self.assertEqual(self.l.sent,[(183,b"v=0"),(180,b"v=0")])
    async def test_late_180_after_final_or_cancel(self):
        self.progress()
        self.progress(183,"v=0")
        self.p.status=200
        await asyncio.sleep(.075)
        self.assertEqual(self.l.sent,[(183,b"v=0")])
    async def test_late_180_after_pending_removed(self):
        self.progress()
        self.progress(183,"v=0")
        self.l.pending_invites.clear()
        await asyncio.sleep(.075)
        self.assertEqual(self.l.sent,[(183,b"v=0")])
    async def test_late_180_after_changed_sdp(self):
        self.progress()
        self.progress(183,"v=0")
        self.p.answer_sdp="v=0 changed"
        await asyncio.sleep(.075)
        self.assertEqual(self.l.sent,[(183,b"v=0")])

if __name__=="__main__":
    unittest.main()
