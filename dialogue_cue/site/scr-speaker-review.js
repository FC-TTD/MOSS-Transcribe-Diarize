window.scrSpeakerReview=(form,row,{url,request,reload})=>{
 if(!row.speaker_group)return;
 const dialog=form.closest('dialog');
 const node=(tag,text)=>{const element=document.createElement(tag);if(text)element.textContent=text;return element};
 const status=node('p');status.setAttribute('role','status');
 const button=(label,action)=>{const control=node('button',label);control.type='button';control.onclick=action;return control};
 const section=node('details');section.className='speakerReview';
 const content=node('div');section.append(node('summary','智能分析'),content,status);form.append(section);
 let groups=[],revision,source,loaded=false;
 async function persist(change,control){
  control.disabled=true;status.textContent='正在保存角色…';
  try{
   await request(url+'/speaker-review',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({from:source.id,revision,...change})});
   dialog.close();await reload();
  }catch(error){status.textContent=error.message;control.disabled=false}
 }
 function picker(group){
  const panel=node('fieldset'),select=node('select'),player=node('div');
  panel.append(node('legend',group.task),select,player);
  select.setAttribute('aria-label',group.task+'证据片段');
  for(const cue of group.cues)select.add(new Option([cue.start+' – '+cue.end,cue.text].filter(Boolean).join(' · '),cue.id));
  if(group===source&&group.cues.some(cue=>cue.id===row.cue_id))select.value=row.cue_id;
  let media=null,watched=null;
  function stop(){
   watched=null;
   if(media){media.pause();media.removeAttribute('src');media.load();media=null}
   player.replaceChildren();updateConfirmation();
  }
  select.onchange=stop;
  const play=button(group.kind==='video'?'查看片段':'回听原声',async()=>{
   for(const peer of players)peer.pause();
   stop();
   const current=node(group.kind==='video'?'video':'audio');
   media=current;current.controls=true;current.preload='none';current.playsInline=true;
   const mode=group.kind==='video'?'video':'audio',id=select.value;
   current.src='./api/jobs/'+group.job+'/speaker-review/clip/'+id+'?mode='+mode;
   current.addEventListener('ended',()=>{if(current===media){watched={id,mode};updateConfirmation()}});
   current.addEventListener('error',()=>{if(current===media)status.textContent='证据片段暂不可播放，请重试'});
   player.append(current);status.textContent='正在加载证据片段…';
   try{await current.play();if(current===media)status.textContent=''}
   catch(error){if(current===media)status.textContent='证据片段未能播放，请重试'}
  });
  panel.insertBefore(play,player);
  const cleanup=()=>stop();
  dialog.addEventListener('close',cleanup,{once:true});
  return {panel,stop,pause:()=>media?.pause(),proof:()=>watched,dispose(){
   dialog.removeEventListener('close',cleanup);stop();panel.remove()
  }};
 }
 const players=[];
 let authorized=null,confirm=null;
 function updateConfirmation(){
  if(confirm)confirm.disabled=!(authorized?.checked&&players.length===2&&players.every(item=>item.proof()));
 }
 function display(){
  content.replaceChildren();
  const suggestion=row.video_hint;
  if(suggestion?.name)content.append(node('p',suggestion.name+(suggestion.reason?' · '+suggestion.reason:'')));
  const name=node('input');name.setAttribute('aria-label','本组角色姓名');name.maxLength=64;name.value=source.name;
  const tools=node('div'),nameGroup=button('确认本组姓名',()=>persist({action:'name',name:name.value},nameGroup));
  nameGroup.disabled=!source.editable;
  name.onkeydown=event=>{if(event.key==='Enter'){event.preventDefault();nameGroup.click()}};
  tools.append(name,nameGroup);
  content.append(node('p',(source.name||'待确认')+' · '+source.total+' 句 · '+source.retained+' 句有人工设置'),tools);
  if(source.associated.length){
   const names=[...new Set(groups.filter(group=>source.associated.includes(group.id)).map(group=>group.task))];
   content.append(node('p','已关联至 '+names.join('、')));
  }
  const targets=groups.filter(group=>group.job!==source.job&&group.editable&&group.cues.length&&group.kind
   &&!source.associated.includes(group.id)&&(!source.name||!group.name||source.name===group.name));
  if(!source.editable||!source.cues.length||!source.kind||!targets.length)return;
  const selector=node('select'),review=node('div');
  selector.setAttribute('aria-label','跨集复核分组');selector.add(new Option('选择另一集的分组',''));
  const counts=new Map();
  for(const group of targets){
   const count=(counts.get(group.job)||0)+1;counts.set(group.job,count);
   selector.add(new Option(group.task+' · '+(group.name||'待确认分组 '+count),group.id));
  }
  selector.onchange=()=>{
   for(const picker of players.splice(0))picker.dispose();
   authorized=null;confirm=null;review.replaceChildren();
   const target=targets.find(group=>group.id===selector.value);if(!target)return;
   players.push(picker(source),picker(target));
   const pair=node('div');pair.className='speakerProofPair';pair.append(...players.map(item=>item.panel));
   authorized=node('input');authorized.type='checkbox';authorized.onchange=updateConfirmation;
   const label=node('label');label.className='speakerProofCheck';label.append(authorized,'两段证据已核对，确认为同一角色');
   confirm=button('确认跨集关联',()=>persist({action:'link',to:target.id,confirmed:true,
     checked:players.map(item=>item.proof())},confirm));
   review.append(pair,label,confirm);updateConfirmation();
  };
  content.append(node('h3','跨集复核'),selector,review);
  if(!source.name)content.append(node('p','确认本组姓名后可关联另一集。'));
 }
 section.ontoggle=async()=>{
  if(!section.open){for(const player of players)player.pause();return}
  if(loaded)return;
  status.textContent='正在读取说话人分组…';
  try{
   const response=await (await request(url+'/speaker-review')).json();
   if(!dialog.open)return;
   groups=response.groups;revision=response.revision;source=groups.find(group=>group.id===row.speaker_group);
   if(!source)throw Error('本句所属分组已更新，请重新打开台词');
   status.textContent='';display();loaded=true;
  }catch(error){status.textContent=error.message}
 };
};
