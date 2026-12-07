async function castRequest(path, options) {
  const reply = await fetch(path, options);
  const result = await reply.json().catch(() => ({}));
  if (!reply.ok) throw new Error(result.detail || '选角资料暂不可用');
  return result;
}

window.scrCast = (() => {
const el = id => document.getElementById(id);
if (!el('castDesk')) return null;
const option = (label,value) => new Option(label,value);
const post = body => ({method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
function empty(text) {
  const paragraph=document.createElement('p');
  paragraph.className='muted';
  paragraph.textContent=text;
  return paragraph;
}
function itemButton(text,selected,action) {
  const button=document.createElement('button');
  button.type='button';
  button.className='row';
  button.textContent=text;
  button.setAttribute('aria-pressed',String(selected));
  button.onclick=action;
  return button;
}
const castDesk = el('castDesk');
const castForm = el('castForm');
const castFields = castForm.elements;
let castingDesk = null, castOpening=0, castGroup='role';

function castEndpoint(job, extension='') {
  return './api/jobs/' + job + '/cast' + extension;
}
function castUUID() {
  if (crypto.randomUUID) return crypto.randomUUID();
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 15) | 64;
  bytes[8] = (bytes[8] & 63) | 128;
  const hex = Array.from(bytes, value=>value.toString(16).padStart(2,'0')).join('');
  return [hex.slice(0,8),hex.slice(8,12),hex.slice(12,16),hex.slice(16,20),hex.slice(20)].join('-');
}
function blankCast() {
  return {role:'',actor:'',credit:'',scene:'',cues:[],casting:'备选',planned:'',recording:'待排期',take_version:null};
}
function roleLineCounts(desk) {
  const totals=new Map();
  for(const cue of Object.values(desk.cues)){
    if(cue.role)totals.set(cue.role,(totals.get(cue.role)||0)+(cue.cast_only?0:1));
  }
  return totals;
}
function roleOrder(desk,includeExcluded=false,totals=roleLineCounts(desk)) {
  return [...totals.keys()].filter(role=>includeExcluded||!desk.state.excluded_roles?.includes(role)).sort((a,b)=>totals.get(b)-totals.get(a)||a.localeCompare(b,'zh-CN'));
}
el('castActorChoices').onchange=event=>{
  if(!event.target.value)return;
  castFields.actor.value=event.target.value;
  event.target.value='';
  castFields.actor.dispatchEvent(new Event('input',{bubbles:true}));
  castFields.actor.focus();
};
function selectionOptions(desk, draft) {
  const cues = Object.entries(desk.cues);
  const roles = roleOrder(desk);
  if (draft.role && !roles.includes(draft.role)) roles.push(draft.role);
  castFields.role.replaceChildren(option('其他角色', ''), ...roles.map(role=>option(role,role)));
  castFields.role.value = draft.role;
  castFields.cues.replaceChildren(...cues.filter(([id,cue])=>draft.cues.includes(id)||(!cue.cast_only&&(!draft.role||cue.role===draft.role)))
    .map(([id,cue])=>new Option([cue.scene,cue.text].filter(Boolean).join(' · '),id,false,draft.cues.includes(id))));
}
function writeCastForm(desk, id, base, value) {
  desk.draft = {id,base,value};desk.castingTouched=false;
  selectionOptions(desk,value);
  for (const key of ['actor','credit','casting','planned','recording']) castFields[key].value=(key==='casting'&&value[key]==='拟约'?'初定':value[key]);
  castFields.schedule_note.value=value.schedule_note||'';
  const locked = base && ['部分完成','完成'].includes(base.recording);
  const picker=el('castActorChoices');
  const actors=[...new Set(Object.values(desk.state.rows).map(row=>row.actor?.trim()).filter(Boolean))].sort((a,b)=>a.localeCompare(b,'zh-CN'));
  picker.replaceChildren(option('选择已有演员',''),...actors.map(name=>option(name,name)));
  picker.disabled=Boolean(locked)||!actors.length;
  for (const key of ['actor','role','cues']) castFields[key].disabled=Boolean(locked);
  for(const opt of castFields.recording.options){
    opt.disabled=locked?!['部分完成','完成'].includes(opt.value):
      !base?.take_version&&!desk.adopted&&['录制中','部分完成','完成','待补录'].includes(opt.value);
  }
}
function collectCast(desk) {
  const data = Object.fromEntries(['role','actor','credit','casting','planned','recording'].map(key=>[key,castFields[key].value]));
  if(desk.draft.base?.casting==='拟约'&&data.casting==='初定'&&!desk.castingTouched)data.casting='拟约';
  data.cues = Array.from(castFields.cues.selectedOptions, opt=>opt.value).sort();
  const prior=desk.draft.base;
  const scenes=new Set(data.cues.map(id=>desk.cues[id]?.scene).filter(Boolean));
  data.scene=prior&&prior.role===data.role&&JSON.stringify([...prior.cues].sort())===JSON.stringify(data.cues)
    ? prior.scene : scenes.size===1?[...scenes][0]:'';
  if(castFields.schedule_note.value.trim())data.schedule_note=castFields.schedule_note.value.trim();
  data.take_version = ['录制中','部分完成','完成','待补录'].includes(data.recording)
    ? desk.draft.base?.take_version ?? desk.adopted : null;
  return data;
}
function hasLocalCastChanges(desk) {
  const {value,base} = desk.draft || {};
  return Boolean(value?.actor && (!base || Object.keys({...base,...value}).some(key=>JSON.stringify(value[key])!==JSON.stringify(base[key]))));
}
function addBatchBindingAction(dialog,openBatch){
  const title=dialog.querySelector('h2'),header=document.createElement('header'),button=document.createElement('button');
  header.className='castBatchHeader';
  button.className='castBatchAction';
  button.type='button';
  button.textContent='批量绑定';
  button.onclick=openBatch;
  title.replaceWith(header);
  header.append(title,button);
}
function editBindings(desk,entries,field){
  function choose([id,row]){
    if(!openCastEditor(desk,id||castUUID(),id?row:null,row))return;
    const input=castFields[field==='count'?'cues':field];
    if(input){const more=input.closest('details');if(more)more.open=true;input.focus({preventScroll:true});}
  }
  if(entries.length===1)return choose(entries[0]);
  const dialog=CueTools.modal('选择要编辑的绑定');
  dialog.setAttribute('aria-label','选择要编辑的绑定');
  dialog.classList.add('bindingChooser','annotationDialog');
  addBatchBindingAction(dialog,()=>pickCastPairs(desk));
  const list=document.createElement('div');list.className='bindingOptions';
  for(const entry of entries){
    const row=entry[1],button=itemButton('',false,()=>{dialog.close();choose(entry)});
    const name=document.createElement('strong'),detail=document.createElement('span');
    name.textContent=row.actor||'未绑定演员';
    detail.textContent=[row.role||'其他角色',castLabel(row.casting),row.planned?.replace('T',' ')||'待排期',row.scene].filter(Boolean).join(' · ');
    button.append(name,detail);list.append(button);
  }
  const actions=document.createElement('footer');actions.className='modalActions';
  actions.append(itemButton('取消',false,()=>dialog.close()));dialog.append(list,actions);
  dialog.onclose=()=>dialog.remove();document.body.append(dialog);dialog.showModal();
}
function castLabel(value){return value==='已确认'?'确定':value==='拟约'?'初定':value||'待选角';}
function pickCastPairs(desk,role='',actor='',onSaved=()=>drawCasting(desk)){
  if(desk.saving||desk.role==='reader')return;
  const dialog=CueTools.modal('批量绑定');dialog.classList.add('castPairDialog');
  dialog.onclose=()=>dialog.remove();
  const lists=document.createElement('div');lists.className='castPairLists';dialog.append(lists);
  const status=document.createElement('output'),actions=document.createElement('footer');
  const cancel=itemButton('取消',false,()=>dialog.close());
  const save=itemButton('保存绑定',false,submit);save.classList.add('primary');
  const totals=roleLineCounts(desk);
  const roles=new Set(role&&!desk.state.excluded_roles?.includes(role)?[role]:[]),actors=new Set(actor?[actor]:[]);
  const existing=new Map();
  for(const row of Object.values(desk.state.rows)){
    if(desk.state.excluded_roles?.includes(row.role))continue;
    if(!existing.has(row.actor))existing.set(row.actor,new Set());
    existing.get(row.actor).add(row.role);
    if(actor&&row.actor===actor&&row.role&&row.casting==='已确认')roles.add(row.role);
  }
  function pairs(){
    const result=[];
    for(const r of roles)for(const a of actors)if(!existing.get(a)?.has(r))result.push({...blankCast(),role:r,actor:a,credit:a});
    return result;
  }
  function refresh(){
    const count=pairs().length;
    if(!roles.size||!actors.size)status.textContent='请选择角色和配音演员';
    else if(count)status.textContent='新增 '+count+' 项备选绑定';
    else status.textContent='所选关系均已绑定 · '+[...roles].join('、');
    save.disabled=!count;
  }
  function pane(title,options,selected,allowNew){
    const section=document.createElement('section'),heading=document.createElement('strong'),input=document.createElement('input'),body=document.createElement('div');
    heading.textContent=title;input.placeholder=allowNew?'搜索或输入新演员':'搜索角色';input.autocomplete='off';
    section.append(heading,input,body);lists.append(section);
    function draw(){
      const query=input.value.trim();body.replaceChildren();
      const choices=options.filter(name=>name.includes(query));
      if(allowNew&&query&&!options.includes(query))choices.unshift(query);
      for(const name of choices){
        const label=document.createElement('label'),check=document.createElement('input');
        check.type='checkbox';check.checked=selected.has(name);
        const caption=document.createElement('span');
        caption.textContent=name;
        if(!allowNew){
          const count=document.createElement('span');
          count.className='castLineCount';
          count.textContent=`（${totals.get(name)??0} 句）`;
          caption.append(document.createElement('wbr'),count);
        }
        label.append(check,caption);body.append(label);
        check.onchange=()=>{if(check.checked){selected.add(name);if(!options.includes(name))options.push(name)}else selected.delete(name);refresh()};
      }
    }
    input.oninput=draw;draw();
  }
  pane('角色',[...new Set([...roles,...roleOrder(desk,false,totals)])],roles,false);pane('配音演员',[...new Set([...actors,...existing.keys()])].filter(Boolean),actors,true);
  dialog.oncancel=event=>{if(lists.inert)event.preventDefault()};
  async function submit(){
    const changes=pairs().map(value=>({id:castUUID(),base:null,value}));
    if(!changes.length)return;
    save.disabled=true;lists.inert=true;cancel.disabled=true;
    try{
      const result=await castRequest(castEndpoint(desk.job),post({changes}));
      desk.state=result.state;
      if(result.conflicts.length)throw Error('绑定已更新，请重新核对');
      dialog.close();
      onSaved(result.state);
    }catch(error){status.textContent=error.message;save.disabled=false}
    finally{lists.inert=false;cancel.disabled=false}
  }
  actions.append(cancel,save);dialog.append(status,actions);refresh();dialog.showModal();
}
const roleExclusions=document.createElement('button');
roleExclusions.id='castRoleExclusions';
roleExclusions.type='button';
roleExclusions.textContent='排除名称';
roleExclusions.setAttribute('aria-haspopup','dialog');
roleExclusions.onclick=()=>{
  const desk=castingDesk;
  if(!desk||desk.saving)return;
  const dialog=CueTools.modal('排除原文名称');
  dialog.classList.add('paperEditDialog');
  const list=document.createElement('div');list.className='captionActorOptions';
  const tip=empty('勾选不参与选角、排期和配音署名的名称。取消勾选可恢复。');
  const excluded=desk.state.excluded_roles||[];
  const names=new Set([...roleOrder(desk,true),...Object.values(desk.state.rows).map(row=>row.role),...excluded]);
  for(const name of names){
    if(!name)continue;
    const label=document.createElement('label'),input=document.createElement('input');
    input.type='checkbox';input.value=name;input.checked=excluded.includes(name);
    label.append(input,name);list.append(label);
  }
  const status=document.createElement('output');status.setAttribute('role','status');
  const footer=document.createElement('footer');footer.className='modalActions';
  const cancel=document.createElement('button'),save=document.createElement('button');
  cancel.textContent='取消';cancel.onclick=()=>dialog.close();
  save.textContent='保存';save.className='primary';
  save.onclick=async()=>{
    save.disabled=true;
    try{
      const roles=[...list.querySelectorAll('input:checked')].map(input=>input.value);
      const result=await castRequest(castEndpoint(desk.job),post({excluded_roles:roles,revision:desk.state.revision}));
      desk.state=result.state;
      if(roles.includes(desk.filterRole))desk.filterRole='';
      drawCasting(desk);
      const audition=el('auditionRole'),current=audition.value;
      audition.replaceChildren(...roleOrder(desk).map(role=>option(role,role)));
      if([...audition.options].some(opt=>opt.value===current))audition.value=current;
      if(el('castLuna').open)loadAudition();
      dialog.close();
    }catch(error){status.textContent=error.message;save.disabled=false}
  };
  footer.append(cancel,save);dialog.append(tip,list,status,footer);dialog.showModal();
};
function drawCasting(desk) {
  function install(table){
    const scroller=el('castRows'),top=scroller.scrollTop,left=scroller.scrollLeft;
    scroller.replaceChildren(table);scroller.scrollTop=top;scroller.scrollLeft=left;
  }
  function editable(cell,entries,field){
    if(desk.role==='reader')return;
    const button=itemButton('',false,()=>editBindings(desk,entries,field));
    button.append(...cell.childNodes);if(!button.textContent)button.textContent='—';cell.append(button);
  }
  const axis=desk.group||'role';
  const labels={role:'角色',actor:'演员',planned:'录音时间',scene:'场次',casting:'选角状态',recording:'录制状态'};
  const roleCues=new Map();
  for(const [id,cue] of Object.entries(desk.cues)){
    if(desk.state.excluded_roles?.includes(cue.role))continue;
    if(!roleCues.has(cue.role))roleCues.set(cue.role,[]);
    if(!cue.cast_only)roleCues.get(cue.role).push(id);
  }
  const bindings=Object.entries(desk.state.rows).filter(([,row])=>!desk.state.excluded_roles?.includes(row.role));
  const assigned=new Set(bindings.map(([,row])=>row.role));
  for(const role of roleCues.keys())if(!assigned.has(role))bindings.push([null,{...blankCast(),role,casting:''}]);
  const groups=new Map();
  for(const [id,row] of bindings){
    if(desk.filterRole&&(row.role||'其他角色')!==desk.filterRole)continue;
    const range=row.cues.length?row.cues:(roleCues.get(row.role)||[]).filter(id=>!row.scene||desk.cues[id].scene===row.scene);
    const name=axis==='casting'?castLabel(row.casting):axis==='count'?String(range.length):row[axis]||({role:'其他角色',actor:'未绑定演员',planned:'待排期'}[axis]||'未填写');
    if(!groups.has(name))groups.set(name,{entries:[],cues:new Set()});
    const group=groups.get(name);
    group.entries.push([id,row]);
    for(const cue of range)group.cues.add(cue);
  }
  const workload=group=>[...new Set(group.entries.map(([,r])=>r.role))].reduce((sum,r)=>sum+(roleCues.get(r)?.length||0),0);
  const stateRank=value=>({'初定':0,'备选':1,'确定':2}[value]??3);
  const sortedGroups=[...groups].sort(([a,ga],[b,gb])=>(axis==='actor'?((a==='未绑定演员')-(b==='未绑定演员')||workload(gb)-workload(ga)):axis==='role'?(roleCues.get(b)?.length||0)-(roleCues.get(a)?.length||0):axis==='count'?Number(b)-Number(a):axis==='casting'?stateRank(a)-stateRank(b):0)||a.localeCompare(b,'zh-CN'));
  if(axis==='role')for(const [,group] of sortedGroups)group.entries.sort(([,a],[,b])=>(b.casting==='已确认')-(a.casting==='已确认')||stateRank(castLabel(a.casting))-stateRank(castLabel(b.casting)));
  desk.visibleBindings=sortedGroups.flatMap(([,group])=>group.entries).filter(([id])=>id);
  const table=document.createElement('table');table.className='castMatrix';table.dataset.axis=axis;
  const head=table.createTHead().insertRow();
  function heading(tr,title,scope){const th=document.createElement('th');th.scope=scope;th.textContent=title;tr.append(th);if(scope==='col'&&title==='角色'){const filter=scrSourceTable.roleFilter(th,[...new Set([...roleOrder(desk),...bindings.map(([,r])=>r.role||'其他角色')])]);filter.value=desk.filterRole||'';filter.parentElement.dataset.active=String(!!filter.value);filter.onchange=()=>{desk.filterRole=filter.value;drawCasting(desk);
      if([...el('auditionRole').options].some(opt=>opt.value===desk.filterRole)){el('auditionRole').value=desk.filterRole;if(el('castLuna').open)loadAudition()}
    }
    if(desk.role!=='reader')th.append(roleExclusions);
  }}
  heading(head,labels[axis]||'台词句数','col');
  if(axis==='planned'){
    for(const label of ['角色','演员','备注'])heading(head,label,'col');
    const body=table.createTBody();
    for(const [slot,group] of sortedGroups.sort(([a],[b])=>(a==='待排期')-(b==='待排期')||a.localeCompare(b))){
      const byActor=new Map();
      for(const entry of group.entries){
        const actor=entry[1].actor||'未绑定演员';
        if(!byActor.has(actor))byActor.set(actor,[]);
        byActor.get(actor).push(entry);
      }
      let first=true;
      for(const [actor,entries] of byActor){
        const tr=body.insertRow();
        if(first){
          const stamp=new Date(slot);
          heading(tr,slot,'rowgroup');
          const cell=tr.cells[0];cell.rowSpan=byActor.size;
          if(slot.includes('T')&&!Number.isNaN(stamp.valueOf())){
            const date=document.createElement('time');date.dateTime=slot;date.title=slot.slice(0,10);
            date.textContent=stamp.toLocaleDateString('zh-CN',{month:'long',day:'numeric'});
            const weekday=document.createElement('small');weekday.textContent=stamp.toLocaleDateString('zh-CN',{weekday:'long'});
            cell.replaceChildren(date,weekday,document.createTextNode(slot.slice(11,16)+' 起'));
          }
          editable(cell,group.entries,'planned');first=false;
        }
        const roles=tr.insertCell();
        for(const [id,row] of entries){
          const edit=itemButton(row.role||'其他角色',false,()=>openCastEditor(desk,id||castUUID(),id?row:null,row));
          edit.disabled=desk.role==='reader';edit.title=[row.casting,row.recording].filter(Boolean).join(' · ');roles.append(edit);
        }
        tr.insertCell().textContent=actor;editable(tr.lastChild,entries,'actor');
        tr.insertCell().textContent=[...new Set(entries.map(([,row])=>[row.scene,row.schedule_note].filter(Boolean).join(' · ')).filter(Boolean))].join('；');editable(tr.lastChild,entries,'schedule_note');
      }
    }
    install(table);return;
  }
  if(axis==='role'){
    for(const title of ['配音演员','句数','录音时间'])heading(head,title,'col');
    const body=table.createTBody();
    for(const [role,group] of sortedGroups){
      const entries=group.entries;
      entries.forEach((entry,index)=>{
        const row=entry[1],tr=body.insertRow();
        if(!index){heading(tr,role,'rowgroup');const name=tr.cells[0];name.rowSpan=entries.length;name.title=role;editable(name,entries,'role');if(name.firstElementChild)CueTools.colorBadge(name.firstElementChild,role,desk)}
        const cell=tr.insertCell(),name=document.createElement(row.casting==='已确认'?'strong':'span');
        name.textContent=row.actor||'未绑定演员';cell.append(name);
        if(row.actor){const status=document.createElement('small');status.className='actorDecision';status.dataset.castStatus=castLabel(row.casting);status.textContent=castLabel(row.casting);cell.append(status)}
        editable(cell,[entry],'actor');
        if(!index&&row.role&&desk.role!=='reader'){const add=itemButton('＋',false,()=>pickCastPairs(desk,row.role));add.setAttribute('aria-label','为'+row.role+'绑定演员');cell.append(add)}
        if(!index){const count=tr.insertCell();count.rowSpan=entries.length;const cues=roleCues.get(role)||[];count.textContent=cues.length+' 句';
          if(desk.role==='reader'&&cues.length){const jump=itemButton(count.textContent,false,()=>desk.focusCue?.(cues[0]));count.replaceChildren(jump)}
          else editable(count,entries,'count')}
        const planned=tr.insertCell();planned.textContent=row.planned.replace('T',' ')||'—';editable(planned,[entry],'planned');
      });
    }
    install(table);return;
  }
  const fields=['role','actor','casting','count','planned'].filter(key=>key!==axis);
  for(const field of fields)heading(head,field==='actor'?'配音演员':labels[field]||'台词句数','col');
  const body=table.createTBody();
  for(const [name,group] of sortedGroups){
    const tr=body.insertRow();
    heading(tr,name.replace(/(\d)T(?=\d)/,'$1 '),'row');
    editable(tr.cells[0],group.entries,axis);if(axis==='casting')tr.cells[0].dataset.castStatus=name;
    for(const field of fields){
      const td=tr.insertCell();
      if(field==='count'){
        const cues=[...group.cues];
        const jump=itemButton(cues.length+' 句',false,()=>desk.role==='reader'?desk.focusCue?.(cues[0]):editBindings(desk,group.entries,'count'));
        jump.disabled=desk.role==='reader'&&!cues.length;td.append(jump);continue;
      }
      for(const [id,row] of group.entries){
        if(field==='role'&&axis==='actor'&&!row.role)continue;
        const value=field==='casting'?castLabel(row.casting):row[field]||(field==='actor'?'未绑定演员':'—');
        const edit=itemButton(value.replace(/(\d)T(?=\d)/,'$1 '),false,()=>editBindings(desk,[[id,row]],field));
        if(field==='role'&&row.role)CueTools.colorBadge(edit,row.role,desk);
        edit.disabled=desk.role==='reader';if(field==='casting')edit.dataset.castStatus=value;td.append(edit);
      }
    if(field==='role'&&axis==='actor'&&group.entries[0][1].actor&&desk.role!=='reader'){
      const editRoles=itemButton('✎',false,()=>pickCastPairs(desk,'',name));
      editRoles.classList.add('castRoleEdit');
      editRoles.title='编辑兼配角色';
      editRoles.setAttribute('aria-label','编辑'+name+'的兼配角色');td.prepend(editRoles);
    }
    }
  }
  install(table);
}
function openCastEditor(desk,id,base,value,restore=false) {
  if(desk.saving)return;
  const dialog=CueTools.modal(base?'编辑绑定':'新增绑定');dialog.classList.add('bindingDialog');
  addBatchBindingAction(dialog,()=>pickCastPairs(desk,castFields.role.value,castFields.actor.value.trim()));
  const trigger=document.activeElement;
  dialog.oncancel=e=>{if(desk.saving)e.preventDefault()};
  dialog.onclose=()=>{
    clearTimeout(desk.timer);desk.draft=null;
    try{localStorage.removeItem(desk.storageKey)}catch{}
    el('castConflicts').replaceChildren();el('castStatus').textContent=dialog.returnValue==='saved'?'已同步':'';
    castForm.hidden=true;castDesk.insertBefore(castForm,el('castLuna'));castDesk.insertBefore(el('castStatus'),el('castRows'));castDesk.append(el('castConflicts'));dialog.remove();
    if(trigger?.isConnected)trigger.focus({preventScroll:true});
    if(dialog.nextBinding){const row=desk.state.rows[dialog.nextBinding];if(row)openCastEditor(desk,dialog.nextBinding,row,row)}
  };
  dialog.append(castForm,el('castStatus'),el('castConflicts'));castForm.hidden=false;writeCastForm(desk,id,base,value);dialog.showModal();
  el('castStatus').textContent=base&&['完成','部分完成'].includes(base.recording)?'已录台词的角色和演员已锁定。补录可新增绑定。':'';
  const ids=desk.visibleBindings||[],position=ids.findIndex(entry=>entry[0]===id);
  for(const [control,step] of [['prevCastRow',-1],['nextCastRow',1]]){
    const button=el(control),next=ids[position+step];button.hidden=!base;button.disabled=position<0||!next;
    button.onclick=async()=>{
      if(desk.saving||!castForm.reportValidity())return;
      dialog.nextBinding=next[0];
      if(!hasLocalCastChanges(desk))dialog.close();
      else{persistCast(desk);if(!await syncCast(desk,true))dialog.nextBinding=null}
    };
  }
  castFields.actor.focus({preventScroll:true});return true;
}
function showCastConflicts(desk,conflicts) {
  const content = [];
  for (const conflict of conflicts) {
    const card = document.createElement('article');
    const label = document.createElement('strong');
    label.textContent = '发现同一条选角记录有两份修改';
    const copies = document.createElement('dl');
    for (const [caption, row] of [['中央',conflict.server],['本机或工作表',conflict.workbook]]) {
      const term = document.createElement('dt');
      term.textContent = caption;
      const info = document.createElement('dd');
      info.textContent = row ? [row.actor,row.credit,row.role,row.scene,row.casting,row.recording,row.planned,row.take_version].filter(Boolean).join(' · ') : '无';
      copies.append(term,info);
    }
    const local = itemButton('采用本机修改',false,()=>{
      writeCastForm(desk,conflict.id,conflict.server,conflict.workbook);
      card.remove();
      persistCast(desk,true);
    });
    const server = itemButton('保留中央修改',false,()=>{
      if (desk.draft?.id===conflict.id && conflict.server) writeCastForm(desk,conflict.id,conflict.server,conflict.server);
      try {localStorage.removeItem(desk.storageKey);} catch {}
      card.remove();
    });
    card.append(label,copies,local,server);
    content.push(card);
  }
  el('castConflicts').replaceChildren(...content);
}
function persistCast(desk, sync=false) {
  if (castingDesk!==desk || !desk.draft) return;
  desk.draft.value=collectCast(desk);
  try {
    localStorage.setItem(desk.storageKey, JSON.stringify(desk.draft));
    el('castStatus').textContent=navigator.onLine?'已存本地 · 待同步':'已存本地 · 离线待同步';
  } catch {
    el('castStatus').textContent='本机存储不可用，待同步';
  }
  clearTimeout(desk.timer);
  if (sync) void syncCast(desk);
}
async function syncCast(desk,finish=false) {
  if (desk.saving || !desk.draft?.value.actor.trim() || castingDesk!==desk) return;
  if (el('castConflicts').childElementCount) return;
  const edit=desk.draft;
  const value=edit.value;
  desk.saving=true;el('closeCastForm').disabled=true;
  try {
    const result=await castRequest(castEndpoint(desk.job),post({changes:[edit]}));
    if (castingDesk!==desk) return;
    desk.state=result.state;
    if (result.conflicts.length) {
      showCastConflicts(desk,result.conflicts);
      el('castStatus').textContent='中央资料已修改，待确认冲突';
      return;
    }
    edit.base=result.state.rows[edit.id];
    if (desk.draft===edit && desk.draft.value===value) {
      try {localStorage.removeItem(desk.storageKey);} catch {}
      el('castStatus').textContent='已同步';
    } else if (desk.draft===edit) {
      try {localStorage.setItem(desk.storageKey, JSON.stringify(edit));} catch {}
      desk.timer=setTimeout(()=>void syncCast(desk),650);
    }
    drawCasting(desk);
    if(finish&&desk.draft===edit&&desk.draft.value===value){castForm.closest('dialog')?.close('saved');return true}
  } catch(error) {
    if (castingDesk===desk) el('castStatus').textContent='待同步 · '+error.message;
  } finally {desk.saving=false;el('closeCastForm').disabled=false;}
}
async function open(job, task, account, focusCue, auditionCue) {
  if(castingDesk?.job===job) {
    castDesk.hidden=false;
    return;
  }
  const request = ++castOpening;
  castingDesk=null;
  el('castLuna').hidden=true;
  if(castForm.closest('table'))castDesk.insertBefore(castForm,el('castLuna'));
  el('castRows').replaceChildren();
  el('mergeCastWorkbook').disabled=true;
  el('castStatus').textContent='正在读取选角与排期';
  el('newCast').disabled=true;
  const result = await castRequest(castEndpoint(job));
  if (request!==castOpening) return;
  const desk=castingDesk={...result,job,focusCue,auditionCue,group:castGroup,storageKey:'scr-cast:'+account+':'+task};
  castDesk.hidden=false;
  el('mergeCastWorkbook').disabled=result.role==='reader';
  el('mergeCastWorkbook').parentElement.hidden=result.role==='reader';
  el('newCast').hidden=result.role==='reader';
  el('newCast').disabled=false;
  castForm.hidden=true;
  el('castLuna').hidden=result.role==='reader';
  const roles=roleOrder(desk);
  el('auditionRole').replaceChildren(...roles.map(role=>option(role,role)));
  el('castLuna').open=false;el('auditionCues').replaceChildren();desk.audition=null;
  el('castStatus').textContent='';
  let draft;
  if (result.role!=='reader') {
    try {draft=JSON.parse(localStorage.getItem(desk.storageKey));} catch {}
    writeCastForm(desk,draft?.id||castUUID(),draft?.base||null,draft?.value||blankCast());
    if (draft) {el('castStatus').textContent='已恢复上次绑定草稿';openCastEditor(desk,draft.id,draft.base,draft.value,true);}
  }
  showCastConflicts(desk,[]);
  drawCasting(desk);
}
function leaveTask() {
  castOpening++;
  if(castForm.closest('table'))castDesk.insertBefore(castForm,el('castLuna'));
  castingDesk=null;
  castDesk.hidden=true;
}
castForm.oninput=event=>{
  const desk=castingDesk;
  if (!desk) return;
  if(event.target===castFields.casting)desk.castingTouched=true;
  if (event.target===castFields.role) {
    const draft=collectCast(desk);
    draft.cues=draft.cues.filter(id=>!draft.role||desk.cues[id]?.role===draft.role);
    selectionOptions(desk,draft);
  }
  persistCast(desk);
};
castForm.onchange=()=>{if(castingDesk)persistCast(castingDesk)};
castForm.onsubmit=async event=>{
  event.preventDefault();
  const desk=castingDesk;
  if(!desk||desk.saving)return;
  if(!castFields.actor.value.trim()){castFields.actor.focus();el('castStatus').textContent='请填写演员姓名';return}
  persistCast(desk);await syncCast(desk,true);
};
window.addEventListener('online',()=>{if(castingDesk)void syncCast(castingDesk);});
el('newCast').onclick=()=>{
  if(castingDesk)pickCastPairs(castingDesk);
};
el('closeCastForm').onclick=()=>{
  castForm.closest('dialog')?.close();
};
el('castAxis').onchange=event=>{
  castGroup=event.target.value;
  if(castingDesk){castingDesk.group=castGroup;drawCasting(castingDesk);}
};
function previewDirectorSheet(desk, rows){
  const dialog=CueTools.modal('核对导演排期表');dialog.classList.add('directorImportDialog');
  const help=document.createElement('p');
  help.textContent='每行填写一个角色和一位演员。同一演员兼配可分行。时间使用 YYYY-MM-DDTHH:mm，个人到场时间或顺序填入备注。';
  dialog.append(help);
  const form=document.createElement('form'),area=document.createElement('textarea'),status=document.createElement('p');
  area.rows=12;area.style.width='100%';area.wrap='off';area.required=true;
  area.setAttribute('aria-label','录音时间、角色、演员、备注，以制表符分隔');
  const fields=['planned','role','actor','schedule_note'];
  area.value=rows.map(row=>fields.map(k=>row[k]).join('\t')).join('\n');
  const caption=document.createElement('label');caption.textContent='录音时间　角色　演员　备注（列间用 Tab 分隔）';caption.append(area);
  const save=document.createElement('button');save.type='submit';save.textContent='合并到当前任务';
  form.append(caption,status,save,itemButton('取消',false,()=>dialog.close()));dialog.append(form);
  form.onsubmit=async event=>{
    event.preventDefault();save.disabled=true;
    try{
      const changes=[],seen=new Set();
      const lines=area.value.split('\n').filter(s=>s.trim());
      const pairCount=new Map();
      for(const line of lines){
        const cells=line.split('\t');
        const pair=JSON.stringify(cells.slice(1,3).map(s=>s.trim()));
        pairCount.set(pair,(pairCount.get(pair)||0)+1);
      }
      for(const line of lines){
        const [planned='',role='',actor='',schedule_note='',extra]=line.split('\t').map(s=>s.trim());
        if(extra!==undefined||!actor||/[、；;]/.test(actor+role)||planned&&!/^\d{4}-\d\d-\d\dT\d\d:\d\d$/.test(planned))throw Error('请拆分多人或多角色，并核对每行的日期和时间');
        const identity=JSON.stringify([role,actor,planned]);
        if(seen.has(identity))throw Error('表内有重复的演员、角色和时段');seen.add(identity);
        const related=Object.entries(desk.state.rows).filter(([,r])=>r.role===role&&r.actor===actor);
        const same=related.filter(([,r])=>r.planned===planned);
        if(same.length>1)throw Error('同一时段有多条台词范围绑定，请在选角表逐条修改');
        const unique=related.length===1&&pairCount.get(JSON.stringify([role,actor]))===1;
        const [id,base]=same[0]||(unique?related[0]:[castUUID(),null]);
        const value={...(base||blankCast()),role,actor,planned,schedule_note};
        changes.push({id,base,value});
      }
      const result=await castRequest(castEndpoint(desk.job),post({changes}));
      desk.state=result.state;showCastConflicts(desk,result.conflicts);drawCasting(desk);
      el('castStatus').textContent=result.conflicts.length?'已合并，有冲突待确认':'导演排期已合并并同步';
      dialog.close();
    }catch(error){status.textContent=error.message;}finally{save.disabled=false;}
  };
  dialog.onclose=()=>dialog.remove();document.body.append(dialog);dialog.showModal();
}
el('mergeCastWorkbook').onchange=async event=>{
  const desk=castingDesk;
  const input=event.target;
  if (!desk || !input.files.length) return;
  const body=new FormData();
  body.append('workbook',input.files[0]);
  input.value='';
  try {
    if(hasLocalCastChanges(desk))throw Error('请先同步正在编辑的绑定，再导入工作表');
    const result=await castRequest(castEndpoint(desk.job,'.xlsx'),{method:'POST',body});
    if (castingDesk!==desk) return;
    if(result.preview){previewDirectorSheet(desk,result.preview);return;}
    desk.state=result.state;
    showCastConflicts(desk,result.conflicts);
    el('castStatus').textContent=result.conflicts.length?'工作表已合并 · 有冲突待确认':'工作表已合并并同步';
    drawCasting(desk);
  } catch(error) {
    if(castingDesk===desk)el('castStatus').textContent=error.message;
  }
};
async function loadAudition(){
  const desk=castingDesk,role=el('auditionRole').value;
  if(!desk||!role)return;
  const route=castEndpoint(desk.job)+'/audition',query='?role='+encodeURIComponent(role);
  const load=(desk.auditionLoad||0)+1;desk.auditionLoad=load;
  const current=()=>castingDesk===desk&&desk.auditionLoad===load&&el('auditionRole').value===role;
  el('saveAudition').disabled=true;el('auditionDownload').hidden=true;el('roleAnalysis').textContent='';
  el('auditionStatus').textContent='';el('auditionCues').replaceChildren();el('auditionDirection').value='';
  try{
    const data=await castRequest(route+query);if(!current())return;
    const displayDownload=edition=>{
      const link=el('auditionDownload');link.hidden=!edition;link.href=route+'/'+edition+query;
    };
    const draftKey=desk.storageKey+':audition:'+role;
    let saved=null;
    try{saved=JSON.parse(localStorage.getItem(draftKey))}catch{}
    const selection=saved?.base===data.edition?saved:data;
    displayDownload(data.edition);el('auditionDirection').value=selection.direction;el('auditionPerformer').value=selection.performer||'';
    if(selection===saved)el('auditionStatus').textContent='已恢复本地试音草稿';
    const values=()=>({role,performer:el('auditionPerformer').value.trim(),direction:el('auditionDirection').value,base:data.edition,cues:[...el('auditionCues').querySelectorAll(':checked')].map(box=>box.value)});
    const saveLocal=()=>{
      if(!current())return;
      try{localStorage.setItem(draftKey,JSON.stringify(values()));el('auditionStatus').textContent='草稿已存本地'}catch{el('auditionStatus').textContent='本机存储不可用，请提交保存'}
    };
    el('auditionDirection').oninput=el('auditionPerformer').oninput=el('auditionCues').onchange=saveLocal;

    for(const [id,cue] of Object.entries(desk.cues).filter(([,c])=>!c.cast_only&&c.role===role)){
      const row=document.createElement('div'),check=document.createElement('input'),line=document.createElement('button');
      row.className='auditionLine';check.type='checkbox';check.value=id;check.checked=selection.cues.includes(id);
      check.setAttribute('aria-label','选作试音片段 · '+cue.text);
      line.type='button';line.textContent=[cue.scene,cue.text].filter(Boolean).join(' · ');
      line.title='播放这句原声';line.onclick=()=>{
        const problem=desk.auditionCue(id);
        el('auditionStatus').textContent=problem||'';
        if(!problem){for(const button of el('auditionCues').querySelectorAll('button'))button.removeAttribute('aria-current');line.setAttribute('aria-current','true')}
      };
      row.append(check,line);el('auditionCues').append(row);
    }
    el('saveAudition').disabled=false;
    el('saveAudition').onclick=async event=>{
      const button=event.currentTarget;button.disabled=true;
      try{
        const submitted=values(),saved=await castRequest(route,post(submitted));
        if(current()&&JSON.stringify(submitted)===JSON.stringify(values())){try{localStorage.removeItem(draftKey)}catch{}}
        if(current()){data.edition=saved.edition;displayDownload(saved.edition);el('auditionStatus').textContent='已提交 · '+saved.cues.length+' 句'}
      }catch(e){if(current())el('auditionStatus').textContent=e.message}finally{if(current())button.disabled=false}
    };
  }catch(e){if(current())el('auditionStatus').textContent=e.message}
}
el('castLuna').ontoggle=()=>{if(el('castLuna').open)loadAudition()};
el('auditionRole').onchange=loadAudition;
el('analyzeRole').onclick=async event=>{
  const desk=castingDesk,role=el('auditionRole').value,button=event.currentTarget;button.disabled=true;
  el('roleAnalysis').textContent='正在分析…';
  try{
    const r=await castRequest(castEndpoint(desk.job)+'/role-analysis',post({role}));
    if(castingDesk===desk&&el('auditionRole').value===role)el('roleAnalysis').textContent=r.analysis+'（转写 '+r.segments+' 段，已有摘要 '+r.summaries+' 段）';
  }catch(e){if(castingDesk===desk&&el('auditionRole').value===role)el('roleAnalysis').textContent=e.message}finally{button.disabled=false}
};

return {open,leaveTask,pickCastPairs,addBatchBindingAction};
})();
