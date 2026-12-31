const fs=require('fs'), assert=require('assert'), path=require('path');
const src=fs.readFileSync(path.join(__dirname,'../package/custom_components/voip_stack/frontend/voip-stack-card.js'),'utf8');
global.window={};global.document={hidden:false};global.cancelAnimationFrame=()=>{};
let configs=[],chunks=[];
global.VideoDecoder=class {constructor(cb){this.cb=cb;this.state='unconfigured';this.decodeQueueSize=0;}
 configure(cfg){configs.push(cfg);this.state='configured';}
 decode(chunk){chunks.push(chunk);} close(){this.state='closed';}};
global.EncodedVideoChunk=class {constructor(data){Object.assign(this,data);}};
const Preview=eval('('+src.slice(src.indexOf('class EarlyVideoPreview {'),src.indexOf('\nclass VoipStackCard extends HTMLElement'))+')');
const p=new Preview({isConnected:true});
const run={role:'receive',streamId:'',lastSeq:0,displayQueue:[],requestKey:false,needKey:true,
 sent:0,received:0,decoded:0,rendered:0,skipped:0,firstFrame:null,lastFrame:0,maxGap:0,lastGap:0,bytes:0};
p.run=run;p.report=()=>{};
p.consume(run,{ready:true,codec:'h264',decoder_codec:'avc1.4d001f',stream_id:'s',reset:true,
 sip_183:true,rtp_packets:2,frames:[{seq:1,key:true,timestamp:0,data:'AAAAAWU='},{seq:2,key:false,timestamp:33333,data:'AAAAAUE='}]});
assert.equal(configs[0].codec,'avc1.4d001f');assert.equal(configs[0].description,undefined);
assert.equal(chunks.length,2);assert.equal(run.received,2);assert.equal(run.sipDiagnostics.sip_183,true);
p.consume(run,{ready:true,codec:'vp8',stream_id:'v',reset:true,frames:[{seq:1,key:true,timestamp:0,data:'AAAA'}]});
assert.equal(configs[1].codec,'vp8');assert.equal(chunks.length,3);
console.log('H264 Annex-B decoder configuration, key/delta delivery and VP8 switch passed');
