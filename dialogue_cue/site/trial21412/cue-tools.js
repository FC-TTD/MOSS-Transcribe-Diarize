// Shared row controls and export configuration for the subtitle workbench.
const CueTools=(()=>{
 const style=document.createElement('style');
 style.textContent=`
:is(#sortDialog,#speechDetails,.annotationDialog){box-sizing:border-box;width:min(320px,calc(100% - 24px));max-height:calc(100dvh - 20px);overflow:auto;
 padding:12px 14px;border:1px solid #ffffff59;border-radius:14px;color:#f6f7fa;
 background:linear-gradient(145deg,rgba(67,71,76,.91),rgba(39,42,47,.89));
 -webkit-backdrop-filter:blur(18px);backdrop-filter:blur(18px);
 box-shadow:0 10px 32px #15192138,inset 0 1px 0 #ffffff21}
:is(#sortDialog,#speechDetails,.annotationDialog)::backdrop{background:#21263018}
:is(#sortForm,#speechForm,.annotationForm){gap:7px}
:is(#sortForm,#speechForm,.annotationForm) h3{margin:0;display:flex;align-items:center;gap:7px;font:650 15px/1.35 system-ui}
:is(#sortForm,#speechForm,.annotationForm) h3 .ico{width:17px;height:17px;color:#decbff}
:is(#sortForm,#speechForm,.annotationForm) blockquote,:is(#sortForm,#speechForm,.annotationForm) .noteTarget{max-height:4.5em;overflow:auto;padding:1px 8px;border-left:2px solid #bca6d7;color:#e4ddeb;font:13px/1.45 system-ui;overflow-wrap:anywhere}
:is(#sortForm,#speechForm,.annotationForm) label{gap:3px;color:#e2e6ea;font:13px/1.4 system-ui}
:is(#sortForm,#speechForm,.annotationForm) :is(input,textarea,select){box-sizing:border-box;width:100%;margin:0;padding:5px 8px;border:1px solid #ffffff47;
 border-radius:6px;background:#ffffff12;color:#fff;font:14px/1.4 system-ui}
:is(#sortForm,#speechForm,.annotationForm) option{color:#20272c;background:#fff}
:is(#sortForm,#speechForm,.annotationForm) textarea{height:3.35em;min-height:3.35em;resize:vertical}
:is(#sortForm,#speechForm,.annotationForm) textarea::placeholder{color:#cad0d7}
:is(#sortForm,#speechForm,.annotationForm) :focus-visible{outline:2px solid #b9d9ef;outline-offset:1px}
:is(#sortForm,#speechForm,.annotationForm) small:empty{display:none}
:is(#sortForm,#speechForm,.annotationForm) .sortActions{gap:6px;margin-top:1px}
:is(#sortForm,#speechForm,.annotationForm) .sortActions button{min-height:29px;padding:3px 12px;border:1px solid #ffffff45;border-radius:6px;background:#ffffff0c;color:#f1f4f7;font:13px system-ui}
:is(#sortForm,#speechForm,.annotationForm) .sortActions .primary{border-color:#b7dec8;background:#c6e7d5;color:#193e2f;font-weight:600}
#sortForm .hintActions button{min-width:0;min-height:26px;white-space:nowrap;padding:2px 9px}
#sortForm .hintActions .removeHint{margin-inline-end:auto}
.annotationForm,.annotationForm label{display:grid}.annotationForm .sortActions{display:flex;justify-content:flex-end}
.annotationForm blockquote{margin:0}.annotationForm textarea{min-height:6em}.annotationForm>div:empty{display:none}
 :root{--dialogue-approved-fill:#d0ead9;--dialogue-candidate-fill:#fff0bc}
.workNoteIcon{display:inline-block;width:16px;height:16px;flex:none;fill:none;stroke:currentColor;stroke-width:1.75;stroke-linecap:round;stroke-linejoin:round}
.annotationForm .workNoteIcon{color:#cad9d1;width:18px;height:18px}
 .castBadge{--badge-fill:rgba(11,65,52,.91)}
 .castBadge[data-kind="Other"]{--badge-fill:rgba(25,57,101,.91)}
 .castBadge[data-kind="Walla"]{--badge-fill:rgba(83,49,20,.91)}

 :is(#sortForm,.cueDialog) .roleChoices .castBadge,.bookRole.castBadge,#stage .castBadge:not(:empty){background:var(--badge-fill);color:#f1f4ef;
 color:var(--actor-color,#e4e9e5);
 box-shadow:inset 0 0 0 1px var(--badge-edge,rgba(230,240,236,.19));text-shadow:none}
 :where(.bookRole).castBadge{border-radius:4px;padding:2px 5px;margin-inline-end:.4em;font-weight:600}
 #stage .castBadge:not(:empty){border-radius:4px;padding:1px 5px}
 .cueDialog{box-sizing:border-box;width:min(460px,94vw);max-height:88dvh;overflow:auto;padding:18px;border:1px solid #b9c9bf;border-radius:10px;background:white;color:#233c30;font:14px/1.5 system-ui,sans-serif}.cueDialog::backdrop{background:#182d2366}.cueDialog h2{margin:0 0 9px;font-size:17px}.cueDialog .colGroup{margin:7px 0;border:1px solid #ccdad1;border-radius:6px;padding:6px 10px}.cueDialog label{display:inline-flex;align-items:center;gap:4px;margin:3px 9px 3px 0;font-size:14px}.cueDialog input[type=checkbox]{width:16px;height:16px;accent-color:#275d47}.cueDialog textarea{width:100%;min-height:56px;font:inherit}.cueDialog p{margin:6px 0}.cueDialog .tip{font-size:13px;color:#52695c}.cueDialog footer{display:flex;justify-content:flex-end;gap:6px;margin-top:10px}.cueDialog button,.cueSeam button{font:inherit;border:1px solid #a4b9ab;border-radius:5px;background:white;color:#274735;padding:4px 8px;cursor:pointer}.cueDialog button.primary{background:#215941;color:white}.cueSeam{display:flex;justify-content:flex-end;align-items:center;gap:4px;position:absolute;right:8px;bottom:0;transform:translateY(50%);z-index:2}.cueSeam button{font-size:12px;line-height:18px;padding:1px 6px}.cueSeam button:disabled{opacity:.48;cursor:default}.cueSeam[hidden]{display:none}
 [data-export-icon]::before{content:"";display:inline-block;width:1.1em;height:1.1em;vertical-align:-.17em;margin-right:.3em;background:currentColor;mask:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='black' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M12 3v12m-4-8 4-4 4 4M4 14v5a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-5'/%3E%3C/svg%3E") center/contain no-repeat}
 .cueDialog.exportDialog{width:min(530px,calc(100vw - 24px));padding:18px 20px}.exportDialog h2{margin-bottom:14px}
 .exportDialog .formatGroup{min-width:0;border:0;padding:0;margin:0 0 14px}
 .exportDialog legend{font-size:13px;font-weight:600;margin:0 0 5px;padding:0}
 .exportDialog .formatGroup label{display:inline-flex;align-items:center;gap:5px;margin:0 5px 3px 0;padding:5px 9px;border:1px solid #bdccc2;border-radius:5px;cursor:pointer;font-size:14px}
 .exportDialog input:is([type=radio],[type=checkbox]){width:15px;height:15px;margin:0;flex:none;accent-color:#245d46}
 .exportDialog .formatGroup label:has(:checked){background:#e6f1e9;border-color:#438064;color:#174e36}
 .exportGrid{border:1px solid #adbfaf;border-spacing:0;border-radius:6px;overflow:hidden;width:100%;table-layout:fixed}
 .exportGrid th,.exportGrid td{text-align:left;padding:9px 12px;vertical-align:top}.exportGrid th{background:#edf3ee;border-bottom:1px solid #bdcfc1;font-size:15px}
 .exportGrid th small{display:block;font-size:12px;font-weight:400;color:#566d5e}.exportGrid th+th,.exportGrid td+td{border-left:1px solid #c6d5ca}
 .exportGrid td label{display:flex;gap:7px;align-items:center;min-height:28px;line-height:1.35;margin:0;cursor:pointer}
 .exportGrid label[hidden],.exportGrid .srtValue{display:none}.exportLayout{display:flex;align-items:center;justify-content:space-between;margin:8px 0;font-size:14px}.exportGrid .fixedCol{background:#f6f8f6;color:#66766a}.exportGrid .fixedCol label:not(.exportRowScope),.exportGrid .srtValue{display:none}.exportGrid .fixedCol .srtValue{display:block;font-size:13px;line-height:28px}
 .exportDialog .tip{margin:7px 0 14px}.exportDialog .folderLabel{display:block;margin:0}.folderLabel span{display:block;font-size:12px}
 .exportDialog .folderLabel input{box-sizing:border-box;width:100%;margin-top:4px;padding:5px 7px;font:inherit}
 .exportDialog .exportStatus{color:#7b4b25;font-size:13px}.exportStatus:empty{display:none}
 .exportDialog footer{border-top:1px solid #dce5df;padding-top:12px}.exportDialog button:disabled{opacity:.55;cursor:default}
 @media(prefers-color-scheme:dark){
  .cueDialog.exportDialog{color-scheme:dark;background:#25302b;color:#edf4ef;border-color:#617268}
  .cueDialog.exportDialog .exportGrid{border-color:#64776b}
  .cueDialog.exportDialog .exportGrid th{background:#34473c;color:#f1f7f2;border-color:#627569}
  .cueDialog.exportDialog .exportGrid th small,.cueDialog.exportDialog .tip{color:#c1d2c7}
  .cueDialog.exportDialog .exportGrid td{border-color:#52665a}
  .cueDialog.exportDialog .exportGrid .fixedCol{background:#29372f;color:#c6d5cb}
  .cueDialog.exportDialog .exportStatus{color:#ffd198}
  .cueDialog.exportDialog footer{border-color:#56695d}
  .cueDialog.exportDialog input[type=checkbox]{accent-color:#a5d8bd}
  .cueDialog.exportDialog :focus-visible{outline:2px solid #b2e2ca;outline-offset:2px}
 }
 @media(min-width:481px){
  .exportGrid:has(.exportRowScope) th:nth-child(-n+2){box-sizing:border-box}
  .exportGrid:has(.exportRowScope) th:first-child{width:20%}
  .exportGrid:has(.exportRowScope) th:nth-child(2){width:30%}
 }
 @media(max-width:480px){.cueDialog.exportDialog{padding:13px}.exportGrid th,.exportGrid td{padding:6px}.exportGrid td label{font-size:13px;gap:4px}.exportDialog .formatGroup label{padding:4px 6px}}
 @media(max-width:480px){
  .cueDialog.exportDialog .exportGrid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr))}
  .exportDialog .exportGrid :is(thead,tbody,tr){display:contents}
  .exportDialog .exportGrid :is(th,td){border:0}
  .exportDialog .exportGrid :is(th,td):nth-child(even){border-inline-start:1px solid #82968870}
  .exportDialog .exportGrid :is(th,td):nth-child(1){grid-column:1}
  .exportDialog .exportGrid :is(th,td):nth-child(2){grid-column:2}
  .exportDialog .exportGrid :is(th,td):nth-child(3){grid-column:1}
  .exportDialog .exportGrid :is(th,td):nth-child(4){grid-column:2}
  .exportDialog .exportGrid th:nth-child(-n+2){grid-row:1}.exportDialog .exportGrid td:nth-child(-n+2){grid-row:2}
  .exportDialog .exportGrid th:nth-child(n+3){grid-row:3}.exportDialog .exportGrid td:nth-child(n+3){grid-row:4}
  .cueDialog.exportDialog .exportGrid:has(.exportRowScope){grid-template-columns:42% 8% 50%}
  .exportDialog .exportGrid:has(.exportRowScope) :is(th,td):nth-child(2){grid-column:2 / 4}
  .exportDialog .exportGrid:has(.exportRowScope) :is(th,td):nth-child(3){grid-column:1 / 3}
  .exportDialog .exportGrid:has(.exportRowScope) :is(th,td):nth-child(4){grid-column:3}
  .exportDialog .exportGrid th small{display:inline;margin-inline-end:5px}
 }

 /* Dialog actions stay on one line, even when their labels are longer than the panel. */
 dialog :is(.sortActions,.modalActions),
 dialog.cueDialog footer,
 dialog.bindingDialog .cast-actions{
  display:flex;flex-wrap:nowrap;align-items:stretch;justify-content:safe flex-end;
  min-width:0;max-width:100%;gap:5px;overflow-x:auto;padding-block-end:3px;
 }
 dialog :is(.sortActions,.modalActions)>button,
 dialog.cueDialog footer>button,
 dialog.bindingDialog .cast-actions>button{
  flex:none;min-width:0;min-height:30px;padding-inline:7px;white-space:nowrap;
 }
 :is(#sortForm,#speechForm,.annotationForm) .sortActions button{padding-inline:7px}
 @media(max-width:480px){
  dialog :is(.sortActions,.modalActions)>button,
  dialog.cueDialog footer>button,
  dialog.bindingDialog .cast-actions>button,
  :is(#sortForm,#speechForm,.annotationForm) .sortActions button{padding-inline:5px}
  dialog.cueDialog.exportDialog footer{gap:4px}
  dialog.cueDialog.exportDialog footer>button{font-size:12px;padding-inline:4px}
 }
 `;document.head.append(style);
 const names={time:'时间码',role:'角色名',note:'上屏提示',text:'台词内容',work_note:'工作备注',history:'编辑记录'};
 const choices=Array.from({length:4},()=>['time','role','text','note','work_note','history']);
 const standardFields=[['time'],['role'],['text','note'],['work_note','history']];
 const defaults=[['time'],['role'],['text','note'],[]];
 let layout=defaults;
 try{
  const current=localStorage.getItem('cue-columns-v4');
  const stored=JSON.parse(current||localStorage.getItem('cue-columns-v3'));
  const saved=Array.isArray(stored)?stored.map(col=>Array.isArray(col)?col.filter(k=>k!=='section'):col):null;
  const oldDefault=JSON.stringify(saved)===JSON.stringify([['time'],['role'],['text'],['note']]);
  if((current||!oldDefault)&&Array.isArray(saved)&&saved.length===4&&saved.some(a=>a.length)
   &&saved.every((a,i)=>Array.isArray(a)&&a.every(k=>k!=='work_note'&&choices[i].includes(k))))layout=saved;
 }catch{}
 function workNoteIcon(){
  const ns='http://www.w3.org/2000/svg',svg=document.createElementNS(ns,'svg');
  svg.setAttribute('viewBox','0 0 24 24');svg.setAttribute('aria-hidden','true');svg.setAttribute('class','workNoteIcon');
  const path=document.createElementNS(ns,'path');
  path.setAttribute('d','M14.5 6.4a4.4 4.4 0 1 1-8.8 0 4.4 4.4 0 1 1 8.8 0ZM11.6 20.7H2.2v-1.4a8 8 0 0 1 13.6-5.7M14 21.5l.8-3.8 5.6-5.6 2.7 2.7-5.6 5.6z');
  svg.append(path);return svg;
 }
 function node(tag,label,cls){const n=document.createElement(tag);if(label)n.textContent=label;if(cls)n.className=cls;return n}
 function modal(title){
  const d=node('dialog',null,'cueDialog');d.append(node('h2',title));document.body.append(d);
  d.addEventListener('keydown',e=>e.stopPropagation());d.onclose=()=>d.remove();return d;
 }
 function button(label,click){const b=node('button',label);b.type='button';b.onclick=click;return b}
 const formats={docx:'Word',xlsx:'Excel',txt:'TXT',srt:'SRT',json:'配音工作台 JSON'};
 let singleFormat='docx',batchFormats=['docx','xlsx','txt','srt'];
 function openExport({batch=false,folder='台词交付',revision,hasAdditions=false,unavailable,advisory,submit,print=false,submittedRevision=null,decorate,initialFrozen=false,allowExcludedNames=false,clientDelivery=false}){
  const d=modal(batch?'批量导出':print?'打印预览':'导出文稿');d.classList.add('exportDialog');
  d.setAttribute('aria-label',batch?'批量导出':print?'打印预览':'导出文稿');
  const formatGroup=node('fieldset',null,'formatGroup');
  formatGroup.append(node('legend',batch?'文件格式（可多选）':'文件格式'));
  function option(type,name,value,labelText,checked){
   const label=node('label'),input=node('input');input.type=type;input.name=name;input.value=value;input.checked=checked;
   label.append(input,labelText);return {label,input};
  }
  let edition='full';
  let version;
  if(submittedRevision!=null){
   const group=node('fieldset',null,'formatGroup');group.append(node('legend','台本版本'));
   version=node('select');
   version.setAttribute('aria-label','选择工作稿或审校版');
   version.add(new Option('工作稿 v'+revision,'draft'));version.add(new Option('审校版 v'+submittedRevision,'submitted'));
   if(initialFrozen)version.value='submitted';group.append(version);d.append(group);
  }
  if(hasAdditions){
   const group=node('fieldset',null,'formatGroup');group.append(node('legend','内容范围'));
   for(const [value,name] of [['full','含新增内容'],['source','不含新增内容']]){
    const item=option('radio','edition',value,name,value===edition);item.input.onchange=()=>{if(item.input.checked)edition=value};group.append(item.label);
   }
   d.append(group);
  }else if(revision!=null)d.querySelector('h2').append(' · v'+revision);
  const formatInputs=[],formatSelect=node('select');
  formatSelect.setAttribute('aria-label','文件格式');
  for(const [value,text] of Object.entries(formats)){
   if(batch){const {label,input}=option('checkbox','output-format',value,text,batchFormats.includes(value));formatGroup.append(label);formatInputs.push(input)}
   else formatSelect.add(new Option(text,value));
  }
  if(!batch){formatSelect.value=singleFormat;formatGroup.append(formatSelect)}
  let custom=false;
  const layoutBar=node('div',null,'exportLayout'),layoutTitle=node('strong','交付字段');
  const configure=button('自定义列',()=>{
   custom=!custom;
   inputs.forEach((fields,i)=>{for(const [key,input] of Object.entries(fields)){
    input.checked=(custom?layout:defaults)[i].includes(key);
   }});
   refresh();
  });
  layoutBar.append(layoutTitle,configure);
  const table=node('table',null,'exportGrid');table.setAttribute('aria-label','导出四列字段');
  const head=table.createTHead().insertRow(),row=table.createTBody().insertRow();
  const inputs=['时间码','角色名','台词内容','备注与记录'].map((title,i)=>{
   const th=node('th');th.scope='col';th.append(node('small',['第一列','第二列','第三列','第四列'][i]),title);head.append(th);
   const cell=row.insertCell();if(i<2)cell.append(node('span',i===0?'IN / OUT':'—','srtValue'));
   const visible=choices[i];
   return Object.fromEntries(visible.map(k=>{
    const {label,input}=option('checkbox','column-'+i,k,names[k],defaults[i].includes(k));
    input.setAttribute('aria-label',title+'列 · '+names[k]);cell.append(label);return [k,input];
   }));
  });
  let excludedNames;
  if(allowExcludedNames){
   const item=option('checkbox','excluded-names','include','包含排除名称',true);
   excludedNames=item.input;
   item.label.classList.add('exportRowScope');
   row.cells[1].append(item.label);
  }
  formatGroup.hidden=print;d.append(formatGroup,layoutBar,table);
  const tip=node('p',null,'tip');d.append(tip);
  let zip,folderInput,folderLabel;
  if(batch){
   const group=node('fieldset',null,'formatGroup');group.append(node('legend','导出位置'));
   const shared=option('radio','destination','folder','共享文件夹',true),archive=option('radio','destination','zip','下载 ZIP',false);
   zip=archive.input;group.append(shared.label,archive.label);d.append(group);
   folderLabel=node('label',null,'folderLabel');folderInput=node('input');folderInput.value=folder;folderInput.setAttribute('aria-label','共享目录下的文件夹');
   folderLabel.append(node('span','TTD / 04_应用 / dialogue-cue-preview / 导出 /'),folderInput);d.append(folderLabel);
  }
  const status=node('p',null,'exportStatus');status.setAttribute('role','status');
  const footer=node('footer'),cancel=button('关闭',()=>d.close()),go=button('导出',send);
  go.className='primary';go.setAttribute('data-export-icon','');footer.append(cancel,go);d.append(status,footer);
  let sending=false;
  const selectedFormats=()=>print?['print']:!batch?[formatSelect.value]:formatInputs.filter(c=>c.checked).map(c=>c.value);
  const clientFields=()=>clientDelivery&&version?.value!=='submitted'&&formatSelect.value!=='json';
  function settings(forRecording=false){
   return choices.map((fields,i)=>fields.filter(k=>inputs[i][k].checked&&(forRecording||!clientFields()||k!=='note')));
  }
  function refresh(){
   const fs=selectedFormats(),cols=settings(),srtOnly=fs.length===1&&fs[0]==='srt';
   configure.hidden=srtOnly;configure.textContent=custom?'恢复标准列':'自定义列';
   for(let i=0;i<inputs.length;i++)for(const [key,input] of Object.entries(inputs[i])){
    input.parentElement.hidden=clientFields()&&key==='note'||(srtOnly?i!==2||!['text','note'].includes(key):!custom&&!standardFields[i].includes(key));
    input.disabled=srtOnly&&(i!==2||!['note','text'].includes(key));
    input.closest('td').classList.toggle('fixedCol',srtOnly&&i!==2);
   }
   tip.textContent=srtOnly?'SRT 固定使用 IN / OUT，字幕文字取自第三列。':fs.includes('srt')?'表格按勾选的列输出。SRT 使用 IN / OUT 和第三列。':'整列留空时，导出的表格会省略该列。';
   if(!srtOnly&&cols.some(fields=>fields.includes('work_note')))tip.textContent='本次文件将包含你自己的工作备注。收到文件的人也能看到。';
   if(batch)folderLabel.hidden=zip.checked;
   const problem=!fs.length?'请至少选择一种文件格式。':fs.includes('srt')&&!cols[2].some(k=>['text','note'].includes(k))?'请在第三列勾选 SRT 的字幕内容。':!cols.some(c=>c.length)?'请至少勾选一个导出字段。':batch&&!zip.checked&&!folderInput.value.trim()?'请输入共享目录下的文件夹。':unavailable(edition);
   status.textContent=problem||advisory?.(edition,fs)||'';go.disabled=Boolean(problem)||sending;
   go.textContent=sending?'正在导出…':batch?(zip.checked?'下载 ZIP':'导出到文件夹'):print?'预览打印':'导出 '+formats[fs[0]];
  }
  d.addEventListener('change',()=>{
   const cols=settings();
   if(custom&&!clientFields()&&cols.some(c=>c.length)){layout=cols.map(fields=>fields.filter(k=>k!=='work_note'));try{localStorage.setItem('cue-columns-v4',JSON.stringify(layout))}catch{}}
   if(batch)batchFormats=selectedFormats();else if(!print)singleFormat=selectedFormats()[0];
   refresh();
  });
  folderInput?.addEventListener('input',refresh);
  d.addEventListener('cancel',e=>{if(sending)e.preventDefault()});
  async function send(){
   refresh();if(go.disabled)return;
   sending=true;cancel.disabled=true;refresh();
   const columns=settings(),isSnapshot=version?.value==='submitted';
   const options={edition,formats:selectedFormats(),columns,submitted:isSnapshot,revision:isSnapshot?submittedRevision:revision,
    share_own_work_notes:columns.some(fields=>fields.includes('work_note'))&&!selectedFormats().every(f=>f==='srt'),zip:zip?.checked||false,folder:folderInput?.value.trim()||''};
   if(excludedNames)options.include_excluded_names=excludedNames.checked;
   if(clientFields())options.client_delivery=true;
   for(const field of d.querySelectorAll('fieldset,table,input'))field.inert=true;
   try{await submit(options);d.close()}
   catch(e){sending=false;cancel.disabled=false;for(const field of d.querySelectorAll('fieldset,table,input'))field.inert=false;refresh();status.textContent=e.message}
  }
  decorate?.(d,settings,version,footer);
  d.addEventListener('cue-export-refresh',()=>{if(!sending)refresh()});refresh();d.showModal();
 }
 function refreshExport(){document.querySelector('.exportDialog[open]')?.dispatchEvent(new Event('cue-export-refresh'))}
 async function download(response,name){
  const a=document.createElement('a');a.href=URL.createObjectURL(await response.blob());a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(a.href),5000);
 }
 function singleExport(path,title,request,unavailable,{revision,hasAdditions=false,advisory,submittedRevision,printPreview,decorate,initialFrozen,allowExcludedNames,clientDelivery}={}){
  openExport({revision,hasAdditions,unavailable,advisory,submittedRevision,decorate,initialFrozen,allowExcludedNames,clientDelivery,print:Boolean(printPreview),submit:async options=>{
   const kind=options.formats[0];
   const response=await request(path+'/export/'+kind,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(options)});
   if(printPreview){printPreview(await response.text());return}
   await download(response,title+'-v'+options.revision+'.'+kind);
  }});
 }
 async function resolveSplit(payload,row,save){
  try{return await save()}catch(error){
   if(payload.action!=='split'||error.message!=='请选择上屏提示归上一句还是下一句')throw error;
   const side=await splitNoteSide(row);
   if(!side||side==='cancel')return false;
   payload.note_side=side;return save();
  }
 }
 function splitNoteSide(row){
  const value=(row?.note||'').trim();
  if(!value)return Promise.resolve(null);
  return new Promise(resolve=>{
   const dialog=modal('无法按原文范围归属的提示');dialog.append(node('p',value));
   const footer=node('footer');
   for(const [side,label] of [['left','归上一句'],['right','归下一句']]){
    footer.append(button(label,()=>{dialog.returnValue=side;dialog.close()}));
   }
   footer.append(button('取消',()=>dialog.close()));dialog.append(footer);
   dialog.addEventListener('close',()=>resolve(dialog.returnValue||'cancel'),{once:true});dialog.showModal();
  });
 }
 function split(text,offset,commit){
  const d=modal('拆成两句'),label=node('label','点选分界位置'),cut=node('textarea');cut.readOnly=true;cut.value=text;label.htmlFor=cut.id='cueCut';
  const first=node('p'),second=node('p'),error=node('p'),footer=node('footer');const save=button('✂ 在此拆句',async()=>{
   save.disabled=true;
   try{if(await commit(Array.from(cut.value.slice(0,cut.selectionStart)).length)!==false)d.close();else error.textContent='拆句未保存，请检查行状态'}catch(e){error.textContent=e.message}finally{save.disabled=false}
  });save.className='primary';
  function show(){const at=cut.selectionStart,l=text.slice(0,at).trimEnd(),r=text.slice(at).trimStart();first.textContent='上一句　'+(l||'—');second.textContent='下一句　'+(r||'—');save.disabled=!l||!r||at!==cut.selectionEnd}
  footer.append(button('取消',()=>d.close()),save);d.append(label,cut,first,second,node('p','方向键微调，Enter 拆句。','tip'),error,footer);d.showModal();cut.focus();
  const chars=Array.from(text),at=offset??chars.slice(0,Math.floor(chars.length/2)).join('').length;cut.setSelectionRange(at,at);show();
  for(const ev of ['click','keyup','selectionchange','select'])cut.addEventListener(ev,show);
  cut.onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();if(!save.disabled)save.click()}};
 }
 function seam(split,merge){
  const n=node('div',null,'cueSeam');n.onclick=e=>e.stopPropagation();
  const s=button('✂ 拆句',split),m=button('↑ 并入上句',merge);s.title='拆开分隔线上方这句';m.title='把本句接在上一句后面';n.append(s,m);return n;
 }
 function isRowBackground(event){
  return event.button===0&&!event.defaultPrevented&&!event.shiftKey&&!event.ctrlKey&&!event.metaKey&&!event.altKey&&
   getSelection().isCollapsed&&!event.target.closest('button,a,input,label,select,textarea,[contenteditable],[role=button],summary');
 }
 function scrollFollowing(list,row,playing=false,immediate=false){
  if(!row||!list.clientHeight||!row.getClientRects().length)return;
  const rect=row.getBoundingClientRect(),box=list.getBoundingClientRect();
  const height=list.clientHeight,top=rect.top-box.top-list.clientTop;
  const delta=top+(Math.min(rect.height,height)-height)/2;
  if(playing&&Math.abs(delta)<=Math.min(100,height*.15)&&top>=0&&top+rect.height<=height)return;
  const smooth=playing&&!immediate&&Math.abs(delta)<height&&!matchMedia('(prefers-reduced-motion: reduce)').matches;
  list.scrollTo({top:list.scrollTop+delta,behavior:smooth?'smooth':'instant'});
 }
 function centeredFollow(button,list,currentRow,preference='cue-center-follow',immediate=false){
  let enabled=true,last=null;
  try{enabled=localStorage.getItem(preference)!=='off'}catch{}
  function display(){
   button.setAttribute('aria-pressed',String(enabled));
   button.title=enabled?'关闭居中跟随，自由浏览列表':'开启居中跟随，定位到当前播放行';
  }
  function center(row,playing=false,force=false){
   if(!row||!enabled||!list.clientHeight||!row.getClientRects().length||(!force&&row===last))return;
   last=row;
   scrollFollowing(list,row,playing,immediate);
  }
  button.onclick=()=>{
   enabled=!enabled;display();
   try{localStorage.setItem(preference,enabled?'on':'off')}catch{}
   if(enabled)center(currentRow(),false,true);
   else list.scrollTo({top:list.scrollTop,behavior:'instant'});
  };
  display();return center;
 }
 function bindTimecodeInput(input,isDropFrame){
  input.inputMode='numeric';
  input.title='输入 8 位时分秒帧，或输入 6 位时分秒后回车或移开焦点，帧数补 00';
  function format(commit){
   const digits=input.value;
   if(!/^\d{8}$/.test(digits)&&!(commit&&/^\d{6}$/.test(digits)))return false;
   const [hours,minutes,seconds,frames='00']=digits.match(/../g);
   input.value=hours+':'+minutes+':'+seconds+(isDropFrame()?';':':')+frames;
   return true;
  }
  function commit(){
   if(format(true))input.dispatchEvent(new Event('input',{bubbles:true}));
  }
  input.addEventListener('input',e=>{if(!e.isComposing)format(false)});
  input.addEventListener('change',commit);
  input.addEventListener('keydown',e=>{if(e.key==='Enter'&&!e.isComposing)commit()});
 }
 function rangeContext(order,row,read){
  const at=order.indexOf(row),start=Math.max(0,Math.min(at-1,order.length-3));
  return order.slice(start,start+3).map(i=>({row:i,...read(i)}));
 }
 function plainHint(value){
  const note=(value||'').trim(),open=note[0],close=note.at(-1);
  if(!((open==='（'&&close==='）')||(open==='('&&close===')')))return note;
  let depth=0;
  for(let i=0;i<note.length;i++){
   if(note[i]===open)depth++;
   if(note[i]===close)depth--;
   if(depth===0&&i<note.length-1)return note;
  }
  return depth===0?note.slice(1,-1).trim():note;
 }
 function screenInfo(value,anchors,lines,withQuote=true){
  if(!value)return '';
  const groups=new Map(),directions=new Set();
  for(const part of anchors){
   const quote=[...(lines[part.line]||'')].slice(part.a,part.b).join('');
   const comment=part.comment||part.quote||value;
   if(!quote||!comment)continue;
   if(part.inline_direction)directions.add(comment);
   if(!groups.has(comment))groups.set(comment,[]);
   groups.get(comment).push(quote);
  }
  // Match whole saved comments. A single comment may itself contain semicolons.
  const comments=[...groups.keys()].sort((a,b)=>b.length-a.length),blocks=[];
  let start=0;
  while(start<value.length){
   const match=comments.find(c=>value.startsWith(c,start)&&
    (start+c.length===value.length||value[start+c.length]==='；'));
   if(!match){
    const end=value.indexOf('；',start);
    blocks.push(value.slice(start,end<0?value.length:end));
    start=end<0?value.length:end+1;
    continue;
   }
   const quote=groups.get(match).join('\n');
   // Earlier editors prefilled the excerpt. Show it only once in the reading card.
   const body=match.startsWith(quote)?match.slice(quote.length).replace(/^[］\]]/u,'').trimStart():match;
   if(withQuote)blocks.push(directions.has(match)?plainHint(match):'“'+quote+'”'+(body?'\n'+body:''));
   else blocks.push(plainHint(body||quote));
   start+=match.length+1;
  }
  return plainHint(blocks.join('；'));
 }
 function trackHint(row,lines){
  const anchors=row.note_anchors||[];
  const text=row.screen_hint
   ?row.hint_body?.trim()||anchors.map(a=>a.quote).filter(Boolean).join('、')||row.note
   :screenInfo(row.note,anchors,lines,false);
  return noteLabel(text);
 }
 function noteLabel(value){
  const note=plainHint(value);return note?'（'+note+'）':'';
 }
 function revisedText(words,marks=[]){
  const out=document.createDocumentFragment(),chars=[...words];
  let pos=0;
  for(const [a,b] of marks){
   out.append(chars.slice(pos,a).join(''));
   const changed=document.createElement('span');changed.className='revisionInk';changed.textContent=chars.slice(a,b).join('');
   out.append(changed);pos=b;
  }
  out.append(chars.slice(pos).join(''));return out;
 }
  function reviewOption(value,label,description,selected,onChange){
    const option=document.createElement('label');option.className='reviewOption';option.title=description;
    const radio=document.createElement('input');radio.type='radio';radio.name='reviewChoice';
    radio.value=value;radio.checked=value===selected;radio.setAttribute('aria-label',description);
    radio.onchange=()=>onChange(value);
    option.append(radio,label);return option;
  }
  function markText(node,text,positions=[],adoptions=[]){
    const chars=Array.from(text), marked=new Set(positions), adopted=new Set(adoptions);
    const styleAt=i=>marked.has(i)?'reviewDiff':adopted.has(i)?'reviewInsertion':'';
    node.replaceChildren();
    for(let i=0;i<chars.length;){
      const style=styleAt(i);
      let end=i+1;
      while(end<chars.length&&styleAt(end)===style)end++;
      const run=chars.slice(i,end).join('');
      if(style){
        const mark=document.createElement(style==='reviewDiff'?'mark':'span');mark.className=style;mark.textContent=run;node.append(mark);
      }else node.append(run);
      i=end;
    }
  }
  function comparisonLine(label,text,positions,side){
    const line=document.createElement('span'),key=document.createElement('strong'),words=document.createElement('span');
    line.className='reviewComparison';key.textContent=label;
    if(side)line.dataset.side=side;
    markText(words,text||'—',positions);line.append(key,words);return line;
  }
 function trackComment(change){
  const quote=parts=>parts.map(part=>'「'+part+'」').join('、');
  if(change.action==='speech_insert')return '转写增词 · '+quote(change.after);
  const label={line:'交付改词',split:'交付拆句',merge:'交付合并',track_delete:'交付删句'}[change.action];
  return label+' · '+quote(change.before)+(change.after.length?' → '+quote(change.after):'');
 }
 function candidateLength(text,rate){
  const letters=(text||'').match(/[\p{L}\p{N}]/gu)?.length||1;
  return Math.max(Math.ceil(1.2*rate),Math.round(letters*60*rate/230));
 }
 function pendingCandidate(row){
  if(row?.status!=='review'&&row?.status!=='ready')return undefined;
  return row.status==='review'&&row.human_confirmed!==true&&row.reason!=='人工确认';
 }
 function dismissRoleOnOutsideClick(dialog){
  const listeners=new AbortController(),{signal}=listeners;
  let startedOutside=false;
  const outside=event=>{
   if(event.target!==dialog)return false;
   const {left,top,right,bottom}=dialog.getBoundingClientRect();
   return event.clientX<left||event.clientX>=right||event.clientY<top||event.clientY>=bottom;
  };
  const dismiss=event=>{
   if(!dialog.open)return;
   event.preventDefault();
   event.stopImmediatePropagation();
   dialog.close();
  };
  dialog.addEventListener('pointerdown',event=>{startedOutside=event.button===0&&outside(event)},{signal});
  dialog.addEventListener('click',event=>{
   if(startedOutside&&outside(event))dismiss(event);
   startedOutside=false;
  },{signal});
  // A modal in the source review iframe covers only that document.
  const host=dialog.ownerDocument.defaultView.frameElement;
  if(host)host.ownerDocument.addEventListener('click',dismiss,{capture:true,signal});
  dialog.addEventListener('close',()=>listeners.abort(),{once:true});
 }
 function roleFields(sortForm,initialRole,counts,job,row=null){
  const dialog=sortForm.closest('dialog');
  if(dialog)dismissRoleOnOutsideClick(dialog);
  const node=(tag,cls,text)=>{const element=document.createElement(tag);if(cls)element.className=cls;if(text)element.textContent=text;return element;};
  const field=(caption,control)=>{const label=node('label','',caption);label.append(control);sortForm.append(label);return control;};
  const name=field('角色名',node('input'));name.required=true;name.maxLength=200;name.value=initialRole;
  name.autocomplete='off';name.spellcheck=false;name.setAttribute('autocorrect','off');
  const choices=node('div','roleChoices');choices.hidden=true;
  const toggle=node('button','roleListToggle','⌄');toggle.type='button';toggle.setAttribute('aria-label','选择已有角色');toggle.setAttribute('aria-expanded','false');
  const shell=node('div','roleInputShell');name.replaceWith(shell);shell.append(name,toggle);sortForm.append(choices);
  const group=node('fieldset','roleTypes'),legend=node('legend','','角色类型');
  const help=node('button','roleHelpButton','');help.type='button';help.setAttribute('aria-label','角色类型说明');
  help.setAttribute('aria-controls','roleTypeHelp');legend.append(help);group.append(legend);sortForm.append(group);
  const guide=node('div','roleHelp');guide.id='roleTypeHelp';
  const types={Role:'有名字或固定称谓的角色，如爷爷。',Other:'可单独辨认的临时角色，如游客。',Walla:'不可分辨个体台词的人群背景声。'};
  for(const [type,description] of Object.entries(types)){
   const label=node('label'),radio=node('input');radio.type='radio';radio.name='roleType';radio.value=type;radio.required=true;
   label.title=description;label.append(radio,node('span','',type));group.append(label);
   guide.append(node('div','',type+' · '+description));
  }
  group.append(guide);
  const showHelp=open=>{guide.hidden=!open;help.setAttribute('aria-expanded',String(open))};
  let pinned=false;
  showHelp(false);
  help.onpointerenter=e=>{if(e.pointerType==='mouse')showHelp(true)};
  help.onpointerleave=()=>{if(!pinned&&document.activeElement!==help)showHelp(false)};
  help.onfocus=()=>showHelp(true);
  help.onclick=()=>{pinned=!pinned;showHelp(pinned)};
  help.onblur=()=>{pinned=false;showHelp(false)};
  help.onkeydown=e=>{if(e.key==='Escape'&&!guide.hidden){e.preventDefault();e.stopPropagation();pinned=false;showHelp(false)}};
  const syncType=()=>{const current=roleKind(name.value,job.role_library);for(const radio of group.querySelectorAll('input'))radio.checked=radio.value===current};
  syncType();name.oninput=syncType;
  const expand=open=>{
   choices.hidden=!open;toggle.setAttribute('aria-expanded',String(open));
   if(open)for(const option of choices.querySelectorAll('[data-name]'))option.setAttribute('aria-pressed',String(option.dataset.name===name.value));
  };
  toggle.onclick=()=>expand(choices.hidden);
  for(const [value,total] of counts){
   const option=node('button','',value+' · '+total);option.type='button';option.dataset.name=value;
   CueTools.colorBadge(option,value,job);option.title=value+' · '+total+' 条台词';
   option.onclick=()=>{name.value=value;syncType();expand(false);name.focus()};choices.append(option);
  }
  const custom=node('button','roleCustom','＋ 自定义角色名');custom.type='button';
  custom.onclick=()=>{expand(false);name.value='';name.placeholder='输入角色名';syncType();name.focus()};choices.append(custom);
  const disposition=row&&field('角色归属',node('select'));
  if(disposition){
   disposition.add(new Option('指定角色',''));
   disposition.add(new Option('未注明角色','unnamed'));
   disposition.add(new Option('非角色','non_role'));
   disposition.value=row.role_disposition||'';
   const scope=node('small','','同一任务中，此原文角色字段对应的内容将标为非台词。');
   if(row.added||!(row.source_values?.role??row.non_role_field??row.role)?.trim())scope.textContent='本行内容将标为非台词。';
   disposition.parentElement.after(scope);
   disposition.onchange=()=>{
    scope.hidden=disposition.value!=='non_role';
    name.disabled=toggle.disabled=group.disabled=!!disposition.value;
    if(disposition.value)expand(false);
   };
   disposition.onchange();
  }
  return ()=>({name:disposition?.value?'':name.value,role_type:group.querySelector('input:checked').value,
               ...(disposition?{role_disposition:disposition.value}:{})});
 }
 function roleKind(name,library){
  if(library&&Object.hasOwn(library,name)){
   const stored=library[name];
   return ({'角色':'Role','NPC':'Other','群杂':'Walla','自定义':''})[stored]??stored;
  }
  if(/^(群杂|众人|人群|walla)($|\s*[-:：])/i.test(name))return 'Walla';
  return /群杂|游客|路人|男孩|女孩|村民/.test(name)?'Other':'Role';
 }
 function colorBadge(badge,name,job){
  badge.classList.add('castBadge');
  badge.dataset.kind=roleKind(name,job.role_library);badge.title=badge.dataset.kind;
  const color=job.actor_colors?.[name];
  badge.style.setProperty('--actor-color',color||'#e4e9e5');
  badge.style.setProperty('--badge-fill',color?'color-mix(in srgb,var(--actor-color) 34%,#101c1d)':'');
  badge.style.setProperty('--badge-edge',color?'color-mix(in srgb,var(--actor-color) 58%,transparent)':'');
 }
 function undoIcon(){
  const svg=document.createElementNS('http://www.w3.org/2000/svg','svg'),path=document.createElementNS(svg.namespaceURI,'path');
  svg.setAttribute('viewBox','0 0 24 24');svg.setAttribute('aria-hidden','true');svg.setAttribute('class','cueUndoIcon');
  path.setAttribute('d','M4 10h10a6 6 0 0 1 0 12M9 5l-5 5 5 5');svg.append(path);return svg;
 }
 function alignTimingIcon(){
  const svg=document.createElementNS('http://www.w3.org/2000/svg','svg');
  const boundaries=document.createElementNS(svg.namespaceURI,'path'),arrows=document.createElementNS(svg.namespaceURI,'path');
  svg.setAttribute('viewBox','0 0 16 16');svg.setAttribute('aria-hidden','true');svg.setAttribute('class','cueAlignTimingIcon');
  boundaries.setAttribute('d','M2.5 3.5v9m11-9v9');
  arrows.setAttribute('d','M5 8h6m-4-2-2 2 2 2m2-4 2 2-2 2');
  arrows.setAttribute('stroke-width','0.85');
  svg.append(boundaries,arrows);return svg;
 }
 function recognitionLabel(text){
  return (text||'').replace(/(?:MOSS\s*(?:原声转写|识别原声|转写)|实录转写)/gi,'对白识别').replace(/等待 MOSS 超时/gi,'等待对白识别超时');
 }
 function analysisStage(state){
  const phase=state.scr_analysis==='queued'?'transcribe':state.scr_analysis_phase;
  const steps=state.scr_analysis_steps;
  const stage=Array.isArray(steps)?steps.indexOf(phase):-1;
  return stage<0?'':('阶段 '+(stage+3)+'/'+(steps.length+2)+' · ');
 }
 function playbackSpace(e,play){
  if((e.code!=='Space'&&e.key!==' ')||e.defaultPrevented||e.isComposing||e.ctrlKey||e.altKey||e.metaKey)return;
  const target=e.target;
  if(target.closest?.('textarea,dialog,[role=textbox]')||target.isContentEditable||
     (target.tagName==='INPUT'&&!['checkbox','radio','range','button','reset','submit','file','image','color'].includes(target.type)))return;
  e.preventDefault();e.stopPropagation();
  if(!e.repeat)play();
 }
 return {playbackSpace,reviewOption,markText,comparisonLine,recognitionLabel,analysisStage,modal,roleFields,bindTimecodeInput,undoIcon,alignTimingIcon,workNoteIcon,resolveSplit,plainHint,screenInfo,trackHint,noteLabel,revisedText,trackComment,candidateLength,pendingCandidate,roleKind,colorBadge,singleExport,openExport,refreshExport,download,split,seam,rangeContext,centeredFollow,scrollFollowing,isRowBackground};
})();

// One amplitude sample per 10 ms, in 32-second chunks relative to media start.
class CueWaveform {
 constructor(svg,source){
  this.svg=svg;this.source=source;this.cache=new Map();this.wanted=[];this.loading=0;
 }
 update(lo,hi,rate,maxFrame){
  const pixelsPerSecond=100,chunkLength=3200;
  const start=lo/rate*pixelsPerSecond,end=hi/rate*pixelsPerSecond;
  this.svg.setAttribute('viewBox',start+' -255 '+(end-start)+' 510');
  const first=Math.max(0,Math.floor(start/chunkLength));
  const last=Math.ceil(Math.min(hi,maxFrame)/rate/32)-1;
  if(first===this.first&&last===this.last)return;
  this.first=first;this.last=last;
  this.wanted=Array.from({length:Math.max(0,last-first+1)},(_,i)=>first+i);
  for(const node of [...this.svg.children]){
   const chunk=Number(node.dataset.chunk);
   if(chunk<first||chunk>last)node.remove();
  }
  for(const chunk of this.wanted){
   const node=this.cache.get(chunk);
   if(node&&!node.parentNode)this.svg.append(node);
  }
  this.load();
 }
 load(){
  if(!this.svg.isConnected)return;
  for(const chunk of this.wanted){
   if(this.loading>=2)break;
   if(this.cache.has(chunk))continue;
   this.cache.set(chunk,null);this.loading++;
   this.fetchChunk(chunk).catch(()=>{
    // Playback and range editing stay usable while a media read is unavailable.
    setTimeout(()=>{if(this.cache.get(chunk)===null){this.cache.delete(chunk);this.load()}},15000);
   }).finally(()=>{this.loading--;this.load()});
  }
 }
 async fetchChunk(chunk){
  const response=await fetch(this.source+chunk);
  if(!response.ok)throw new Error('waveform '+response.status);
  const peaks=new Uint8Array(await response.arrayBuffer());
  if(!this.svg.isConnected)return;
  const path=document.createElementNS(this.svg.namespaceURI,'path');
  const points=[];
  for(let i=0;i<peaks.length;i++)points.push(i+','+(-peaks[i]));
  for(let i=peaks.length-1;i>=0;i--)points.push(i+','+peaks[i]);
  path.setAttribute('d',points.length?'M'+points.join(' ')+'Z':'');
  path.dataset.chunk=chunk;path.setAttribute('transform','translate('+chunk*3200+' 0)');
  this.cache.set(chunk,path);
  if(chunk>=this.first&&chunk<=this.last)this.svg.append(path);
  if(this.cache.size>12){
   for(const [key,node] of this.cache){
    if(node&&!node.parentNode)this.cache.delete(key);
    if(this.cache.size<=12)break;
   }
  }
 }
}

// Frame coordinates are relative to the media start. Hosts supply the timecode base.
/* Prototype scenes are independent of the editable script and use its frame clock. */
class ScrSceneRail {
 constructor(range, options){
  this.range=range;this.options=options;this.scenes=[];this.blocks=new Map();this.selected=null;
  this.summaries=[];this.sceneRows=new Map();this.task=null;
  this.panel=options.panel;this.panel.classList.add('sceneCard');this.panel.open=false;
  this.cardHeader=this.panel.querySelector('summary');
  this.cardHeader.innerHTML='<span class="sceneCardLabel">场景分析</span><button type="button" class="sceneCardCode" title="定位此场" disabled></button><span class="sceneCurrentNote"></span><span class="sceneCurrentDuration"></span>';
  this.currentCode=this.cardHeader.querySelector('.sceneCardCode');
  this.currentNote=this.cardHeader.querySelector('.sceneCurrentNote');
  this.currentDuration=this.cardHeader.querySelector('.sceneCurrentDuration');
  this.currentCode.onclick=event=>{
   if(!this.panel.open||!this.scenes.length)return;
   event.preventDefault();event.stopPropagation();
   const scene=this.scenes[0];this.select(scene);this.options.seek(scene.a);
  };
  this.sceneList=this.panel.querySelector('#chapterItems,#sceneAnalysisItems');
  const makeChapters=this.panel.querySelector('#makeChapters');
  if(makeChapters)makeChapters.hidden=true;
  this.element=document.createElement('div');this.element.className='sceneRail';this.element.hidden=true;
  this.element.innerHTML='<button type="button" class="sceneSwitch" aria-controls="mediaChapters" aria-expanded="false" title="展开或收起场次列表">场次</button><div class="sceneScale" tabindex="0" aria-label="分场标尺，可拖动空白区域圈场"><span class="scenePrompt"></span><span class="sceneGhost" hidden></span></div><span class="sceneAnnouncement" role="status"></span>';
  this.scale=this.element.querySelector('.sceneScale');
  this.element.querySelector('.sceneSwitch').setAttribute('aria-controls',this.panel.id);
  const switcher=this.element.querySelector('.sceneSwitch');
  const syncExpanded=()=>{
   switcher.setAttribute('aria-expanded',String(this.panel.open));
   this.showSceneHeader();
   if(this.panel.open)this.followSceneList();
  };
  switcher.onclick=()=>{
   this.panel.open=!this.panel.open;syncExpanded();
   if(this.panel.open){
    const target=this.scenes[0]&&(this.current===this.scenes[0]||!this.current)
      ?this.currentCode:this.sceneRows.get(this.current)||this.cardHeader;
    target.focus({preventScroll:true});
   }
  };
  this.panel.addEventListener('toggle',syncExpanded);
  const actions=document.createElement('div');actions.className='sceneCardActions';
  actions.innerHTML='<button type="button" data-scene-add title="在分场标尺上拖动圈场">手动圈场</button><button type="button" data-scene-play disabled>整场试听</button>';
  this.sceneList.after(actions);
  this.add=actions.querySelector('[data-scene-add]');
  this.play=actions.querySelector('[data-scene-play]');
  this.prompt=this.element.querySelector('.scenePrompt');
  this.ghost=this.element.querySelector('.sceneGhost');
  this.announce=this.element.querySelector('.sceneAnnouncement');
  const axis=range.querySelector('.rangeAxis');
  const timeRail=document.createElement('div');timeRail.className='sceneTimeRail';
  this.timeLabel=document.createElement('span');this.timeLabel.className='sceneTimeLabel';
  this.timeLabel.textContent='时间码';this.timeLabel.hidden=true;
  axis.before(timeRail);
  timeRail.append(this.timeLabel,axis);
  timeRail.after(this.element);
  this.add.onclick=()=>{this.armed=!this.armed;this.keyboardStart=null;this.refreshTools();if(this.armed)this.scale.focus()};
  this.play.onclick=()=>{const scene=this.selected||this.current;if(scene)options.listen(scene)};
  this.scale.onpointerdown=e=>this.startDrag(e);
  this.scale.onpointermove=e=>this.moveDrag(e);
  this.scale.onpointerup=e=>this.finishDrag(e);
  this.scale.onlostpointercapture=()=>this.cancelDrag();
  this.scale.onkeydown=e=>this.keydown(e);
 }
 segmentsFromScript(rows, intervals, max){
  const groups=[];
  let last=null;
  rows.forEach((row,index)=>{
   if(['excluded','merged'].includes(row.status))return;
   const title=String(row.section??'').trim();
   if(!title||/^R\d+$/i.test(title)){last=null;return}
   if(last?.title!==title){last={title,a:Infinity,b:-Infinity};groups.push(last)}
   const valid=pair=>pair&&Number.isSafeInteger(pair[0])&&Number.isSafeInteger(pair[1])&&pair[0]>=0&&pair[1]>pair[0];
   const pair=valid(row.scene_range)?row.scene_range:intervals[index];
   if(!valid(pair))return;
   last.a=Math.min(last.a,pair[0]);last.b=Math.max(last.b,pair[1]);
  });
  const result=[];
  for(const group of groups.filter(s=>Number.isFinite(s.a)).sort((a,b)=>a.a-b.a)){
   const a=Math.max(0,group.a,result.at(-1)?.b??0),b=Math.min(max,group.b);
   if(a<b)result.push({a,b,title:group.title,source:'script',tone:result.length%4});
  }
  return result;
 }
 segmentsFromSummaries(max){
  const scenes=[],rate=this.range.config.rate;
  for(const item of [...this.summaries].sort((left,right)=>left.start-right.start)){
   if(!Number.isFinite(item.start)||!Number.isFinite(item.end)||item.end<=item.start)continue;
   const a=Math.max(0,Math.round(item.start*rate),scenes.at(-1)?.b??0);
   const b=Math.min(max,Math.round(item.end*rate));
   if(a<b)scenes.push({a,b,title:'',source:'analysis',tone:scenes.length%4});
  }
  return scenes;
 }
 load(source){
  this.storageKey=source.key;
  let saved;
  try{saved=JSON.parse(localStorage.getItem(source.key))}catch{}
  this.scenes=this.options.fromSummaries
   ?this.segmentsFromSummaries(source.max)
   :this.segmentsFromScript(source.rows,source.intervals,source.max);
  if(Array.isArray(saved)){
   let last=0;
   this.scenes=saved.filter(s=>{
    if(!s||!Number.isSafeInteger(s.a)||!Number.isSafeInteger(s.b)||s.a<last||s.b<=s.a||s.b>source.max||typeof s.title!=='string')return false;
    last=s.b;return true;
   }).map((scene,index)=>({...scene,tone:[0,1,2,3].includes(scene.tone)?scene.tone:index%4}));
  }
  this.selected=null;this.armed=false;this.keyboardStart=null;
  this.redraw();
 }
 persist(){
  try{localStorage.setItem(this.storageKey,JSON.stringify(this.scenes))}
  catch{this.announce.textContent='浏览器无法保存分场，刷新后将还原。'}
 }
 refreshTools(){
  this.add.setAttribute('aria-pressed',String(Boolean(this.armed)));
  this.play.disabled=!(this.selected||this.current)||!this.options.canListen();
  this.prompt.textContent=this.armed?'拖动圈场，或用 Enter 标记起止点':this.scenes.length?'':'拖动空白处圈场';
 }
 describe(scene){
  const {stamp,rate}=this.range.config;
  const seconds=(scene.b-scene.a)/rate;
  const duration=seconds>=60?Math.floor(seconds/60)+' 分 '+(seconds%60).toFixed(1)+' 秒':seconds.toFixed(2)+' 秒';
  return {duration,tip:scene.title+' · '+stamp(scene.a)+' – '+stamp(scene.b)+' · '+duration+(scene.source==='script'?' · 来自台本':'')};
 }
 redraw(){
  for(const block of this.blocks.values())block.remove();
  this.blocks.clear();
  for(const scene of this.scenes){
   const block=document.createElement('div');block.className='sceneBlock';
   block.innerHTML='<button type="button" class="sceneName"><span class="sceneNumber" aria-hidden="true"></span></button><button type="button" class="sceneGrip" data-edge="a" aria-label="调整分场入点"></button><button type="button" class="sceneGrip" data-edge="b" aria-label="调整分场出点"></button>';
   block.scene=scene;block.dataset.tone=scene.tone;
   const name=block.firstElementChild;
   block.code=this.sceneCode(scene);
   name.onclick=()=>{this.select(scene);this.options.seek(scene.a)};
   name.ondblclick=()=>{if(this.options.canListen())this.options.listen(scene)};
   this.scale.append(block);this.blocks.set(scene,block);
   this.label(scene);
  }
  this.refreshTools();this.render();this.drawSceneList();
 }
 setSummaries(items){
  if(this.summaries===items)return;
  this.summaries=items;
  if(this.source)this.drawSceneList();
 }
 describeContent(scene){
  const rate=this.range.config.rate;
  const notes=this.summaries.filter(item=>{
   const middle=(item.start+item.end)*rate/2;
   return scene.a<=middle&&middle<scene.b;
  });
  const summaries=[...new Set(notes.map(item=>item.brief||item.summary).filter(Boolean))];
  const related=[...new Set(notes.flatMap(item=>item.related||[]).map(item=>item.episode+' · '+item.text))];
  if(summaries.length)return {text:summaries.join('；'),related};
  const index=this.source.intervals.findIndex((pair,i)=>pair&&scene.a<=pair[0]&&pair[0]<scene.b&&
   !['excluded','merged'].includes(this.source.rows[i]?.status));
  const text=index>=0?this.options.line(index):'';
  return {text:text?'台词：'+text:'暂无场景说明',related:[]};
 }
 drawSceneList(){
  this.sceneRows.clear();
  for(const scene of this.scenes){
   const row=document.createElement('button'),time=document.createElement('time');
   const code=document.createElement('span'),note=document.createElement('span');
   row.type='button';row.className='sceneCardItem';row.dataset.tone=scene.tone;
   time.className='sceneCardTime';time.textContent=this.range.config.stamp(scene.a);
   code.className='sceneCardCode';code.textContent=this.sceneCode(scene);
   note.className='sceneCurrentNote';
   const description=this.sceneDescription(scene);
   this.roleSummary(note,description.text);
   row.append(time,code,note);
   if(description.related.length){
    const related=document.createElement('small');
    related.textContent='关联事件 · '+description.related.join(' ／ ');
    row.append(related);
   }
   row.onclick=()=>{this.select(scene);this.options.seek(scene.a)};
   this.sceneRows.set(scene,row);
  }
  if(this.sceneRows.size)this.sceneList.replaceChildren(...this.sceneRows.values());
  else{
   const empty=document.createElement('p');empty.textContent='暂无分场，可在上方标尺圈场。';
   this.sceneList.replaceChildren(empty);
  }
  this.showCurrent(this.range.position,true);
 }
 showCurrent(frame,force=false){
  if(!this.source)return;
  const scene=this.scenes.find(item=>item.a<=frame&&frame<item.b);
  if(!force&&this.current===scene)return;
  this.sceneRows.get(this.current)?.removeAttribute('aria-current');
  this.current=scene;this.refreshTools();
  this.sceneRows.get(scene)?.setAttribute('aria-current','true');
  this.showSceneHeader();
  if(this.panel.open)this.followSceneList();
 }
 showSceneHeader(){
  const scene=this.panel.open?this.scenes[0]:this.current;
  this.currentCode.disabled=!this.panel.open||!scene;
  this.cardHeader.toggleAttribute('data-playing-scene',Boolean(this.panel.open&&scene&&scene===this.current));
  this.cardHeader.dataset.tone=scene?.tone??'';
  this.currentCode.textContent=scene?this.sceneCode(scene):'';
  this.roleSummary(this.currentNote,scene?this.sceneDescription(scene).text:
   this.scenes.length?'当前位置未分场':'在上方标尺拖动圈场');
  this.currentDuration.textContent=scene?this.describe(scene).duration:'';
 }
 followSceneList(){
  if(this.current===this.scenes[0]){this.sceneList.scrollTop=0;return}
  const row=this.sceneRows.get(this.current);
  if(!row)return;
  const viewport=this.sceneList.getBoundingClientRect(),rect=row.getBoundingClientRect();
  if(rect.top<viewport.top)this.sceneList.scrollTop+=rect.top-viewport.top;
  else if(rect.bottom>viewport.bottom)this.sceneList.scrollTop+=rect.bottom-viewport.bottom;
 }
 setTask(task){
  this.task=task;
  if(this.source)this.redraw();
 }
 sceneCode(scene){
  const task=this.task;
  const episode=String(task?.episode??task?.code??task?.name??'').match(/(?:^|\bEP\s*|第\s*)(\d{1,4})(?=$|\s|集|[_.-])/i)?.[1];
  const order=String(this.scenes.indexOf(scene)+1).padStart(2,'0');
  return episode?'E'+episode.padStart(2,'0')+'·'+order:order;
 }
 sceneDescription(scene){
  const description=this.describeContent(scene);
  const title=scene.title.replace(/^(?:第\s*|手动分场\s+)?\d{1,4}[A-Z]?(?:场|[.、-])?\s*/i,'');
  const text=title&&!description.text.includes(title)?title+' · '+description.text:description.text;
  return {...description,text};
 }
 roleSummary(node,text){
  const mapping=new Map();
  const identities=this.options.roleRows();
  for(const row of identities){
   if(row.role_disposition||!row.role)continue;
   mapping.set(row.role,row.role);
  }
  const ambiguous=new Set();
  for(const row of identities){
   const alias=row.source_values?.role?.trim(),canonical=row.role;
   if(!alias||alias.length<2||alias===canonical||!mapping.has(canonical))continue;
   if(mapping.has(alias)&&mapping.get(alias)!==canonical)ambiguous.add(alias);
   else mapping.set(alias,canonical);
  }
  const names=[...mapping.keys()].filter(name=>!ambiguous.has(name)||mapping.get(name)===name).sort((a,b)=>b.length-a.length);
  if(!names.length){node.textContent=text;return}
  const patterns=names.map(name=>{
   const escaped=name.replace(/[.*+?^\${}()|[\]\\]/g,'\\$&');
   return /^[a-z0-9]+$/i.test(name)?'\\b'+escaped+'\\b':escaped;
  });
  const parts=[];
  let last=0;
  for(const match of text.matchAll(new RegExp(patterns.join('|'),'gu'))){
   parts.push(text.slice(last,match.index));
   const badge=document.createElement('span'),name=mapping.get(match[0]);
   badge.className='bookRole sceneRoleBadge';badge.textContent=name;
   this.options.colorRole(badge,name);
   parts.push(badge);last=match.index+match[0].length;
  }
  parts.push(text.slice(last));
  node.replaceChildren(...parts);
 }
 label(scene){
  const block=this.blocks.get(scene),{tip}=this.describe(scene);
  block.firstElementChild.title=[block.code,tip].filter(Boolean).join(' · ');
  block.firstElementChild.setAttribute('aria-label',block.firstElementChild.title);
  for(const grip of block.querySelectorAll('[data-edge]'))grip.title=(grip.dataset.edge==='a'?'入点 ':'出点 ')+this.range.config.stamp(scene[grip.dataset.edge]);
 }
 select(scene){
  this.selected=scene;this.refreshTools();this.render();
 }
 paint(){
  const source=this.options.source();
  this.timeLabel.hidden=this.element.hidden=this.panel.hidden=!source;
  if(!source)return;
  this.source=source;
  if(this.storageKey!==source.key){
   this.load(source);
   if(this.options.zoomOnLoad)queueMicrotask(()=>{
    if(this.storageKey===source.key&&this.range.config){
     this.range.zoomAt(Math.min(source.max,this.range.config.rate*45),0,0);
    }
   });
  }
  this.render();this.showCurrent(this.range.position);
 }
 render(){
  const {lo,hi,span,position}=this.range;
  if(!span||!this.source)return;
  const pixelsPerFrame=this.scale.clientWidth/span;
  for(const [scene,block] of this.blocks){
   const {a,b}=this.drag?.scene===scene?this.drag.proposed:scene;
   block.hidden=a>=hi||b<=lo;
   if(block.hidden)continue;
   block.dataset.active=String(scene===this.selected);
   block.dataset.current=String(a<=position&&position<b);
   block.firstElementChild.setAttribute('aria-pressed',String(scene===this.selected));
   const visibleStart=Math.max(a,lo),visibleLength=Math.min(b,hi)-visibleStart;
   block.style.left=(visibleStart-lo)*100/span+'%';
   block.style.width=visibleLength*100/span+'%';
   const number=block.firstElementChild.firstElementChild;
   const capacity=visibleLength*pixelsPerFrame;
   if(number.textContent!==block.code)number.textContent=block.code;
   number.hidden=!block.code||capacity<block.code.length*7+8;
   block.children[1].hidden=a<lo;block.children[2].hidden=b>hi;
  }
  const ghost=this.drag&&!this.drag.scene&&this.drag.proposed;
  this.ghost.hidden=!ghost||ghost.a===ghost.b;
  if(!this.ghost.hidden){
   this.ghost.style.left=(ghost.a-lo)*100/span+'%';
   this.ghost.style.width=(ghost.b-ghost.a)*100/span+'%';
  }
 }
 gap(frame){
  if(this.scenes.some(s=>s.a<=frame&&frame<s.b))return null;
  return [this.scenes.findLast(s=>s.b<=frame)?.b??0,this.scenes.find(s=>s.a>frame)?.a??this.source.max];
 }
 limits(scene,edge){
  const index=this.scenes.indexOf(scene);
  return edge==='a'?[this.scenes[index-1]?.b??0,scene.b-1]:[scene.a+1,this.scenes[index+1]?.a??this.source.max];
 }
 frame(x){
  const rect=this.scale.getBoundingClientRect();
  const fraction=Math.max(0,Math.min(1,(x-rect.left)/rect.width));
  return Math.round(Math.max(0,Math.min(this.source.max,this.range.lo+fraction*this.range.span)));
 }
 startDrag(event){
  if(event.button!==0||!event.isPrimary||!this.options.canEdit())return;
  const edge=event.target.closest('[data-edge]')?.dataset.edge;
  const block=event.target.closest('.sceneBlock');
  if(!edge&&block)return;
  const scene=edge?block.scene:null,at=this.frame(event.clientX),limits=scene?this.limits(scene,edge):this.gap(at);
  if(!limits)return;
  event.preventDefault();
  this.options.pause();
  this.scale.setPointerCapture(event.pointerId);
  if(scene)this.select(scene);
  this.drag={id:event.pointerId,x:event.clientX,at,scene,edge,limits,proposed:scene?{a:scene.a,b:scene.b}:{a:at,b:at}};
 }
 moveDrag(event){
  const drag=this.drag;
  if(!drag||drag.id!==event.pointerId)return;
  const [min,max]=drag.limits,frame=this.frame(event.clientX);
  const target=drag.scene?drag.scene[drag.edge]+frame-drag.at:frame;
  const at=Math.max(min,Math.min(max,target));
  if(drag.scene)drag.proposed[drag.edge]=at;
  else if(Math.abs(event.clientX-drag.x)>=4)drag.proposed={a:Math.min(at,drag.at),b:Math.max(at,drag.at)};
  this.render();
 }
 finishDrag(event){
  const drag=this.drag;
  if(!drag||drag.id!==event.pointerId)return;
  this.moveDrag(event);
  this.drag=null;
  if(drag.scene)this.update(drag.scene,drag.proposed);
  else if(drag.proposed.a<drag.proposed.b)this.create(drag.proposed.a,drag.proposed.b);
  this.render();
 }
 cancelDrag(){
  if(!this.drag)return;
  this.drag=null;this.render();
 }
 create(a,b){
  let number=this.scenes.length+1;
  while(this.scenes.some(s=>s.title==='手动分场 '+number))number++;
  const before=this.scenes.findLast(s=>s.b<=a),after=this.scenes.find(s=>s.a>=b);
  const tone=[0,1,2,3].find(value=>value!==before?.tone&&value!==after?.tone);
  const scene={a,b,title:'手动分场 '+number,source:'manual',tone};
  this.scenes.push(scene);this.scenes.sort((first,second)=>first.a-second.a);
  this.selected=scene;this.armed=false;this.keyboardStart=null;
  this.persist();this.redraw();this.announce.textContent='已圈选'+scene.title;
 }
 update(scene,{a,b}){
  scene.a=a;scene.b=b;this.label(scene);this.persist();this.render();this.drawSceneList();
 }
 keydown(event){
  if(event.key==='Escape'&&(this.armed||this.drag)){
   event.stopPropagation();this.cancelDrag();this.armed=false;this.keyboardStart=null;this.refreshTools();return;
  }
  if(!this.options.canEdit())return;
  const edge=event.target.dataset.edge;
  if(edge&&['ArrowLeft','ArrowRight'].includes(event.key)){
   event.preventDefault();event.stopPropagation();
   const scene=event.target.closest('.sceneBlock').scene;
   const [min,max]=this.limits(scene,edge);
   const delta=(event.key==='ArrowLeft'?-1:1)*(event.shiftKey?10:1);
   this.update(scene,{a:scene.a,b:scene.b,[edge]:Math.max(min,Math.min(max,scene[edge]+delta))});
  }else if(this.armed&&event.target===this.scale&&event.key==='Enter'){
   event.preventDefault();event.stopPropagation();
   const at=Math.round(this.range.position);
   if(this.keyboardStart===null){this.keyboardStart=at;this.announce.textContent='已标记一点，请定位另一端后再按 Enter';return}
   const a=Math.min(at,this.keyboardStart),b=Math.max(at,this.keyboardStart),gap=this.gap(a);
   if(a<b&&gap&&b<=gap[1])this.create(a,b);
   else this.announce.textContent='所选范围与已有分场重叠，或没有有效长度。';
  }
 }
}

customElements.define('cue-range',class extends HTMLElement{
 connectedCallback(){
  if(this.lanes)return;
  this.queue=Promise.resolve();this.rangeWrites=[];this.pending=0;this.failed=false;this.conflicts=0;
  this.innerHTML='<div class="rangeHead"><strong>字幕轨</strong><output></output></div><div class="rangeAxis" role="slider" tabindex="0" aria-label="字幕标尺定位"><span></span><b></b><span></span></div><div class="rangeBody"><div class="rangeLabels"><span>原声转写</span><span title="已确认的正式台词">定稿台词</span><span class="sharedLaneLabel" title="候选台词、叠加台词和上屏提示">辅助轨</span></div><div class="rangeViewport"><div class="rangeLanes"></div><i class="rangePlayhead" aria-hidden="true"></i><i class="rangeSnap" hidden aria-hidden="true"></i></div></div><div class="rangeFoot"><span>拖两端调边界，拖中间平移</span><small class="rangeStatus" role="status"></small><button type="button" class="rangeUndo" disabled>撤销</button><button type="button" class="listen">▷ 试听区段</button></div>';
  this.speech=document.createElement('div');this.speech.className='syncSpeech';
  this.querySelector('.rangeLanes').before(this.speech);
  this.io=document.createElement('div');this.io.className='syncIO';
  this.io.hidden=true;
  for(const edge of ['IN','OUT']){
   const field=document.createElement('time');field.dataset.edge=edge;
   field.setAttribute('aria-label',edge==='IN'?'所选条目入点':'所选条目出点');this.io.append(field);
  }
  this.querySelector('.rangeHead strong').after(this.io);

  this.lanes=this.querySelector('.rangeLanes');this.guide=this.querySelector('.rangeSnap');
  this.querySelector('.rangeFoot span').title='底边加深表示播放头所在句。拖至相邻字幕边缘会吸附，按住 Option / Alt 可自由拖动';
  for(const [label,factor,title] of [['−',2,'缩小时间轴'],['＋',.5,'放大时间轴']]){
   const button=document.createElement('button');button.className='rangeZoom';button.type='button';button.textContent=label;button.title=title;button.setAttribute('aria-label',title);
   button.onclick=()=>{if(this.config&&!this.config.recording)this.zoomAt(this.span*factor,(this.lo+this.hi)/2,.5)};
   this.querySelector('output').before(button);
  }
  this.zoomSlider=document.createElement('input');this.zoomSlider.type='range';this.zoomSlider.className='rangeZoomSlider';
  this.zoomSlider.min=0;this.zoomSlider.max=1000;this.zoomSlider.setAttribute('aria-label','时间轴缩放');
  this.querySelector('.rangeZoom').after(this.zoomSlider);
  this.zoomSlider.oninput=()=>{
   if(!this.config||this.config.recording)return;
   const extent=Math.max(this.config.rate,this.config.max);
   this.zoomAt(extent*(this.config.rate/extent)**(this.zoomSlider.value/1000),(this.lo+this.hi)/2,.5);
  };
  const axis=this.querySelector('.rangeAxis');
  const seek=e=>{
   if(!this.config||this.config.recording||e.button!==0)return;
   const rect=this.lanes.getBoundingClientRect();
   const frame=Math.round(this.lo+(e.clientX-rect.left)*(this.hi-this.lo)/rect.width);
   seekAt(Math.max(0,Math.min(frame,this.config.seekMax??this.config.max)));
  };
  const seekAt=frame=>{
   this.config.seek(frame);
   this.setTime(frame,frame,true);
  };
  axis.title='点击定位播放头 · 按住向下拖放大、向上拖缩小';
  axis.setAttribute('aria-description','左右方向键逐帧定位。按住标尺向下拖动放大，向上拖动缩小。');
  axis.onpointerdown=e=>{
   if(!e.isPrimary||e.button!==0||!this.config||this.config.recording||this.pointerEditing)return;
   const rect=this.lanes.getBoundingClientRect();
   if(!rect.width)return;
   // A ruler click seeks the running transport directly. Editing a clip still pauses.
   const rollingSeek=this.config.rollingSeek;
   if(!rollingSeek)this.config.pauseEditing?.();
   const fractionAt=x=>Math.max(0,Math.min(1,(x-rect.left)/rect.width));
   const left=this.lo,span=this.span,fraction=fractionAt(e.clientX),anchor=left+fraction*span;
   const head=this.querySelector('.rangePlayhead');
   const frameAt=x=>Math.max(0,Math.min(Math.round(left+fractionAt(x)*span),this.config.seekMax??this.config.max));
   let gesture=null;
   const preview=x=>{
    head.style.setProperty('--ruler-target',100*(frameAt(x)-left)/span+'%');
    head.classList.add('rulerPreview');
   };
   axis.setPointerCapture(e.pointerId);
   preview(e.clientX);
   const move=event=>{
    if(event.pointerId!==e.pointerId||!this.config||this.config.recording)return;
    const dx=Math.abs(event.clientX-e.clientX),dy=event.clientY-e.clientY;
    if(!gesture&&Math.max(dx,Math.abs(dy))>=8){
     gesture=Math.abs(dy)>dx?'zoom':'seek';
     if(gesture==='zoom'){
      head.classList.remove('rulerPreview');axis.classList.add('zooming');
     }
    }
    if(gesture==='zoom')this.zoomAt(span*2**(-dy/96),anchor,fraction);
    else preview(event.clientX);
   };
   axis.onpointermove=move;
   axis.onpointerup=up=>{
    if(up.pointerId!==e.pointerId||!this.config||this.config.recording)return;
    move(up);
    if(gesture==='zoom')return;
    const target=frameAt(up.clientX);
    if(!rollingSeek?.(target))seekAt(target);

   };
   axis.onlostpointercapture=()=>{
    head.classList.remove('rulerPreview');head.style.removeProperty('--ruler-target');
    axis.classList.remove('zooming');axis.onpointermove=axis.onpointerup=axis.onlostpointercapture=null;
   };
  };
  axis.onkeydown=e=>{
   if(!['ArrowLeft','ArrowRight'].includes(e.key)||this.config?.recording)return;
   e.preventDefault();e.stopPropagation();const frame=this.position+(e.key==='ArrowLeft'?-1:1)*(e.shiftKey?10:1);
   seekAt(Math.max(0,Math.min(frame,this.config.seekMax??this.config.max)));
  };
  const viewport=this.querySelector('.rangeViewport');
  // The hand comes from the OS, just like the cue band. Only its chevrons are drawn here.
  const arrows=document.createElement('i');
  arrows.className='panChevrons';arrows.hidden=true;arrows.setAttribute('aria-hidden','true');
  viewport.append(arrows);
  const placeArrows=e=>{
   if(e.pointerType!=='mouse'||!this.config||this.config.recording||
      e.target.closest('button,[data-part]')||this.pointerEditing){arrows.hidden=true;return}
   const rect=viewport.getBoundingClientRect();
   arrows.hidden=e.clientX<rect.left||e.clientX>rect.right||e.clientY<rect.top||e.clientY>rect.bottom;
   arrows.style.transform='translate('+Math.round(e.clientX-rect.left-viewport.clientLeft-16)+'px,'+
    Math.round(e.clientY-rect.top-viewport.clientTop-5)+'px)';
  };
  viewport.addEventListener('pointerover',placeArrows);
  viewport.addEventListener('pointermove',placeArrows);
  viewport.addEventListener('pointerleave',()=>{arrows.hidden=true});

  const wheel=e=>{
   if(!this.config||this.config.recording||this.pointerEditing||e.ctrlKey||e.metaKey)return;
   const width=viewport.clientWidth;
   const delta=Math.abs(e.deltaX)>Math.abs(e.deltaY)?e.deltaX:e.deltaY;
   if(!delta||!width)return;
   const pixels=delta*(e.deltaMode===1?16:e.deltaMode===2?width:1);
   e.preventDefault();
   if(!this.browsing)this.config.pauseEditing?.();
   this.panTo(this.lo+pixels*this.span/width);
  };
  this.querySelector('.rangeBody').addEventListener('wheel',wheel,{passive:false});
  axis.addEventListener('wheel',wheel,{passive:false});
  viewport.onpointerdown=e=>{
   if(!e.isPrimary||e.button!==0||e.target.closest('button,[data-part]')||!this.config||this.config.recording)return;
   const rect=viewport.getBoundingClientRect(),startX=e.clientX,startLo=this.lo;
   let moved=false;
   viewport.classList.add('panning');
   viewport.setPointerCapture(e.pointerId);
   viewport.onpointermove=move=>{
    if(move.pointerId!==e.pointerId)return;
    const dx=move.clientX-startX;
    if(!moved&&Math.abs(dx)<4)return;
    if(!moved)this.config.pauseEditing?.();
    moved=true;this.panTo(startLo-dx*this.span/rect.width);
   };
   viewport.onpointerup=up=>{if(up.pointerId===e.pointerId&&!moved)seek(up)};
   viewport.onlostpointercapture=()=>{viewport.classList.remove('panning');viewport.onpointermove=viewport.onpointerup=viewport.onlostpointercapture=null};
  };
  this.lanes.onpointerdown=e=>{
   const target=e.target.closest('[data-part]');
   if(!target)return;
   if(!e.isPrimary||e.button!==0||this.failed||this.pointerEditing||this.config.recording)return;
   e.stopPropagation();
   const lane=target.closest('.rangeLane'),row=Number(lane.dataset.row);
   this.linkedSegment=null;
   this.selectedHintId=null;
   if((this.config.tracks?.insert||this.config.multiSelect)&&!this.config.temporary&&(e.shiftKey||e.metaKey||e.ctrlKey)){
    e.preventDefault();
    if(!this.placed.some(cue=>cue.row===row)||this.dirty||this.pending)return;
    this.config.pauseEditing?.();
    const hasAnchor=this.placed.some(cue=>cue.row===this.pickAnchor);
    const anchor=hasAnchor?this.pickAnchor:row;
    if(!hasAnchor&&!this.activate(target))return;
    this.pickAnchor=anchor;
    const picks=new Set(this.picks??[anchor]);
    if(e.shiftKey){
     const ordered=this.placed.map(cue=>cue.row),a=ordered.indexOf(anchor),b=ordered.indexOf(row);
     if(a<0||b<0)return;
     if(!e.metaKey&&!e.ctrlKey)picks.clear();
     for(const id of ordered.slice(Math.min(a,b),Math.max(a,b)+1))picks.add(id);
    }else if(row!==anchor||this.picks){
     if(picks.has(row))picks.delete(row);else picks.add(row);
    }
    if(picks.size===1){
     const [only]=picks;
     const band=this.lanes.querySelector('[data-row="'+only+'"] [data-part="both"]');
     if(band&&this.activate(band))this.pickAnchor=only;
     this.picks=picks;
    }else this.picks=picks;
    const active=picks.has(row)?row:[...picks].at(-1);
    if(active==null)this.io.hidden=true;else this.showSelectionTime(null,active);
    this.paintPicks();
    this.dispatchEvent(new Event('rangepicks'));return;
   }
   if(this.config.readOnly){
    e.preventDefault();this.config.select(row);
    if(!this.config.reviewWorkspace&&this.config.row===row&&this.pair[0]!=null)this.config.locate?.(this.pair[0]);
    return;
   }
   const sentence=e.target.closest('.rangeSentence');
   const sentenceAt=Number(sentence?.dataset.at),sentenceEnd=Number(sentence?.dataset.end);
   const hintGesture=target.matches('.linkedHint')||target.closest('.hintLane')&&target.dataset.part==='both';
   if(!this.activate(target))return;
   this.selectedHintId=hintGesture?this.items.find(item=>item.row===row)?.cueId:null;this.paint();
   this.pickAnchor=row;this.picks=null;this.paintPicks();this.dispatchEvent(new Event('rangepicks'));
   e.preventDefault();
   const config=this.config,part=target.dataset.part,control=this.activeLane.querySelector('[data-part="'+part+'"]');
   control.classList.add('pointerFocus');
   this.pointerEditing=true;control.focus({preventScroll:true});this.lanes.dataset.dragPart=part;this.lanes.setPointerCapture(e.pointerId);
   const x=e.clientX,w=this.track.getBoundingClientRect().width,length=this.hi-this.lo,original=this.pair.slice();
   const whole=part==='both'&&original[0]!=null;
   const from=original[0]==null?this.pendingPlacement(this.items.find(item=>item.row===row)):original;
   if(!from){delete this.lanes.dataset.dragPart;this.pointerEditing=false;this.lanes.releasePointerCapture(e.pointerId);return}
   const initialFrame=this.position,initialBrowsing=this.browsing;
   const grabOffset=initialFrame>=from[0]&&initialFrame<from[1]?initialFrame-from[0]:0;
   const edges=whole?[]:config.catalog().filter(c=>c.row!==config.row&&c.a!=null&&c.b!=null);
   const radius=Math.min(6*length/w,Math.max(1,Math.round(config.rate*0.16)));
   this.showSnap(null);
   let dragged=false,moveFrame=0;
   const movedLane=this.activeLane;
   const resetOffset=()=>{movedLane?.style.removeProperty('transform')};
   const move=ev=>{
    if(ev.pointerId!==e.pointerId||this.config!==config)return;
    // At low zoom a whole frame can be less than three pixels.
    if(Math.abs(ev.clientX-x)>=Math.min(3,w/(2*length)))dragged=true;
    if(!dragged)return;
    const drawnShift=(ev.clientX-x)*length/w;
    if(whole){
     const shift=Math.max(config.min-from[0],Math.min(config.max-from[1],drawnShift));
     const frames=Math.round(shift);
     this.pair=[from[0]+frames,from[1]+frames];
     movedLane.style.transform='translateX('+shift*w/length+'px)';
     if(!this.io.hidden&&this.ioRow===row)this.writeTimes(this.pair);
     return;
    }
    const delta=Math.round(drawnShift);
    const snap=ev.altKey||part==='both'?null:this.findSnap(part,from,delta,edges,radius);
    this.showSnap(snap?.frame??null);this.adjust(part,snap?.delta??delta,from);
    if(config.positionDrag){
     const frame=part==='out'?this.pair[1]:this.pair[0]+(part==='both'?grabOffset:0);
     if(this.position!==frame){this.position=frame;this.browsing=true;config.positionDrag(frame);this.paint()}
    }
    if(part==='both'){
     // Follow the pointer between frame boundaries. The saved pair stays frame-aligned.
     const unclamped=this.pair[0]===from[0]+delta;
     const offset=!snap&&unclamped?ev.clientX-x-delta*w/length:0;
     this.activeLane.style.transform='translateX('+offset+'px)';
    }
   };
   this.lanes.onpointermove=ev=>{
    cancelAnimationFrame(moveFrame);
    moveFrame=requestAnimationFrame(()=>move(ev));
   };
   const finish=()=>{
    cancelAnimationFrame(moveFrame);this.pointerEditing=false;delete this.lanes.dataset.dragPart;resetOffset();
    this.lanes.onpointermove=this.lanes.onpointerup=this.lanes.onpointercancel=this.lanes.onlostpointercapture=null;
   };
   this.lanes.onpointerup=up=>{
    if(up.pointerId!==e.pointerId)return;
    if(this.config!==config){finish();return}
    move(up);
    if(dragged&&whole&&this.dirty)config.preview?.(...this.pair,part);
    finish();
    if(dragged){
     if(whole&&!this.dirty)return;
     const at=whole?this.pair[0]+grabOffset:this.position;
     if(whole&&config.positionDrag){this.position=at;this.browsing=true}
     this.commit();
     config.positionDrag?.(at,true,false);
     if(!this.guide.hidden)this.guideTimer=setTimeout(()=>this.showSnap(null),260);
    }
    else if(hintGesture){
     const last=this.lastHintClick,at=performance.now(),id=config.row;
     if(last&&last.row===id&&at-last.at<500&&Math.abs(x-last.x)<6){this.lastHintClick=null;config.editHint?.(id)}
     else{this.lastHintClick={row:id,at,x};config.locateHint?.(id)}
    }else{
     if(original[0]!=null)config.locate?.(sentenceAt>=original[0]&&sentenceAt<original[1]?sentenceAt:original[0]);
     if(part==='both'){config.edit?.(config.row);config.highlightSource?.(config.row)}
     if(sentence&&sentenceAt<sentenceEnd&&this.ioRow===row)this.writeTimes([sentenceAt,sentenceEnd]);
    }
    if(dragged||!hintGesture)this.lastHintClick=null;
   };
   this.lanes.onpointercancel=this.lanes.onlostpointercapture=ev=>{
    if(ev.pointerId!==e.pointerId)return;
    finish();
    if(dragged&&this.config===config){
     this.setPair(...original);
     if(!whole){
      if(original[0]!=null)config.preview?.(...original,part);
      if(config.positionDrag){
       this.position=initialFrame;this.browsing=initialBrowsing;
       config.positionDrag(initialFrame,true,false);this.paint();
      }
     }
    }
    this.showSnap(null);
   };
  };
  this.lanes.addEventListener('focusout',e=>e.target.classList.remove('pointerFocus'));
  this.lanes.onkeydown=e=>{
   e.target.classList.remove('pointerFocus');
   const target=e.target.closest('[data-part]');if(!target||this.config.recording||this.failed)return;
   if(e.key==='Enter'){
    e.preventDefault();
    if(this.config.reviewWorkspace){this.config.edit?.(Number(target.closest('.rangeLane').dataset.row));return}
    if(this.activate(target)){
     if(this.pair[0]!=null)this.config.locate?.(this.pair[0]);
     this.config.edit?.(this.config.row);
    }
    return;
   }
   if(!['ArrowLeft','ArrowRight'].includes(e.key))return;
   e.preventDefault();e.stopPropagation();if(!this.activate(target))return;
   this.activeLane.querySelector('[data-part="'+target.dataset.part+'"]').focus({preventScroll:true});
   const from=this.pair[0]==null?this.pendingPlacement(this.items.find(item=>item.row===this.config.row)):this.pair;
   if(from){this.adjust(target.dataset.part,(e.key==='ArrowRight'?1:-1)*(e.shiftKey?10:1),from);this.commit()}
  };
  for(const type of ['pointerover','pointerout','focusin','focusout']){
   this.addEventListener(type,e=>{
    if(this.config?.tracks?.linkCandidates&&e.target.closest('.syncSpeech,.rangeLanes')){
     cancelAnimationFrame(this.linkFrame);
     this.linkFrame=requestAnimationFrame(()=>this.paintCandidateLinks());
    }
   });
  }
  this.querySelector('.rangeUndo').prepend(CueTools.undoIcon());
  this.querySelector('.rangeUndo').onclick=()=>this.config?.undo();
  this.listenButton=this.querySelector('.listen');
  this.listenButton.onclick=()=>this.config.listen(...this.pair);
 }
 panTo(left){
  this.browsing=true;
  this.lo=Math.max(-this.span/2,Math.min(this.config.max-this.span/2,left));
  this.hi=this.lo+this.span;
  if(this.lo<this.windowLeft||this.hi>this.windowRight)this.windowTracks();
  this.paint();
 }
 zoomAt(span,anchor,fraction){
  this.span=Math.max(Math.round(this.config.rate),Math.min(this.config.max||this.span,span));
  this.panTo(anchor-fraction*this.span);
 }
 commit(){
  if(!this.dirty||this.failed)return;
  const config=this.config,[a,b]=this.pair;
  config.a=a;config.b=b;
  const item=this.items.find(c=>c.row===config.row);item.a=a;item.b=b;
  config.apply(a,b);this.layoutTracks();this.paint();
  if(config.temporary)return;
  const write={config,a,b};
  const last=this.rangeWrites.at(-1);
  if(last?.config.row===config.row){
   this.rangeWrites[this.rangeWrites.length-1]=write;
   return;
  }
  this.rangeWrites.push(write);
  this.pending++;
  this.querySelector('.rangeStatus').textContent='正在保存…';
  this.refreshUndo();
  if(this.pending===1)this.queue=this.queue.then(()=>this.flushRanges());
 }
 async flushRanges(){
  const status=this.querySelector('.rangeStatus');
  let config;
  while(this.rangeWrites.length){
   const write=this.rangeWrites.shift();
   config=write.config;
   try{
    await config.persist(write.a,write.b);
    this.pending--;
   }catch(e){
    this.failed=true;
    this.rangeWrites.length=0;
    status.textContent='区段未保存，刷新后核对。'+e.message;
    if(e.status===409&&config.recoverConflict){
     this.conflicts++;
     try{
      await config.recoverConflict();
      this.failed=false;
      status.textContent='其他窗口已更新区段，请核对后重新拖动';
     }catch{status.textContent='区段同步失败，请刷新后重试'}
    }
    this.pending=0;
    this.refreshUndo();
    return;
   }
  }
  status.textContent='已自动保存';
  this.refreshUndo();
  config?.refreshAfterSave?.();
 }
 activate(target){
  const row=Number(target.closest('.rangeLane').dataset.row);
  if(row!==this.config.row&&this.dirty){this.querySelector('.rangeStatus').textContent='请先保存或取消当前句的手输修改。';return false}
  // Stop playback follow before selecting a bar so it cannot redirect the gesture.
  this.config.pauseEditing?.();
  if(row!==this.config.row){
   this.switching=true;
   try{this.config.select(row)}finally{this.switching=false}
  }
  if(this.config?.row!==row||this.config.readOnly)return false;
  this.showSelectionTime(null,row);
  return true;
 }
 findSnap(part,[start,end],delta,edges,radius){
  const {min,max}=this.config;
  let best=null;
  function consider(frame,edge){
   const shift=frame-edge,distance=Math.abs(shift-delta);
   if((shift===0&&delta!==0)||distance>radius||(best&&distance>=best.distance))return;
   const a=part==='out'?start:start+shift,b=part==='in'?end:end+shift;
   if(a>=min&&b<=max&&b>a)best={frame,delta:shift,distance};
  }
  for(const other of edges){
   if(part!=='out')consider(other.b,start);
   if(part!=='in')consider(other.a,end);
  }
  return best;
 }
 showSnap(frame){
  clearTimeout(this.guideTimer);this.snapFrame=frame;this.guide.hidden=frame==null;
  if(frame!=null)this.guide.style.left=100*(frame-this.lo)/this.span+'%';
 }
 adjust(part,delta,from){
  const [a,b]=from,{min,max}=this.config,clamp=(v,lo,hi)=>Math.max(lo,Math.min(hi,v));
  let start=a,end=b;
  if(part==='both'){const shift=clamp(delta,min-a,max-b);start+=shift;end+=shift}
  else if(part==='in')start=clamp(a+delta,min,b-1);
  else end=clamp(b+delta,a+1,max);
  this.setPair(start,end);this.config.preview?.(start,end,part);
 }
 refreshUndo(){
  const button=this.querySelector('.rangeUndo');if(!button)return;
  const label=this.config?.undoLabel?.();
  button.disabled=!label||!!this.pending||this.failed;
  button.title=(label?'撤销'+label:'暂无可撤销的编辑')+'（⌘Z / Ctrl+Z）';
 }
 get dirty(){return !!this.config&&(this.pair[0]!==this.config.a||this.pair[1]!==this.config.b)}
 setRange(config){
  if(!(config?.tracks?.insert||config?.multiSelect)||config.selectionScope!==this.config?.selectionScope||config.temporary||
     (!this.picks?.size&&config.row!==this.config?.row)){this.picks=null;this.pickAnchor=null}
  if(!config?.tracks?.insert||config.row!==this.config?.row)this.io.hidden=true;
  this.showSnap(null);
  this.dataset.readOnly=String(Boolean(config?.readOnly));
  this.classList.toggle("syncReview",!!(config?.tracks?.insert||config?.reviewWorkspace));
  this.classList.toggle("mediaTracks",!!config?.tracks);
  this.speech.inert=Boolean(config?.temporary);
  if((config?.waveSource??null)!==(this.waveform?.source??null)){
   this.waveform?.svg.remove();this.waveform=null;
   if(config?.waveSource){
    const svg=document.createElementNS('http://www.w3.org/2000/svg','svg');
    svg.classList.add('rangeWave');svg.setAttribute('aria-hidden','true');svg.setAttribute('preserveAspectRatio','none');
    this.lanes.before(svg);this.waveform=new CueWaveform(svg,config.waveSource);
   }
  }
  this.querySelector('.rangeFoot span').textContent=config?.readOnly?'语音转写 · 原始时段':'滚轮浏览时间线 · 拖字幕中部平移，两端调边界';
  this.listenButton.hidden=!config;
  this.listenButton.disabled=!config?.listen||config.a==null||config.recording;
  this.querySelector('.rangeAxis').setAttribute('aria-disabled',String(Boolean(config?.recording)));
  this.pointerEditing=false;
  const keepView=this.switching||((config?.keepView||this.scrollFollow===false)&&Boolean(this.config)&&Number.isFinite(this.lo));
  if(config?.selectionScope!==this.config?.selectionScope||!config?.tracks?.linkCandidates)this.linkedSegment=null;
  this.pickerKey=null;this.browsing=Boolean(keepView);this.hidden=!config;this.config=config;this.refreshUndo();this.dispatchEvent(new Event('rangechange'));if(!config)return;
  if(!this.pending&&!this.failed)this.querySelector('.rangeStatus').textContent='';
  this.pair=[config.a,config.b];
  {
   const durations=config.context.filter(c=>c.a!=null).map(c=>c.b-c.a).sort((a,b)=>a-b);
   this.span??=Math.max(Math.round(config.rate*6),(durations[Math.floor(durations.length/2)]??0)*4);
   this.position=config.position;
   if(!keepView)this.lo=this.position-this.span/2;
   this.hi=this.lo+this.span;
   this.layoutTracks();
  }
  this.paint();
 }
 layoutTracks(){
  this.lanes.classList.add('fixedTracks');
  const all=this.config.catalog(),ends=[];
  // Assign by time over the entire document, so viewport entry never changes a cue's lane.
  this.placed=all.filter(c=>c.a!=null).sort((a,b)=>a.a-b.a||a.row-b.row);
  this.laneHeight=this.config.tracks?30:26;
  let laneCount;
  if(this.config.tracks){

   laneCount=2;
  }else{
   this.placed.forEach((cue,index)=>{
    let lane=index%2;
    if(ends[lane]>cue.a){lane=ends.findIndex(end=>end==null||end<=cue.a);if(lane<0)lane=ends.length}
    cue.lane=lane;ends[lane]=cue.b;
   });
   laneCount=Math.max(2,ends.length);
  }
  const pendingStart=this.config.tracks?laneCount:ends.length;
  this.pendingItems=this.config.review&&!this.config.showUnplaced?[]:all.filter(c=>c.a==null&&this.config.context.some(item=>item.row===c.row)).map((c,i)=>({...c,lane:pendingStart+i}));
  this.baseLanes=Math.max(laneCount,pendingStart+this.pendingItems.length);
  this.windowTracks();
 }
 placeDialogue(visible){
  const lanes=[[],[]];
  // Pack each track separately. Touching endpoints can share a row.
  for(const cue of visible){
   const primary=!(cue.pendingMatch||cue.screenHint||cue.added);
   const usePrimary=primary&&(!lanes[0].length||lanes[0][0].b<=cue.a);
   const slots=lanes[usePrimary?0:1];
   const overlaps=slots.filter(other=>other.b>cue.a);
   cue.overlap=overlaps.length>0||(primary&&!usePrimary);
   if(primary&&!usePrimary)lanes[0][0].overlap=true;
   for(const other of overlaps)other.overlap=true;
   let slot=slots.findIndex(other=>other.b<=cue.a);
   if(slot<0)slot=slots.length;
   slots[slot]=cue;cue.lane=usePrimary?0:slot+1;
  }
  this.auxStart=Math.max(1,lanes[0].length);

  this.baseLanes=this.auxStart+Math.max(1,lanes[1].length);
  this.querySelector('.rangeLabels').style.gridTemplateRows='50px '+(this.auxStart*this.laneHeight)+'px 30px';
 }
 windowTracks(){
  this.windowLeft=this.lo-this.span/2;this.windowRight=this.hi+this.span/2;
  const visible=this.placed.filter(c=>c.row===this.config.row||(c.b>=this.windowLeft&&c.a<=this.windowRight));
  if(this.config.tracks){
   this.placeDialogue(visible);
   for(const [i,item] of this.pendingItems.entries())item.lane=this.baseLanes+i;
   this.baseLanes+=this.pendingItems.length;
  }
  this.renderTracks([...visible,...this.pendingItems]);
 }
 paintPicks(){
  for(const lane of this.lanes.children)lane.classList.toggle('multiPicked',this.picks?.has(Number(lane.dataset.row))??false);
 }
 setWorkNoteCues(ids){
  this.workNoteCues=new Set(ids);
  this.items?.forEach((item,i)=>this.markWorkNote(this.trackNodes[i],item));
  if(this.config)this.paint();
 }
 markWorkNote(lane,item){
  const noted=this.workNoteCues?.has(item.cueId)??false;
  const band=lane.querySelector('.rangeBand');
  let marker=lane.querySelector('.rangeWorkNote');
  band.classList.toggle('hasWorkNote',noted);
  if(!noted){marker?.remove();band.removeAttribute('aria-description');return}
  band.setAttribute('aria-description','有工作备注');
  if(!marker){
   marker=document.createElement('span');marker.className='rangeWorkNote';
   marker.setAttribute('aria-hidden','true');marker.append(CueTools.workNoteIcon());band.append(marker);
  }
 }
 // The handles, edits and IDs stay on the single saved cue. Split only its
 // painted label, retaining inline highlights and their original text offsets.
 renderSentences(label,item){
  const parts=item.sentences;
  label.classList.toggle('sentenceStrip',Boolean(parts?.length));
  label.parentElement.classList.toggle('speechAligned',Boolean(parts?.some(p=>p.speech)));
  if(!parts?.length)return;
  const nodes=Array.from(label.childNodes);
  const strip=document.createDocumentFragment();
  let offset=0,idx=0;
  for(const part of parts){
   const span=document.createElement('span');
   span.className='rangeSentence';span.dataset.at=part.at;span.dataset.end=part.end;
   span.style.left=(100*(part.at-item.a)/(item.b-item.a))+'%';
   span.style.width=(100*(part.end-part.at)/(item.b-item.a))+'%';
   span.title=this.config.stamp(part.at)+' – '+this.config.stamp(part.end)+' · '+part.text;
   const end=part.offset+part.text.length;
   while(idx<nodes.length&&offset<end){
    const node=nodes[idx],next=offset+node.textContent.length;
    const copy=node.cloneNode(false);
    copy.textContent=node.textContent.slice(Math.max(0,part.offset-offset),end-offset);
    span.append(copy);
    if(next>end)break;
    offset=next;idx++;
   }
   strip.append(span);
  }
  label.replaceChildren(strip);
 }
 renderTracks(items){
  const nodes=new Map([...this.lanes.children].map(n=>[Number(n.dataset.row),n]));
  this.items=items;this.trackNodes=[];
  const nextInLane=[];
  this.nextStarts=new Map();
  for(const item of items.slice().reverse()){
   if(item.a==null)continue;
   this.nextStarts.set(item.row,nextInLane[item.lane]);
   nextInLane[item.lane]=item.a;
  }
  for(const item of items){
   let lane=nodes.get(item.row);
   if(!lane){
    lane=document.createElement('div');lane.className='rangeLane';lane.dataset.row=item.row;
    lane.innerHTML='<div class="rangeTrack"><div class="rangeBand" data-part="both" role="slider" tabindex="0"><span></span></div><button type="button" data-part="in"></button><button type="button" data-part="out"></button></div>';
    this.lanes.append(lane);
   }
   nodes.delete(item.row);lane.classList.toggle('multiPicked',this.picks?.has(item.row)??false);
   const active=item.row===this.config.row;lane.classList.toggle('activeLane',active);lane.classList.toggle('addedLane',Boolean(item.added));lane.classList.toggle('transcriptLane',Boolean(item.fromTranscript));lane.classList.toggle('hintLane',Boolean(item.screenHint));
   if(typeof item.pendingMatch==='boolean')lane.dataset.reviewState=item.pendingMatch?'candidate':'approved';
   else delete lane.dataset.reviewState;
   lane.style.top=(item.lane*this.laneHeight)+'px';
   lane.style.order=this.trackNodes.length;
   const track=lane.firstElementChild,label=track.firstElementChild.firstElementChild;
   if(item.diffPositions?.length){
    ScrDelivery.markText(label,item.text,item.diffPositions);
   }else if(item.speechMarks?.length){
    const chars=Array.from(item.text);
    let cursor=0;
    label.replaceChildren();
    for(const [start,end] of [...item.speechMarks].sort((a,b)=>a[0]-b[0])){
     if(end<=cursor)continue;
     label.append(chars.slice(cursor,start).join(''));
     const added=document.createElement('span');added.className='insertedSpeech';
     added.textContent=chars.slice(Math.max(start,cursor),end).join('');
     label.append(added);cursor=end;
    }
    label.append(chars.slice(cursor).join(''));
   }else label.textContent=item.text;
   if(item.screenHint)label.textContent=item.note||item.text;
   this.renderSentences(label,item);
   if(item.differenceLabel){
    const difference=document.createElement('b');difference.className='rangeDifference';
    difference.textContent=item.differenceLabel;label.prepend(difference);
   }
   const band=track.firstElementChild;
   band.dataset.role=item.overlap&&item.role?item.role:'';
   const linked=item.differenceLabel&&(item.recognizedSpeech?'识别：'+item.recognizedSpeech:item.speechSegments?.length?'有对应转写':'无对应转写');
   band.title=[item.differenceLabel,item.role,item.screenHint?item.note:item.text,linked].filter(Boolean).join(' · ');
   band.setAttribute('aria-label',band.title);
   this.markWorkNote(lane,item);
   let hint=lane.querySelector('.linkedHint');
   if(item.note&&!item.screenHint){
    if(!hint){
     hint=document.createElement('button');hint.type='button';hint.className='linkedHint';lane.append(hint);
    }
    hint.textContent=item.note;hint.setAttribute('aria-label','上屏提示 · '+item.note);
    hint.disabled=!this.config.editHint||this.config.recording;
    hint.dataset.part='both';hint.onclick=e=>{if(!e.detail)this.config.editHint?.(item.row)};
   }else hint?.remove();
   for(const [i,verb] of ['平移','调整入点','调整出点'].entries()){const control=track.children[i];control.setAttribute('aria-label',(this.config.readOnly?'定位':verb)+' · '+(item.screenHint?item.note:item.text))}
   let approve=track.querySelector('.approveCue');
   const alignOriginal=Boolean(item.alignToOriginal&&this.config.alignTiming);
   const align=alignOriginal||Boolean(item.alignToSpeech&&this.config.alignTiming);
   band.classList.toggle('alignTimingBand',align);
   if(!align)band.classList.remove('alignTimingAttached');
   if(align||(this.config.tracks?.approve&&!this.config.temporary&&item.a!=null&&item.pendingMatch)){
    if(!approve){
     approve=document.createElement('button');approve.type='button';approve.className='approveCue';
     track.append(approve);
    }
    if(!approve.firstChild||approve.classList.contains('alignCue')!==align){
     approve.classList.toggle('alignCue',align);
     if(align)approve.replaceChildren(CueTools.alignTimingIcon());
     else approve.textContent='↑';
    }
    approve.classList.toggle('alignOriginalCue',alignOriginal);
    approve.title=alignOriginal?'对齐原声':align?'对齐实录':'确认加入正式台词';
    approve.setAttribute('aria-label',approve.title+' · '+item.text);
    approve.onclick=align?()=>this.config.alignTiming?.(item,approve):()=>this.config.tracks.approve(item.row,approve);
   }else approve?.remove();
   let pending=lane.querySelector('.pendingCue');
   if(item.a==null&&!this.config.placePending){
    if(!pending){pending=document.createElement('button');pending.type='button';pending.className='pendingCue';lane.append(pending)}
    pending.textContent=(this.config.showUnplaced?'待定位':'待拍')+' · '+item.text;pending.onclick=()=>this.config.edit?.(item.row);
   }else pending?.remove();
   this.trackNodes.push(lane);
   if(active){this.activeLane=lane;this.track=track}
  }
  for(const node of nodes.values())node.remove();
 }
 showSelectionTime(segment,row){
  if(!this.config?.tracks?.insert)return;
  const speech=this.config.tracks.segments[segment];
  const item=this.placed.find(c=>c.row===row);
  const pair=segment!=null&&speech?[Math.floor(speech.start*this.config.rate+1e-8),Math.ceil(speech.end*this.config.rate-1e-8)]:
   row===this.config.row?this.pair:item?[item.a,item.b]:null;
  this.ioRow=row;this.io.hidden=!pair;
  if(pair)this.writeTimes(pair);
 }
 writeTimes(pair){
  this.io.querySelectorAll('time').forEach((field,i)=>{
   const text=pair?.[i]!=null?this.config.stamp(pair[i]):'—';
   field.textContent=text;field.dataset.compact=text.replace(/^00:/,'');
   field.title=field.getAttribute('aria-label')+' · '+text;
   field.setAttribute('aria-description',text);
  });
 }
 setPair(a,b){
  this.pair=[a,b];
  if(!this.io.hidden&&this.ioRow===this.config.row)this.writeTimes(this.pair);
  this.paint();
 }
 setTime(frame,visual=frame,recenter=false){
  if(!this.config||this.pointerEditing)return;
  if(this.scrollFollow===false&&!recenter){
   if(this.browsing&&this.position===frame)return;
   this.browsing=true;this.position=frame;this.paint();
   return;
  }
  const left=visual-this.span/2;
  if(!recenter&&this.position===frame&&(this.browsing||this.lo===left))return;
  this.browsing=false;
  this.position=frame;this.lo=left;this.hi=this.lo+this.span;
  if(this.lo<this.windowLeft||this.hi>this.windowRight)this.windowTracks();
  this.paint();
 }
 paintSpeech(){
  const {segments,insertions,insert}=this.config.tracks;
  const visible=new Set();
  for(const [k,s] of segments.entries()){
   const a=Math.floor(s.start*this.config.rate+1e-8),b=Math.ceil(s.end*this.config.rate-1e-8);
   if(!s.text.trim()||b<=this.lo||a>=this.hi)continue;
   visible.add(k);
   let button=this.speechButtons.get(k);
   if(!button){
    button=document.createElement('button');button.type='button';button.onclick=()=>{
     if(this.config.tracks.linkCandidates)this.linkedSegment=k;
     this.config.tracks.select(k);this.showSelectionTime(k,null);
    };
    this.speechButtons.set(k,button);this.speech.append(button);
   }
   const diffKey=s.diffPositions?.join(',')||'';
   if(button.textContent!==s.text||(button.dataset.diff||'')!==diffKey){
    if(diffKey)ScrDelivery.markText(button,s.text,s.diffPositions);else button.textContent=s.text;
    button.title=s.text;button.dataset.diff=diffKey;
   }
   button.dataset.segment=k;
   button.style.left=(100*(a-this.lo)/this.span)+'%';
   button.style.width=(100*(b-a)/this.span)+'%';
   const suggestion=insertions?.[k];
   let arrow=this.mergeButtons.get(k);
   if(suggestion){
    if(!arrow){
     arrow=document.createElement('button');arrow.type='button';arrow.className='speechMerge';arrow.textContent='↓';
     arrow.dataset.mergeSegment=k;this.mergeButtons.set(k,arrow);this.speech.append(arrow);
    }
    if(arrow.suggestion!==suggestion){
     arrow.suggestion=suggestion;arrow.title=(suggestion.standalone?'按转写时段独立添加：':'并入对应台词：')+suggestion.text;
     arrow.setAttribute('aria-label',arrow.title);arrow.onclick=()=>insert(k,suggestion);
    }
    button.classList.add('hasInsertion');
    arrow.style.left=(100*(b-this.lo)/this.span)+'%';
    arrow.style.width='min(22px,'+(100*(b-a)/this.span*.38)+'%)';
    button.style.paddingRight='min(22px,'+(100*(b-a)/this.span*.38)+'%)';
   }else{button.classList.remove('hasInsertion');button.style.paddingRight=''}
   const on=a<=this.position&&this.position<b;button.classList.toggle('onAir',on);
  }
  for(const [k,button] of this.speechButtons)if(!visible.has(k)){button.remove();this.speechButtons.delete(k)}
  for(const [k,arrow] of this.mergeButtons)if(!visible.has(k)||!insertions?.[k]){arrow.remove();this.mergeButtons.delete(k)}
  if(!visible.has(this.linkedSegment))this.linkedSegment=null;
 }
 paintCandidateLinks(){
  const enabled=Boolean(this.config?.tracks?.linkCandidates);
  if(!enabled&&!this.linksWereEnabled)return;
  this.linksWereEnabled=enabled;
  const speech=enabled&&this.speech.querySelector('[data-segment]:is(:hover,:focus-visible)');
  const band=enabled&&this.lanes.querySelector('.rangeBand:is(:hover,:focus-visible)');
  const segment=speech?Number(speech.dataset.segment):this.linkedSegment;
  const sourceRow=band?Number(band.closest('.rangeLane').dataset.row):this.config?.row;
  const segments=enabled?this.items.find(item=>item.row===sourceRow)?.speechSegments:[];
  const hasMatch=enabled&&this.items.some(item=>item.speechSegments?.includes(segment));
  for(const [index,button] of this.speechButtons||[])button.classList.toggle('linkedCandidate',Boolean(segments?.includes(index)||hasMatch&&index===segment));
  for(const [index,item] of (this.items||[]).entries()){
   this.trackNodes[index].classList.toggle('linkedSpeech',Boolean(enabled&&item.speechSegments?.includes(segment)));
  }
 }
 pendingPlacement(item){
  if(!item||!this.config.placePending||item.row!==this.config.row)return null;
  const {min,max,rate}=this.config;
  const length=Math.min(max-min,CueTools.candidateLength(item.text||item.note,rate));
  if(length<1)return null;
  const start=Math.max(min,Math.min(max-1,Math.round(this.position)));
  return [start,Math.min(max,start+length)];
 }
 paint(){
  if(this.config.tracks){this.speechButtons??=new Map();this.mergeButtons??=new Map();this.paintSpeech()}
  const [a,b]=this.pair,{stamp,rate}=this.config;
  const extent=Math.max(rate,this.config.max);
  this.zoomSlider.disabled=!!this.config.recording||extent===rate;
  this.zoomSlider.value=extent>rate?1000*Math.log(extent/this.span)/Math.log(extent/rate):0;
  this.zoomSlider.setAttribute('aria-valuetext','显示 '+(this.span/rate).toFixed(1)+' 秒');
  if(this.snapFrame!=null)this.guide.style.left=100*(this.snapFrame-this.lo)/this.span+'%';
  this.waveform?.update(this.lo,this.hi,rate,this.config.max);
  const step=rate*Math.max(1,Math.round(this.span/(rate*8)));
  const viewport=this.querySelector('.rangeViewport'),phase=Math.floor(this.lo/step)*step-this.lo;
  const ruler=this.querySelector('.rangeAxis');
  ruler.style.setProperty('--tick',100*step/this.span+'%');
  ruler.style.setProperty('--offset',100*phase/this.span+'%');
  viewport.style.setProperty('--step',100*step/this.span+'%');
  viewport.style.setProperty('--phase',100*phase/this.span+'%');
  const head=this.querySelector('.rangePlayhead'),relative=this.browsing?(this.position-this.lo)/this.span:.5;
  head.style.left=(relative*100)+'%';head.hidden=relative<0||relative>1;
  const live=this.config.live?.(this.config.row,this.position),pair=live===undefined?this.pair:live;
  this.querySelector('output').textContent=pair&&pair[0]!=null?stamp(pair[0])+' → '+stamp(pair[1])+' · '+((pair[1]-pair[0])/rate).toFixed(2)+' 秒':'待定位';
  const axis=this.querySelector('.rangeAxis');axis.setAttribute('aria-valuenow',this.position);axis.setAttribute('aria-valuetext',stamp(this.position));axis.setAttribute('aria-valuemax',this.config.seekMax??this.config.max);axis.children[1].textContent=stamp(this.browsing?Math.round((this.lo+this.hi)/2):this.position);axis.firstElementChild.textContent=this.lo>=0?stamp(Math.round(this.lo)):"";axis.lastElementChild.textContent=stamp(Math.round(this.hi));
  this.sceneRail?.paint();
  const pixelsPerFrame=this.lanes.clientWidth/this.span;
  const occupied=[],hints=[];
  this.items.forEach((item,i)=>{
   const active=item.row===this.config.row,live=this.config.live?.(item.row,this.position);
   const actual=(live===undefined?(active?this.pair:[item.a,item.b]):live)??[null,null];
   const suggested=actual[0]==null?this.pendingPlacement(item):null;
   const [start,end]=suggested||actual;
   const lane=this.trackNodes[i],pending=lane.querySelector('.pendingCue');
   lane.classList.toggle('selectedHint',Boolean(active&&this.selectedHintId&&item.cueId===this.selectedHintId));
   lane.classList.toggle('unplacedCue',Boolean(suggested));
   if(pending)pending.hidden=start!=null;
   const hint=lane.querySelector('.linkedHint');
   const track=lane.firstElementChild;track.hidden=start==null;
   if(hint)hint.hidden=start==null||end<=this.lo||start>=this.hi;
   if(start==null)return;
   const left=100*(start-this.lo)/this.span;
   const width=100*(end-start)/this.span;
   const [band,first,last,approve]=track.children;
   const barPixels=(end-start)*pixelsPerFrame;
   band.classList.toggle('withRole',Boolean(band.dataset.role)&&barPixels>=120);
   band.classList.toggle('compactHint',Boolean(item.screenHint)&&barPixels<72);
   track.style.setProperty('--grip-width',Math.min(16,Math.max(2,barPixels/3))+'px');
   band.style.left=left+'%';band.style.width=width+'%';
   if(item.lane>=1&&end>this.lo&&start<this.hi)(occupied[item.lane]??=[]).push([start,end]);
   if(hint&&!hint.hidden){
    const visibleLeft=Math.max(0,left);
    hint.style.left=visibleLeft+'%';hint.style.width=Math.max(0,Math.min(100,left+width)-visibleLeft)+'%';
    hints.push({hint,start,end,ownerLane:item.lane});
   }
   band.hidden=end<=this.lo||start>=this.hi;first.hidden=start<this.lo||start>=this.hi;last.hidden=end<=this.lo||end>this.hi;
   if(approve?.classList.contains('alignCue')){
    approve.hidden=band.hidden;
    const limit=Math.min(this.hi,this.nextStarts.get(item.row)??this.hi);
    const after=(limit-end)*pixelsPerFrame>=24;
    const visibleWidth=Math.max(0,Math.min(end,this.hi)-Math.max(start,this.lo))*pixelsPerFrame;
    const grip=after||last.hidden?0:Math.min(4,visibleWidth/4);
    const size=after?24:Math.min(24,Math.max(0,visibleWidth-grip));
    // Extend the fill to the OUT edge without taking the drag target.
    approve.style.setProperty('--align-grip',grip+'px');
    approve.classList.toggle('alignInset',!after);
    approve.style.width=size+'px';
    approve.style.left=after?(left+width)+'%':'max(0px, calc('+Math.min(100,left+width)+'% - '+(size+grip)+'px))';
    band.classList.toggle('alignTimingAttached',after);
    track.style.setProperty('--align-icon-space',(after?0:size+grip)+'px');
   }else if(approve){
    approve.style.width='';
    approve.hidden=last.hidden;
    const fitsAfter=(this.hi-end)*pixelsPerFrame>=24;
    const fitsBefore=(start-this.lo)*pixelsPerFrame>=24;
    approve.style.left=fitsAfter?(left+width)+'%':fitsBefore?'calc('+left+'% - 24px)':'calc(100% - 24px)';
    approve.style.top=fitsAfter||fitsBefore?'2px':'-24px';
   }
   const playing=start<=this.position&&this.position<end;
   band.classList.toggle('onAir',playing);
   if(item.sentences?.length){
    const children=band.firstElementChild.children;
    item.sentences.forEach((part,n)=>children[n]?.classList.toggle('currentSentence',
     playing&&part.at<=this.position&&this.position<part.end));
   }
   first.style.left=left+'%';last.style.left=(left+width)+'%';
   band.setAttribute('aria-valuenow',start);band.setAttribute('aria-valuetext',stamp(start)+' 到 '+stamp(end));
   band.setAttribute('aria-valuemin',active?this.config.min:0);band.setAttribute('aria-valuemax',active?this.config.max-(end-start):Math.max(this.hi,end));
  });
  // Hints share the owner's interval. Stack only the overlapping auxiliary items.
  let count=this.baseLanes;
  for(const {hint,start,end,ownerLane} of hints){
   let slot=this.config.tracks?this.auxStart:this.baseLanes;
   while(occupied[slot]?.some(([a,b])=>a<end&&start<b))slot++;
   (occupied[slot]??=[]).push([start,end]);
   hint.style.top=((slot-ownerLane)*this.laneHeight+2)+'px';
   count=Math.max(count,slot+1);
  }
  this.lanes.style.height=count*this.laneHeight+'px';
  this.paintCandidateLinks();
 }
});
{
 const sheet=document.createElement('style');sheet.textContent=`
 .rangeZoom{display:none}.syncReview .rangeZoom{display:block}.syncReview .rangeZoom:first-of-type{margin-left:auto}
 .syncSpeech,.syncIO{display:none}
 .syncReview .rangeHead output{display:none}
 cue-range{--range-dialogue-fill:#c4d9cc;--range-dialogue-playing-fill:#37765a}
 .mediaTracks{--lane-label-width:68px}
 .rangeLabels{display:none}
 .mediaTracks .rangeAxis{min-height:25px;margin-left:var(--lane-label-width)}
 .mediaTracks .rangeBody{display:grid;grid-template-columns:var(--lane-label-width) minmax(0,1fr)}
 .mediaTracks .rangeLabels{display:grid;grid-template-rows:50px 30px 30px;align-content:start;padding-top:1px;font-weight:600}
 .rangeBody .rangeViewport{overflow:clip}
 .mediaTracks .rangeAxis{font-size:12px}
 .mediaTracks .syncSpeech,.mediaTracks .rangeLanes{position:relative}
 .mediaTracks .syncSpeech{display:block;height:30px;margin-bottom:20px}
 .mediaTracks .rangeWave{top:30px;height:20px}
 .syncSpeech button{position:absolute;top:2px;height:26px;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;border:1px solid #9ab5a4;background:#f1f8f3;color:#294638;padding:0 3px;font:13px system-ui}
 .mediaTracks .rangeLane{height:30px}
 .mediaTracks .fixedTracks{background-size:100% 30px;background-image:linear-gradient(to bottom,transparent 29px,#dbe5de 29px)}
 .mediaTracks :is(.syncSpeech button,.rangeBand){box-sizing:border-box;height:26px;font:13px/24px system-ui;border-radius:4px}
 .mediaTracks .syncSpeech .hasInsertion{padding-left:1px;text-overflow:clip}
 .mediaTracks .syncSpeech .speechMerge{transform:translateX(-100%);padding:0;border:0;border-left:1px solid #91bda6;
 border-radius:0 4px 4px 0;background:#d2e9da;color:#144e36;font:700 16px/24px system-ui;text-overflow:clip;z-index:1}
 .mediaTracks .syncSpeech .speechMerge:hover,.mediaTracks .syncSpeech .speechMerge:focus-visible{background:#246047;color:white}
 .syncSpeech button.onAir{border-color:#74a58a;background:#e0f0e5}
 .rangeZoomSlider{display:none}.syncReview .rangeZoomSlider{display:block;min-width:0;width:clamp(50px,8vw,112px);height:26px;padding:0;margin:0;accent-color:#397958;cursor:ew-resize}
 .rangeHead>strong{font-size:15px;font-weight:650}
 .syncReview .rangeHead{min-height:40px}
 .syncReview .syncIO:not([hidden]){display:flex;align-items:baseline;gap:10px;white-space:nowrap}
 .syncIO time{display:inline-flex;align-items:baseline;gap:3px;color:#54675b;font:12px/1.3 ui-monospace,monospace;font-variant-numeric:tabular-nums}
 .syncIO time:before{content:attr(data-edge);font:11px/1 system-ui;color:#67796e}
 cue-range{display:block;background:#f6f9f7;color:#273f32;border:1px solid #bbcdc1;border-radius:7px;padding:7px 10px;font:13px system-ui,sans-serif}cue-range[hidden]{display:none}
 .rangeHead,.rangeFoot,.rangeAxis{display:flex;gap:6px;align-items:center;flex-wrap:wrap}.rangeHead output{margin-left:auto;font:12px ui-monospace,monospace}
 .rangeAxis{display:grid;grid-template-columns:1fr auto 1fr;margin:5px 1px 2px;color:#667b70;font:12px ui-monospace,monospace}.rangeAxis b{color:#315d49}.rangeAxis span:last-child{text-align:right}
 .rangeViewport{position:relative;overflow:hidden;border:1px solid #cddbd2;border-radius:5px;background:repeating-linear-gradient(90deg,#d5e2d9 var(--phase) calc(var(--phase) + 1px),transparent calc(var(--phase) + 1px) calc(var(--phase) + var(--step))),#edf3ef}
 button.followToggle{display:inline-flex;align-items:center;justify-content:center;gap:5px;flex:none;min-height:30px;border:1px solid #a9bcb0;background:white;border-radius:5px;color:#40594c;padding:3px 8px;font:13px system-ui,sans-serif;white-space:nowrap}
 button.followToggle:before{content:"";width:14px;height:14px;background:currentColor;mask:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='black' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M12 2v6m-3-3 3 3 3-3M4 12h16m-8 10v-6m-3 3 3-3 3 3'/%3E%3C/svg%3E") center/contain no-repeat}
 button.followToggle[aria-pressed=true]{background:#e3f0e7;border-color:#42705a;color:#194e38}
 .rangeWave{position:absolute;inset:0;width:100%;height:100%;fill:#cecece;pointer-events:none}
 .rangeViewport{touch-action:pan-y;cursor:grab}.rangeViewport.panning{cursor:grabbing}
 .panChevrons{position:absolute;left:0;top:0;width:32px;height:10px;z-index:5;pointer-events:none;
 background:center/contain no-repeat url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 10' fill='none' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='m4 2-3 3 3 3m24-6 3 3-3 3' stroke='white' stroke-width='3'/%3E%3Cpath d='m4 2-3 3 3 3m24-6 3 3-3 3' stroke='%23252a27' stroke-width='1.5'/%3E%3C/svg%3E")}
 .rangeViewport:has(:is(button,[data-part]):hover):not(.panning) .panChevrons{visibility:hidden}
 .rangeLanes{position:relative;display:flex;flex-direction:column}.fixedTracks{background:repeating-linear-gradient(to bottom,transparent 0 25px,#dbe5de 25px 26px)}
 .fixedTracks .rangeLane{position:absolute;inset-inline:0;border:0;pointer-events:none}.fixedTracks [data-part],.fixedTracks .pendingCue{pointer-events:auto}
 .rangeLane{position:relative;min-width:0;height:26px}.rangeLane+.rangeLane{border-top:1px solid #dbe5de}
 .rangeAxis{cursor:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='24' height='24' viewBox='0 0 24 24' fill='white' stroke-linejoin='round' stroke-linecap='round'%3E%3Cpath d='M4 2l13.6 11.6-6-.2 3.2 6.1-3.3 1.6-3-6.6-4.3 4z' stroke='white' stroke-width='3.1'/%3E%3Cpath d='M4 2l13.6 11.6-6-.2 3.2 6.1-3.3 1.6-3-6.6-4.3 4z' stroke='%23243b31' stroke-width='1.55'/%3E%3C/svg%3E") 4 2,default;touch-action:none;user-select:none;-webkit-user-select:none;min-height:25px;padding-bottom:4px;box-sizing:border-box;outline:none;background:repeating-linear-gradient(90deg,#95ad9e var(--offset) calc(var(--offset) + 1px),transparent calc(var(--offset) + 1px) calc(var(--offset) + var(--tick))) bottom / 100% 4px no-repeat}
 .rangeAxis.zooming{cursor:ns-resize}.rangeAxis[aria-disabled=true]{cursor:default}.rangeAxis:focus{outline:none}.rangeAxis:focus-visible b{text-decoration:underline;text-underline-offset:2px}
 .rangeLane{cursor:inherit}.rangeLane .pendingCue{position:absolute;inset:1px auto 1px 6px;max-width:95%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font:12px system-ui;color:#53675c;background:transparent;border:0;padding:0 4px}
 .rangeTrack{height:100%;position:relative;touch-action:none}
 .rangeBand{position:absolute;top:2px;bottom:2px;border-radius:3px;background:var(--range-dialogue-fill);color:#274535;cursor:grab;touch-action:none;overflow:hidden;min-width:1px;padding:0 4px;font:12px/21px system-ui;text-align:left;white-space:nowrap;text-overflow:ellipsis}.rangeBand:active{cursor:grabbing}.activeLane .rangeBand{background:#acd0b8;color:#183d29;box-shadow:inset 0 0 0 1px #47755c}.rangeBand:hover{box-shadow:inset 0 0 0 1px #56816a}.rangeBand.onAir{background:var(--range-dialogue-playing-fill);color:white}
 .rangeWorkNote{position:absolute;right:0;bottom:0;z-index:2;display:grid;place-items:center;width:12px;height:12px;border-radius:3px;background:var(--work-note-fill,#f9eee3);color:var(--work-note-ink,#624a39);pointer-events:none}
 .rangeWorkNote .workNoteIcon{width:9px;height:9px}
 .rangeLane.addedLane:not([data-review-state]) .rangeBand{background:#f7e8ce;color:#513a1b;box-shadow:inset 0 0 0 1px #ad895a}.rangeLane.addedLane.activeLane:not([data-review-state]) .rangeBand{background:#f5dcae;box-shadow:inset 0 0 0 2px #8b6637}
 .rangeLane[data-review-state="approved"]{--cue-fill:var(--range-dialogue-fill);--cue-edge:#397a5a}
 .rangeLane[data-review-state="approved"].activeLane{--cue-fill:#acd0b8}
 .rangeLane[data-review-state="approved"] .rangeBand.onAir{background:var(--range-dialogue-playing-fill);color:white}
 .rangeLane[data-review-state="approved"] .rangeBand.onAir .insertedSpeech{color:#fff0b0}
 .rangeLane[data-review-state="candidate"]{--cue-fill:var(--dialogue-candidate-fill);--cue-edge:#866227}
 .rangeDifference{background:#f4daa0;color:#573b11;padding:1px 4px;margin-inline-end:4px;border-radius:2px;font-size:12px}
 .syncSpeech button.linkedCandidate,.rangeLane.linkedSpeech .rangeBand{outline:2px solid #93661d;outline-offset:-2px}
 .rangeLane[data-review-state] :is(.rangeBand,.pendingCue){background:var(--cue-fill);color:#233e32}
 .rangeLane[data-review-state].activeLane .rangeBand{box-shadow:inset 0 0 0 1px var(--cue-edge)}
 .rangeLane[data-review-state] .rangeBand.onAir{box-shadow:inset 0 -2px var(--cue-edge)}
 .rangeLane.transcriptLane[data-review-state=approved] .rangeBand{background:#c1e7d2;color:#195335;box-shadow:inset 0 -2px #609b79}
 .rangeLane.transcriptLane[data-review-state=approved] .rangeBand.onAir{background:#2e7452;color:#fff}
 .fixedTracks .linkedHint{position:absolute;box-sizing:border-box;height:26px;min-height:0;min-width:0;margin:0;padding:0 5px;border:1px solid #bd9dce;border-radius:4px;background:#eee4f3;color:#59396d;overflow:hidden;white-space:nowrap;text-overflow:ellipsis;text-align:left;font:13px/24px system-ui;pointer-events:auto}
 .fixedTracks .linkedHint{cursor:grab;touch-action:none}.fixedTracks .linkedHint:active{cursor:grabbing}
 .fixedTracks .linkedHint:hover{border-color:#80648f}
 #docRange .rangeLane.selectedHint .linkedHint,#docRange .rangeLane.selectedHint.hintLane .rangeBand{outline:2px solid #171917;outline-offset:-2px}
 .fixedTracks .linkedHint:disabled{opacity:1;pointer-events:none}
 .revisionInk{color:#75439b;text-decoration:underline;text-underline-offset:.16em;text-decoration-thickness:1.5px;font-weight:600}
 .rangeBand .insertedSpeech{color:#123e76;font-weight:650;text-decoration:underline;text-underline-offset:2px}
 .rangeTrack button[data-part]{position:absolute;top:2px;bottom:2px;width:var(--grip-width,10px);min-width:0;min-height:0;border:0;border-radius:2px;padding:0;background:transparent;cursor:ew-resize;touch-action:none}
 .syncReview .rangeBand{padding-inline:calc(var(--grip-width,10px) / 2 + 3px)}
 .rangeBand>.sentenceStrip:first-child{display:block;position:absolute;inset:0;max-width:none}
 .rangeSentence{position:absolute;box-sizing:border-box;top:0;bottom:0;padding:0 5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;box-shadow:inset 1px 0 currentColor}
 .rangeSentence:first-child{padding-left:10px;box-shadow:none}
 .rangeBand.onAir .rangeSentence:not(.currentSentence){background:#ffffff24}
 .rangeBand.onAir .currentSentence{font-weight:700;text-decoration:underline;text-underline-offset:3px}
 .rangeLane[data-review-state=approved] .rangeBand.speechAligned{background:transparent;box-shadow:none}
 cue-range[data-read-only=true] .rangeBand{cursor:pointer}
 .rangeBand.speechAligned .rangeSentence{pointer-events:auto;background:var(--cue-fill);color:#233e32;border-radius:3px;box-shadow:inset 0 0 0 1px var(--cue-edge)}
 .rangeBand.speechAligned .rangeSentence.currentSentence{background:var(--range-dialogue-playing-fill);color:white}
 .rangeBand.hasWorkNote{padding-inline-end:14px}
 .rangeLanes[data-drag-part],.rangeLanes[data-drag-part] *{cursor:ew-resize!important}
 .rangeLanes[data-drag-part=both],.rangeLanes[data-drag-part=both] *{cursor:grabbing!important}
 .rangeBand.withRole::before{content:attr(data-role) ' · ';font-weight:600}
 .rangeTrack{user-select:none;-webkit-user-select:none}
 .rangeTrack button[data-part="out"]{transform:translateX(-100%)}
 .rangeTrack button[data-part]::before{content:'';position:absolute;inset:0}
 .rangeTrack button[data-part=in]::before{left:-4px}
 .rangeTrack button[data-part=out]::before{right:-4px}
 .rangeTrack button[data-part]:focus-visible:not(.pointerFocus)::after{content:'';position:absolute;top:3px;bottom:3px;width:3px;background:#26523f;border-radius:2px;pointer-events:none}
 .rangeTrack button[data-part=in]::after{left:0}.rangeTrack button[data-part=out]::after{right:0}
 .rangeTrack button[data-part]:hover{background:transparent}
 cue-range .rangeTrack :is([data-part],.approveCue):focus{outline:none}
 cue-range .rangeTrack .rangeBand:focus-visible:not(.pointerFocus)>span,cue-range .approveCue:focus-visible{text-decoration:underline;text-underline-offset:3px}
 .rangeLane.unplacedCue .rangeBand,.rangeLane.unplacedCue .rangeBand.onAir{background:var(--dialogue-candidate-fill,#fff0b8);color:#4d401d}
 .rangeLane.unplacedCue .rangeBand::before{content:'待定位 · '}
 .mediaTracks .rangeLabels>span{position:relative}
 .overlapPicker{position:absolute;inset:3px 2px auto auto;width:18px;height:20px;min-width:0;min-height:0;appearance:none;text-align:center;text-align-last:center;color:inherit;background:#f6f9f7;border:1px solid #b3c3b8;border-radius:4px;font:12px system-ui;padding:1px 0}
 .overlapPicker option{text-align:start;text-align-last:start}
 .mediaTracks .rangeLane{isolation:isolate}
 .mediaTracks .rangeLane.activeLane{z-index:1}
 .mediaTracks .rangePlayhead{z-index:2}
 .mediaTracks .rangeLanes:before{content:'';position:absolute;inset-inline:0;top:30px;border-top:1px solid #b8c8bc;pointer-events:none}
 .fixedTracks .approveCue{box-sizing:border-box;position:absolute;top:2px;height:26px;width:24px;min-width:0;min-height:0;padding:0;opacity:0;pointer-events:none;border:0;border-left:1px solid #c7ae69;border-radius:0 4px 4px 0;color:#5d410e;background:#ffe49a;font:bold 16px/24px system-ui;cursor:pointer}
 .fixedTracks .rangeLane:is(.activeLane,:hover,:focus-within) .approveCue{opacity:1;pointer-events:auto;z-index:3}
 .fixedTracks .rangeLane:has(.approveCue):is(:hover,:focus-within){z-index:2}
 .rangeTrack:has(.approveCue) button[data-part=out]::before{right:0}
 .fixedTracks .approveCue:hover,.fixedTracks .approveCue:focus-visible{background:#eed07a;color:#3d2b08}
 .fixedTracks .approveCue.alignCue{background:#cde6d7;color:#25573f;border-left-color:#93baa3;overflow:visible}
 .fixedTracks .approveCue.alignCue:is(:hover,:focus-visible){background:#b4dac4;color:#173f2e}
 .fixedTracks .approveCue.alignCue.alignInset{border-radius:0}
 .fixedTracks .alignCue.alignInset::after{content:'';position:absolute;inset:0 auto 0 100%;width:var(--align-grip);background:inherit;border-radius:0 3px 3px 0;pointer-events:none}
 .fixedTracks .rangeLane .alignCue:not([hidden]){display:grid;place-items:center;opacity:1;pointer-events:auto;z-index:3}
 .cueAlignTimingIcon{width:16px;height:16px;vertical-align:-3px;margin-inline-end:.25em;stroke:currentColor;fill:none;stroke-width:1.5;stroke-linecap:round;stroke-linejoin:round;pointer-events:none}
 .fixedTracks .alignCue .cueAlignTimingIcon{margin:0}
 .mediaTracks .rangeTrack .rangeBand.alignTimingAttached{border-top-right-radius:0;border-bottom-right-radius:0}
 .syncReview .rangeBand.alignTimingBand:not(.hasWorkNote){padding-inline-end:0}
 .rangeBand.alignTimingBand>span:first-child{display:inline-block;max-width:max(0px,calc(100% - var(--align-icon-space,0px)));overflow:hidden;text-overflow:ellipsis;vertical-align:top}
 .rangeBand.alignTimingBand .rangeWorkNote{right:var(--align-icon-space,0px)}
 .fixedTracks .alignCue .cueAlignTimingIcon{max-width:100%}
 cue-range .rangeTrack .alignCue:focus-visible{outline:2px solid #245584;outline-offset:-2px}
 .rangeLane.hintLane[data-review-state] .rangeBand,.rangeLane.hintLane .rangeBand{background:#ede2f3;color:#543766;box-shadow:inset 0 0 0 1px #c2a1ce}
 .rangeLane.hintLane .rangeBand.compactHint{padding-inline:1px;font-size:12px}
 .rangeLane.hintLane .rangeBand.onAir{background:#69477b;color:white}
 .rangePlayhead.rulerPreview{display:block!important;left:var(--ruler-target)!important}
 .rangePlayhead{position:absolute;left:50%;top:0;bottom:0;border-left:1px solid #a6502a;pointer-events:none}.rangePlayhead:before{content:'';position:absolute;left:-4px;top:0;border:3px solid transparent;border-top-color:#a6502a}
 .rangeSnap{position:absolute;inset-block:0;z-index:2;width:2px;transform:translateX(-50%);background:#086762;box-shadow:0 0 0 1px #f6fffa;pointer-events:none}
 .rangeSnap:before,.rangeSnap:after{content:"";position:absolute;left:50%;width:6px;height:6px;background:#086762;transform:translateX(-50%) rotate(45deg)}.rangeSnap:before{top:-2px}.rangeSnap:after{bottom:-2px}.rangeSnap[hidden]{display:none}
 .cueUndoIcon{width:1.15em;height:1.15em;vertical-align:-.18em;margin-right:.22em;fill:none;stroke:currentColor;stroke-width:1.8;stroke-linecap:round;stroke-linejoin:round}
 .rangeFoot{margin-top:5px}.rangeFoot span{font-size:12px;margin-right:auto}.rangeFoot button{font:12px system-ui,sans-serif;padding:3px 6px}.rangeStatus:not(:empty){font-size:12px;color:#536c5c}cue-range :focus-visible{outline:2px solid #245584;outline-offset:1px}
 `;document.head.append(sheet);
}
