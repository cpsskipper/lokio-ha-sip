const fs=require('fs'), assert=require('assert'), path=require('path');
const src=fs.readFileSync(path.join(__dirname,'../package/custom_components/voip_stack/frontend/voip-stack-card.js'),'utf8');
global.document={hidden:true};
global.window={addEventListener(){},removeEventListener(){}};
global.voipStackEngine={mediaClientId:'doc'};
global.VideoDecoder=function(){};global.EncodedVideoChunk=function(){};
const Preview=eval('('+src.slice(src.indexOf('class EarlyVideoPreview {'),src.indexOf('\nclass VoipStackCard extends HTMLElement'))+')');
const pause=ms=>new Promise(r=>setTimeout(r,ms));
(async()=>{
 const p=new Preview({isConnected:true,_hass:{},_render(){}});
 const snap={endpoint_id:'104',call_id:'call-1',generation:1};
 let receive=0, stop=0, consumed=0, pending=0, maxPending=0;
 p.request=async(_,op,extra)=>{
  if(op==='stop'){stop++;return {};}
  assert.equal(op,'receive');receive++;pending++;maxPending=Math.max(maxPending,pending);
  await pause(15);pending--;return {ready:true,codec:'h264',frames:[]};
 };
 p.consume=()=>{consumed++};
 p.sync(snap,'receive');
 await pause(35);
 assert(p.run);assert.equal(receive,1);assert.equal(consumed,0);
 assert.equal(window.__voipEarlyVideoBeta.status,'background waiting');
 // Foreground return wakes even before the next 250 ms background timer.
 document.hidden=false;p.visibilityChanged();
 await pause(65);assert(consumed>0);assert.equal(maxPending,1);
 // Hidden again during an in-flight receive must not stop or decode.
 document.hidden=true;p.visibilityChanged();
 await pause(40);const n=consumed;
 await pause(275);assert.equal(consumed,n);assert.equal(stop,0);assert(p.run);
 // Hidden -> foreground during an in-flight request.
 p.visibilityChanged(); document.hidden=false;p.visibilityChanged();
 await pause(65);assert(consumed>n);assert.equal(maxPending,1);
 p.sync({...snap,state:'in_call'},'');await pause(40);assert.equal(stop,1);assert.equal(p.run,null);
 document.hidden=true;p.sync(snap,'send');assert.equal(p.run,null);
 console.log('Hidden arrival, foreground wake, hidden/visible switching, no parallel receives, terminal cleanup, sender privacy passed');
})().catch(err=>{console.error(err);process.exit(1)});
