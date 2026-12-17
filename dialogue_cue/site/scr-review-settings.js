window.ScrReview = (() => {
  const style = document.createElement('style');
  style.textContent = `
    .reviewFiles { display:grid; gap:8px; margin-block:8px }
    .reviewFiles p { margin:0 }
    .reviewFileRow { display:grid; grid-template-columns:minmax(0,1fr) auto; gap:8px; align-items:center; padding:5px 0; border-bottom:1px solid var(--review-line,#66817766) }
    .reviewFileRow>span { display:grid; grid-template-columns:auto minmax(0,1fr); gap:5px; align-items:baseline }
    .reviewFileRow output { justify-self:start; font-size:13px; padding:2px 5px; border-radius:4px; overflow-wrap:anywhere }
    .reviewFileRow output[data-source="delivered"] { background:#e8f3ee; color:#285c49 }
    .reviewFileRow output[data-source="replacement"] { background:#fcf1d8; color:#70551d }
    .reviewFiles :is(button, a) { white-space:nowrap }
    .reviewFiles summary { cursor:pointer; font-size:13px }
    .reviewFiles details>div { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:8px; margin-top:5px }
    .reviewFiles details label { display:grid; gap:3px; font-size:13px }
    .reviewFiles input { min-width:0; width:100%; box-sizing:border-box }
    .reviewFiles footer { display:flex; justify-content:flex-end; gap:8px; flex-wrap:wrap }
    .reviewFiles footer[hidden] { display:none }
    #reviewSubtask .reviewFiles footer { justify-content:flex-start }
    .reviewFiles [role=status] { font-size:13px; overflow-wrap:anywhere }
    .reviewFiles [role=status]:empty { display:none }
    @media(prefers-color-scheme:dark) {
      .reviewFileRow output[data-source="delivered"] { background:#294638; color:#c8edda }
      .reviewFileRow output[data-source="replacement"] { background:#453d28; color:#f6e2a6 }
    }
    #qcImportDialog .reviewFiles { --review-line:var(--qc-border) }
    #qcImportDialog .reviewFiles [data-primary] { background:var(--qc-accent); color:#102a20; border-color:var(--qc-accent); font-weight:650 }
    #qcImportDialog .reviewFiles input { background:var(--qc-control); color:var(--qc-text); border-color:var(--qc-border) }
    #qcImportDialog .reviewFileRow output[data-source="delivered"] { background:#294638; color:#c8edda }
    #qcImportDialog .reviewFileRow output[data-source="replacement"] { background:#453d28; color:#f6e2a6 }
  `;
  document.head.append(style);

  const fields = [
    ['audio','复核媒体','.wav,.mp3,.m4a,.flac,.mp4,.m4v,.mov,.mkv,.webm'],
    ['script','台本','.docx,.doc,.xlsx,.xls,.csv,.txt,.srt,.pdf'],
    ['cast','演员表','.docx,.doc,.xlsx,.csv']
  ];
  const statuses = {queued:'等待对白识别',transcribing:'对白识别中',ready:'对白识别完成，可复核',failed:'对白识别失败'};
  const endpoint = (project,path='') => './api/scr/delivery/'+encodeURIComponent(project)+path;
  const taskPath = project => './?task='+encodeURIComponent(project);
  const audioPath = (project,reference) => endpoint(project,'/audio?'+new URLSearchParams({reference}));
  const status = state => state.final?.task_revision?'已确认 · v'+state.final.task_revision:state.final?'已审核':(state.return?.status==='transcribing' && CueTools.recognitionLabel(state.return.progress))||statuses[state.return?.status]||'待导入对白轨';
  const processing = state => ['queued','transcribing'].includes(state?.return?.status);
  const openPath = (project,state) => state.scope.job
    ? './document?track=review#'+encodeURIComponent(state.scope.job) : taskPath(project);
  function filenames(state,ref=state.return){
    const version = ref?.version ?? state.scope.submitted;
    return [
      ref?.filename || (ref?'已导入对白轨':'待提供'),
      ref?.documents?.script?.name || (version?'交付版 v'+version:'待提供'),
      ref?.documents?.cast?.name || (version?'交付版 v'+version:'沿用台本审校')
    ];
  }
  async function load(project,path='',options){
    const response=await fetch(endpoint(project,path),options);
    const data=await response.json().catch(()=>({}));
    if(!response.ok)throw new Error(typeof data.detail==='string'?data.detail:'复核材料暂不可用，请重试');
    return data;
  }
  function mount(host,project,initial,onStart,onSaved=onStart,player=null){
    const form=document.createElement('form');
    form.className='reviewFiles';
    form.innerHTML=`
      <div class="reviewFileList"></div>
      <p class="reviewBasis"></p>
      <details><summary>工程帧率与起始时间码</summary><div>
        <label>帧率<input name="rate" required></label>
        <label>起始时间码<input name="origin" pattern="[0-9]{2}:[0-9]{2}:[0-9]{2}[:;][0-9]{2}" required></label>
      </div></details>
      <p class="reviewFeedback" role="status"></p>
      <footer><button class="primary" data-primary type="submit">开始复核</button></footer>`;
    const list=form.querySelector('.reviewFileList'),feedback=form.querySelector('.reviewFeedback'),start=form.querySelector('button');
    const rows=fields.map(([name,title,accept])=>{
      const row=document.createElement('div');
      row.className='reviewFileRow';
      row.innerHTML='<span><b></b><output></output></span><input type="file" hidden><button type="button"></button>';
      const input=row.querySelector('input'),button=row.querySelector('button');
      const heading=row.querySelector('b');
      heading.textContent=name==='cast'?'演员表（选填）':title;
      if(player&&name==='audio'){
        row.classList.add('qcAudioFile');
        heading.replaceWith(player.audioLabel);
      }
      input.name=name;input.accept=accept;input.setAttribute('aria-label','替换'+title);
      button.setAttribute('aria-label','替换'+title);
      button.onclick=()=>input.click();
      list.append(row);
      if(player&&name==='audio')list.append(player.audioTools,player.videoRow,player.documentsTitle);
      return {name,input,button,output:row.querySelector('output')};
    });
    let state,busy=false;
    const editable=()=>Boolean(state.scope.recorder||state.scope.director);
    const sameVersion=()=>state.return?.version===(state.scope.submitted||0)?state.return:null;
    const timeBase=()=>sameVersion()||state;
    const playerFile=()=>player?.upload?.();
    const changed=()=>Boolean(playerFile())||rows.some(row=>row.input.files.length)
      || form.elements.rate.value!==timeBase().rate || form.elements.origin.value!==timeBase().origin;
    function drawFiles(){
      const saved=sameVersion(),version=state.scope.submitted;
      const names=filenames(state,saved);
      const adopted=state.scope.adopted;
      const basis=version?'审校交付 v'+version:'导入台本';
      form.querySelector('.reviewBasis').textContent=(state.has_source_media?'保留原画面，仅替换对白。':'')+
        '按'+basis+'转写比对，差异逐条确认。'+(adopted&&adopted!==version?'录音仍在用 v'+adopted+'，请核对录音版本。':'');
      for(const [i,{name,input,button,output}] of rows.entries()){
        const file=input.files[0],replacement=name==='audio'?saved:saved?.documents?.[name];
        output.textContent=file?'待替换 · '+file.name:names[i];
        output.dataset.source=file||replacement?'replacement':name!=='audio'&&version?'delivered':'missing';
        button.hidden=!editable();
        button.disabled=busy;
        button.textContent=name==='audio'?(saved?'替换对白轨':'导入对白轨'):'替换';
        if(player&&name==='audio')player.audioOutput(output,file);
        if(name==='audio')button.setAttribute('aria-label',button.textContent);
      }
      const needsReview=editable()&&(changed()||!state.return||state.return.status==='failed');
      start.textContent=needsReview?'开始复核':'查看复核';
      start.parentElement.hidden=!needsReview&&!onStart;
      start.disabled=busy||(!editable()&&!state.return);
    }
    function update(next){
      const reset=!state||next.return?.id!==state.return?.id||next.scope.submitted!==state.scope.submitted;
      state=next;
      if(reset){
        form.reset();
        form.elements.rate.value=timeBase().rate;
        form.elements.origin.value=timeBase().origin;
      }
      form.elements.rate.readOnly=form.elements.origin.readOnly=Boolean(state.scope.submitted);
      form.querySelector('details').hidden=!editable();
      if(reset)feedback.textContent=!state.scope.submitted&&!sameVersion()?.documents?.script&&editable()?'本任务尚无交付版，请提供对比台本。':'';
      drawFiles();
    }
    form.oninput=drawFiles;
    form.onsubmit=async event=>{
      event.preventDefault();
      if(busy)return;
      const saved=sameVersion(),hasChanges=changed();
      if(!hasChanges&&state.return&&state.return.status!=='failed'){onStart?.(state);return}
      if(!editable()){if(state.return)onStart?.(state);return}
      if(!saved&&!playerFile()&&!form.elements.audio.files.length){feedback.textContent='请导入对白轨。';return}
      if(!state.scope.submitted&&!saved?.documents?.script&&!form.elements.script.files.length){feedback.textContent='请提供对比台本。';return}
      if(state.scope.adopted&&state.scope.adopted!==state.scope.submitted&&!confirm(
        'REC 仍在用 v'+state.scope.adopted+'。确定这条录音对应审校交付 v'+state.scope.submitted+' 吗？'))return;
      const body=new FormData(form);
      for(const {name,input} of rows)if(!input.files.length)body.delete(name);
      const chosen=playerFile();
      if(chosen&&!body.has('audio')){
        body.set('audio',chosen.file);body.set('channel',chosen.channel);
      }
      body.set('version',state.scope.submitted||0);
      body.set('seen_adopted',state.scope.adopted||0);
      body.set('base_reference',state.return?.id||'none');
      busy=true;drawFiles();
      feedback.textContent=body.has('audio')?'正在上传对白轨…':'正在更新复核材料…';
      try{
        await load(project,'/return',{method:'POST',body});
      }catch(error){
        feedback.textContent=error.message;
        busy=false;drawFiles();return;
      }
      onSaved(state);
    };
    host.replaceChildren(form);
    update(initial);
    return {update,refresh:drawFiles,isBusy:()=>busy,hasChanges:changed,reset:()=>{if(!busy){const current=state;state=null;update(current);}}};
  }
  return {mount,load,audioPath,status,processing,openPath,filenames};
})();
