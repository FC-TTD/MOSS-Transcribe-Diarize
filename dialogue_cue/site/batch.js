'use strict';
const folderFiles=new Map(), pairings=new Map();
let batchId=null, manifest=null, uploadingBatch=false, poll=null;
const natural=new Intl.Collator('zh-CN',{numeric:true});
const movie=/\.(mp4|mov|m4v|mkv|avi|webm|mpeg|mpg|ts|wav|mp3|aac|m4a|flac|ogg)$/i;
const documentFile=/\.(txt|md|markdown|docx?|pdf|rtf|od[stp]|xlsx?|csv|tsv|pptx?|html?|srt|vtt|lrc|ass|ssa|fountain|png|jpe?g|tiff?|webp)$/i;
const leaf=p=>p.split('/').at(-1);
const stem=p=>leaf(p).replace(/\.[^.]+$/,'').normalize('NFKC').toLowerCase().trim();
function chineseNumber(s){
 if(/^\d+$/.test(s))return Number(s);
 const digits='零一二三四五六七八九';
 if(!s.includes('十')&&!s.includes('百'))return Number([...s].map(c=>digits.indexOf(c==='〇'?'零':c)).join(''));
 let total=0,digit=0;for(const c of s){if(c==='百'||c==='十'){total+=(digit||1)*(c==='百'?100:10);digit=0}else digit=Math.max(0,digits.indexOf(c))}return total+digit;
}
function episode(path){
 const parts=path.normalize('NFKC').toLowerCase().split('/').reverse();
 for(const part of parts){
  const cn=part.match(/第\s*([\d零〇一二三四五六七八九十百]+)\s*[集话話]/);
  const ep=part.match(/(?:ep(?:isode)?|e)[ ._-]*0*(\d+)(?!\d)/i);
  const bare=part.match(/^(\d{1,3})(?:\.[a-z0-9]+)?$/);
  if(cn||ep||bare)return cn?chineseNumber(cn[1]):Number((ep||bare)[1]);
 }
 return null;
}
function season(path){
 const cn=path.match(/第([\d零一二三四五六七八九十百]+)季/);
 const s=path.match(/(?:^|[^a-z])s(?:eason)?[ ._-]*(\d+)/i);
 return cn?chineseNumber(cn[1]):s?Number(s[1]):null;
}
function episodeHint(media,script){
 if(!media||!script)return null;
 const m=episode(media),s=episode(script),ms=season(media),ss=season(script);
 if([m,s,ms,ss].every(x=>x===null))return {warning:false,text:'文件名未标明集号，请核对素材。'};
 const label=(season,ep)=>(season===null?'':'第'+season+'季')+(ep===null?'集号未识别':'第'+ep+'集');
 const warning=(m!==null&&s!==null&&m!==s)||(ms!==null&&ss!==null&&ms!==ss);
 return {warning,text:'文稿 '+label(ss,s)+' · 音视频 '+label(ms,m)+(warning?'。季集信息不一致，请检查所选文件。':'')};
}
function suggest(media,scripts){
 const compatible=scripts.filter(s=>season(media)===null||season(s)===null||season(s)===season(media));
 for(const matches of [compatible.filter(s=>stem(s)===stem(media)),compatible.filter(s=>episode(media)!==null&&episode(s)===episode(media))]){
  if(matches.length===1)return matches[0];
  if(matches.length>1){
   const near=matches.filter(s=>s.split('/').slice(0,-1).join('/')===media.split('/').slice(0,-1).join('/'));
   return near.length===1?near[0]:'';
  }
 }
 return '';
}
function switchMode(batch){
 el('batch').hidden=!batch;el('form').hidden=batch;
 el('createSingle').hidden=batch;el('batchActions').hidden=!batch;el('timeSettings').hidden=batch&&Boolean(manifest);
 el('singleMode').setAttribute('aria-pressed',String(!batch));el('batchMode').setAttribute('aria-pressed',String(batch));
}
el('singleMode').onclick=()=>{if(batchId)location.assign(location.pathname);else switchMode(false)};
el('batchMode').onclick=()=>switchMode(true);
el('folder').onchange=e=>{
 for(const file of e.target.files){
  const path=file.webkitRelativePath||file.name;
  if(path.split('/').some(part=>part.startsWith('~$')||part.startsWith('.')))continue;
  if(movie.test(path)||documentFile.test(path))folderFiles.set(path,file);
 }
 e.target.value='';drawBatch();
};
function draft(){
 const paths=[...folderFiles.keys()].sort(natural.compare);
 const scripts=paths.filter(p=>documentFile.test(p));
 const movies=paths.filter(p=>movie.test(p)).map(media=>({media,script:pairings.get(media)??suggest(media,scripts)}));
 const used=new Set(movies.map(e=>e.script));
 return [...movies,...scripts.filter(p=>!used.has(p)).map(script=>({media:'',script}))];
}
function newFiles(){
 if(!manifest)return [];
 const used=new Set(manifest.episodes.flatMap(e=>[e.media,e.script]).filter(Boolean));
 return draft().filter(ep=>ep.script && !used.has(ep.media||ep.script) && (!ep.media||!used.has(ep.script)));
}
function spec(ep){
 const m=folderFiles.get(ep.media),s=folderFiles.get(ep.script);
 return {...ep,media_size:m?.size||0,media_mtime:m?.lastModified||0,script_size:s.size,script_mtime:s.lastModified};
}
function sameFile(path,size,mtime){
 const f=folderFiles.get(path);
 return f && f.size===size && f.lastModified===mtime;
}
function drawBatch(){
 const box=el('batchList');box.replaceChildren();
 const episodes=manifest?.episodes||draft();
 const scripts=[...folderFiles.keys()].filter(p=>documentFile.test(p)).sort(natural.compare);
 let count=0;
 for(const ep of episodes){
  const row=node('div','batchrow');row.append(node('span','',ep.media||'纯文档'));
  if(manifest){
   row.append(node('span','',ep.script));
   if(ep.id){
    const link=node('a','',ep.status);link.href='?batch='+batchId+'#'+ep.id;link.target='_blank';link.rel='noopener';const controls=node('div');controls.append(link);
    if(ep.reviewable){const verify=node('button','',ep.verified?'✓ 已完成校对':'确认校对完成');verify.disabled=ep.verified;verify.onclick=async()=>{try{await api('./api/batches/'+batchId+'/episodes/'+manifest.episodes.indexOf(ep)+'/verify',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({revision:ep.revision})});await refreshBatch()}catch(e){error(e)}};controls.append(verify)}row.append(controls);
   }else{
    const available=(!ep.media||sameFile(ep.media,ep.media_size,ep.media_mtime))&&sameFile(ep.script,ep.script_size,ep.script_mtime);
    row.append(node('small','',available?'待上传':'请重选原文件夹'));if(available)count++;
   }
  }else if(!ep.media){row.append(node('span','',ep.script));count++
  }else{
   const select=node('select');select.ariaLabel=leaf(ep.media)+' 的剧本';select.add(new Option('选择对应剧本或跳过',''));
   for(const s of scripts)select.add(new Option(s,s));
   select.value=ep.script;select.onchange=()=>{pairings.set(ep.media,select.value);drawBatch()};
   row.append(select);if(ep.script)count++;
  }
  const hint=episodeHint(ep.media,ep.script);
  if(hint){const message=node('small','episodeHint',hint.text);message.classList.toggle('episodeWarning',hint.warning);row.append(message)}
  box.append(row);
 }
 const added=newFiles();
 el('timeSettings').hidden=Boolean(manifest);
 for(const ep of added){const row=node('div','batchrow');row.append(node('span','',ep.media||'纯文档'),node('span','',ep.script),node('small','','新发现'));box.append(row)}
 count+=added.length;
 el('refreshBatch').hidden=!manifest;
 const summary=el('pairSummary');
 summary.hidden=Boolean(manifest)||!episodes.length;
 if(!summary.hidden){
  const paired=episodes.filter(ep=>ep.media&&ep.script).length;
  const scriptsOnly=episodes.filter(ep=>!ep.media).length;
  summary.textContent='已配对 '+paired+' 组 · 仅文稿 '+scriptsOnly+' 份 · 待配对音视频 '+(episodes.length-paired-scriptsOnly)+' 份';
 }
 el('batchExport').hidden=!manifest;
 CueTools.refreshExport();
 el('resetBatch').hidden=!manifest;el('resetBatch').disabled=uploadingBatch;el('singleMode').disabled=uploadingBatch;
 el('startBatch').disabled=uploadingBatch||!count;el('folder').disabled=uploadingBatch;
 el('startBatch').textContent=manifest?(added.length?'加入并上传 '+count+' 份':'继续上传（'+count+' 份）'):count?'创建批次（'+count+' 份文稿）':'创建批次';
 if(!uploadingBatch)el('batchStatus').textContent=manifest?'已提交 '+episodes.filter(e=>e.id).length+' / '+episodes.length+' 份 · 完成校对 '+episodes.filter(e=>e.verified).length+' 份':episodes.some(ep=>ep.media&&!ep.script)?'未配对的音视频将跳过，请检查对应文稿。':'';
}
async function refreshBatch(){
 const d=await(await api('./api/batches/'+batchId)).json();manifest=d;drawBatch();
 clearTimeout(poll);
 if(!uploadingBatch && d.episodes.some(e=>e.id&&!['待校对','失败'].includes(e.status)))poll=setTimeout(()=>refreshBatch().catch(error),4000);
}
function randomKey(){return Array.from(crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,'0')).join('')}
el('resetBatch').onclick=()=>{location.hash='folders';location.reload()};
el('startBatch').onclick=async()=>{
 if(uploadingBatch)return;
 const pending=manifest?[...manifest.episodes.filter(ep=>!ep.id),...newFiles()]:draft();
 const warnings=pending.filter(ep=>episodeHint(ep.media,ep.script)?.warning);
 if(warnings.length&&!confirm(warnings.length+' 组素材的季集信息不一致。仍要开始分析吗？'))return;
 uploadingBatch=true;clearTimeout(poll);el('error').textContent='';drawBatch();
 let fail='';
 try{
  if(!manifest){
   const episodes=draft().filter(ep=>ep.script).map(spec);
   const config={episodes,rate:el('form').elements.rate.value,origin:el('form').elements.origin.value};
   // Preserve a lost registration response and repeated clicks in the same tab.
   const last=JSON.parse(sessionStorage.getItem('cue-registration')||'null'),signature=JSON.stringify(config);
   batchId=last?.signature===signature?last.id:randomKey();
   sessionStorage.setItem('cue-registration',JSON.stringify({signature,id:batchId}));
   await historyReady;
   manifest=await(await api('./api/batches/'+batchId+(sharedHistory?'?team_history=true':''),{method:'PUT',headers:{'Content-Type':'application/json'},body:signature})).json();
   location.hash='batch-'+batchId;
  }
  const added=newFiles();
  if(added.length)manifest=await(await api('./api/batches/'+batchId+'/append',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(added.map(spec))})).json();
  for(const [i,ep] of manifest.episodes.entries()){
   if(ep.id||(ep.media&&!sameFile(ep.media,ep.media_size,ep.media_mtime))||!sameFile(ep.script,ep.script_size,ep.script_mtime))continue;
   el('batchStatus').textContent='正在上传 '+(ep.media||ep.script);
   const fd=new FormData();if(ep.media)fd.append('media',folderFiles.get(ep.media),leaf(ep.media));fd.append('script',folderFiles.get(ep.script),leaf(ep.script));
   try{
    const result=await(await api('./api/batches/'+batchId+'/episodes/'+i,{method:'POST',body:fd})).json();
    ep.id=result.id;ep.status='已提交';drawBatch();
   }catch(e){fail+=(ep.media||ep.script)+'：'+e.message+'\n'}
  }
 }catch(e){fail+=e.message}
 finally{uploadingBatch=false;if(manifest)await refreshBatch().catch(error);else drawBatch();if(fail)error(Error(fail));else if(modalCreate&&manifest)parent.location.assign('./#batch-'+batchId)}
};
el('refreshBatch').onclick=()=>refreshBatch().catch(error);
document.addEventListener('visibilitychange',()=>{if(batchId&&manifest&&!document.hidden&&!uploadingBatch)refreshBatch().catch(error)});
el('openBatchExport').onclick=()=>{
 const revisions=Object.fromEntries(manifest.episodes.map(ep=>[ep.id,ep.revision]));
 CueTools.openExport({hasAdditions:manifest.episodes.some(ep=>ep.has_additions),
 batch:true,folder:localStorage.getItem('export-folder-'+batchId)||'台词交付',
 unavailable:()=>{
  if(uploadingBatch||newFiles().length)return '请先完成新增文稿的上传与校对。';
  const pending=manifest.episodes.filter(ep=>!ep.verified).length;
  return pending?'还有 '+pending+' 份文稿需要确认校对完成。':manifest.episodes.length?'':'批次中没有可导出的文稿。';
 },
 submit:async options=>{
  const response=await api('./api/batches/'+batchId+'/export',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({...options,revisions})});
  if(options.zip){await CueTools.download(response,'批量台词本.zip');el('bulkResult').textContent='已下载 ZIP'}
  else{const data=await response.json();localStorage.setItem('export-folder-'+batchId,options.folder);el('bulkResult').textContent='已导出 '+data.count+' 个文件至 '+data.folder}
  await refreshBatch().catch(error);
 }
})};
if(/^batch-[a-f0-9]{32}$/.test(key)){
 batchId=key.slice(6);switchMode(true);refreshBatch().catch(error);
}else if(key==='folders')switchMode(true);
const parentBatch=new URLSearchParams(location.search).get('batch');
if(/^[a-f0-9]{32}$/.test(parentBatch||'')){
 const link=node('a','','返回剧集批次');link.href=location.pathname+'#batch-'+parentBatch;el('newjob').before(link);
}
window.addEventListener('hashchange',()=>{
 const next=location.hash.slice(1);
 if(next!==key && !(manifest && next==='batch-'+batchId))location.reload();
});
