/* A single HTMLMediaElement remains the master clock for both tracks and the script.
   Fetching is bounded by playback time, never by the running time of the title. */
window.ScrPicture=(()=>{
 'use strict';
 const localKey='scr-picture-helper:'+location.hash.slice(1,33);
 const token=location.hash.match(/^#[a-f0-9]{32}~local-([a-f0-9]{48})$/)?.[1];
 if(token){
  history.replaceState(null,'',location.href.split('~local-')[0]);
  try{sessionStorage.setItem(localKey,token)}catch{}
 }
 const localOrigin='http://127.0.0.1:17946';
 let localToken=token;
 try{localToken ||= sessionStorage.getItem(localKey)}catch{}
 function mediaType(info){
  return 'video/mp4; codecs="avc1.4d401f'+(info.audio?', flac':'')+'"';
 }
 async function read(endpoint,signal,local=false){
  const r=await fetch(endpoint,{cache:'no-store',signal,redirect:'error',
   ...(local?{credentials:'omit',headers:{'X-TTD-Playback':localToken}}:{})});
  if(!r.ok){
   const err=new Error((await r.json().catch(()=>({}))).detail||'画面读取失败');
   err.status=r.status;throw err;
  }
  return r;
 }
 async function resolve(base,file,reel='',localOnly=false,signal,known=null,lightweight=false){
  if(!file?.name)return;
  const query=reel?'reel='+encodeURIComponent(reel)+'&':'';
  const info=localOnly?null:known||await (await read(base+'/picture-info?'+query,signal)).json();
  if(!localOnly&&!info.video)return;
  function plan(meta,local){
   if(!meta?.version||!window.MediaSource?.isTypeSupported(mediaType(meta)))return;
   const [num,den=1]=meta.fps.split('/').map(Number);
   const endpoint=local?localOrigin+'/picture-chunk?':base+'/picture-chunk?'+query;
   return {meta,local,step:meta.frames*den/num,
    chunk:endpoint+'version='+encodeURIComponent(meta.version)+(lightweight&&!local?'&lightweight=true':'')+'&index='};
  }
  const remote=plan(info,false);
  if(localToken){
   try{
    const params=new URLSearchParams({name:file.name,size:String(info?.size??file.size)});
    const helper=await (await read(localOrigin+'/picture-info?'+params,AbortSignal.timeout(3000),true)).json();
    if(helper.video&&(!info||helper.codec===info.codec&&helper.fps===info.fps&&Math.abs(helper.seconds-info.seconds)<.001)){
     const selected=plan(helper,true);
     if(selected)return {...selected,backup:remote};
    }
   }catch(e){if(signal?.aborted)throw e}
  }
  return remote;
 }
 function open(video,source,start,onFailure,onProgress){
  const mse=new MediaSource(),blob=URL.createObjectURL(mse);
  let buffer,dead=false,active=null,failed=false,queued=0,initial=true,started=false;
  let destination=null,afterSeek=null;
  let retries=0,timer=0,backoff=false;
  const {step,meta}=source;
  const last=Math.max(0,Math.ceil((meta.seconds-.00001)/step)-1);
  const indexAt=t=>Math.min(last,Math.max(0,Math.floor((t+.000001)/step)));
  function covered(i){
   const time=(i*step+Math.min(meta.seconds,(i+1)*step))/2;
   const ranges=buffer.buffered;
   for(let n=0;n<ranges.length;n++)if(ranges.start(n)<=time&&ranges.end(n)>time)return true;
   return false;
  }
  function fail(e){
   if(dead||failed)return;
   failed=true;active?.abort();clearTimeout(timer);
   onFailure(e);
  }
  function pump(){
   if(dead||failed||!buffer||buffer.updating||backoff||mse.readyState==='closed'||video.error)return;
   if(destination!==null&&covered(indexAt(destination))){
    const time=destination;
    destination=null;
    video.currentTime=time;
    resumeIfRequested();
   }
   const t=destination??(initial?start:video.currentTime);
   const at=indexAt(t);
   if(active){
    if(queued===at||covered(at)&&queued>=at&&queued<=at+6)return;
    active.abort();active=null;
   }
   // Evict whole fragments only. A paused seek needs one fragment, not a full window.
   const ranges=buffer.buffered;
   const left=Math.max(0,(at-2)*step),right=(at+7)*step;
   if(ranges.length&&ranges.start(0)<left-.01){buffer.remove(0,left);return}
   if(ranges.length&&ranges.end(ranges.length-1)>right+.01){buffer.remove(right,Infinity);return}
   const max=video.paused?at:Math.min(last,at+5);
   let next=at;
   while(next<=max&&covered(next))next++;
   if(next>max){
    if(max===last&&mse.readyState==='open'&&!video.paused)mse.endOfStream();
    return;
   }
   queued=next;
   const controller=active=new AbortController();
   const timeout=setTimeout(()=>{if(controller===active)controller.abort()},22000);
   read(source.chunk+next,controller.signal,source.local).then(r=>r.arrayBuffer()).then(bytes=>{
    if(dead||controller!==active)return;
    retries=0;
    // Both tracks have PTS 0 in each fragment. Always use the original rational frame clock.
    buffer.timestampOffset=next*step;
    buffer.appendBuffer(bytes);active=null;
   }).catch(e=>{
    if(dead||controller!==active)return;
    active=null;
    if([429,503,504].includes(e.status)&&retries++<2){
     onProgress('正在准备画面，约 1 秒后重试…');backoff=true;
     timer=setTimeout(()=>{backoff=false;pump()},1000);
    }else fail(e);
   }).finally(()=>clearTimeout(timeout));
  }
  function tick(){try{pump()}catch(e){fail(e)}}
  function attached(){
   if(dead||buffer)return;
   try{
    buffer=mse.addSourceBuffer(mediaType(meta));mse.duration=meta.seconds;
    buffer.addEventListener('error',()=>fail(new Error('兼容画面解码失败')));
    buffer.addEventListener('updateend',()=>{
     if(dead||failed)return;
     if(initial){
      initial=false;
      if(!started&&start>0)video.currentTime=start;
     }
     tick();
    });
    tick();
   }catch(e){fail(e)}
  }
  // Chromium can report the requested time but paint the first buffered frame
  // when stepping just before a splice. Seek once the target is actually present.
  function resumeIfRequested(){
   const resume=afterSeek;
   afterSeek=null;
   resume?.();
  }
  function seekTo(time){
   started=true;
   if(video.paused&&(!buffer||!covered(indexAt(time)))){
    destination=time;tick();return;
   }
   destination=null;
   video.currentTime=time;
   resumeIfRequested();
   tick();
  }
  function seek(){started=true;tick()}
  const events=['play','timeupdate','waiting','seeked','canplay'];
  for(const ev of events)video.addEventListener(ev,tick);
  video.addEventListener('seeking',seek);
  mse.addEventListener('sourceopen',attached);
  video.src=blob;
  return {blob,seekTo,whenReady(fn){if(destination===null)fn();else afterSeek=fn},get pending(){return destination},stop(){
   dead=true;active?.abort();clearTimeout(timer);
   for(const ev of events)video.removeEventListener(ev,tick);
   video.removeEventListener('seeking',seek);
   mse.removeEventListener('sourceopen',attached);
   URL.revokeObjectURL(blob);
  }};
 }
 // A media element's code 4 also covers a bad HTTP response. Verify access first.
 async function readable(src,signal){
  const response=await fetch(src,{signal,headers:{Range:'bytes=0-0'},cache:'no-store',redirect:'error'});
  await response.body?.cancel();
  return response.ok&&(!response.headers.get('content-type')?.includes('text/html'));
 }
 return {open,resolve,readable};
})();
