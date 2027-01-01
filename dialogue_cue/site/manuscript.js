// The manuscript is a projection of the imported lines. Cue edits only change annotations.
const manuscript = (() => {
 const page=el('manuscript'),text=el('manuscriptText'),rail=el('marginNotes'),context=el('bookContext');
 const paper=el('bookPaper');
 const picks=new Set(), marks=new Map(),expandedHistory=new Set();
 text.addEventListener('click',event=>{
  if(!embedded||!CueTools.isRowBackground(event)||event.target.closest('mark,.sourceInk'))return;
  const paragraph=event.target.closest('p');
  const row=event.target.closest('[data-seek-source]')||paragraph?.querySelector(':scope > [data-seek-source]');
  const source=row?.dataset.seekSource;
  if(source===undefined)return;
  const index=Number(source);
  if(!job.rows[index]||saving||savingFields)return;
  clear();openSourceCue(index);
 });
 let selection=null, playing=null, revision=null;
 let playbackKey=null,playbackMarks=[];
 function syncRailPlayback(rows,running){
  if(!embedded||!job)return;
  const signature=JSON.stringify([running,...rows.map(r=>r.cue_id??r.added_id??r.source)]);
  if(playbackKey===signature)return;
  playbackKey=signature;
  for(const mark of playbackMarks)mark.classList.remove('bookAir');
  playbackMarks=[];
  for(const row of rows){
   const key=CSS.escape(String(row.added_id??row.source));
   const selector=row.screen_hint?'[data-hint-owner="'+key+'"]':row.added_id?'[data-added-id="'+key+'"]':'[data-cue="'+key+'"]';
   playbackMarks.push(...(!row.screen_hint&&!row.added_id?marks.get(row.source)||[]:paper.querySelectorAll(selector)));
   if(!row.screen_hint)playbackMarks.push(...paper.querySelectorAll('[data-hint-owner="'+key+'"]'));
  }
  for(const mark of playbackMarks)mark.classList.add('bookAir');
  if(running&&el('centerFollow').getAttribute('aria-pressed')==='true')centerMark(playbackMarks[0],true);
 }
 window.syncRailPlayback=syncRailPlayback;
 let selectedExcerpt=null, boundSelection=false, dragStart=null, rangeMarks=null, paragraphCount=0;
 let anchorRow=null, popupAnchor=null, choosing=false, dismissed=false;
 let marginItems=[], personalNotes={}, personalRanges={}, noteProject=null, noteRevision=null, noteRequest=0;
 function anchorPopup(source,y,x){
  context.classList.remove('docked');
  const rect=source.getBoundingClientRect(),bounds=page.getBoundingClientRect();
  popupAnchor={source,x:x??rect.right,y:(y??rect.top)-bounds.top+page.scrollTop};
 }
 function positionPopup(){
  if(context.hidden||!popupAnchor)return;
  const gap=24,edge=6;
  context.classList.remove('docked');
  const bounds=page.getBoundingClientRect(),x=popupAnchor.x,y=popupAnchor.y+bounds.top-page.scrollTop;
  context.style.visibility=y<bounds.top-8||y>bounds.bottom+8?'hidden':'visible';
  const rects=[...popupAnchor.source.getClientRects()].filter(r=>r.width&&r.height&&r.bottom>bounds.top&&r.top<bounds.bottom);
  context.style.width=Math.min(150,bounds.width-2*edge)+'px';
  const w=context.offsetWidth,h=context.offsetHeight;
  const clamp=(v,a,b)=>Math.max(a,Math.min(v,b));
  const overlaps=(a,b,r)=>a<r.right+4&&a+w>r.left-4&&b<r.bottom+4&&b+h>r.top-4;
  const left=Math.min(x,...rects.map(r=>r.left)),right=Math.max(x,...rects.map(r=>r.right));
  const top=Math.min(y,...rects.map(r=>r.top)),bottom=Math.max(y,...rects.map(r=>r.bottom));
  const tx=clamp(x+gap,bounds.left+edge,bounds.right-w-edge),ty=clamp(y-h/3,bounds.top+edge,bounds.bottom-h-edge);
  const positions=[[x+gap,ty],[right+gap,ty],[left-gap-w,ty],[tx,bottom+gap],[tx,top-gap-h]];
  for(const [a,b] of positions){
   if(a<bounds.left+edge||b<bounds.top+edge||a+w>bounds.right-edge||b+h>bounds.bottom-edge||rects.some(r=>overlaps(a,b,r)))continue;
   context.style.left=a+'px';context.style.top=b+'px';return;
  }
  // A selection filling the reading area still needs accessible actions outside its text.
  context.classList.add('docked');
 }
 page.addEventListener('scroll',positionPopup,{passive:true});window.addEventListener('resize',positionPopup);
 function prompt(message){el('bookMessage').textContent=message}
 function cue(i){return ['ready','review'].includes(job?.rows[i]?.status)}
 function button(label,fn){
  const b=node('button','',label);b.type='button';b.onpointerdown=e=>e.preventDefault();b.onclick=fn;return b;
 }
 const actions={
  '标为角色':['speakerRole','标为角色','#326653'],
  '标为台词':['check','标为台词','#26734c'],
  '非台词':['exclude','非台词','#86602e'],
  '对齐原声':[CueTools.alignTimingIcon,'对齐原声','#305946'],
  '修改':['editWords','修改','#285d9c'],
  '上屏提示':['commentAdd','上屏提示','#8047a1'],
  '工作备注':[CueTools.workNoteIcon,'工作备注','var(--work-note-ink)'],
  '移除':['trash','移除','#a6413c'],
  '合并':['joinCue','合并','#166b70'],
  '取消选择':['exclude','取消','#53635d']
 };
 function tool(label,run){
  const [symbol,caption,color]=actions[label],b=button(label,run);
  b.replaceChildren(typeof symbol==='function'?symbol():icon(symbol),node('span','',caption));b.title=caption;b.setAttribute('aria-label',caption);
  if(symbol===CueTools.workNoteIcon)b.classList.add('workNoteAction');
  if(symbol===CueTools.alignTimingIcon)b.firstElementChild.classList.add('ico');
  b.style.setProperty('--action-ink',color);return b;
 }
 function noteForSelection(excerpt){
  const ranges=excerpt.ranges||[excerpt];
  if(ranges.length===1){
   const {line,start,end}=ranges[0],chars=[...job.lines[line]];
   const quote=chars.slice(start,end).join('').trim();
   const full=/^(?:（[^（）]+）|\([^()]+\))$/u.test(quote);
   const inner=!full&&((chars[start-1]==='（'&&chars[end]==='）')||(chars[start-1]==='('&&chars[end]===')'));
   if(full||inner){
    const boundary=inner?start-1:start;
    const owners=sourceOrder.filter(i=>cue(i)&&
     (job.rows[i].spans||[job.rows[i]]).some(part=>part.line===line&&part.b<=boundary&&!chars.slice(part.b,boundary).join('').trim()));
    if(owners.length===1){editLaneNote(owners[0],excerpt,null,true);return}
   }
  }
  const same=sourceOrder.filter(i=>cue(i)&&ranges.every(part=>(job.rows[i].spans||[job.rows[i]]).some(
   span=>span.line===part.line&&span.a<=part.start&&part.end<=span.b)));
  const target=same.includes(rowIndex)?rowIndex:same.length===1?same[0]:null;
  if(target==null){editScreenHint(excerpt);return}
  editLaneNote(target,excerpt);
 }
 function workNote(row,excerpt){
  const ranges=excerpt?.ranges||(excerpt?[excerpt]:[]);
  const lines=[...new Set(ranges.map(s=>s.line))];
  if(!row&&ranges.length){
   const contains=spans=>ranges.every(s=>spans.some(p=>p.line===s.line&&p.a<=s.start&&s.end<=p.b));
   const active=job.rows.filter((r,i)=>cue(i));
   const owners=[...active,...(job.added_subtitles||[])].filter(r=>contains([
    ...(r.note_anchors||[]),...(r.margin_notes||[]).flatMap(note=>note.spans)
   ]));
   const hits=owners.length?owners:active.filter(r=>contains(r.spans||[r]));
   if(hits.length===1)row=hits[0];
  }
  const target=row?{cue_id:row.cue_id,line:row.line,added:Boolean(row.added_id),cue_origins:row.cue_origins}:null;
  parent.postMessage({type:'open-work-note',row:target,lines,ranges:ranges.map(({line,start,end,quote})=>({line,start,end,quote})),quote:excerpt&&excerpt===selectedExcerpt?excerpt.quote:undefined},location.origin);
  clear();
 }
 function clear(){selectedExcerpt=null;boundSelection=false;rangeMarks=null;paragraphCount=0;dismissed=true;prompt('');anchorRow=null;popupAnchor=null;context.style.visibility="";picks.clear();selection=null;getSelection()?.removeAllRanges();refresh()}
 async function save(action,extra){
  const ok=await changeRow(action,null,null,null,extra);
  if(ok){clear();prompt('已保存，可撤销')}else prompt(el('topnote').textContent);
  return ok;
 }
 async function classify(dialogue,i=null){
  const excerpt=selection;
  if(dialogue&&i!=null&&!excerpt&&embedded&&CueTools.pendingCandidate(job.rows[i])&&parent.approveSourceCandidate){
   const accepted=await keepPosition(()=>parent.approveSourceCandidate(i,job.rows[i].cue_id,job.revision));
   if(accepted!==null){
    if(accepted){clear();prompt('已标为台词，可撤销')}
    else prompt(parent.document.getElementById('message')?.textContent||'请先完成当前编辑');
    return;
   }
  }
  const ok=await keepPosition(()=>dialogue?stageCandidate(i,excerpt):changeRow('book_non_dialogue',i,null,null,excerpt||{}));
  if(!ok){prompt(el('topnote').textContent);return}
  clear();
  const updated=job.rows[job.classified_row];
  prompt(dialogue&&updated&&(!updated.in||!updated.out)?'已标为台词，待定位':dialogue?'已标为台词':'已标为非台词');
 }
 function refresh(){
  for(const [i,items] of marks)for(const m of items){
   m.classList.toggle('bookPicked',rangeMarks?rangeMarks.has(m):picks.has(i));
   m.classList.toggle('bookCurrent',!dismissed&&!rangeMarks&&!selection&&!picks.size&&player.paused&&i===rowIndex);
  }
  context.replaceChildren();
  if(selection){
   if(selection===selectedExcerpt&&boundSelection){
    context.append(tool('标为台词',()=>classify(true)),tool('非台词',()=>classify(false)),
     tool('上屏提示',()=>noteForSelection(selection)),tool('工作备注',()=>workNote(null,selection)));
   }else context.append(tool('上屏提示',()=>noteForSelection(selection)),tool('标为台词',()=>classify(true)),tool('工作备注',()=>workNote(null,selection)));
   const rawHeading=[...(job.lines[selection.line]||'')];
   if((selection.ranges?.length??1)===1&&!rawHeading.slice(0,selection.start).join('').trim()
    &&/^\s*(?:[（(【\[［].*[）)】\]］])?\s*[:：]?\s*$/u.test(rawHeading.slice(selection.end).join(''))
    &&/\p{L}/u.test(selection.quote)&&/^[\w·・/／\u3400-\u9fff-]{1,30}$/u.test(selection.quote.trim())){
    context.append(tool('标为角色',()=>keepPosition(()=>save('mark_speaker_heading',selection))));
   }
   if(selection.markTarget)context.append(tool('移除',()=>save('book_remove',{mark_target:selection.markTarget})));
  }else if(picks.size===1){
   const [i]=picks,r=job.rows[i];
   if(CueTools.pendingCandidate(r)||!cue(i)){
    context.append(tool('标为台词',()=>classify(true,i)));
    if(r.status==='excluded'){
     context.append(tool('上屏提示',()=>{
      const ranges=(r.cancelled_range?[r.cancelled_range]:r.spans||[r]).map(({line,a,b})=>({
       line,start:a,end:b,quote:[...job.lines[line]].slice(a,b).join('')
      }));
      noteForSelection({...ranges[0],ranges,quote:ranges.map(part=>part.quote).join('\n')});
     }));
    }else context.append(tool('非台词',()=>classify(false,i)));
   }else{
    if(job.scr_scenario==='foreign'&&document.body.classList.contains('scrSourcePanel')){
     const timing=r.foreign_align,matched=timing&&r.in===timing.in&&r.out===timing.out;
     const align=tool('对齐原声',async()=>{
      align.disabled=true;
      try{if(!await window.alignForeignReview(i))prompt(el('topnote').textContent||'本句时码未保存')}
      finally{if(align.isConnected)align.disabled=false}
     });
     align.disabled=!timing||Boolean(matched)||!parent.canRestoreTrackMark?.();
     if(!timing)align.title='本句没有可对齐的原声时段';
     else if(matched)align.title='本句时码已与原声对齐';
     else align.title='对齐原声 · '+timing.in+' – '+timing.out;
     context.append(align);
    }else context.append(tool('非台词',()=>classify(false,i)));
    context.append(tool('修改',()=>editBookWords(i)),
     tool('上屏提示',()=>editLaneNote(i)),tool('工作备注',()=>workNote(r)),tool('移除',()=>command('delete')));
    if(r.reason==='台词待定位确认'||!r.in||!r.out)context.append(node('span','bookLocateHint','需定位'));
   }
  }else if(picks.size){
   context.append(node('strong','','已选 '+picks.size+' 句'));
   if(!rangeMarks)context.append(tool('移除',()=>command('delete')));
   if(picks.size>=2)context.append(tool('合并',()=>command('merge')));
   if(rangeMarks&&selectedExcerpt)context.append(tool('工作备注',()=>workNote(null,selectedExcerpt)));
  }
  context.hidden=!context.childNodes.length;positionPopup();
 }
 let insertionSlots=new Map();
 let spacedReviewRows=new Set();
 function positionNotes(){
  const anchors=new Map();
  for(const line of text.querySelectorAll('[data-book-line]')){
   if(!anchors.has(line.dataset.bookLine))anchors.set(line.dataset.bookLine,line);
  }
  const visible=[];
  for(const b of rail.children){
   const anchor=anchors.get(b.dataset.anchor);
   const hidden=!anchor||Boolean(anchor.closest('.roleFiltered'));
   if(b.hidden!==hidden)b.hidden=hidden;
   if(!hidden)visible.push([b,b.matches('[data-foreign-review],[data-video-row]')?anchor.querySelector('.sourceDialogueCell')||anchor:anchor]);
  }
  const heights=new Map();
  for(const [card,anchor] of visible){
   if(!card.matches('[data-foreign-review],[data-video-row]'))continue;
   const paragraph=anchor.closest('p');
   if(!paragraph)continue;
   const offset=anchor.getBoundingClientRect().top-paragraph.getBoundingClientRect().top;
   heights.set(paragraph,(heights.get(paragraph)??offset)+card.offsetHeight+8);
  }
  for(const paragraph of spacedReviewRows)if(!heights.has(paragraph))paragraph.style.minHeight='';
  for(const [paragraph,height] of heights)paragraph.style.minHeight=Math.ceil(height)+'px';
  spacedReviewRows=new Set(heights.keys());
  const origin=rail.getBoundingClientRect().top;
  const measurements=insertionSlots.size?null:visible.map(([b,a])=>[a.getBoundingClientRect().top-origin,b.offsetHeight]);
  let bottom=0;
  for(const [i,[b,anchor]] of visible.entries()){
   const slot=insertionSlots.get(b.dataset.insertion);
   if(slot){
    const available=rail.getBoundingClientRect().right-text.getBoundingClientRect().left;
    if(available>0)b.style.maxWidth=available+'px';
   }
   const [baseline,height]=measurements?.[i]||[(slot||anchor).getBoundingClientRect().top-origin,b.offsetHeight];
   const top=Math.max(bottom,baseline+(slot?1:0));
   b.style.top=top+'px';bottom=top+height+8;
   if(slot)slot.style.height=Math.ceil(top+height-baseline)+'px';
  }
  rail.style.minHeight=bottom+'px';
 }
 new ResizeObserver(positionNotes).observe(text);
 function headingBadge(cell,name,target,n){
  const value=cell.textContent;
  const match=value.match(/^(\s*)([^（(【\[［:：]+?)(?=\s*[（(【\[［:：]|\s*$)/u);
  if(!match)return;
  const badge=node('span','bookRole',match[2]);
  cell.replaceChildren(match[1],badge,value.slice(match[0].length));
  roleBadge(badge,name,target,n);
 }
 function roleBadge(badge,name,target,headingLine=null){
  if(headingLine==null&&job.rows[target]?.role_disposition)badge.textContent=name;
  badge.classList.add('bookRole');CueTools.colorBadge(badge,name,job);
  badge.tabIndex=0;badge.setAttribute('role','button');badge.setAttribute('aria-label','绑定角色 · '+(name||'未注明角色'));
  badge.onclick=e=>{
   if(!getSelection().isCollapsed&&e.detail)return;
   getSelection().removeAllRanges();clear();
   chooseLane('bind_role',target,name||job.rows[target]?.video_hint?.name,headingLine);
  };
  badge.onkeydown=e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();badge.click()}};
 }
 function addedDialogueActions(element,id){
  element.dataset.addedId=id;
  element.title='点击定位，右键编辑新增对白';
  element.onclick=()=>{
   if(!getSelection().isCollapsed)return;
   clear();parent.locateTranscriptDialogue(id);
  };
  element.oncontextmenu=e=>{if(getSelection().isCollapsed){e.preventDefault();parent.editTranscriptDetails(id)}};
  element.onkeydown=e=>{
   if(e.key==='ContextMenu'||(e.shiftKey&&e.key==='F10')){e.preventDefault();parent.editTranscriptDetails(id)}
   else if(element.tagName!=='BUTTON'&&(e.key==='Enter'||e.key===' ')){e.preventDefault();element.click()}
  };
 }
 // Manual additions have a timeline address but no source-text selection.
 function additionLine(added){
  if(Number.isInteger(added.speech_anchor))return added.speech_anchor;
  const explicit=added.script_hits?.[0]?.line??added.note_anchors?.[0]?.line;
  if(Number.isInteger(explicit))return explicit;
  const start=(frames(added.in)-frames(job.origin))/base().rate;
  let closest=null,distance=Infinity;
  for(const cue of timedRows){
   const gap=Math.max(cue.start-start,start-cue.end,0);
   if(gap<distance||(gap===distance&&cue.start<=start&&cue.start>closest.start)){
    closest=cue;distance=gap;
   }
  }
  return closest?job.rows[closest.i].line:0;
 }
 function render(){
  if(!embedded||!job)return;
  const firstRender=revision===null;
  if(rangeMarks){picks.clear();rangeMarks=null;paragraphCount=0}
  if(revision!==job.revision){selection=null;picks.clear();revision=job.revision}
  insertionSlots=new Map();
  const spans=job.lines.map(()=>[]),notes=[];
  for(const added of job.added_subtitles||[]){
   if(added.screen_hint){
    notes.push({anchor:added.line,added,note:added.note});
    for(const part of added.note_anchors||[])spans[part.line]?.push({...part,added,note:true});
    continue;
   }
   if(['merged','excluded'].includes(added.status))continue;
   const line=additionLine(added);
   if(!spans[line])continue;
   if(!added.from_transcript){
    const at=(frames(added.in)-frames(job.origin))/base().rate;
    let preceding=null,first=null;
    for(const cue of timedRows){
     if(!first||cue.start<first.start)first=cue;
     if(cue.start<=at&&(!preceding||cue.start>preceding.start))preceding=cue;
    }
    const source=preceding||first;
    const parts=source&&(job.rows[source.i].spans||[job.rows[source.i]]);
    const anchor=parts?.[preceding?parts.length-1:0]?.line??line;
    notes.push({anchor,added,note:added.note||'',manual:true,at,source:source?.i,before:!preceding});
    continue;
   }
   const hits=(added.script_hits||[]).filter(h=>spans[h.line]);
   if(!hits.length)notes.push({anchor:line,added,note:added.note||'',transcript:true});
   else if(added.note?.trim())notes.push({anchor:added.note_anchors?.[0]?.line??line,added,note:added.note});
   for(const hit of hits)spans[hit.line].push({...hit,added});
   for(const part of added.note_anchors||[]){
    if(added.note?.includes(part.comment||part.quote))spans[part.line]?.push({...part,added,note:true});
   }
  }
  job.rows.forEach((r,i)=>{
   if(r.status==='merged')return;
   for(const [index,annotation] of (r.margin_notes||[]).entries()){
    notes.push({i,index,anchor:annotation.spans[0].line,note:annotation.text});
    for(const span of annotation.spans)spans[span.line]?.push({...span,i,index,note:true,margin:true});
   }
   const unmarked=r.status==='excluded'&&(r.kind==='non_dialogue'||['人工排除','从交付字幕删除'].includes(r.reason));
   const parts=r.cancelled_range?(r.a===r.cancelled_range.a?[r.cancelled_range]:[]):r.spans||[r];
   if(cue(i)||unmarked)for(const s of parts)spans[s.line]?.push({...s,i,note:false,unmarked});
   if(!cue(i)&&(!r.note_anchors?.length||r.reason==='人工排除'))return;
   if(r.note?.trim()){
    const anchors=(r.note_anchors||[]).filter(s=>r.note.includes(s.comment||s.quote));
    for(const a of anchors)spans[a.line]?.push({...a,i,note:true});
    if(anchors.length){
     notes.push({i,anchor:anchors[0].line,note:r.note});
    }else notes.push({i,anchor:r.line,note:r.note});
   }
  });
  playing=null;playbackKey=null;playbackMarks=[];marks.clear();text.replaceChildren();rail.replaceChildren();
  const sheet=document.body.classList.contains('scrSourcePanel')?scrSourceTable.setup(page,job):null;
  let paragraph=null;
  job.lines.forEach((line,n)=>{
   const heading=job.role_headings?.[n];
   if(sheet?.table||!paragraph||!job.role_headings?.[n-1]){paragraph=node('p');text.append(paragraph)}
   else paragraph.append(document.createTextNode('\n'));
   const lineNode=node('span','bookLine');lineNode.dataset.bookLine=n;paragraph.append(lineNode);
   let headingTarget=null;
   if(heading){
    for(let k=n+1;k<spans.length&&!job.role_headings?.[k];k++){
     const cues=spans[k].filter(s=>!s.added&&!s.note&&cue(s.i));
     const same=cues.find(s=>roleText(s.i)===heading);
     if(same||cues.length){headingTarget=same?.i??(k===n+1?cues[0].i:null);break}
    }
   }
   const targetRow=headingTarget!=null?job.rows[headingTarget]:null;
   const inherited=targetRow?.source_values?.role===targetRow?.role&&job.scr_scenario==='original';
   const display=targetRow?.bound_role&&!inherited?roleText(headingTarget):job.heading_names?.[n]||heading;
   if(heading&&!sheet?.table){
    lineNode.textContent=line;
    headingBadge(lineNode,display,headingTarget,n);
    if(display!==heading)lineNode.title='原稿角色 '+heading+' · 绑定角色 '+display;
    return;
   }
   const chars=[...line],items=spans[n];
   const seek=items.find(span=>!span.note&&!span.added&&cue(span.i)&&(job.rows[span.i].in||job.rows[span.i].reference_interval));
   if(seek)lineNode.dataset.seekSource=seek.i;
   const role=sheet?.table?null:items.filter(s=>!s.added&&!s.margin).map(s=>roleText(s.i)).filter(Boolean).find(name=>line.trimStart().startsWith(name+'：')||line.trimStart().startsWith(name+':'));
   const actorStart=role?[...line.slice(0,line.indexOf(role))].length:0,actorEnd=role?actorStart+[...role].length:0;
   const cuts=[...new Set([0,actorStart,actorEnd,chars.length,...(sheet?.table?scrSourceTable.positions(line):[]),...items.flatMap(s=>[s.a,s.b])])].sort((a,b)=>a-b);
   for(let k=1;k<cuts.length;k++){
    const a=cuts[k-1],b=cuts[k],value=chars.slice(a,b).join('');
    if(sheet?.table&&value==='\t'){lineNode.append(value);continue}
    if(role&&a===actorStart&&b===actorEnd){
     const badge=node('span','bookRole',value);roleBadge(badge,role,items.find(s=>cue(s.i)&&roleText(s.i)===role)?.i??null);lineNode.append(badge);continue;
    }
    if(sheet?.header&&line.includes('\t')&&line!==sheet.header){
     const column=chars.slice(0,a).join('').split('\t').length-1;
     if(column!==sheet.dialogueColumn && sheet.dialogueColumn>=0){
      lineNode.append(document.createTextNode(value));continue;
     }
    }
    const covering=items.filter(s=>s.a<=a&&b<=s.b),addition=covering.find(s=>s.added&&s.note)||covering.find(s=>s.added);
    const hits=covering.filter(s=>!s.added),hit=hits.find(s=>s.note&&!s.margin)||hits.find(s=>!s.margin&&cue(s.i))||hits.find(s=>s.margin)||hits[0];
    if(addition&&!addition.note&&(!hit||(!hit.note&&!cue(hit.i)))){
     const mark=node('mark','bookAddedDialogue',value);
     mark.tabIndex=0;mark.setAttribute('role','button');addedDialogueActions(mark,addition.added.added_id);
     lineNode.append(mark);continue;
    }
    if(!hit&&!addition?.note){lineNode.append(document.createTextNode(value));continue}
    const r=job.rows[hit?.i],perf=addition?.note||hit.note;
    const m=node('mark',perf?'bookPerformance':hit.unmarked?'bookNonDialogue':CueTools.pendingCandidate(r)?'bookPending':'bookMatched',value);
    m.tabIndex=0;
    if(perf){
     lineNode.append(m);
     m.dataset.hintOwner=addition?.added.added_id??hit.i;
     if(addition?.added.screen_hint){
      const id=addition.added.added_id;
      m.onclick=()=>{if(getSelection().isCollapsed){clear();parent.locateTranscriptDialogue(id)}};
      m.onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();m.click()}};
      continue;
     }
     m.onclick=e=>{
      if(!getSelection().isCollapsed)return;
      player.pause();dismissed=false;picks.clear();rangeMarks=null;anchorRow=null;
      const mark=addition?.note?addition:hit,owner=mark.added||job.rows[mark.i];
      const markTarget={owner:owner.cue_id,line:mark.line,a:mark.a,b:mark.b,annotation:mark.index,comment:mark.comment??mark.quote};
      selection={line:n,start:a,end:b,quote:value,markTarget};anchorPopup(m,e.detail?e.clientY:undefined,e.detail?e.clientX:undefined);refresh();
     };
     m.onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();m.click()}};
     continue;
    }
    m.dataset.cue=hit.i;
    // Preserve the original text nodes for verbatim selections and comment offsets.
    if(job.scr_scenario==='video'&&r.revised&&r.review_text&&!marks.has(hit.i)){
     m.dataset.corrected=r.review_text;
     m.setAttribute('aria-label',r.review_text+'，原声转写：'+cueText(r));
    }
    if(job.scr_scenario==='video'&&embedded&&job.scr_role!=='reader'){
     m.addEventListener('dblclick',event=>{
      if(parent.canRestoreTrackMark?.()===false||r.spans||lineNode.querySelector('.videoEdit'))return;
      event.preventDefault();getSelection().removeAllRanges();clear();
      const input=node('textarea','videoEdit');input.setAttribute('aria-label','修改本句台词');
      input.value=r.review_text??cueText(r);input.maxLength=12000;
      const cancel=()=>{m.hidden=false;form.remove();positionNotes()};
      const form=node('span','');form.append(input,button('取消',cancel),button('保存',async()=>{
       if(!input.value.trim()||input.disabled)return;
       input.disabled=true;
       try{await manuscript.keepPosition(()=>changeRow('book_words',hit.i,null,null,{text:input.value}))}
       finally{input.disabled=false}
      }));
      input.onkeydown=e=>{e.stopPropagation();if(e.key==='Escape')cancel();if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing){e.preventDefault();form.lastChild.click()}};
      m.hidden=true;m.after(form);input.focus();positionNotes();
     });
    }
    if(r.reason==='对白语义匹配')m.title='语义匹配';
    if(!marks.has(hit.i))marks.set(hit.i,[]);marks.get(hit.i).push(m);lineNode.append(m);
    m.onmousedown=e=>{if(e.shiftKey||e.ctrlKey||e.metaKey)e.preventDefault()};
    m.onclick=e=>{
     if(!getSelection().isCollapsed&&!e.shiftKey&&!e.ctrlKey&&!e.metaKey)return;
     if(e.shiftKey||e.ctrlKey||e.metaKey||!embedded||!CueTools.pendingCandidate(job.rows[hit.i]))player.pause();
     rangeMarks=null;paragraphCount=0;dismissed=false;selection=null;anchorPopup(m,e.detail?e.clientY:undefined,e.detail?e.clientX:undefined);prompt('');
     if(e.shiftKey){
      getSelection().removeAllRanges();
      const order=[...marks.keys()],a=order.indexOf(anchorRow??rowIndex),b=order.indexOf(hit.i);
      picks.clear();for(const j of order.slice(Math.min(a<0?b:a,b),Math.max(a,b)+1))picks.add(j);
     }else if(e.metaKey||e.ctrlKey){
      getSelection().removeAllRanges();
      if(picks.has(hit.i))picks.delete(hit.i);else picks.add(hit.i);
      anchorRow=hit.i;

     }else{
      picks.clear();picks.add(hit.i);anchorRow=hit.i;choosing=true;
      try{openSourceCue(hit.i)}finally{choosing=false}
     }
     if(picks.size>1){
      const spans=[...picks].flatMap(i=>job.rows[i].spans||[job.rows[i]]).sort((p,q)=>p.line-q.line||p.a-q.a);
      const ranges=[];
      for(const {line,a,b} of spans){
       const last=ranges.at(-1);
       if(last?.line===line&&a<=last.end)last.end=Math.max(last.end,b);
       else ranges.push({line,start:a,end:b});
      }
      for(const r of ranges)r.quote=[...job.lines[r.line]].slice(r.start,r.end).join('');
      selectedExcerpt=selection={...ranges[0],ranges,quote:ranges.map(r=>r.quote).join('\n')};boundSelection=true;
     }
     refresh();
    };
    m.onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();m.click()}};
    m.ondblclick=()=>{if(perf)editLaneNote(hit.i)};
   }
   if(sheet?.table){
    scrSourceTable.cells(lineNode,line,n+1,sheet.header);
    const cell=scrSourceTable.roleCell(lineNode,sheet.header);
    const target=items.find(span=>!span.note&&!span.added&&cue(span.i));
    const headingCell=job.scr_scenario==='original'&&heading&&line!==sheet.header&&
     [...lineNode.children].find(part=>part.textContent.trim().split(/[（(【\[［:：]/,1)[0].trim()===heading||Boolean(job.heading_names?.[n]&&part.textContent.trim()));
    if(headingCell){
     lineNode.dataset.filterRole=display;
     headingBadge(headingCell,display,headingTarget,n);
    }else if(cell&&target&&line!==sheet.header){
     const name=job.rows[target.i].line===n?roleText(target.i):cell.textContent.trim();
     lineNode.dataset.filterRole=name;
     if(name&&cell.textContent.trim().split(/[（(【\[［]/,1)[0].trim()===name&&cell.textContent.trim()!==name)
      headingBadge(cell,name,target.i,null);
     else roleBadge(scrSourceTable.roleLabel(cell),name,target.i);
    }
   }
  });
  // Reserve a gap at the insertion point so the next source cue stays below the card.
  const tails=new Map();
  for(const n of notes.filter(n=>n.manual).sort((a,b)=>a.at-b.at)){
   const matches=marks.get(n.source);
   const target=matches?.[n.before?0:matches.length-1]||text.querySelector('[data-book-line="'+n.anchor+'"]');
   if(!target)continue;
   const slot=node('span');slot.style.display='block';slot.setAttribute('aria-hidden','true');
   if(n.before)target.closest('p').before(slot);
   else (tails.get(target)||target).after(slot);
   tails.set(target,slot);insertionSlots.set(n.added.added_id,slot);
  }
  if(sheet?.table)scrSourceTable.filterSource(text,sheet.header,(cell,i,row)=>{
   if(!job.rows[i])return;
   const badge=scrSourceTable.roleLabel(cell);
   row.dataset.filterRole=badge.textContent.trim();
   roleBadge(badge,roleText(i),i);
  })?.addEventListener('change',positionNotes);
  marginItems=notes;
  if(noteProject!==key||noteRevision!==job.revision){
   if(noteProject!==key){personalNotes={};personalRanges={}}
   noteProject=key;noteRevision=job.revision;loadPersonalNotes();
  }
  renderMargin();
  refresh();
  if(firstRender&&parent.document.getElementById('findQuery')?.value)requestAnimationFrame(()=>parent.searchCues?.());
 }
 async function loadPersonalNotes(){
  const request=++noteRequest,project=key;
  try{
   const {notes,ranges}=await(await api('./api/jobs/'+project+'/work-notes?include_ranges=true')).json();
   if(request!==noteRequest||project!==key)return;
   personalNotes=notes;personalRanges=ranges;renderMargin();
  }catch(err){if(request===noteRequest)prompt('工作备注读取失败 · '+err.message)}
 }
 window.addEventListener('message',event=>{
  if(event.source===parent&&event.origin===location.origin&&event.data?.type==='work-notes-changed'&&job)loadPersonalNotes();
 });
 function sharedComment(n){
  const row=n.added||job.rows[n.i],anchors=n.index==null?row.note_anchors||[]:row.margin_notes[n.index].spans;
  if(n.manual||n.transcript){
   const b=button('',()=>parent.editTranscriptDetails(row.added_id));
   b.className='marginComment addedCueCard';b.dataset.anchor=n.anchor;b.dataset.addedId=row.added_id;
   b.append(node('span','addedCuePrefix',n.manual?'加句':'转写补充'));
   const body=node('span','addedCueBody');
   if(row.role){
    const role=node('span','bookRole',row.role);CueTools.colorBadge(role,row.role,job);body.append(role);
   }
   body.append(document.createTextNode(row.corrected_text||''));
   if(n.note.trim())body.append(node('span','addedCueHint','（'+CueTools.screenInfo(n.note,anchors,job.lines).replace(/^[（(](.*)[）)]$/s,'$1')+'）'));
   b.append(body);
   if(n.transcript){
    b.title='点击编辑转写补充';
    b.oncontextmenu=e=>{if(getSelection().isCollapsed){e.preventDefault();b.click()}};
   }else b.title='编辑加句';
   return b;
  }
  const value=row.screen_hint?n.note:CueTools.screenInfo(n.note,anchors,job.lines);
  const b=button(value,()=>row.screen_hint?editScreenHint(null,row):n.added?parent.editTranscriptDetails(n.added.added_id):editLaneNote(n.i,null,n.index));
  b.prepend(icon('commentAdd'));b.title='编辑上屏提示';b.className='marginComment';b.dataset.anchor=n.anchor;
  if(n.index!=null)b.append(node('small','unassignedNote','选择所属台词'));
  return b;
 }
 function renderMargin(){
  const cards=marginItems.map(item=>({item,anchor:item.anchor,personal:[]}));
  const forCue=new Map(),atLine=new Map();
  function register(card){
   const group=atLine.get(card.anchor)||[];
   group.push(card);atLine.set(card.anchor,group);
  }
  for(const card of cards){
   const n=card.item;
   register(card);
   const id=(n.added||job.rows[n.i])?.cue_id;
   if(id&&n.index==null)forCue.set(id,card);
  }
  function addCard(anchor){
   const card={anchor,personal:[]};cards.push(card);register(card);return card;
  }
  if(document.body.classList.contains('scrSourcePanel')){
   const workflow=embedded?parent.scrSourceWorkflow?.():'';
   const videoEvidence=job.scr_scenario==='video'&&(!workflow||workflow==='video');
   job.rows.forEach((row,i)=>{
    if(videoEvidence&&['review','ready'].includes(row.status)){
     const card=forCue.get(row.cue_id)??addCard(row.line);
     forCue.set(row.cue_id,card);card.videoRow=i;
    }
    if(!row.foreign_review)return;
    const card=forCue.get(row.cue_id)??addCard(row.line);
    forCue.set(row.cue_id,card);
    card.review=i;
   });
  }
  for(const row of [...job.rows,...(job.other_rows||[]),...(job.added_subtitles||[])]){
   if(['excluded','merged'].includes(row.status))continue;
   const targets=[...new Set([row.cue_id,...(row.cue_origins||[])])].filter(id=>personalNotes[id]);
   if(!targets.length)continue;
   const anchor=row.added_id&&!row.screen_hint?additionLine(row):row.speech_anchor??row.line;
   const card=forCue.get(row.cue_id)??(job.lines[anchor]!=null?addCard(anchor):null);
   if(card)for(const target of targets)card.personal.push({row,target});
  }
  for(const target of Object.keys(personalNotes)){
   if(!/^p:\d+$/.test(target))continue;
   const anchor=Number(target.slice(2));
   if(job.lines[anchor]==null)continue;
   const group=atLine.get(anchor);
   const card=group?.length===1?group[0]:addCard(anchor);
   card.personal.push({target,line:anchor});
  }
  const additions=new Map((job.added_subtitles||[]).map(r=>[r.added_id,r]));
  for(const change of job.track_comments||[]){
   const targets=(change.targets||[]).map(id=>typeof id==='number'?job.rows[id]:additions.get(id)).filter(Boolean);
   const anchors=change.lines?.length?change.lines:targets.map(r=>r.speech_anchor??r.line);
   for(const anchor of new Set(anchors)){
    if(job.lines[anchor]==null)continue;
    const owner=targets.find(r=>(r.speech_anchor??r.line)===anchor);
    const group=atLine.get(anchor);
    const card=forCue.get(owner?.cue_id)??(group?.length===1?group[0]:addCard(anchor));
    (card.history??=[]).push({change,owner});
   }
  }
  function renderCard(card){
   const upper=card.item&&sharedComment(card.item);
   if(!card.personal.length&&!card.history&&card.review==null&&card.videoRow==null)return upper;
   const wrap=node('div','marginComment noteCard');wrap.dataset.anchor=card.anchor;
   if(card.videoRow!=null){
    wrap.dataset.videoRow=card.videoRow;
    const i=card.videoRow,r=job.rows[i],hint=r.video_hint||{};
    const done=Boolean(r.bound_role||r.role_edited);
    const box=node('div','videoEvidence');box.dataset.done=String(done);
    box.append(node('strong','',done?(r.role_disposition?roleText(i):r.role?'已确认 · '+r.role:'已确认 · 无角色'):hint.name?'候选 · '+hint.name:'角色可留空'));
    if(!done)box.append(node('small','',hint.reason||'可直接交接，也可补充角色'));
    const play=(label,source)=>button(label,event=>{
     const bounds=window.frameElement.getBoundingClientRect(),at=event.currentTarget.getBoundingClientRect();
     parent.previewDialogue?.(source,bounds.left+(event.detail?event.clientX:at.left+at.width/2),
         bounds.top+(event.detail?event.clientY:at.bottom),event.currentTarget);
    });
    if(r.in&&r.out)box.append(play('查看片段',i));
    if(hint.name&&!done){
     const evidence=job.rows.findIndex(row=>row.ids?.includes(hint.segment));
     if(evidence>=0&&evidence!==i)box.append(play('查看依据',evidence));
    }
    if(job.scr_role!=='reader'&&parent.canRestoreTrackMark?.()!==false){
     box.append(button(done?'修改角色':'确认角色',()=>chooseLane('bind_role',i,r.role||hint.name||'')));
     if(!done||r.role)box.append(button('无角色',()=>manuscript.keepPosition(()=>changeRow('anonymous_line',i))));
     box.append(button('改词',()=>editBookWords(i)));
    }
    wrap.append(box);
   }
   if(card.review!=null){
    const i=card.review,r=job.rows[i],options=r.foreign_review,issues=node('div','reviewIssues');
    wrap.dataset.foreignReview='';
    issues.setAttribute('role','group');issues.setAttribute('aria-label','待审差异 · 原稿第 '+(r.line+1)+' 行');
    const issue=(kind,entry,extra)=>{
     const line=ScrDelivery.issueLine(entry,()=>window.openForeignReview(i,kind));
     line.firstElementChild.setAttribute('aria-label',entry.label);
     if(extra)line.append(extra);
     issues.append(line);
    };
    const quick=(choice,label,timing)=>parent.canRestoreTrackMark?.()&&ScrDelivery.quickIssue(label,async control=>{
     control.disabled=true;
     try{if(!await saveForeignReview(i,choice))prompt(el('topnote').textContent)}
     finally{control.disabled=false}
    },timing);
    if(options.words){
     const actual=options.translation_diff?.slice(0,16)||[],source=options.source_diff?.slice(0,16)||[];
     const hasDiff=actual.length>0||source.length>0;
     const label=hasDiff?'字词差异':CueTools.recognitionLabel(r.reason)||'未找到对应转写';
     const entry={label,f:{kind:'改词',actual:options.translation,source:r.review_text??cueText(r),changes:[{actual,source}]}};
     if(hasDiff)entry.part=0;
     issue('words',entry,options.translation&&quick('retain','保留原文'));
    }
    if(options.timing_pending){
     const label='时间偏移';
     issue('timing',{label,f:{kind:label}},quick('align','对齐实录',options.timing.in+' – '+options.timing.out));
    }else if(options.unplaced)issue('locate',{label:'待定位',f:{kind:'待定位'}});
    wrap.append(issues);
   }
   if(upper){upper.classList.replace('marginComment','noteCardPrompt');wrap.append(upper)}
   for(const {target,row,line} of card.personal){
    const value=personalNotes[target];
    const b=button('',()=>parent.postMessage({type:'open-work-note',target,
     row:row&&{cue_id:row.cue_id,line:row.line,added:Boolean(row.added_id),cue_origins:row.cue_origins},
     lines:Number.isInteger(line)?[line]:[]},location.origin));
    b.className='noteCardWork';b.title='编辑工作备注';b.setAttribute('aria-label','编辑工作备注 · '+value);
    b.append(CueTools.workNoteIcon(),document.createTextNode(value));wrap.append(b);
   }
   if(!card.history?.length)return wrap;
   const group=node('details','noteHistory'),key=JSON.stringify([card.anchor,card.history.map(h=>h.change.targets)]);
   group.open=expandedHistory.has(key);
   group.append(node('summary','','编辑记录 · '+card.history.length+' 条'));
   group.ontoggle=()=>{if(!group.isConnected)return;if(group.open)expandedHistory.add(key);else expandedHistory.delete(key);positionNotes()};
   wrap.append(group);
   for(const {change,owner} of card.history){
    const edit=change.action==='line'&&owner&&!['merged','excluded'].includes(owner.status);
    const log=edit?button('',()=>owner.added_id?parent.editTranscriptDetails(owner.added_id):editBookWords(job.rows.indexOf(owner))):node('div');
    log.textContent=CueTools.trackComment(change);group.append(log);
    const index=job.track_comments.indexOf(change);
    if(index>=0&&parent.canRestoreTrackMark?.()){
     const remove=button('删除标记',()=>save('restore_track_mark',{comment:index}));
     remove.className='removeHistoryMark';remove.title='恢复这次编辑前的状态';group.append(remove);
    }
   }
   return wrap;
  }
  const fragment=document.createDocumentFragment(),listCells=new Map();
  for(const cell of el('pairs').querySelectorAll('.listAnnotations')){
   cell.replaceChildren();
   for(const line of cell.dataset.lines.split(' ').filter(Boolean))if(!listCells.has(+line))listCells.set(+line,cell);
  }
  for(const card of cards.sort((a,b)=>a.anchor-b.anchor||(a.item?.at??-Infinity)-(b.item?.at??-Infinity))){
   const element=renderCard(card);
   if(card.item?.manual)element.dataset.insertion=card.item.added.added_id;
   fragment.append(element);listCells.get(card.anchor)?.append(renderCard(card));
  }
  rail.replaceChildren(fragment);underlineSources(cards);positionNotes();
 }
 // Project card bindings onto the immutable manuscript. Offsets use Unicode code points.
 function underlineSources(cards){
  const byLine=new Map();
  for(const row of job.rows)for(const part of row.transcript_ink||[]){
   if(!byLine.has(part.line))byLine.set(part.line,[]);
   byLine.get(part.line).push({...part,kind:'transcript'});
  }
  const rowSpans=r=>r?.added_id?r.script_hits||[]:r?.spans||(r?[r]:[]);
  const full=line=>({line,a:0,b:[...(job.lines[line]||'')].length});
  function add(kind,spans){
   for(const {line,a,b} of spans){
    if(job.lines[line]==null||!Number.isInteger(a)||!Number.isInteger(b)||a<0||a>=b)continue;
    if(!byLine.has(line))byLine.set(line,[]);
    byLine.get(line).push({a,b,kind});
   }
  }
  for(const card of cards){
   for(const {target,row,line} of card.personal){
    add('work',personalRanges[target]|| (row?rowSpans(row):[full(line)]));
   }
   for(const {change} of card.history||[]){
    if(change.source_ranges){add('history',change.source_ranges.filter(s=>s.line===card.anchor));continue}
    // Older records only carry text and line numbers. Match inside that line only.
    const line=job.lines[card.anchor];
    for(const before of change.before||[]){
     if(!before)continue;
     const pos=line.indexOf(before);
     if(pos<0||line.indexOf(before,pos+1)>=0)continue;
     const a=[...line.slice(0,pos)].length;add('history',[{line:card.anchor,a,b:a+[...before].length}]);
    }
   }
  }
  const lines=[...text.querySelectorAll('.bookLine:not(.bookRole)'),...el('pairs').querySelectorAll('.sourceSlice')];
  for(const element of lines){
   const line=Number(element.dataset.bookLine??element.dataset.sourceLine),ranges=byLine.get(line)||[];
   const signature=JSON.stringify(ranges);
   if(element.dataset.ink===signature)continue;
   element.dataset.ink=signature;
   for(const span of element.querySelectorAll('.sourceInk'))span.replaceWith(...span.childNodes);
   if(!ranges.length)continue;
   const walker=document.createTreeWalker(element,NodeFilter.SHOW_TEXT),nodes=[];
   while(walker.nextNode())nodes.push(walker.currentNode);
   let offset=Number(element.dataset.start||0);
   for(const original of nodes){
    const chars=[...original.data],start=offset,end=offset+chars.length;offset=end;
    const hits=ranges.filter(s=>s.a<end&&s.b>start);
    if(!hits.length||original.parentElement.closest('.bookRole'))continue;
    const cuts=[...new Set([start,end,...hits.flatMap(s=>[Math.max(s.a,start),Math.min(s.b,end)])])].sort((a,b)=>a-b);
    const pieces=document.createDocumentFragment();
    for(let i=1;i<cuts.length;i++){
     const a=cuts[i-1],b=cuts[i],value=chars.slice(a-start,b-start).join('');
     const active=hits.filter(s=>s.a<=a&&s.b>=b);
     if(!active.length){pieces.append(document.createTextNode(value));continue}
     const kinds=new Set(active.filter(s=>s.kind!=='transcript'||s.spoken).map(s=>s.kind));
     const span=node('span','sourceInk '+[...kinds].join(' '),value);
     // Generated words paint at their source boundary without shifting DOM selection offsets.
     for(const side of ['before','after']){
      const added=active.map(s=>s[side]||'').join('');
      if(added)span.dataset[side]=added;
     }
     pieces.append(span);
    }
    original.replaceWith(pieces);
   }
  }
 }
 function focus(i,scroll=true){
  if(!embedded||!marks.has(i))return;
  dismissed=false;refresh();
  if(!choosing&&scroll&&!page.hidden&&el('centerFollow').getAttribute('aria-pressed')!=='false')centerMark(marks.get(i)[0],false);
 }
 function centerPlaying(i,running=false){
  centerMark(embedded?playbackMarks[0]:marks.get(i)?.[0],running);
 }
 function centerMark(mark,running){
  if(document.body.matches('.listTools,.locating'))return;
  CueTools.scrollFollowing(page,mark,running,embedded);
 }
 el('centerFollow').addEventListener('click',()=>{
  if(el('centerFollow').getAttribute('aria-pressed')==='true')centerPlaying(playing??rowIndex);
  else page.scrollTo({top:page.scrollTop,behavior:'instant'});
 });
 player.addEventListener('play',()=>{paper.querySelectorAll('.railSourceSelected').forEach(m=>m.classList.remove('railSourceSelected'));if(text.contains(document.activeElement))document.activeElement.blur();clear();if(el('centerFollow').getAttribute('aria-pressed')==='true')centerPlaying(playing??rowIndex,true)});
 function time(i){
  if(i===playing)return;
  for(const m of marks.get(playing)||[])m.classList.remove('bookAir');
  playing=i;
  for(const m of marks.get(i)||[])m.classList.add('bookAir');
  if(i!=null&&!player.paused&&el('centerFollow').getAttribute('aria-pressed')==='true')centerPlaying(i,true);
 }
 function fromTrack(i){
  clear();if(i!=null&&cue(i)){player.pause();focus(i)}
 }
 function wholeCuesSelected(){
  return !rangeMarks||[...picks].every(i=>marks.get(i).every(m=>rangeMarks.has(m)));
 }
 function command(action){
  const i=picks.size?[...picks][0]:rowIndex;
  if(action==='add'){
   if(selection)return save('book_add',selection);
   parent.document.getElementById('addSubtitle').click();return;
  }
  if(rangeMarks&&(!picks.size||!wholeCuesSelected())){prompt('请点选完整台词后编辑');return}
  if(dismissed||!cue(i)){prompt('请先选中原稿台词或已匹配字幕条');return}
  if(action==='delete'){
   const rows=picks.size?[...picks]:[i];return save('book_delete',{rows});
  }
  if(action==='split'){
   if(picks.size>1){prompt('请选中一句台词拆分');return}
   return CueTools.split(job.rows[i].review_text??cueText(job.rows[i]),undefined,c=>changeRow('split',i,null,c));
  }
  if(action==='merge'){
   const ordered=sourceOrder.filter(cue);
   const ids=picks.size>1?[...picks]:[ordered[ordered.indexOf(i)-1],i];
   if(ids.some(j=>!cue(j))){prompt('请选择相邻台词');return}
   return save('book_merge',{rows:ids});

  }
 }
 function readSelection(event){
  if(event.shiftKey||event.metaKey||event.ctrlKey)return;
  const sel=getSelection();if(!sel.rangeCount||sel.isCollapsed)return;
  const range=sel.getRangeAt(0);
  if(!text.contains(range.startContainer)||!text.contains(range.endContainer))return;
  const line=(range.startContainer.parentElement?.closest('.bookLine')||range.startContainer.closest?.('.bookLine'));
  dismissed=false;rangeMarks=null;paragraphCount=0;anchorPopup(range.cloneRange(),event.clientY,event.clientX);
   const overlaps=element=>{
    const part=document.createRange();part.selectNodeContents(element);
    return range.compareBoundaryPoints(Range.END_TO_START,part)<0&&range.compareBoundaryPoints(Range.START_TO_END,part)>0;
   };
  boundSelection=[...text.querySelectorAll('mark,.sourceInk')].some(overlaps);
  if(!line||!line.contains(range.endContainer)){
   selection=null;picks.clear();rangeMarks=new Set();
   // Boundary contact alone is not selected text. A merged cue can have
   // several marks on distant lines; only paint the fragments under the drag.
   for(const p of text.children)if(overlaps(p)&&p.textContent.trim())paragraphCount++;
   for(const [i,items] of marks)for(const m of items)if(overlaps(m)){rangeMarks.add(m);picks.add(i)}
   const ranges=[];
   for(const lineEl of text.querySelectorAll('.bookLine')){
    if(!overlaps(lineEl))continue;
    const part=document.createRange();part.selectNodeContents(lineEl);
    if(lineEl.contains(range.startContainer))part.setStart(range.startContainer,range.startOffset);
    if(lineEl.contains(range.endContainer))part.setEnd(range.endContainer,range.endOffset);
    const before=part.cloneRange();before.selectNodeContents(lineEl);before.setEnd(part.startContainer,part.startOffset);
    const quote=part.toString(),start=[...before.toString()].length;
    if(quote.trim())ranges.push({line:+lineEl.dataset.bookLine,start,end:start+[...quote].length,quote});
   }
   selectedExcerpt=ranges.length?{...ranges[0],ranges,quote:ranges.map(s=>s.quote).join('\n')}:null;
   if(selectedExcerpt){selection=selectedExcerpt;player.pause()}
   refresh();prompt('');return;
  }
  const before=range.cloneRange();before.selectNodeContents(line);before.setEnd(range.startContainer,range.startOffset);
  const quote=range.toString(),start=[...before.toString()].length;
  if(quote.trim()){player.pause();selection={line:+line.dataset.bookLine,start,end:start+[...quote].length,quote};selectedExcerpt=selection;picks.clear();refresh();prompt('')}
 }
 text.addEventListener('mousedown',e=>{
  if((e.shiftKey||e.metaKey||e.ctrlKey)&&e.target.closest('p')?.querySelector('mark'))e.preventDefault();
 });
 // Plain manuscript text and the page margin share the same dismissal gesture.
 if(embedded){
  const interactive='button,a,label,input,textarea,select,summary,dialog,[role=button],[role=slider],[tabindex],mark,.pair,#bookContext,[data-part],.rangeLane,.screen #stage';
  const listeners=new AbortController();
  for(const doc of [document,parent.document]){
   let down=null;
   doc.addEventListener('pointerdown',e=>{down=e.isPrimary&&e.button===0?[e.clientX,e.clientY]:null},{capture:true,signal:listeners.signal});
   doc.addEventListener('click',e=>{
    if(!down||!e.detail||Math.hypot(e.clientX-down[0],e.clientY-down[1])>4||e.target.closest(interactive))return;
    if(text.contains(e.target)&&e.detail>1)return;
    if(!document.body.classList.contains('listTools')&&!page.hidden&&!dismissed)clear();
   },{signal:listeners.signal});
  }
  window.addEventListener('pagehide',()=>listeners.abort(),{once:true});
 }
 function caretAt(x,y){
  const column=text.getBoundingClientRect(),bounds=page.getBoundingClientRect();
  x=Math.max(column.left+1,Math.min(column.right-1,x));
  y=Math.max(bounds.top+1,Math.min(bounds.bottom-1,y));
  const point=document.caretPositionFromPoint?.(x,y);
  if(point&&text.contains(point.offsetNode))return [point.offsetNode,point.offset];
  const caret=document.caretRangeFromPoint?.(x,y);
  if(caret&&text.contains(caret.startContainer))return [caret.startContainer,caret.startOffset];
 }
 text.addEventListener('pointerdown',e=>{
  dragStart=null;
  if(e.button!==0||e.shiftKey||e.ctrlKey||e.metaKey)return;
  if(e.pointerType==='mouse')dragStart={id:e.pointerId,x:e.clientX,y:e.clientY,caret:caretAt(e.clientX,e.clientY)};
 });
 document.addEventListener('pointerup',e=>{
  const start=dragStart;dragStart=null;
  if(start?.id===e.pointerId&&start.caret&&Math.hypot(e.clientX-start.x,e.clientY-start.y)>3){
   const end=caretAt(e.clientX,e.clientY);
   if(end)getSelection().setBaseAndExtent(...start.caret,...end);
  }
  if(start||text.contains(e.target))readSelection(e);
 });
 document.addEventListener('pointercancel',()=>{dragStart=null});
 text.onkeyup=readSelection;
 document.addEventListener('keydown',e=>{if(e.key==='Escape'&&!sorter.open){if(!context.hidden)clear();parent.exitCandidate?.()}});
 function clearFind(){
  window.CSS?.highlights?.delete('manuscript-find');
  document.querySelector('.sourceFindLine')?.classList.remove('sourceFindLine');
 }
 function jumpToMatch(n,at,length){
  const line=text.querySelector('[data-book-line="'+n+'"]');
  if(!line||saving||savingFields)return;
  const nodes=document.createTreeWalker(line,NodeFilter.SHOW_TEXT),range=document.createRange();
  let pos=0,started=false;
  while(nodes.nextNode()){
   const node=nodes.currentNode,end=pos+node.length;
   if(!started&&at<end){range.setStart(node,at-pos);started=true}
   if(started&&at+length<=end){range.setEnd(node,at+length-pos);break}
   pos=end;
  }
  if(!started||range.collapsed)return;
  player.pause();
  const mark=[...line.querySelectorAll('mark')].find(m=>range.intersectsNode(m));
  const headingMark=job.role_headings?.[n]?line.nextElementSibling?.querySelector('mark'):null;
  const target=mark||headingMark,i=target?Number(target.dataset.cue):job.rows.findIndex(r=>r.line===n);
  if(i>=0&&cue(i)){choosing=true;try{openCue(i)}finally{choosing=false}}
  if(document.body.classList.contains('listTools')){
   const pair=rowNodes.get(i);
   if(pair){if(pair.hidden){filterMode='all';refreshFilters()}pair.classList.add('sourceFindLine');pair.scrollIntoView({block:'center'});return}
   el('bookList').click();
  }
  if(window.CSS?.highlights)CSS.highlights.set('manuscript-find',new Highlight(range));
  else line.classList.add('sourceFindLine');
  const rect=range.getBoundingClientRect(),bounds=page.getBoundingClientRect();
  page.scrollTop+=rect.top+rect.height/2-bounds.top-bounds.height/2;
 }
 async function keepPosition(write){
  const top=page.scrollTop;
  choosing=true;
  try{return await write()}finally{page.scrollTop=top;choosing=false}
 }
 return {roleBadge,render,renderMargin,focus,time,fromTrack,command,noteForSelection,keepPosition,clearFind,jumpToMatch};
})();
window.manuscriptCommand=manuscript.command;
window.refreshSourceWorkflow=()=>{if(embedded&&job?.rows)manuscript.renderMargin()};
window.manuscriptTrack=i=>manuscript.fromTrack(i);

window.clearManuscriptFind=manuscript.clearFind;
window.jumpToManuscriptMatch=manuscript.jumpToMatch;

window.highlightRailSource=(row,hint=false)=>{
 const root=document.getElementById('bookPaper');
 root.querySelectorAll('.railSourceSelected').forEach(m=>m.classList.remove('railSourceSelected'));
 const key=CSS.escape(String(row.added_id??row.source));
 const body=row.added_id?'[data-added-id="'+key+'"]':'[data-cue="'+key+'"]';
 let hits=root.querySelectorAll(hint?'[data-hint-owner="'+key+'"]':body);
 if(!hits.length&&hint)hits=root.querySelectorAll(body);
 for(const mark of hits)mark.classList.add('railSourceSelected');
 hits[0]?.scrollIntoView({block:'nearest',inline:'nearest'});
};
window.focusAddedDialogue=id=>window.highlightRailSource({added_id:id});
document.getElementById('manuscript').addEventListener('pointerdown',()=>document.querySelectorAll('.railSourceSelected').forEach(m=>m.classList.remove('railSourceSelected')));
