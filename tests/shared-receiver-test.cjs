const fs=require('fs'), assert=require('assert'), path=require('path');
const src=fs.readFileSync(path.join(__dirname,'../package/custom_components/voip_stack/frontend/voip-stack-card.js'),'utf8');
class Canvas {
 constructor(){this.width=640;this.height=360;this.style={};this.draws=0;this.parentNode=null;}
 setAttribute(){}
 get isConnected(){return !!this.parentNode;}
 getContext(){return {drawImage:()=>this.draws++};}
 remove(){if(this.parentNode){this.parentNode.child=null;this.parentNode=null;}}
}
function host(){return {hidden:true,child:null,replaceChildren(c){this.child?.remove();this.child=c;c.parentNode=this;}};}
global.document={hidden:false,createElement:()=>new Canvas()};
global.window={addEventListener(){},removeEventListener(){}};
global.voipStackEngine={mediaClientId:'doc'};
global.VideoDecoder=function(){};global.EncodedVideoChunk=function(){};
const {sync,receivers,Preview}=eval('(()=>{'+src.slice(src.indexOf('const sharedEarlyVideoReceivers ='),src.indexOf('\nclass VoipStackCard extends HTMLElement'))+';return {sync:syncSharedEarlyReceiver,receivers:sharedEarlyVideoReceivers,Preview:EarlyVideoPreview};})()');
const pause=ms=>new Promise(r=>setTimeout(r,ms));
(async()=>{
 let stops=0,receives=0,pending=0,maxPending=0;
 Preview.prototype.request=async(_,op)=>{
   if(op==='stop'){stops++;return {};}
   assert.equal(op,'receive');receives++;pending++;maxPending=Math.max(maxPending,pending);
   await pause(5);pending--;return {ready:true,codec:'vp8',frames:[]};
 };
 const snap={endpoint_id:'104',call_id:'call-1',generation:1,direction:'incoming',state:'ringing'};
 const makeView=()=>({isConnected:true,_hass:{},rendered:0,_render(){this.rendered++}});
 const dashboard=makeView(),popup=makeView(),dhost=host(),phost=host();
 sync(dashboard,snap,true);
 const receiver=dashboard._earlyReceiver;
 sync(popup,{...snap,generation:'1'},true);
 assert.strictEqual(receiver,popup._earlyReceiver);assert.equal(receivers.size,1);
 assert.equal(receiver.views.size,2);
 const preview=receiver.preview;
 await pause(40);
 assert(receives>0);assert.equal(maxPending,1);
 preview.image=new Canvas();
 assert(receiver.show(dashboard,dhost));assert(receiver.show(popup,phost));
 assert.notStrictEqual(dhost.child,phost.child);
 assert(dhost.child.draws>0 && phost.child.draws>0);
 const dBefore=dhost.child.draws,pBefore=phost.child.draws;
 receiver.paintMirrors();
 assert.equal(dhost.child.draws,dBefore+1);assert.equal(phost.child.draws,pBefore+1);
 // Closing the popup does NOT send stop or remove the dashboard's canvas.
 sync(popup,null,false);await pause(10);
 assert.equal(stops,0);assert(dhost.child);assert.equal(phost.child,null);
 // Reopen while the same call is ringing.
 sync(popup,snap,true);assert.strictEqual(popup._earlyReceiver,receiver);
 receiver.show(popup,phost);
 assert.equal(stops,0);
 // One shared visibility reset even when both card event handlers fire.
 let resets=0;
 const old=preview.visibilityChanged.bind(preview);
 preview.visibilityChanged=()=>{resets++;old();};
 document.hidden=true;receiver.visibilityChanged();receiver.visibilityChanged();
 assert.equal(resets,1);assert.equal(dhost.child,null);assert.equal(phost.child,null);
 document.hidden=false;receiver.visibilityChanged();receiver.visibilityChanged();assert.equal(resets,2);
 // Terminal state removes both mirrors and sends exactly one server stop.
 sync(dashboard,snap,false);sync(popup,snap,false);await pause(40);
 assert.equal(stops,1);assert.equal(receivers.size,0);assert.equal(preview.run,null);
 // No popup at all: single dashboard starts and stops the receiver.
 sync(dashboard,{...snap,call_id:'new-call'},true);
 assert(dashboard._earlyReceiver.preview.run);
 sync(dashboard,null,false);await pause(10);
 assert.equal(stops,2);assert.equal(receivers.size,0);
 console.log('Shared receiver: dashboard alone, simultaneous popup/dashboard, independent mirrors, popup reopen, visibility dedupe, single final stop passed');
})().catch(err=>{console.error(err);process.exit(1)});
