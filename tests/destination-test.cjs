const fs=require("fs"),assert=require("assert"),path=require("path");
const src=fs.readFileSync(path.join(__dirname,"../package/custom_components/voip_stack/frontend/voip-stack-card.js"),"utf8");
function publicDialTarget(entry) {
  if (typeof entry === "string") return entry.trim();
  const kind = String(entry?.metadata?.endpoint_kind || entry?.endpoint_kind || entry?.kind || "").trim().toLowerCase();
  const phone = ["esphome", "sip_account", "browser", "sip_account"].includes(kind);
  const id = String(entry?.id || "").trim();
  const deviceId = String(entry?.device_id || entry?.metadata?.device_id || "").trim();
  const username = id !== deviceId && /^[a-zA-Z0-9_.-]+$/.test(id) ? id : "";
  const preferred = phone
    ? [entry?.username || entry?.metadata?.username, entry?.sip_uri_user || entry?.metadata?.sip_uri_user,
      username, entry?.extension, entry?.number, entry?.sip_uri, entry?.name]
    : [entry?.extension, entry?.number, entry?.sip_uri, entry?.name];
  for (const value of preferred) {
    const address = String(value ?? "").trim();
    if (address) return address;
  }
  return "";
}


const mem=new Map();
global.localStorage={getItem:k=>mem.get(k)||null,setItem:(k,v)=>mem.set(k,String(v)),removeItem:k=>mem.delete(k)};
const p104={endpoint_id:"104",device_id:"tablet",name:"Example tablet",kind:"sip_account",extension:"104",account_username:"104",availability:"available",state:"idle"};
const p100={endpoint_id:"100",device_id:"pc",name:"Cabinet",kind:"sip_account",extension:"100",availability:"available",state:"idle"};
let snapshot={ready:true,phones:new Map([["100",p100],["104",p104],["110",{...p104,endpoint_id:"110",device_id:"mobile",extension:"110",availability:"offline"}]])};
let reply={call_id:"call1",state:"calling"},called;
const voipStackEngine={phoneStateSnapshot:()=>snapshot,originatePhone:async(owner,target)=>{called=publicDialTarget(target);return reply;}};
class HTMLElement {}
const C=eval("(()=>{"+src.slice(src.indexOf("class VoipStackCard extends HTMLElement"),src.indexOf('if (!customElements.get("voip-stack-card"))'))+";return VoipStackCard;})()");
function make(id="pc",endpoint="100") {
  return Object.assign(Object.create(C.prototype),{config:{device_id:id},_rosterEntries:[],_accountDestination:"",_accountLastManualTarget:"",_legacyAccountTargetId:"",_accountKeypadOpen:false,_accountManualTarget:"",_callOperationId:1,_getAccountEndpointId:()=>endpoint,_getConfigDeviceId:()=>id,_phonePreferenceStorageId:()=>id,_isSipAccountMode:()=>true,_getHaName:()=>id,_accountRequestScope:()=>({}),_microphoneAntiAliasEnabled:()=>true,_loadAccountState:async()=>{},_render(){},_targetFromRosterEntry(e){return e;}});
}
(async()=>{
  let card=make();
  assert.deepEqual(card._accountTargets().map(publicDialTarget),["104"]);
  assert.equal(card._getAccountTargetDevice().name,"Example tablet");
  // Empty/revoked monitor cannot leak a stale address.
  snapshot={...snapshot,ready:false};
  assert.equal(card._getAccountTargetDevice(),null);
  card._accountKeypadOpen=true;card._accountManualTarget="104";
  await card._startAccountCall({},1);
  assert.equal(called,"104"); assert.equal(card._accountDestination,"104");
  assert.equal(card._getAccountTargetDevice().number,"104");
  // An ordinary green Call button now redials without using the keypad.
  await card._startAccountCall({},1);assert.equal(called,"104");
  const fresh=make();fresh._loadAccountTargetPreference();
  assert.equal(fresh._accountDestination,"104");
  assert.equal(publicDialTarget(fresh._getAccountTargetDevice()),"104");
  assert.equal(make("tablet","104")._accountTargets().length,0);
  // Roster restored: same canonical number is deduplicated.
  snapshot={...snapshot,ready:true};
  assert.deepEqual(fresh._accountTargets().map(publicDialTarget),["104"]);
  // Do not repopulate intentional disabled entries from the monitor.
  fresh._rosterEntries=[{...p104,enabled:false}];
  assert.equal(fresh._accountTargets().length,1);assert(fresh._accountTargets()[0].manual);
  // Failed/cancelled or URI calls must not replace the saved number.
  reply={call_id:"x",state:"failed"};await fresh._startAccountCall({},1,"110");
  assert.equal(fresh._accountDestination,"104");
  reply={call_id:"x",state:"calling",superseded:true};await fresh._startAccountCall({},1,"112");
  assert.equal(fresh._accountDestination,"104");
  reply={call_id:"x",state:"calling"};await fresh._startAccountCall({},1,"sip:user:password@example.invalid");
  assert.equal(fresh._accountDestination,"104");
  // An old selection is not silently replaced by the first target.
  fresh._accountDestination="999";assert.equal(fresh._getAccountTargetDevice(),null);
  console.log("Destination monitor fallback, redial, persistence, deduplication, account isolation, rejection and credential exclusion passed");
})().catch(err=>{console.error(err);process.exit(1)});
