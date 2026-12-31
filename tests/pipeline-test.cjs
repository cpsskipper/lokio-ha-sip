const fs = require('fs');
const assert = require('assert');
const path = require('path');
const src = fs.readFileSync(path.join(__dirname,'../package/custom_components/voip_stack/frontend/voip-stack-card.js'),'utf8');
const code = src.slice(src.indexOf('class EarlyVideoPreview {'),src.indexOf('\nclass VoipStackCard extends HTMLElement'));
global.window = {};
global.document = {hidden:false};
const Preview = eval('('+code+')');
const preview = new Preview({isConnected:true});
const run = {encoder:{}, encodeStarts:new Map(), sendQueue:[], uploading:false, dropUntilKey:true,
  sent:0, skipped:0, encoded:0, encodedFirst:null, encodedLast:0, maxEncodeMs:0, maxPending:0,
  maxGap:0,lastGap:0,firstFrame:null,lastFrame:0,bytes:0,uploadBatches:0,errors:0,role:'send',
  forceKey:false};
preview.run=run;
preview.report=()=>{};
let delivered=[];
const batches=[];
preview.request=async (_r,op,{frames})=>{
  assert.equal(op,'send_batch');
  assert(frames.length>0&&frames.length<=4);
  batches.push(frames.length);
  await new Promise(resolve=>setTimeout(resolve,86));
  delivered.push(...frames.map(f=>f.timestamp));
  return {ready:true,codec:'vp8',batch:true,accepted_count:frames.length,need_keyframe:false};
};
(async()=>{
 for(let i=0;i<20;i++) {
   preview.encodedFrame(run,run.encoder,{timestamp:1000+33333*i,type:i===0?'key':'delta',byteLength:3,copyTo:a=>a.set([i===0?0:1,0,0])});
   await new Promise(resolve=>setTimeout(resolve,33));
 }
 for(let i=0;i<25&&(run.uploading||run.sendQueue.length);i++) await new Promise(resolve=>setTimeout(resolve,40));
 assert.deepEqual(delivered,Array.from({length:20},(_,i)=>1000+33333*i));
 assert.equal(run.sent,20);
 assert.equal(run.skipped,0);
 assert(batches.some(x=>x>1));
 assert(run.maxPending<=6);
 console.log('Pipeline simulation: 20 ordered frames, 86ms ACK latency, batched uploads, zero drops',batches);
})().catch(err=>{console.error(err);process.exitCode=1;});
