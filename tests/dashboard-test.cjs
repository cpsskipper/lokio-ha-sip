const fs=require("fs"),path=require("path"),assert=require("assert");
const base=path.join(__dirname,"../package/custom_components/voip_stack/frontend");
const model=fs.readFileSync(path.join(base,"voip-stack-dashboard-model.js"),"utf8");
const phoneCallPresentation=(snap)=>({outgoing:snap?.direction==="outgoing",incoming:snap?.direction==="incoming"&&["ringing","early","incoming"].includes(snap.state)});
const {normaliseDashboardConfig,dashboardCallTile,dashboardCallOccurrence,dashboardOutgoingPopup,dashboardIconFor,phonePresentation}=eval(
  "(()=>{"+model.slice(model.indexOf("const ACTIVE_STATES")).replace(/^export /gm,"")+";return {normaliseDashboardConfig,dashboardCallTile,dashboardCallOccurrence,dashboardOutgoingPopup,dashboardIconFor,phonePresentation};})()");
const owner={endpoint_id:"104",device_id:"tablet",browser_client:true,state:"idle"};
const rows=[{tile_key:"endpoint:100",endpoint_id:"100",extension:"100",kind:"sip_account"},{tile_key:"endpoint:201",endpoint_id:"201",extension:"201",kind:"sip_account"},{tile_key:"contact:foo",kind:"contact"}];
assert.equal(normaliseDashboardConfig({}).call_popup,false);
assert.equal(normaliseDashboardConfig({show_contacts:false}).show_contacts,false);
assert.equal(normaliseDashboardConfig({show_header_call:false}).show_header_call,false);
assert.equal(normaliseDashboardConfig({show_extension_count:false}).show_extension_count,false);
assert.equal(dashboardIconFor(rows[0],{"100":"mdi:desktop-classic"}),"mdi:desktop-classic");
assert.equal(dashboardIconFor(rows[1],{"201":"bad"}),"mdi:phone-classic");
assert.equal(dashboardCallTile({peer_endpoint_id:"201",id:"a"},rows),"endpoint:201");
assert.equal(dashboardCallTile({peer_name:"Office example",id:"a"},rows),"");
assert.equal(dashboardCallTile({id:"a"},rows,"contact:foo"),"contact:foo");
assert.equal(dashboardCallTile({id:"a"},rows.slice(0,2),"contact:foo"),"");
const snap={endpoint_id:"104",device_id:"tablet",call_id:"call1",generation:1,state:"calling",direction:"outgoing"};
assert(dashboardOutgoingPopup(owner,snap));
assert(!dashboardOutgoingPopup(owner,{...snap,direction:"incoming"}));
assert(!dashboardOutgoingPopup(owner,{...snap,endpoint_id:"100"}));
assert(!dashboardOutgoingPopup(owner,null));
assert(!dashboardCallOccurrence(owner,{...snap,state:"idle"}));
const src=fs.readFileSync(path.join(base,"voip-stack-dashboard-card.js"),"utf8");
const renderMailboxIndicator=()=>{};
class HTMLElement {}
const C=eval("(()=>{"+src.slice(src.indexOf("class VoipStackDashboardCard"),src.indexOf('if (!customElements.get("voip-stack-dashboard-card"))'))+";return VoipStackDashboardCard;})()");
const el=()=>({hidden:false,dataset:{},classList:{toggle(){},add(){},remove(){}},setAttribute(){},removeAttribute(){}});
const host={...el(),open:true,modals:0,close(){this.open=false;},showModal(){assert(!this.open);this.open=true;this.modals++;},setAttribute(k){if(k==="open")this.open=true;}};
const card=Object.assign(Object.create(C.prototype),{
  isConnected:true,_config:normaliseDashboardConfig({call_popup:true}),_owner:()=>owner,
  _ownerSnapshot:snap,_phonePresentation:{},_callPopupKey:"",_callPopupMinimized:"",_callPopupOpen:false,
  _phoneView:{setDashboardCallPopup(){}},_t:x=>x,_els:{phoneHost:host,dialog:{close(){}},phoneTitle:el(),card:el(),scroller:el(),voicemail:el(),options:el(),keypad:el()}});
card._renderPhoneSurface();assert.equal(host.dataset.theme,"dark");
card._hass={themes:{darkMode:false}};card._syncCallPopupTheme();assert.equal(host.dataset.theme,"light");
card._hass={themes:{darkMode:true}};card._syncCallPopupTheme();assert.equal(host.dataset.theme,"dark");
assert(card._callPopupOpen);assert(!host.hidden);assert(!card._els.scroller.hidden);assert.equal(host.modals,1);
card._renderPhoneSurface();assert.equal(host.modals,1);
card._minimizeCallPopup();assert(!card._callPopupOpen);assert(host.hidden);assert(!card._els.scroller.hidden);
card._renderPhoneSurface();assert.equal(host.modals,1);
card._callTileKey="endpoint:100";
card._selectTile("endpoint:100");assert(card._callPopupOpen);assert.equal(host.modals,2);
card._ownerSnapshot={...snap,direction:"",state:"in_call"};card._renderPhoneSurface();assert(card._callPopupOpen);
card._ownerSnapshot={...snap,state:"idle"};card._renderPhoneSurface();assert(!card._callPopupOpen);assert(host.hidden);
card._ownerSnapshot={...snap,call_id:"call2",generation:2};card._renderPhoneSurface();assert(card._callPopupOpen);assert.equal(host.modals,3);
card._ownerSnapshot={...snap,call_id:"call3",direction:"incoming",state:"ringing"};card._renderPhoneSurface();assert(!card._callPopupOpen);
card._config.call_popup=false;card._ownerSnapshot=snap;card._renderPhoneSurface();assert(!card._callPopupOpen);
console.log("Dashboard settings, peer identity, outgoing popup lifecycle, minimize/reopen, incoming isolation passed");
