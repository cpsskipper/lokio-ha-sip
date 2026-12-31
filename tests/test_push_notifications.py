"""Isolated lifecycle tests; no live Home Assistant instance or push transport."""
import asyncio
import importlib.util
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1] / "custom_components/voip_stack"
NS = "lokio_push_test"
S = types.SimpleNamespace

def module(name, **attrs):
    result = types.ModuleType(name)
    result.__dict__.update(attrs)
    return result

def load(name, file):
    spec = importlib.util.spec_from_file_location(name, ROOT / file)
    result = importlib.util.module_from_spec(spec)
    sys.modules[name] = result
    spec.loader.exec_module(result)
    return result

class Unauthorized(Exception):
    pass

def permission(hass, user, endpoint, policy):
    if not user or not user.allowed or endpoint is None:
        raise Unauthorized()

def load_push():
    stubs = {
        "homeassistant": module("homeassistant"),
        "homeassistant.core": module("homeassistant.core", callback=lambda f: f),
        "homeassistant.exceptions": module("homeassistant.exceptions", Unauthorized=Unauthorized),
        NS+".ha.configuration.account_records": module("", phone_subentry_by_endpoint_id=lambda entry, endpoint: entry.get(endpoint)),
        NS+".ha.configuration.const": module("", CALL_EVENT="voip_stack.call_event"),
        NS+".ha.web.authorization": module("", POLICY_CONTROL="control", require_user_endpoint_permission=permission),
        NS+".pbx.call.route_selection": module("", RouteChoice=S),
        NS+".pbx.call.termination": module("", TerminationInitiator=S(LOCAL_USER="local")),
        NS+".ha.services.terminal_inputs": module("", command_termination=lambda *a, **k: S(reason=S(value="declined"))),
    }
    with patch.dict(sys.modules, stubs):
        settings = load(NS+".ha.configuration.push_settings", "ha/configuration/push_settings.py")
        push = load(NS+".ha.companion.push_notifications", "ha/companion/push_notifications.py")
    return settings, push

settings, push = load_push()

class FakeServices:
    def __init__(self):
        self.sent = []
    def has_service(self, domain, name):
        return domain == "notify" and name == "mobile_app_test"
    async def async_call(self, domain, name, payload, **kwargs):
        self.sent.append((domain,name,payload))

class FakeOffers:
    def __init__(self):
        self.pending = {ep: S(leg=S(endpoint_id=ep), closed=False,
                            response=asyncio.get_running_loop().create_future()) for ep in ("104", "100")}
        self.choices = []
    def current(self, leg):
        return True
    def respond(self, choice):
        self.choices.append(choice)
        offer = self.pending[choice.endpoint_id]
        if offer.response.done():
            return False
        offer.response.set_result(choice)
        return True

class NotificationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.offers = FakeOffers()
        self.dial = S(accepting=True, offers=self.offers)
        self.session = S(call_id="call-1", live=True, artifacts=S(dial_attempt=self.dial))
        self.routes = []
        self.services = FakeServices()
        async def auth(uid): return S(allowed=uid=="allowed")
        self.hass = S(services=self.services, auth=S(async_get_user=auth),
                      async_create_task=lambda c,n: asyncio.create_task(c))
        self.runtime = S(sip=S(get_session=lambda cid:self.session if cid==self.session.call_id else None,
                            resolve_session_id=lambda cid:cid,
                            record_route=lambda *a,**k:self.routes.append((a,k))),
                         endpoints={"100":S(), "104":S()})
        self.entry = {"104":S(data={"push_enabled":True,"push_notify_service":"notify.mobile_app_test",
                                  "push_answer_page":"/lovelace/intercom"})}
        self.owner = push.IncomingCallPush(self.hass, self.entry, self.runtime)
        self.addAsyncCleanup(self.owner.async_close)

    def event(self, endpoint="104", kind="account_offered"):
        return S(data={"event_type":kind,"call_id":"call-1","endpoint_id":endpoint,"caller":"Кабинет"})

    async def send(self):
        self.owner._call_event(self.event())
        await asyncio.sleep(0)
        return next(iter(self.owner.active.values()))

    def action(self,item,user="allowed"):
        return S(data={"action":item.action,"endpoint_id":"100","call_id":"wrong"},
                 context=S(user_id=user))

    async def test_offer_dedup_open_uri_and_decline_exact_account(self):
        item=await self.send()
        self.owner._call_event(self.event())
        self.owner._call_event(self.event("100"))
        self.assertEqual(len(self.services.sent),1)
        payload=self.services.sent[0][2]
        self.assertEqual(payload["title"],"Входящий звонок")
        self.assertEqual(payload["data"]["actions"][0]["uri"],"/lovelace/intercom")
        self.assertEqual(payload["data"]["actions"][0]["action"],"URI")
        await self.owner._action_event(self.action(item))
        self.assertEqual(self.offers.choices[0].endpoint_id,"104")
        self.assertFalse(self.offers.pending["100"].response.done())
        await self.owner._action_event(self.action(item))
        self.assertEqual(len(self.offers.choices),1)
        await item.task
        self.assertEqual(self.services.sent[-1][2],{"message":"clear_notification","data":{"tag":item.tag}})

    async def test_stale_and_unauthorized(self):
        item=await self.send()
        await self.owner._action_event(self.action(item,"other"))
        await self.owner._action_event(self.action(item,None))
        self.assertFalse(self.offers.choices)
        self.session.artifacts.dial_attempt=S(accepting=True,offers=FakeOffers())
        await self.owner._action_event(self.action(item))
        self.assertFalse(self.offers.choices)
        await item.task
        self.assertFalse(self.owner.active)

    async def test_answered_elsewhere_and_close(self):
        item=await self.send()
        self.dial.accepting=False
        await item.task
        self.assertFalse(self.owner.active)
        self.assertEqual(self.services.sent[-1][2]["message"],"clear_notification")

    async def test_no_push_without_opt_in_or_for_outgoing(self):
        self.owner._call_event(self.event("100"))
        self.owner._call_event(self.event(kind="outgoing"))
        self.entry["104"].data["push_enabled"]=False
        self.owner._call_event(self.event())
        await asyncio.sleep(0)
        self.assertFalse(self.services.sent)

class SettingsTests(unittest.TestCase):
    def test_internal_uri(self):
        for page in ["/lovelace", "/dashboard-a/intercom?x=1", "/"]:
            self.assertTrue(settings.valid_page(page))
        for page in ["https://example.com", "//evil.com", "/%2Fevil.com", "/\\evil.com", "/%0aevil"]:
            self.assertFalse(settings.valid_page(page))
        self.assertFalse(settings.valid_service("notify.notify"))
        self.assertTrue(settings.valid_service("notify.mobile_app_iphone"))

if __name__=="__main__":
    unittest.main()
