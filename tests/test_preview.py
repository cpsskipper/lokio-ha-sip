"""Isolated protocol tests with mocked HA/runtime. Not an HA integration test."""
import base64, sys, types, unittest
from pathlib import Path
from enum import Enum
from dataclasses import dataclass, replace
from types import SimpleNamespace as N
import importlib.util
PKG = "custom_components.voip_stack"
for name in ["custom_components", PKG, PKG+".ha", PKG+".ha.web", PKG+".ha.directory", PKG+".ha.media", PKG+".ha.runtime", PKG+".drivers", PKG+".drivers.ws", PKG+".pbx", PKG+".pbx.call", "homeassistant", "homeassistant.components"]:
    mod=types.ModuleType(name); mod.__path__=[]; sys.modules[name]=mod
def mod(name, **kwargs):
    m=types.ModuleType(name); m.__dict__.update(kwargs); sys.modules[name]=m
class Unauthorized(Exception): pass
class Phase(Enum): RINGING="ringing"
class Conn:
    def __init__(self, user): self.user=user; self.result=None; self.allowed=True
    def send_result(self, _, value): self.result=value
    def send_error(self, _, code, message): self.result={"error":code}
@dataclass
class Doc:
    endpoint_id:str; document_id:str; user_id:str; connection:object; token:object
def endpoint(hass, ident): return N(supports_ha_client=True) if ident in ("100","104","999","kitchen","bedroom") else None
def control(hass, conn, ep):
    if not conn.allowed: raise Unauthorized()
class Service:
    def __init__(self,h,r): pass
    def video_permissions(self,e): return True,True
mod("voluptuous",Required=lambda k:k, Optional=lambda k,**kw:k, In=lambda *a:None, All=lambda *a:None, Length=lambda **kw:None, Range=lambda **kw:None)
mod("homeassistant.components.websocket_api",websocket_command=lambda _:lambda f:f)
mod("homeassistant.core",callback=lambda f:f)
mod("homeassistant.exceptions",Unauthorized=Unauthorized)
mod(PKG+".drivers.ws.browser_media_descriptor",browser_media_descriptor=lambda registry,c,s,document_id: registry.desc if document_id==registry.desc["media_client_id"] else None)
mod(PKG+".pbx.call.phases",LegPhase=Phase)
mod(PKG+".ha.directory.phone_selectors",browser_endpoint=endpoint)
mod(PKG+".ha.media.document",HADocumentServices=Service)
mod(PKG+".ha.runtime.entry",require_runtime_data=lambda h:h.runtime)
mod(PKG+".ha.web.authorization",require_websocket_authenticated=lambda c:c.user,require_websocket_endpoint_control=control)
mod(PKG+".ha.web.phone_views",phone_views=lambda h:N(account_state=lambda e:h.views[e]))
path=Path(__file__).resolve().parents[1]/"package/custom_components/voip_stack/ha/web/early_video_preview.py"
name=PKG+".ha.web.early_video_preview"
spec=importlib.util.spec_from_file_location(name,path); m=importlib.util.module_from_spec(spec); sys.modules[name]=m; spec.loader.exec_module(m)
class Test(unittest.TestCase):
    def setUp(self):
        self.sender=Doc("104","media2-sender-00000","s",Conn("s"),object())
        self.target=Doc("100","media2-target-00000","t",Conn("t"),object())
        self.other=Doc("999","media2-other-000000","o",Conn("o"),object())
        self.docs=[self.sender,self.target,self.other]
        self.offer=N(closed=False,choice=None)
        self.session=N(call_id="call-1",generation=1,live=True,answer_committed=False,legs={},participants=N(source_endpoint_id="104",ring_endpoint_ids=("100",)),artifacts=N(dial_attempt=N(accepting=True,operation=N(operation_id="dial-1"),offers=N(pending={"browser:100:"+self.target.document_id:self.offer}))))
        self.registry=N(resolve_session_id=lambda c:c,get_session=lambda c:self.session if c=="call-1" else None,desc={"media_client_id":self.sender.document_id,"camera_send_authorized":True})
        runtime=N(sip=self.registry,browser_documents=N(documents_for=lambda e:[d for d in self.docs if d.endpoint_id==e],is_current=lambda d:any(x.token is d.token for x in self.docs)))
        self.h=N(runtime=runtime,data={},loop=N(call_later=lambda *a:None),views={"104":{"call_id":"call-1","direction":"outgoing","state":"remote_ringing"},"100":{"call_id":"call-1","direction":"incoming","state":"ringing"}})
        self.key=base64.b64encode(b"\x00\x00\x00\x9d\x01\x2a"+(640).to_bytes(2,"little")+(360).to_bytes(2,"little")+b"key").decode()
        self.delta=base64.b64encode(b"\x01\x00\x00delta").decode()
    def cmd(self,doc,op,**kw):
        msg={"id":1,"endpoint_id":doc.endpoint_id,"document_id":doc.document_id,
             "call_id":"call-1","op":op,"frame":"","keyframe":False}
        msg.update(kw)
        m.websocket_early_video(self.h,doc.connection,msg)
        return doc.connection.result
    def slot(self):
        return next(iter(self.h.data[m._PREFIX].values()))
    def send(self,key=True):
        self.slot().frame_at=m.monotonic()-.04
        return self.cmd(self.sender,"send",frame=self.key if key else self.delta,keyframe=key)
    def test_preview_renew_and_answer(self):
        self.assertFalse(self.cmd(self.sender,"ready")["ready"])
        self.assertTrue(self.cmd(self.target,"receive")["ready"])
        self.assertTrue(self.send()["accepted"])
        self.assertEqual(self.cmd(self.target,"receive")["frames"][0]["data"],self.key)
        self.target=replace(self.target); self.docs[1]=self.target
        self.assertEqual(self.cmd(self.target,"receive")["frames"][0]["data"],self.key)
        self.session.answer_committed=True
        self.assertFalse(self.cmd(self.target,"receive")["ready"])
        self.assertFalse(self.send()["ready"])
    def test_permissions_and_stop(self):
        self.assertIn("error",self.cmd(self.other,"receive"))
        self.cmd(self.target,"receive")
        self.registry.desc["camera_send_authorized"]=False
        self.assertFalse(self.send()["ready"])
        self.registry.desc["camera_send_authorized"]=True
        self.assertIn("error",self.cmd(self.sender,"send",frame="notvp8",keyframe=True))
        self.send()
        self.cmd(self.target,"stop")
        self.assertFalse(self.cmd(self.sender,"ready")["ready"])
    def test_offer_and_group(self):
        self.offer.closed=True
        self.assertIn("error",self.cmd(self.target,"receive"))
        self.offer.closed=False
        self.session.participants.ring_endpoint_ids=("100","999")
        self.assertFalse(self.cmd(self.target,"receive")["ready"])
    def test_arbitrary_browser_endpoints_and_reverse_direction(self):
        for caller,callee in (("kitchen","bedroom"),("bedroom","kitchen")):
            self.h.data.clear()
            self.sender.endpoint_id=caller
            self.target.endpoint_id=callee
            self.session.participants.source_endpoint_id=caller
            self.session.participants.ring_endpoint_ids=(callee,)
            self.session.artifacts.dial_attempt.offers.pending={
                f"browser:{callee}:{self.target.document_id}":self.offer}
            self.h.views={caller:{"call_id":"call-1","direction":"outgoing","state":"remote_ringing"},
                          callee:{"call_id":"call-1","direction":"incoming","state":"ringing"}}
            self.assertEqual(self.cmd(self.target,"receive")["codec"],"vp8")
            self.assertTrue(self.send()["accepted"])
            self.assertEqual(self.cmd(self.target,"receive")["frames"][0]["data"],self.key)
            self.cmd(self.target,"stop")
            self.assertFalse(self.h.data[m._PREFIX])
    def test_expiry(self):
        self.cmd(self.target,"receive")
        self.slot().recipient_at-=3
        self.assertFalse(self.cmd(self.sender,"ready")["ready"])
        self.assertFalse(self.h.data[m._PREFIX])
    def test_initial_key_and_ordered_batch(self):
        self.cmd(self.target,"receive")
        self.assertFalse(self.send(False)["accepted"])
        self.assertTrue(self.send()["accepted"])
        self.assertTrue(self.send(False)["accepted"])
        self.assertTrue(self.send(False)["accepted"])
        batch=self.cmd(self.target,"receive")
        self.assertTrue(batch["reset"])
        self.assertEqual([x["seq"] for x in batch["frames"]],[1,2,3])
        self.assertEqual([x["key"] for x in batch["frames"]],[True,False,False])
        empty=self.cmd(self.target,"receive",stream_id=batch["stream_id"],last_seq=3)
        self.assertFalse(empty["reset"])
        self.assertEqual(empty["frames"],[])
    def test_gap_requires_key(self):
        self.cmd(self.target,"receive")
        self.send()
        for i in range(25): self.send(False)
        result=self.cmd(self.target,"receive",last_seq=1,stream_id=self.slot().stream_id)
        self.assertTrue(result["reset"])
        self.assertFalse(result["frames"])
        self.assertTrue(self.slot().need_keyframe)
        self.assertFalse(self.send(False)["accepted"])
        self.assertTrue(self.send()["accepted"])
        result=self.cmd(self.target,"receive",last_seq=1,stream_id=self.slot().stream_id)
        self.assertTrue(result["frames"][0]["key"])
        self.assertTrue(result["reset"])
    def test_explicit_resync(self):
        self.cmd(self.target,"receive")
        self.send()
        self.send(False)
        self.assertEqual(self.cmd(self.target,"receive",request_keyframe=True)["frames"],[])
        self.assertTrue(self.cmd(self.sender,"ready")["need_keyframe"])
        self.assertFalse(self.send(False)["accepted"])
        self.send()
        self.assertTrue(self.cmd(self.target,"receive")["frames"][0]["key"])
    def test_rate_limit_and_header(self):
        self.cmd(self.target,"receive")
        self.send()
        self.slot().frame_at=m.monotonic()-.001
        self.assertFalse(self.cmd(self.sender,"send",frame=self.delta)["accepted"])
        self.assertTrue(self.slot().need_keyframe)
        self.assertFalse(self.send(False)["accepted"])
        self.assertTrue(self.send()["accepted"])
        self.assertTrue(m._valid_vp8(self.key,True))
        self.assertTrue(m._valid_vp8(self.delta,False))
        self.assertFalse(m._valid_vp8(self.delta,True))
        self.assertFalse(m._valid_vp8("a"*(m._MAX_FRAME+1),False))
    def test_frame_ttl(self):
        self.cmd(self.target,"receive")
        self.send()
        self.slot().frames[0]["at"]-=2
        self.assertEqual(self.cmd(self.target,"receive")["frames"],[])
        self.assertTrue(self.slot().need_keyframe)
    def test_batch_order_and_key_recovery(self):
        self.cmd(self.target,"receive")
        frames=[{"key":True,"data":self.key,"timestamp":1000},
                {"key":False,"data":self.delta,"timestamp":34333},
                {"key":False,"data":self.delta,"timestamp":67666}]
        result=self.cmd(self.sender,"send_batch",frames=frames)
        self.assertEqual(result["accepted_count"],3)
        batch=self.cmd(self.target,"receive")
        self.assertEqual([f["timestamp"] for f in batch["frames"]],[1000,34333,67666])
        self.assertEqual([f["seq"] for f in batch["frames"]],[1,2,3])
        self.cmd(self.target,"receive",request_keyframe=True)
        self.assertEqual(self.cmd(self.sender,"send_batch",frames=frames[1:])["accepted_count"],0)
        self.assertEqual(self.cmd(self.sender,"send_batch",frames=frames)["accepted_count"],3)
    def test_batch_rate_and_size(self):
        self.cmd(self.target,"receive")
        frames=[{"key":True,"data":self.key,"timestamp":1000+i*33333} for i in range(4)]
        self.assertEqual(self.cmd(self.sender,"send_batch",frames=frames)["accepted_count"],4)
        self.assertEqual(self.cmd(self.sender,"send_batch",frames=frames)["accepted_count"],4)
        self.assertEqual(self.cmd(self.sender,"send_batch",frames=frames)["accepted_count"],0)
        self.assertIn("error",self.cmd(self.sender,"send_batch",frames=frames+[frames[0]]))
    def test_batch_permissions(self):
        self.cmd(self.target,"receive")
        frames=[{"key":True,"data":self.key,"timestamp":1000}]
        self.registry.desc["camera_send_authorized"]=False
        self.assertFalse(self.cmd(self.sender,"send_batch",frames=frames)["ready"])
        self.registry.desc["camera_send_authorized"]=True
        self.assertEqual(self.cmd(self.sender,"send_batch",frames=frames)["accepted_count"],1)
        self.session.answer_committed=True
        self.assertFalse(self.cmd(self.sender,"send_batch",frames=frames)["ready"])
if __name__=="__main__": unittest.main()
