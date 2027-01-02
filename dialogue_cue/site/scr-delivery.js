window.ScrDelivery = (() => {
  const post = values => ({method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(values)});
  const finalPath = (project,suffix) => './api/scr/delivery/'+encodeURIComponent(project)+suffix;
  const message = text => Object.assign(document.createElement('p'),{textContent:text});
  function fieldLabel(text,input){
    const label=document.createElement('label');
    label.append(text,input);
    return label;
  }
  const {reviewOption,markText,comparisonLine}=CueTools;
  function reviewResultLine(cue){
    const line=comparisonLine('审核结果',cue.text);
    line.classList.add('reviewResult');
    line.lastElementChild.setAttribute('aria-live','polite');
    markText(line.lastElementChild,cue.text||'—',[],cue.adoptedPositions);
    return line;
  }
  function changedText(item,part,side){
    const chars=Array.from(item[side]),positions=item.changes[part][side];
    return positions.map(n=>chars[n]).join('');
  }
  const wordState={keep:'保留原文',actual:'采用转写',edit:'已修改',retake:'待补录'};
  const isTiming=f=>f.kind==='时间偏移'||(f.kind==='待定位'&&f.start&&f.end&&f.actual);
  function issues(cue,decisions){
    return cue.findings.flatMap(f=>{
      const saved=decisions[f.id];
      if(f.kind==='改词'&&f.changes?.length&&!(saved?.action==='edit'&&!saved.parts)){
        return f.changes.flatMap((change,part)=>{
          if(!change)return [];
          const before=changedText(f,part,'source'),after=changedText(f,part,'actual');
          const choice=saved?.parts?saved.parts[part]:saved;
          const label=before&&after?before+' → '+after:before?'漏读「'+before+'」':'多读「'+after+'」';
          return {f,part,label,choice};
        });
      }
      return [{f,label:f.kind,choice:saved}];
    });
  }
  function issueStatus(issue){
    if(!issue.choice)return '待确认';
    if(issue.choice.manual_timing)return '已调时';
    if(isTiming(issue.f))return issue.choice.action==='actual'?'已对齐':'保留原时间';
    if(issue.f.kind==='增录'&&issue.choice.action==='keep')return '已忽略';
    if(issue.choice.action==='edit'&&issue.choice.text)return '已修改为「'+issue.choice.text+'」';
    if(issue.part!=null&&issue.choice.action==='edit'&&!issue.choice.text)return '已删除';
    return wordState[issue.choice.action]||'待确认';
  }
  function compactIssue(issue){
    const status=issueStatus(issue);
    if(issue.part==null)return issue.label+' · '+(issue.choice.action==='edit'&&issue.choice.text?'已改词':status);
    const action=issue.choice.action;
    const change=issue.f.changes[issue.part];
    if(action==='actual'&&change.kind==='多读'){
      const inserted=Array.from(issue.f.actual).slice(change.actual[0],change.actual.at(-1)+1).join('');
      return status+' · 新增『'+inserted+'』';
    }
    const excerpt=action==='keep'?changedText(issue.f,issue.part,'source'):
      action==='actual'?changedText(issue.f,issue.part,'actual'):action==='edit'?issue.choice.text:'';
    const label=action==='edit'&&excerpt?'已改词':status;
    if(excerpt)return label+' · '+excerpt;
    const removed=action==='actual'?changedText(issue.f,issue.part,'source'):'';
    return removed?label+' · 删除「'+removed+'」':label;
  }
  function speechDiffs(segments,entries,decisions){
    const out=segments.map(s=>({...s,diffPositions:[]}));
    const cursors=new Map();
    for(const cue of entries){
      for(const f of cue.findings.filter(f=>f.kind==='改词')){
        const group=(f.segments||[]).map(i=>out[i]);
        if(!group.length||group.some(s=>!s))continue;
        const joined=group.map(s=>s.text).join(' ');
        const key=f.segments.join(',');
        const at=joined.indexOf(f.actual,cursors.get(key)||0);
        if(at<0)continue;
        cursors.set(key,at+f.actual.length);
        const offset=Array.from(joined.slice(0,at)).length;
        const marks=issues({findings:[f]},decisions).filter(x=>!x.choice||x.choice.action==='retake')
          .flatMap(x=>(f.changes?.[x.part]?.actual||[]).map(n=>n+offset));
        let start=0;
        for(const seg of group){
          const end=start+Array.from(seg.text).length;
          seg.diffPositions.push(...marks.filter(n=>n>=start&&n<end).map(n=>n-start));start=end+1;
        }
      }
    }
    return out;
  }
  const css=document.createElement('style');
  css.textContent=`
    .reviewExport{font-size:13px;line-height:1.45}
    .reviewExport [hidden]{display:none!important}
    .reviewToolbar{position:sticky;top:0;z-index:2;display:flex;flex-wrap:wrap;gap:5px;align-items:center;background:#f7faf7;color:#345447;padding:5px 8px}
    .reviewToolbar output{flex:1;font-size:12px}
    @media(max-width:520px){.reviewToolbar output{min-inline-size:min(100%,11rem)}}
    .reviewDirectionLog{font:12px/1.45 system-ui;color:#435e52}
    .reviewDirectionLog summary{cursor:pointer;padding:4px 2px}
    .reviewDirectionLog[open]{flex-basis:100%}
    .reviewDirectionLog ul{max-height:9rem;overflow:auto;margin:3px 0 0;padding:3px 8px;list-style:none;border-top:1px solid #cddad2}
    .reviewDirectionLog li{display:flex;flex-wrap:wrap;gap:0 8px;padding:3px 0;overflow-wrap:anywhere}
    .reviewDirectionTime{font:12px/1.45 ui-monospace,monospace}
    .reviewDirectionNote{font:12px/1.45 system-ui;color:#435e52;padding:2px 5px;border-inline-start:2px solid #a4b1a8;overflow-wrap:anywhere}
    .reviewSheet{--source-cols: calc(12ch + 14px) minmax(4em,16%) minmax(0,1fr);margin:8px;color:#213a30;border-inline:1px solid #d3dfd7}
    .reviewSheet .sourceSheetRow{cursor:pointer}
    .reviewSheet .sourceSheetCell{align-content:start}
    .reviewSheet .reviewRoleButton{cursor:pointer;font:inherit;white-space:normal;text-align:start}
    .reviewSheet .reviewRoleButton:not(.castBadge){border:1px solid #a8bcb1;padding:2px 5px}
    .reviewSheet .reviewRoleButton:focus-visible{outline:2px solid #41876a;outline-offset:2px}
    .reviewSheet .castBadge{background:var(--badge-fill,#295247);color:var(--actor-color,#fff);box-shadow:inset 0 0 0 1px var(--badge-edge,#ffffff30);padding:1px 4px;border-radius:4px;font-weight:600}
    .reviewSheet .sourceTimecode{font:12px/1.65 ui-monospace,monospace;padding-inline:3px;white-space:nowrap}
    @media(prefers-color-scheme:light){
      #workspace[data-scr-desk=dubbing] .reviewToolbar{background:#e5f3fa;color:#154962;border-bottom:1px solid #bedbe9;padding:9px}
      #workspace[data-scr-desk=dubbing] .reviewSheet .sourceSheetRow:hover{box-shadow:inset 3px 0 #3386a6}
      #workspace[data-scr-desk=dubbing] .reviewSheet .sourceTimecode{color:#20556d}
    }
    .reviewSheet .reviewText{border-radius:3px;box-decoration-break:clone}
    .reviewSheet [data-state=checked] .reviewText{background:#cfe7d7}
    .reviewSheet [data-state=excluded] .reviewText{color:#53675d}
    .reviewDiff,.reviewDecision mark.reviewDiff{background:#ffe6a0;color:#482f09;border-radius:2px;padding:0}
    :is(.reviewSheet,.reviewResult) .reviewInsertion{text-decoration:underline solid #176268 2px;text-underline-offset:2px}
    .reviewSheet .sourceSheetRow{grid-template-columns:2.2rem var(--source-cols) minmax(7.5rem,24%)}
    .reviewIssues{display:grid;align-content:start;gap:3px;background:#f5f7f4}
    .reviewIssues button,.paperReviewNote{font:12px/1.45 system-ui;text-align:left;white-space:normal;overflow-wrap:anywhere}
    .reviewIssues :is(.reviewIssue,.issueQuick,.retakeBadge){border-radius:2px;padding:3px 6px}
    .reviewIssueLine{display:flex;gap:3px;align-items:baseline;flex-wrap:wrap}
    .reviewIssueLine .issueQuick{border:1px solid #9eb6a6;background:transparent;color:#305946;line-height:1.35}
    .reviewIssues .reviewIssue{border:0;border-inline-start:2px solid #ad761e;background:#ffefb0;color:#5c400d}
    .reviewIssues .reviewIssue[data-done=true]{border-color:#638b72;background:#d5eade;color:#254b38}
    .reviewIssues .reviewIssue[data-time=true]{padding-block:1px}
    .reviewDecision .quickActions{display:flex;gap:5px;flex-wrap:wrap;margin-top:6px}
    .reviewDecision .reviewListen{display:inline-flex;align-items:center;gap:5px;flex-shrink:0;white-space:nowrap;margin-inline-start:auto}
    .reviewDecision .reviewListen::before{content:"";flex:none;width:9px;height:11px;background:currentColor;clip-path:polygon(0 0,100% 50%,0 100%)}
    .reviewDecision .quickActions{clear:both}
    .reviewDecision .quickActions .keepWords{background:#216447;color:white;border-color:#216447}
    .reviewDecision .quickActions .useSpeech{background:#a73e38;color:white;border-color:#a73e38}
    .reviewDecision .quickActions :is(.keepWords,.useSpeech){font-weight:600;padding-inline:12px}
    .reviewDecision .quickActions .retakeTag,.reviewIssues .retakeBadge{display:inline-flex;align-items:center;justify-self:start;gap:4px;background:#fff0bc;color:#684808;border:1px solid #d2ad54}
    .reviewDecision .quickActions .retakeTag,.reviewDecision .quickActions .reviewConfirm{margin-inline-start:auto}
    .reviewDecision .quickActions:has(>.reviewConfirm)>.retakeTag{margin-inline-start:0}
    .reviewDecision .reviewRoleSelect{width:min(100%,13rem)}
    .reviewDecision .reviewExtraForm{margin-top:8px}
    .reviewIssues .retakeBadge::before,
    .retakeTag::before{content:"";width:9px;height:12px;background:currentColor;clip-path:polygon(0 0,100% 0,100% 100%,50% 75%,0 100%)}
    .reviewDecision .quickActions .retakeTag[aria-pressed=true]{background:#f4cb63;border-color:#a17920;color:#523a0b}
    .reviewComparison{display:grid;grid-template-columns:max-content minmax(0,1fr);align-items:baseline;gap:8px;margin-top:5px}
    .reviewComparison:has(>.reviewLineActions){grid-template-columns:max-content minmax(0,1fr) auto}
    .reviewDecision .reviewLineActions[hidden]{display:none}
    .reviewDecision .reviewLineActions{display:flex;align-items:center;gap:6px;justify-content:flex-end}
    .reviewDecision label.reviewOption{display:inline-flex;align-items:center;gap:4px;min-height:28px;margin:0;white-space:nowrap;font-size:12px;cursor:pointer}
    .reviewDecision .reviewOption input{width:17px;height:17px;margin:0;cursor:pointer;accent-color:#348262}
    .reviewDecision .reviewLineActions .editReviewWords{padding:2px 5px;white-space:nowrap;font-size:12px}
    .reviewDecision .reviewTimingDetails{margin-top:8px;padding-top:4px;border-top:1px solid #839a8c60}
    .reviewDecision .reviewTimingDetails .reviewComparison>span{font-size:12px;font-variant-numeric:tabular-nums}
    .reviewComparison strong{font:650 12px/1.4 system-ui;color:#425e50;background:#e8eeea;padding:1px 5px;border-radius:3px}
    .reviewDecision .reviewComparison[data-side=actual]>strong{background:#fff0c2;color:#604616}
    .reviewDecision .reviewResult{padding:6px 8px;border-radius:4px;background:#e4f1e9;color:#203d31}
    .reviewDecision .reviewComparison.reviewResult strong{color:#2d5e48;background:#d2e7db}
    .reviewIssueLine .reviewComparison{gap:4px;margin:0}
    .reviewIssueLine .reviewComparison strong{font-size:12px;background:transparent;padding:0;color:inherit}
    .reviewIssues .reviewIssueLine{gap:3px;align-items:center}
    #workspace .panel:has(>.reviewDecision){position:relative}
    #workspace .panel>.reviewDecision{position:absolute;inset:0;margin:auto;width:min(460px,calc(100% - 12px));max-width:none;max-height:calc(100% - 12px);height:fit-content;z-index:8;box-shadow:0 5px 20px #152e2433;container-type:inline-size}
    #workspace .panel>.reviewCueDecision{width:min(560px,calc(100% - 12px))}
    .reviewCueDecision :is(.reviewComparison[data-side],.reviewResult){padding-inline:8px;grid-template-columns:58px minmax(0,1fr)}
    .reviewCueDecision .reviewComparison[data-side]:has(>.reviewLineActions:not([hidden])){grid-template-columns:58px minmax(0,1fr) auto}
    .reviewCueDecision :is(.reviewComparison[data-side],.reviewResult)>strong{justify-self:start}
    .reviewDecision .quickActions button{white-space:nowrap}
    @container(max-width:380px){.reviewDecision .quickActions{gap:3px}.reviewDecision .quickActions>button{font-size:12px;padding:4px}}
    @media(prefers-color-scheme:dark){
      .reviewDecision .reviewComparison strong{background:#3c4c44;color:#e4eee7}
      .reviewDecision .quickActions .retakeTag{background:#584921;color:#ffe5a0;border-color:#a58a43}
      .reviewDecision .quickActions .retakeTag[aria-pressed=true]{background:#e5c16b;color:#362a0a}
    }
    @media(prefers-color-scheme:dark){
      .reviewDecision .quickActions .keepWords{background:#a9dbc3;color:#143d2b;border-color:#a9dbc3}
      .reviewDecision .quickActions .useSpeech{background:#efb4b0;color:#59211f;border-color:#efb4b0}
    }
    .paperReviewNote{display:block;color:#232323;background:transparent;border:0;border-radius:0;padding:0;margin:3px 0;line-height:1.55}
    .paperReviewNote:hover,.paperReviewNote:focus-visible{text-decoration:underline}
    @media print{.paperReviewNote{color:#000;background:none;border:0;box-shadow:none;text-decoration:none}}
    .reviewDecision .decisionHead,.reviewDecision .decisionSummary{display:flex;align-items:center;gap:8px;margin:0 0 8px}
    .reviewDecision .decisionHead h2{margin:0}.reviewDecision .decisionHead .closeDecision{margin-left:auto;display:grid;place-items:center;width:32px;height:32px;padding:0;font-size:22px;line-height:1}
    .reviewDecision .decisionHead h2{white-space:nowrap}
    .reviewDecision .decisionHead .subjectRole{font-weight:600;font-size:13px;min-width:0;overflow:hidden;white-space:nowrap;text-overflow:ellipsis}
    .reviewDecision .decisionHead:has(>.reviewListen) .closeDecision{margin-left:0;flex-shrink:0}
    .reviewDecision .editCommands{display:flex;align-items:center;gap:6px;justify-content:flex-end}
    .reviewDecision form button{width:auto}
    .reviewIssues .retakeBadge{justify-self:start}
    .reviewSheet .roleHint{font:12px/1.5 system-ui;color:#66497a}

    @media(max-width:520px){.reviewSheet .sourceSheetRow.sourceSheetRow{grid-template-columns:1.7rem var(--source-cols)}
    .reviewSheet .reviewIssues{grid-column:3/-1;display:flex;flex-wrap:wrap}.reviewSheet .reviewIssues:empty{display:none}}
    .reviewSheet .bookCurrent{text-decoration:underline;text-underline-offset:2px}
    .reviewSheet small{font-size:12px;color:#675127;padding-inline-start:5px}
    .reviewSheet [role=row]:focus-visible{outline:2px solid #41876a;outline-offset:-2px}
    .reviewDecision{max-width:min(32rem,94vw);max-height:84dvh;overflow:auto}
    .reviewDecision.reviewCueDecision{width:min(560px,94vw);max-width:94vw}
    .reviewDecision article{margin:6px 0}.reviewDecision mark{background:#ffe3a5;color:#533712}
    .reviewDecision footer{display:flex;justify-content:flex-end}
    @media(max-width:520px){.reviewSheet{margin-inline:2px;--source-cols:calc(12ch + 10px) minmax(3em,19%) minmax(0,1fr)}.reviewSheet .sourceSheetCell{padding-inline:3px}.reviewSheet .sourceSheetRow{grid-template-columns:1.7rem var(--source-cols)}}
    .reviewExport summary{cursor:pointer;font-weight:650;padding:5px 0}
    .reviewExport>details{margin-top:6px}
    .reviewExport form{display:grid;gap:6px;margin:6px 0}
    .reviewExport label{display:grid;grid-template-columns:minmax(5em,auto) minmax(0,1fr);gap:7px;align-items:start;margin:0;font-size:13px}
    .reviewExport :is(input,select,textarea){min-width:0;max-width:100%;box-sizing:border-box}
    .reviewExport label[hidden],.reviewExport form[hidden],.reviewExport button[hidden]{display:none}
    .reviewExport audio:not([hidden]){display:block;width:100%;height:36px;margin:5px 0}
    .reviewExport article,.reviewExport fieldset{border:1px solid #839a8c80;border-radius:6px;padding:8px;margin:6px 0;min-width:0}
    .reviewExport article h3,.reviewExport section h3{font-size:14px;margin:0}
    .reviewExport .cast-actions{display:flex;gap:6px;flex-wrap:wrap}
    .reviewExport p{overflow-wrap:anywhere}
    .reviewExport p:empty{display:none}
    #signedFiles:not([hidden]){display:flex;flex-wrap:wrap;gap:8px;align-items:center;font-size:14px}
    #signedFiles :is(select,button){font:inherit}
    .reviewExport .exportResult{border-top:1px solid #839a8c80;margin-top:8px;padding-top:8px}
  `;
  document.head.append(css);
  function decisionDialog(name){
    const dialog=CueTools.modal('台词复核');dialog.classList.add('reviewDecision','reviewCueDecision','reviewExport');
    const heading=document.createElement('div');heading.className='decisionHead';
    heading.append(dialog.querySelector('h2'));
    const role=document.createElement('span');role.className='subjectRole';role.textContent=name;
    const close=document.createElement('button');close.type='button';close.className='closeDecision';
    close.textContent='×';close.title='关闭';close.setAttribute('aria-label','关闭');close.onclick=()=>dialog.close();heading.append(role,close);dialog.append(heading);
    return dialog;
  }
  function showReviewDialog(dialog,label,panel){
    dialog.setAttribute('aria-label',label);
    if(panel){
      panel.append(dialog);
      dialog.addEventListener('keydown',event=>{if(event.key==='Escape'){event.preventDefault();dialog.close()}});
      dialog.show();
    }else dialog.showModal();
  }

  function issueLine(issue,open){
    const line=document.createElement('div');line.className='reviewIssueLine';
    const btn=document.createElement('button');btn.type='button';btn.className='reviewIssue';
    btn.dataset.time=Boolean(isTiming(issue.f));btn.dataset.done=Boolean(issue.choice&&issue.choice.action!=='retake');
    if(btn.dataset.done==='true'){
      btn.textContent=compactIssue(issue);
      btn.setAttribute('aria-label',issue.label+' · '+btn.textContent);
    }else if(issue.part!=null){
      btn.append(comparisonLine('识别',changedText(issue.f,issue.part,'actual')),
        comparisonLine('定稿',changedText(issue.f,issue.part,'source')));
    }else btn.textContent=issue.label;
    btn.onclick=e=>{e.stopPropagation();open()};line.append(btn);
    return line;
  }

  function lineActions(line){
    let actions=line.querySelector('.reviewLineActions');
    if(!actions){
      actions=document.createElement('span');actions.className='reviewLineActions';line.append(actions);
    }
    return actions;
  }
  function addLineEditor(block,source,cue,saveWords){
    const actions=block.querySelector('.reviewExtraForm,.quickActions');
    const edit=document.createElement('button');edit.type='button';edit.className='editReviewWords';edit.textContent='改词';
    if(block.classList.contains('compactReview'))actions.prepend(edit);
    else lineActions(source).prepend(edit);
    edit.onclick=()=>{
      actions.hidden=true;
      const compareActions=block.querySelectorAll('.reviewLineActions');
      for(const controls of compareActions)controls.hidden=true;
      const form=document.createElement('form');form.className='reviewLineEditor';
      const text=document.createElement('textarea');text.rows=3;text.maxLength=12000;text.required=true;text.value=cue.text;
      const current=block.querySelector('.reviewResult');
      if(current)current.hidden=true;
      const controls=document.createElement('div');controls.className='editCommands';
      const cancel=document.createElement('button');cancel.type='button';cancel.textContent='取消';
      cancel.onclick=()=>{
        form.remove();actions.hidden=false;if(current)current.hidden=false;
        for(const rowActions of compareActions)rowActions.hidden=false;
        edit.focus();
      };
      const save=document.createElement('button');save.type='submit';save.textContent='保存';save.className='primary';
      controls.append(cancel,save);
      form.append(fieldLabel('台词',text),controls);
      form.onsubmit=e=>{
        e.preventDefault();
        void saveWords(text.value,save);
      };
      source.after(form);text.focus();
    };
    return edit;
  }
  function listenButton(){
    const button=document.createElement('button');button.type='button';button.className='reviewListen';
    button.textContent='回听';button.setAttribute('aria-label','播放本段回听');return button;
  }

  function renderReviewEntry(desk,issue,cue,dialogHead,{listen,save,previewDecision,report,showExtra,canKeepTime=true}){
    const {f:item,part,choice}=issue, timing=isTiming(item);
    const block=document.createElement('article');
    const compact=Boolean(choice&&choice.action!=='retake'&&!timing&&item.kind!=='增录');
    block.classList.toggle('compactReview',compact);
    const heading=compact?dialogHead:document.createElement('div');
    if(!compact){
      heading.className='decisionSummary';
      const title=document.createElement('h3');
      title.textContent=(part!=null?'字词差异':issue.label)+(choice?' · '+issueStatus(issue):'');
      heading.append(title);block.append(heading);
    }
    if(item.start){
      const hear=listenButton();
      hear.onclick=listen;
      if(compact)heading.lastElementChild.before(hear);
      else heading.append(hear);
    }
    if(item.kind==='增录'){
      showExtra(block);
      return block;
    }
    block.append(comparisonLine('识别',item.actual,item.changes?.[part]?.actual,'actual'),
      comparisonLine('定稿',item.source,item.changes?.[part]?.source,'source'));
    const result=timing?null:reviewResultLine(cue);
    const resultWords=result?.lastElementChild;
    if(result)block.append(result);
    else if(cue.text!==cue.originalText)block.append(comparisonLine('复核结果',cue.text));
    if(timing){
      const times=document.createElement('div');times.className='reviewTimingDetails';
      const stored=desk.return.cue_timing?.[cue.id];
      times.append(comparisonLine('识别时间',[item.start,item.end].filter(Boolean).join(' – ')),
        comparisonLine('定稿时间',[cue.start,cue.end].filter(Boolean).join(' – ')));
      if(stored?.mode==='manual'){
        times.append(comparisonLine('当前时间',[stored.start,stored.end].filter(Boolean).join(' – ')));
      }
      block.append(times);
    }
    const actions=document.createElement('div');actions.className='quickActions';block.append(actions);
    function button(label,callback){
      const btn=document.createElement('button');btn.type='button';btn.textContent=label;
      btn.onclick=()=>callback(btn);actions.append(btn);return btn;
    }
    if(!desk.scope.director||desk.final)return block;
    if(item.kind==='漏录')button('标为非台词',btn=>save(btn,'non_dialogue'));
    if(timing){
      if(canKeepTime)button('保留原时间',btn=>save(btn,'keep')).classList.add('keepWords');
      if(item.actual){
        const align=button('对齐实录',btn=>save(btn,'actual'));
        align.classList.add('useSpeech');
        align.prepend(CueTools.alignTimingIcon());
      }
    }else if(!cue.edited){
      const chosen=['actual','keep'].includes(choice?.action)?choice.action:'';
      let selected=chosen, previewRevision, sequence=0;
      const confirm=button('确认',btn=>save(btn,selected,{},part!=null,previewRevision));
      confirm.className='primary reviewConfirm';confirm.disabled=true;
      async function preview(action){
        const requestId=++sequence;
        selected=action;confirm.disabled=true;
        report('');
        if(action===chosen){
          markText(resultWords,cue.text||'—',[],cue.adoptedPositions);
          return;
        }
        resultWords.textContent='正在预览…';
        try{
          const result=await previewDecision(action);
          if(requestId!==sequence||!resultWords.isConnected)return;
          markText(resultWords,result.text||'—',[],result.adopted);
          previewRevision=result.revision;
          confirm.disabled=false;
        }catch(error){
          if(requestId!==sequence||!resultWords.isConnected)return;
          markText(resultWords,cue.text||'—',[],cue.adoptedPositions);
          report(error.message);
        }
      }
      for(const [side,value,label,text] of [['actual','actual','采用转写','采用'],['source','keep','保留原文','保留']]){
        if(value==='actual'&&!item.actual)continue;
        const option=reviewOption(value,text,label,chosen,preview);
        if(compact)confirm.before(option);
        else lineActions(block.querySelector('[data-side="'+side+'"]')).append(option);
      }
    }
    return block;
  }

  function quickIssue(label,run,timing=''){
    const button=document.createElement('button');button.type='button';button.className='issueQuick';
    button.textContent=label;
    if(timing){button.title=timing;button.prepend(CueTools.alignTimingIcon())}
    button.onclick=e=>{e.stopPropagation();void run(button)};
    return button;
  }
  function mount(host,project,onState,playAt,onSelect,decorateRole) {
    host.innerHTML=`
      <div class="reviewExport">
        <p id="finalStatus" role="status"></p>
        <p id="returnStatus" role="status"></p>
        <p id="incomingDocuments" hidden><a>下载交接台本</a>　<a>下载排期表</a></p>
        <button id="receiveRecording" type="button" hidden>接收可录版</button>
        <audio id="returnAudio" controls preload="none" hidden></audio>
        <div class="reviewToolbar"><output id="reviewCount"></output><button id="reviewUndo" type="button" disabled>撤销</button><button class="followToggle" id="reviewFollow" type="button">居中跟随</button>
          <details id="reviewDirectionLog" class="reviewDirectionLog" hidden><summary></summary><ul></ul></details></div>
        <section id="reviewOriginal" class="sourceSheet reviewSheet" role="table" aria-label="复核定稿原文"></section>
        <button id="submitRetake" type="button" hidden>提交所选台词补录</button>
        <p id="retakeStatus" role="status"></p>
        <details id="deliveryCredits" hidden><summary>交付署名</summary><div id="creditTables"></div></details>
        <div class="exportResult">
          <button id="signFinal" class="primary" type="button" hidden>确认并更新台本版本</button>
          <p id="signStatus"></p>
          <div id="signedFiles" hidden>
            <label>交付内容 <select id="signedScope"><option value="script">最终台词本</option><option value="combined">台本与演职员表</option><option value="all">分文件打包</option><option value="cast">配音演员表</option><option value="crew">录音职员表</option></select></label>
            <label>表头 <select id="signedLanguage"><option value="zh">中文</option><option value="en">英文</option></select></label>
            <button type="button" data-kind="docx">导出 Word</button>
            <button type="button" data-kind="xlsx">导出 Excel</button>
          </div>

        </div>
      </div>`;
    const el=id=>host.querySelector('#'+id);
    let sourceKey, original, entries=[], rowNodes=[], activeId, dialog, tableKey;
    el('reviewDirectionLog').querySelector('summary').addEventListener('keydown',event=>{
      if(event.code==='Space')event.stopPropagation();
    });
    const undoButton=el('reviewUndo');undoButton.prepend(CueTools.undoIcon());undoButton.onclick=()=>undo(undoButton);
    const follow=CueTools.centeredFollow(el('reviewFollow'),host,()=>rowNodes.find(row=>row.dataset.id===activeId),'cue-review-center-follow');
    function highlight(id,playing=false,force=false,scroll=true){
      if(id===activeId&&!force)return;
      const old=rowNodes.find(row=>row.dataset.id===activeId);
      old?.querySelector('.reviewText').classList.remove('bookCurrent');
      old?.removeAttribute('aria-current');activeId=id;
      const row=rowNodes.find(row=>row.dataset.id===id);
      if(row){row.setAttribute('aria-current','true');row.querySelector('.reviewText').classList.add('bookCurrent');if(scroll)follow(row,playing,force)}
    }
    function choose(id,open=true,focusIssue=null,startEditing=false){
      const cue=entries.find(c=>c.id===id);
      if(!cue)return;
      if(onSelect)onSelect(cue);
      else if(cue.start)el('returnAudio').currentTime=timeInAudio(cue.start,finalDesk.return);
      highlight(id,false,true);
      if(!open){dialog?.close();return}
      dialog?.close();
      dialog=decisionDialog(cue.role||(cue.screen_hint?'上屏提示':''));
      const heading=dialog.querySelector('.decisionHead'),close=heading.lastElementChild;
      const notes=issues(cue,finalDesk.decisions);
      if(focusIssue||notes.some(x=>!x.choice||x.choice.action==='retake')){
        const issue=focusIssue||notes.find(x=>!x.choice)||notes[0];
        dialog.append(reviewEntry(finalDesk,issue,cue,heading));
      }
      else{
        const block=document.createElement('article');dialog.append(block);
        const match=cue.speech_match||cue.findings.find(f=>f.actual);
        if(cue.nonDialogue||finalDesk.return.status!=='ready'){
          const status=document.createElement('strong');
          status.textContent=cue.nonDialogue?'已标为非台词':ScrReview.status(finalDesk);
          block.append(status);
        }
        const start=match?.start||cue.start,end=match?.end||cue.end;
        if(start){
          const hear=listenButton();hear.onclick=()=>listenCue(cue.id,start,end);close.before(hear);
        }
        block.append(comparisonLine('识别',match?.actual,undefined,'actual'),comparisonLine('定稿',cue.originalText,undefined,'source'));
        if(cue.text!==cue.originalText)block.append(reviewResultLine(cue));
        const actions=document.createElement('div');actions.className='quickActions';block.append(actions);
        if(cue.reviewable&&finalDesk.scope.director&&!finalDesk.final){
          const align=document.createElement('button');align.type='button';
          const existing=finalDesk.return.cue_timing?.[cue.id];
          const measured=cue.speech_match?.start?cue.speech_match:cue.findings.find(f=>isTiming(f)&&f.actual);
          const done=existing?.mode==='speech'||!existing&&notes.some(n=>isTiming(n.f)&&n.choice?.action==='actual');
          align.textContent=done?'已对齐实录':'对齐实录';align.disabled=done||!measured?.start;
          align.prepend(CueTools.alignTimingIcon());
          align.title=measured?.start?measured.start+' – '+measured.end:'本句缺少独立的实录起止时间';
          const reference=finalDesk.return.id;
          align.onclick=()=>alignTiming(reference,cue.id,align);
          actions.append(align);
        }
      }
      let editButton;
      if(finalDesk.return.status==='ready'&&finalDesk.scope.director&&!finalDesk.final){
        const wordFinding=focusIssue?.f.kind==='改词'?focusIssue.f:notes.find(note=>note.f.kind==='改词')?.f;
        if(cue.confirmed||wordFinding){
          const block=dialog.querySelector('article');
          const line=block.querySelector('[data-side="source"]')||block.querySelector('[data-side="actual"]');
          if(line)editButton=addLineEditor(block,line,cue,(text,save)=>{
            if(!cue.confirmed&&wordFinding)return finalChange(finalDesk,'/review',{finding:wordFinding.id,choice:{action:'edit',text}},save);
            return editCue({action:'line',cues:[cue.id],text},save);
          });
        }
      }
      if(cue.reviewable&&finalDesk.return.status==='ready'&&finalDesk.scope.director&&!finalDesk.final){
        const desk=finalDesk,tag=document.createElement('button');tag.type='button';tag.className='retakeTag';
        const paint=()=>{const active=finalDesk.return.retake_cues.includes(cue.id);
          tag.setAttribute('aria-pressed',String(active));tag.textContent=active?'✓ 需补录':'需补录';
          tag.title=active?'移出本轮补录范围':'加入本轮 REC 补录范围';};
        paint();tag.onclick=async()=>{
          await finalChange(desk,'/retake-tag',{reference:desk.return.id,cue:cue.id,enabled:tag.getAttribute('aria-pressed')!=='true'},tag);
          if(tag.isConnected){paint();tag.disabled=false}
        };
        const actions=dialog.querySelector('.quickActions');
        const confirm=actions.querySelector('.reviewConfirm');
        if(actions.closest('.compactReview'))actions.prepend(tag);
        else if(confirm)confirm.before(tag);
        else actions.append(tag);
      }

      showDialog('台词复核');
      if(startEditing)editButton?.click();
    }
    function showDialog(label){
      showReviewDialog(dialog,label,host.closest('#workspace .panel'));
    }
    function canChangeRole(cue,desk){
      return cue.reviewable&&!cue.screen_hint&&desk.scope.director&&!desk.final&&desk.return.status==='ready';
    }
    function reviewRolePicker(current,onChange){
      const select=document.createElement('select');select.className='reviewRoleSelect';
      const counts=new Map(original.cues.filter(c=>c.reviewable&&!c.screen_hint&&c.role?.trim())
        .map(c=>[c.role.trim(),0]));
      if(current&&!counts.has(current))counts.set(current,0);
      for(const cue of entries){
        const role=cue.role?.trim();
        if(role&&cue.reviewable&&!cue.screen_hint)counts.set(role,(counts.get(role)||0)+1);
      }
      const names=[...counts].sort(([a,n],[b,m])=>m-n||a.localeCompare(b,'zh-CN')).map(([name])=>name);
      if(!current){
        const placeholder=new Option('选择角色','',true,true);placeholder.disabled=true;select.append(placeholder);
      }
      for(const name of names)select.append(new Option(name,name));
      const custom=new Option('自定义角色名','');custom.dataset.custom='true';select.append(custom);
      if(current)select.value=current;
      const input=document.createElement('input');input.maxLength=200;input.autocomplete='off';
      const inputField=fieldLabel('新角色名',input);
      inputField.hidden=true;
      const picked=()=>select.selectedOptions[0]?.dataset.custom?input.value.trim():select.value;
      select.onchange=()=>{
        inputField.hidden=!select.selectedOptions[0]?.dataset.custom;
        onChange();
        if(!inputField.hidden)input.focus();
      };
      input.oninput=onChange;
      return {select,field:fieldLabel('角色',select),inputField,picked};
    }
    function openRoleEditor(cue,trigger){
      dialog?.close();
      dialog=CueTools.modal('更换角色');dialog.classList.add('reviewDecision','reviewExport');
      const opened=dialog,form=document.createElement('form');
      const footer=document.createElement('footer'),cancel=document.createElement('button'),save=document.createElement('button');
      cancel.type='button';cancel.textContent='取消';cancel.onclick=()=>opened.close();
      save.type='submit';save.textContent='保存';save.className='primary';
      const sync=()=>{
        save.disabled=!roles.picked()||roles.picked()===cue.role;
      };
      const roles=reviewRolePicker(cue.role,sync);sync();
      footer.append(cancel,save);form.append(roles.field,roles.inputField,footer);
      opened.append(form);
      opened.addEventListener('close',()=>{
        (trigger.isConnected?trigger:rowNodes.find(row=>row.dataset.id===cue.id)?.querySelector('.reviewRoleButton'))
          ?.focus({preventScroll:true});
      },{once:true});
      form.onsubmit=e=>{
        e.preventDefault();
        if(!save.disabled)void editCue({action:'role',cues:[cue.id],role:roles.picked()},save);
      };
      showDialog('更换角色');roles.select.focus();
    }
    function listenCue(cueId,start,end){
      const ref=finalDesk.return,saved=ref.cue_timing?.[cueId];
      const seconds=timeInAudio(saved?.start||start,ref);
      const stop=saved?.end||end;
      listenTo(seconds,stop?timeInAudio(stop,ref):null,cueId);
    }
    function listenTo(seconds,end,cueId){
      if(playAt)return playAt(seconds,end,cueId);
      const audio=el('returnAudio');audio.currentTime=seconds;
      audio.ontimeupdate=()=>{if(end!=null&&audio.currentTime>=end){audio.pause();audio.ontimeupdate=null}};
      audio.play().catch(error=>finalMessage(error.message));
    }
    function drawDirectionLog(){
      const details=el('reviewDirectionLog'), log=original.direction_log||[];
      if(details.dataset.reference!==original.reference)details.open=false;
      details.dataset.reference=original.reference;
      details.hidden=!log.length;
      details.querySelector('summary').textContent='已过滤表演提示 · '+log.length+' 条';
      details.querySelector('ul').replaceChildren(...log.map(entry=>{
        const line=document.createElement('li'),time=document.createElement('span');
        time.className='reviewDirectionTime';
        time.textContent=entry.time||'待定位';
        line.append(time,[entry.role,entry.directions.join('')].filter(Boolean).join(' · '));
        return line;
      }));
    }
    function drawTable(state){
      const ref=state.return;
      if(!ref||!original)return;
      const key=ref.id+'/'+ref.status+'/'+state.revision;
      if(tableKey===key)return;
      const findings=ref.findings||[], byCue=new Map(), extras=[], edits=ref.cue_edits||{};
      for(const f of findings){
        if(!f.cue){
          const choice=state.decisions[f.id],adopted=['actual','edit'].includes(choice?.action);
          extras.push({id:f.id,text:choice?.action==='edit'?choice.text:f.actual,role:adopted?choice.role:'实录增录',
            originalText:'',start:f.start,end:f.end,extra:!adopted,reviewable:adopted,findings:[f]});
          continue;
        }
        if(!byCue.has(f.cue))byCue.set(f.cue,[]);
        byCue.get(f.cue).push(f);
      }
      entries=original.cues.map(c=>({...c,originalText:c.text,findings:byCue.get(c.id)||[]}));
      const known=new Set([...entries,...extras].map(c=>c.id));
      for(const [id,edit] of Object.entries(edits)){
        if(!known.has(id)&&!edit.deleted&&'character' in edit){
          const parent=entries.find(c=>c.id===edit.after);
          extras.push({id,text:edit.text,originalText:edit.text,role:edit.final_role||parent?.role||'',
            start:edit.in,end:edit.out,reviewable:true,created:true,findings:[]});
        }
      }
      for(const extra of extras){
        const at=entries.findIndex(c=>c.start&&c.start>extra.start);
        entries.splice(at<0?entries.length:at,0,extra);
      }
      entries=entries.filter(c=>!edits[c.id]?.deleted||edits[c.id].non_dialogue);
      const allIssues=entries.flatMap(c=>issues(c,state.decisions));
      const pending=allIssues.filter(x=>!x.choice).length;
      el('reviewCount').textContent='定稿 '+original.cues.length+' 句 · 对白识别 '+original.segments.filter(s=>s.text.trim()).length+' 段'+(ref.status==='ready'?' · '+pending+' 项待确认':' · '+ScrReview.status(state));
      drawDirectionLog();
      tableKey=key;
      rowNodes=entries.map((cue,i)=>{
        const notes=issues(cue,state.decisions);
        cue.pendingIssues=notes.filter(note=>!note.choice||note.choice.action==='retake');
        const edit=edits[cue.id];
        cue.nonDialogue=Boolean(edit?.non_dialogue);
        if(cue.nonDialogue)cue.reviewable=false;
        cue.ignored=cue.nonDialogue||cue.extra&&notes.every(note=>note.choice?.action==='keep');
        cue.confirmed=Boolean(cue.reviewable&&!cue.screen_hint&&ref.status==='ready'&&!ref.retake_cues.includes(cue.id)&&
          notes.every(note=>note.choice&&note.choice.action!=='retake'));
        const diff=cue.findings.find(f=>f.kind==='改词');
        if(diff?.preview_text!=null){
          const at=cue.text.indexOf(diff.source);
          const prefix=at<0?'':cue.text.slice(0,at);
          const offset=Array.from(prefix).length;
          cue.diffPositions=at<0&&diff.preview_text===diff.source?[]:
            diff.preview_marks.map(n=>n+offset);
          cue.adoptedPositions=(diff.preview_adopted||diff.preview_insertions||[]).map(n=>n+offset);
          if(diff.preview_text!==diff.source){
            cue.text=prefix+diff.preview_text+(at<0?'':cue.text.slice(at+diff.source.length));
          }
        }
        if(edit){
          cue.roleChanged=edit.final_role!=null&&cue.role!==edit.final_role;
          cue.role=edit.final_role??cue.role;
          if(edit.text!=null){
            if(edit.text!==cue.text)cue.adoptedPositions=[];
            cue.text=edit.text;
            cue.edited=true;
            cue.diffPositions=[];
          }
        }
        const row=document.createElement('div');row.className='sourceSheetRow';row.setAttribute('role','row');row.tabIndex=0;
        row.dataset.sheetRow=i+1;row.dataset.id=cue.id;
        cue.textConfirmed=Boolean(ref.status==='ready'&&cue.reviewable&&!cue.screen_hint&&notes.every(note=>
          isTiming(note.f)||Boolean(note.choice&&note.choice.action!=='retake')));
        row.dataset.state=cue.nonDialogue?'excluded':ref.status==='ready'?(cue.textConfirmed?'checked':'difference'):'pending';
        const cell=(text,cls='')=>{const n=document.createElement('span');n.className='sourceSheetCell '+cls;n.setAttribute('role','cell');n.textContent=text;row.append(n);return n};
        const timing=ref.cue_timing?.[cue.id];
        const aligned=cue.findings.find(f=>['时间偏移','待定位'].includes(f.kind)&&state.decisions[f.id]?.action==='actual');
        const [start,end]=timing?.start?[timing.start,timing.end]:edit?.in?[edit.in,edit.out]:
          aligned?.start?[aligned.start,aligned.end]:cue.source_time?[cue.source_time,cue.source_end]:[cue.start,cue.end];
        const clockCell=cell(start||'待定位','sourceTimecode');
        if(start&&end)clockCell.append('-',document.createElement('br'),end);
        const roleCell=cell('');
        if(canChangeRole(cue,state)){
          const badge=document.createElement('button');badge.type='button';badge.className='reviewRoleButton';
          badge.textContent=cue.role?.trim()||'指定角色';
          if(cue.role?.trim())decorateRole?.(badge,cue.role);
          badge.title='更换角色';badge.setAttribute('aria-label',cue.role?'更换角色 · '+cue.role:'指定角色');
          badge.onclick=e=>{e.stopPropagation();choose(cue.id,false);openRoleEditor(cue,badge)};
          roleCell.append(badge);
        }else if(cue.role?.trim()){
          const badge=document.createElement('span');badge.textContent=cue.role;decorateRole?.(badge,cue.role);roleCell.append(badge);
        }else if(cue.screen_hint){
          const hint=document.createElement('span');hint.className='roleHint';hint.textContent='上屏提示';roleCell.append(hint);
        }
        const text=document.createElement('span');text.className='reviewText';markText(text,cue.text,cue.diffPositions,cue.adoptedPositions);
        cell('').append(text);text.onclick=e=>{e.stopPropagation();choose(cue.id)};
        const side=cell('','reviewIssues');side.setAttribute('aria-label','复核备注');
        if(cue.nonDialogue){
          const note=document.createElement('span');note.className='reviewDirectionNote';note.textContent='已标为非台词';
          side.append(note);
        }
        if(cue.roleChanged&&!cue.edited){
          const note=document.createElement('button');note.type='button';note.className='reviewIssue';note.dataset.done='true';
          note.textContent='角色 · 已更换';
          note.disabled=!canChangeRole(cue,state);
          note.onclick=e=>{e.stopPropagation();choose(cue.id,false);openRoleEditor(cue,note)};
          side.append(note);
        }
        if(cue.edited&&!cue.nonDialogue){
          const note=document.createElement('button');note.type='button';note.className='reviewIssue';note.dataset.done='true';
          note.textContent=cue.created?'台词 · 新增':'台词 · 已修订';
          note.onclick=e=>{e.stopPropagation();choose(cue.id)};side.append(note);
        }
        if(ref.retake_cues.includes(cue.id)){
          const badge=document.createElement('button');badge.className='retakeBadge';badge.type='button';badge.textContent='需补录';
          badge.onclick=e=>{e.stopPropagation();choose(cue.id)};side.append(badge);
        }
        for(const issue of notes){
          const line=issueLine(issue,()=>choose(cue.id,true,issue));side.append(line);
          if(!issue.choice&&state.scope.director&&!state.final){
            const timing=isTiming(issue.f);
            const quick=quickIssue(timing?'对齐实录':issue.f.cue?'保留原文':'忽略增录',
              button=>finalChange(state,'/review',{finding:issue.f.id,...(issue.part!=null?{part:issue.part}:{}),
                choice:{action:timing?'actual':'keep'}},button),timing?issue.f.start+' – '+issue.f.end:'');
            line.append(quick);
            if(issue.f.kind==='漏录'){
              const exclude=document.createElement('button');exclude.type='button';exclude.className='issueQuick';
              exclude.textContent='标为非台词';
              exclude.onclick=e=>{
                e.stopPropagation();
                void finalChange(state,'/review',{finding:issue.f.id,choice:{action:'non_dialogue'}},exclude);
              };
              line.append(exclude);
            }
          }
        }
        if(cue.filtered_directions?.length){
          const note=document.createElement('span');note.className='reviewDirectionNote';
          note.textContent='已过滤 · '+cue.filtered_directions.join('');
          side.append(note);
        }
        row.onclick=()=>choose(cue.id,false);
        row.onkeydown=e=>{if(e.target===row&&e.key==='Enter'){e.preventDefault();choose(cue.id,false)}};
        return row;
      });
      el('reviewOriginal').replaceChildren(...rowNodes);
      highlight(activeId,false,true,false);
    }
    let finalDesk=null,timer;
    const finalMessage=text=>{
      el('finalStatus').textContent=text;
      if(text&&dialog?.open){
        const alert=dialog.querySelector('[role=alert]')||document.createElement('p');
        alert.setAttribute('role','alert');alert.textContent=text;dialog.append(alert);
      }
    };
    async function refresh(updateCredits=true) {
      try{
        const state=await ScrReview.load(project);
        if(!host.isConnected)return;
        const key=state.return && [state.return.id,state.return.status,state.return.progress].join('/');
        if(key && key!==sourceKey){
          original=await ScrReview.load(project,'/original?reference='+encodeURIComponent(state.return.id));
          original.segments??=[];sourceKey=key;
        }
        if(finalDesk&&state.revision<finalDesk.revision)return;
        finalDesk={...state,project};
        syncUndo();
        drawTable(state);
        drawFinalDesk(finalDesk,updateCredits);
        await onState?.(state,original,entries);
        finalMessage('');
      }catch(error){
        if(host.isConnected){
          finalMessage(error.message);
          if(ScrReview.processing(finalDesk))scheduleRefresh();
        }
      }
    }
    function scheduleRefresh(){
      clearTimeout(timer);
      timer=setTimeout(()=>{if(host.isConnected)void refresh(false)},3000);
    }
    function showExtraDecision(block,desk,issue,cue,save){
      const {f,choice}=issue;
      const speech=comparisonLine('识别',f.actual,undefined,'actual');
      block.append(speech);
      if(!cue.extra&&cue.text!==f.actual)block.append(comparisonLine('复核结果',cue.text));
      if(!desk.scope.director||desk.final)return;
      const form=document.createElement('form'),fields=document.createElement('div');
      form.className='reviewExtraForm';
      const actions=document.createElement('div');actions.className='quickActions';
      const confirm=document.createElement('button');confirm.type='submit';confirm.className='primary reviewConfirm';confirm.textContent='确认';
      const saved=choice?choice.action==='keep'?'keep':'actual':'';
      const role=cue.extra?'':cue.role;
      let selected=saved;
      const sync=()=>{
        fields.hidden=selected==='keep';
        confirm.disabled=selected==='actual'?(!roles.picked()||saved==='actual'&&roles.picked()===role):
          selected!=='keep'||saved==='keep';
      };
      function choose(value){selected=value;sync()}
      const adopt=reviewOption('actual','采用','采用转写',saved,choose);
      const ignore=reviewOption('keep','忽略','忽略增录',saved,choose);
      const roles=reviewRolePicker(role,()=>{
        if(!selected&&roles.picked()){
          adopt.querySelector('input').checked=true;
          selected='actual';
        }
        sync();
      });
      lineActions(speech).append(adopt,ignore);
      fields.append(roles.field,roles.inputField);actions.append(confirm);form.append(fields,actions);block.append(form);sync();
      form.onsubmit=e=>{
        e.preventDefault();
        if(confirm.disabled)return;
        if(selected==='keep'){void save(confirm,'keep');return}
        const values={role:roles.picked()};
        if(choice?.action==='edit')void save(confirm,'edit',{...values,text:choice.text});
        else void save(confirm,'actual',values);
      };
    }
    function reviewEntry(desk,issue,cue,dialogHead){
      const item=issue.f,part=issue.part;
      const save=(btn,action,values={},word=false,expectedRevision)=>finalChange(desk,'/review',{
        finding:item.id,...(word?{part}:{}),choice:{action,...values}},btn,expectedRevision);
      return renderReviewEntry(desk,issue,cue,dialogHead,{
        listen:()=>listenCue(cue.id,item.start,item.end),
        save,report:finalMessage,showExtra:block=>showExtraDecision(block,desk,issue,cue,save),
        previewDecision:action=>ScrReview.load(project,'/review-preview',post({finding:item.id,
          ...(part!=null?{part}:{}),choice:{action},reference:desk.return.id,revision:desk.revision}))
      });
    }

    function creditsSection(desk,table) {
      const box=document.createElement('section');
      const h=document.createElement('h3');
      h.textContent=table==='cast'?'配音演员表':'录音职员表';
      const stored=desk.credits[table];
      const canEdit=table==='cast'?desk.scope.director:desk.scope.crew;
      const seed=stored?.rows||(table==='cast'?desk.initial_cast:[]);
      if(!canEdit||desk.final) {
        const summary=document.createElement('dl');
        summary.className='credit-summary';
        for(const credit of seed) {
          const title=document.createElement('dt');
          title.textContent=[credit.role,credit.translated_role].filter(Boolean).join(' · ');
          const name=document.createElement('dd');
          name.textContent=[...new Set([credit.name,credit.credit,credit.translated_credit].filter(Boolean))].join(' · ');
          summary.append(title,name);
        }
        box.append(h,message(stored?.confirmed_by?'已确认署名':'待确认署名'),summary);
        return box;
      }
      const form=document.createElement('form');
      const rows=document.createElement('div');
      rows.className='credit-rows';
      function addCredit(data={}) {
        const row=document.createElement('fieldset');
        row.className='settings-grid';
        const label=document.createElement('legend');
        label.textContent=table==='cast'?'演员署名':'职员署名';
        row.append(label);
        const labels={role:table==='cast'?'角色／岗位':'岗位',
          translated_role:'交付语言岗位名',name:'人员姓名',credit:'原文署名',
          translated_credit:'交付署名',order:'排序'};
        for(const [key,title] of Object.entries(labels)) {
          const control=document.createElement('input');
          control.name=key;
          control.value=data[key]??(key==='order'?rows.childElementCount+1:'');
          control.disabled=!canEdit||Boolean(desk.final);
          control.required=['role','name','order'].includes(key);
          if(key==='order'){control.type='number';control.min='0';control.max='9999';}
          else control.maxLength=200;
          row.append(fieldLabel(title,control));
        }
        if(canEdit&&!desk.final) {
          const remove=document.createElement('button');
          remove.type='button';remove.textContent='移除此行';
          remove.onclick=()=>row.remove();row.append(remove);
        }
        rows.append(row);
      }
      seed.forEach(addCredit);
      form.append(rows);
      if(canEdit&&!desk.final) {
        const controls=document.createElement('div');
        controls.className='cast-actions';
        const add=document.createElement('button');
        add.type='button';add.textContent='新增署名';add.onclick=()=>addCredit();
        const save=document.createElement('button');
        save.value='draft';save.textContent='保存草稿';
        const confirm=document.createElement('button');
        confirm.value='confirmed';confirm.textContent='确认署名';
        confirm.className='primary';
        controls.append(add,save,confirm);
        form.append(controls);
        form.onsubmit=async event=>{
          event.preventDefault();
          const values=Array.from(rows.children,fieldset=>Object.fromEntries(
            Array.from(fieldset.querySelectorAll('input'),input=>[input.name,input.type==='number'?Number(input.value):input.value])));
          await finalChange(desk,'/credits/'+table,{rows:values,confirm:event.submitter.value==='confirmed'},event.submitter);
        };
      }
      box.append(h,message(stored?.confirmed_by?'已确认署名':'待确认署名'),form);
      return box;
    }

    function drawFinalDesk(desk,updateCredits=true) {
      const incoming=el('incomingDocuments');
      incoming.hidden=!desk.scope.recorder||!desk.scope.submitted;
      if(!incoming.hidden){
        const [script,schedule]=incoming.querySelectorAll('a');
        const prefix=finalPath(desk.project,'/incoming/'+desk.scope.submitted);
        script.href=prefix+'/script';schedule.href=prefix+'/schedule';
        script.textContent='下载交接台本 v'+desk.scope.submitted;schedule.textContent='下载排期表 v'+desk.scope.submitted;
      }
      el('receiveRecording').hidden=!desk.web_receive||!desk.scope.recorder||!desk.scope.submitted||desk.scope.adopted===desk.scope.submitted;
      el('receiveRecording').textContent='接收可录版 v'+desk.scope.submitted;
      const reference=desk.return;
      const names=ScrReview.filenames(desk);
      el('returnStatus').textContent=reference
        ? [names[0],'台本 '+names[1],'演员表 '+names[2],ScrReview.status(desk)].join(' · ')
        : ScrReview.status(desk);
      const audio=el('returnAudio');
      el('returnStatus').hidden=Boolean(playAt);
      audio.hidden=!reference||Boolean(playAt);
      if(reference&&audio.dataset.reference!==reference.id) {
        audio.src=ScrReview.audioPath(desk.project,reference.id);
        audio.dataset.reference=reference.id;
      }
      const findings=reference?.findings;
      const retakes=reference?.retake_cues?.length||0;
      el('submitRetake').hidden=!desk.scope.director||!retakes||desk.retake?.reference===reference?.id&&desk.retake?.submitted&&desk.retake.cues.join()===reference.retake_cues.join();
      el('submitRetake').textContent=(reference?.version?'提交至 REC 补录':'登记补录范围')+'（'+retakes+' 句）';
      el('submitRetake').disabled=false;
      el('retakeStatus').textContent=desk.retake?.submitted
        ? (desk.scope.adopted===desk.retake.version?'REC 已接收补录 · v':'等待 REC 接收补录 · v')+desk.retake.version : desk.retake?.manual&&desk.retake.reference===reference?.id?'已登记人工补录范围，可导入新一轮对白合成轨。':'';
      el('deliveryCredits').hidden=!desk.scope.director&&!desk.scope.crew&&!desk.final;
      if(updateCredits)el('creditTables').replaceChildren(creditsSection(desk,'cast'),creditsSection(desk,'crew'));
      el('signFinal').hidden=!desk.scope.director||!desk.scope.job||!reference||Boolean(desk.final?.task_revision);
      const pending=issues({findings:findings||[]},desk.decisions).filter(x=>!x.choice||x.choice.action==='retake').length;
      el('signedFiles').hidden=!desk.final?.task_revision||desk.final.reference!==reference?.id;
      el('signFinal').disabled=!findings||Boolean(pending||retakes);
      el('signStatus').textContent=desk.final?.task_revision?'已更新原任务台本 · v'+desk.final.task_revision:retakes?retakes+' 句需补录':pending?pending+' 项差异待处理':!reference?'导入对白轨后可确认并更新台本版本。':'';

      clearTimeout(timer);
      if(ScrReview.processing(desk))scheduleRefresh();
    }
    let writes=Promise.resolve();
    function finalChange(desk,path,values,button,expectedRevision){
      button.disabled=true;
      const opened=button.closest('dialog.reviewDecision');
      async function submit(){
        try{
          if(desk.return?.id!==finalDesk.return?.id)throw Error('复核材料已替换，请重新选择');
          const liveRevision=['/review','/cue-edit','/review-undo','/retake-tag','/timing'].includes(path)?finalDesk.revision:desk.revision;
          await ScrReview.load(project,path,post({...values,revision:expectedRevision??liveRevision}));
          await refresh(path.startsWith('/credits')||path==='/sign');
          if(opened?.open&&path!=='/retake-tag')opened.close();
          return true;
        }catch(error){
          await refresh(false);finalMessage(error.message);button.disabled=false;return false;
        }
      }
      writes=writes.then(submit,submit);
      return writes;
    }
    el('receiveRecording').onclick=()=>{if(finalDesk)void finalChange(finalDesk,'/receive',{version:finalDesk.scope.submitted},el('receiveRecording'));};
    for(const button of el('signedFiles').querySelectorAll('button'))button.onclick=async()=>{
      const signed=finalDesk?.final;if(!signed)return;
      const format=button.dataset.kind,part=el('signedScope').value;
      button.disabled=true;
      try{
        const response=await fetch(finalPath(project,'/export'),post({format,part,language:el('signedLanguage').value,
          reference:signed.reference,task_revision:signed.task_revision}));
        if(!response.ok)throw Error((await response.json()).detail||'交付文件未生成');
        const link=document.createElement('a');
        link.href=URL.createObjectURL(await response.blob());
        link.download=finalDesk.name+'_'+el('signedScope').selectedOptions[0].textContent+'_v'+signed.task_revision+'.'+(part==='all'?'zip':format);
        link.click();setTimeout(()=>URL.revokeObjectURL(link.href),30000);
      }catch(e){finalMessage(e.message)}finally{button.disabled=false}
    };
    el('signFinal').onclick=()=>{if(finalDesk)void finalChange(finalDesk,'/sign',{task_revision:finalDesk.task_revision},el('signFinal'));};
    el('submitRetake').onclick=()=>{if(finalDesk)void finalChange(finalDesk,'/retake',{},el('submitRetake'));};
    finalMessage('正在读取复核结果…');
    void refresh();
    const enclosing=host.closest('dialog');
    enclosing?.addEventListener('close',()=>clearTimeout(timer),{once:true});
    function openFinding(id,part){
      if(id.startsWith('retake:')){
        const cue=entries.find(c=>'retake:'+c.id===id);
        if(cue){choose(cue.id);return true}
        return false;
      }
      const cue=entries.find(c=>c.findings.some(f=>f.id===id));
      if(!cue)return false;
      const issue=issues(cue,finalDesk.decisions).find(x=>x.f.id===id&&(part==null||x.part==null||part===x.part));
      if(!issue)return false;
      choose(cue.id,true,issue);return true;
    }
    function saveRange(reference,cue,a,b){
      async function persist(){
        if(reference!==finalDesk?.return?.id)throw Error('复核材料已替换');
        const reply=await ScrReview.load(project,'/timing',post({reference,cue,a,b,mode:'manual',revision:finalDesk.revision}));
        finalDesk.revision=reply.revision;
        (finalDesk.return.cue_timing??={})[cue]=reply.timing;
      }
      writes=writes.then(persist,persist);return writes;
    }
    function editCue(values,button){
      const ref=finalDesk?.return;
      if(!ref)return false;
      return finalChange(finalDesk,'/cue-edit',{...values,reference:ref.id},button);
    }
    function alignTiming(reference,cue,button){
      if(finalDesk?.return?.id!==reference||finalDesk.return.status!=='ready'||!finalDesk.scope.director||finalDesk.final)return false;
      return finalChange(finalDesk,'/timing',{reference,cue,mode:'speech'},button);
    }
    let undoing=false;
    function syncUndo(){
      undoButton.disabled=undoing||!finalDesk?.scope.director||Boolean(finalDesk.final)||!finalDesk.return?.can_undo;
    }
    async function undo(button=document.getElementById('docRange')?.querySelector('.rangeUndo')||undoButton){
      if(undoing||!finalDesk?.scope.director||finalDesk.final||!finalDesk.return?.can_undo||button.disabled)return;
      undoing=true;syncUndo();
      try{return await finalChange(finalDesk,'/review-undo',{reference:finalDesk.return.id},button)}
      finally{undoing=false;syncUndo()}
    }
    return {choose,highlight,openFinding,saveRange,editCue,alignTiming,undo,refresh:()=>refresh(false),close:()=>dialog?.close()};
  }
    function timeInAudio(value,desk) {
      const [num,den=1]=desk.rate.split('/').map(Number);
      const rate=num/den;
      function frames(address) {
        const [h,m,s,f]=address.split(/[:;]/).map(Number);
        const minutes=h*60+m;
        return (minutes*60+s)*Math.round(rate)+f-(address.includes(';')?2*(minutes-Math.floor(minutes/10)):0);
      }
      return Math.max(0,(frames(value)-frames(desk.origin))/rate);
    }
  return {mount,timeInAudio,markText,issues,issueStatus,speechDiffs,decisionDialog,showReviewDialog,renderReviewEntry,addLineEditor,issueLine,quickIssue};
})();
if(document.getElementById('reviewSubtask')){
    function renderProjectReview(project,refresh=false) {
      const section=el('reviewSubtask'),host=el('reviewInputs'),summary=el('reviewSummary');
      section.hidden=!project;
      if(host.dataset.project===(project||'')&&!refresh)return;
      const modal=el('reviewSettingsDialog'),entry=el('enterReview'),settings=el('reviewSettings');
      if(modal.open)modal.close();
      entry.hidden=settings.hidden=true;
      const generation=host.dataset.generation=String(Number(host.dataset.generation||0)+1);
      host.dataset.project=project||'';
      host.replaceChildren();
    el('taskReviewExport').hidden=true;
      summary.textContent=project?'正在读取复核材料…':'';
      if(!project)return;
      ScrReview.load(project).then(state=>{
        if(host.dataset.generation!==generation)return;
        summary.textContent=ScrReview.status(state);
      el('taskReviewExport').hidden=true;
        const open=state=>{
          if(host.dataset.project!==project)return;
          if(state.scope.job)location.assign(ScrReview.openPath(project,state));
          else if(state.return)void openTaskReviewExport(project);
        };
        const controller=ScrReview.mount(host,project,state,open,next=>{
          modal.close();
          if(next.scope.job)open(next);
          else renderProjectReview(project,true);
        });
        const editable=Boolean(state.scope.recorder||state.scope.director);
        const footer=host.querySelector('footer');
        const cancel=document.createElement('button');
        cancel.type='button';
        cancel.textContent='取消';
        cancel.onclick=()=>{if(!controller.isBusy())modal.close()};
        modal.oncancel=e=>{if(controller.isBusy())e.preventDefault()};
        modal.onclose=()=>{host.querySelector('audio')?.pause();controller.reset()};
        footer.prepend(cancel);
        settings.hidden=false;
        settings.onclick=()=>modal.showModal();
        entry.hidden=false;
        const strip=entry.closest('#soundStrip');
        if(strip&&el('recMaterialIcon')){
          el('recMaterialIcon').replaceChildren(strip.querySelector('svg').cloneNode(true));
          el('reviewSettingsTitle').textContent=state.return?'对白录音 · 素材管理':'对白录音 · 导入复核素材';
          el('recMaterialContext').textContent=[el('projects').querySelector('[aria-pressed=true]')?.textContent,el('title').textContent].filter((v,i,a)=>v&&a.indexOf(v)===i).join(' / ');
          settings.textContent='素材管理';
          settings.hidden=!state.return&&editable;
        }
        entry.textContent=strip?(state.return?'进入复核':'导入录音'):(state.return?'查看复核':'开始复核');
        entry.disabled=!state.return&&!editable;
        entry.onclick=()=>state.return?open(state):modal.showModal();
        if(state.has_source_media&&state.scope.job){
          const playback=document.createElement('button');
          playback.type='button';
          playback.id='playbackEntry';
          playback.textContent='播放来源';
          playback.onclick=()=>{
            if(controller.isBusy())return;
            if(controller.hasChanges()){
              host.querySelector('.reviewFeedback').textContent='请先提交复核材料或取消修改，再切换播放来源。';
              return;
            }
            location.assign('./document?track=review&panel=media#'+encodeURIComponent(state.scope.job));
          };
          footer.prepend(playback);
        }
        if(state.return&&!state.has_source_media){
          const audio=document.createElement('audio');
          audio.controls=true;audio.preload='none';audio.src=ScrReview.audioPath(project,state.return.id);
          host.append(audio);
        }
      }).catch(error=>{if(host.dataset.generation===generation)summary.textContent=error.message});
    }


    async function openTaskReviewExport(project) {
      try{
        const state=await ScrReview.load(project);
        if(state.scope.job){
          location.replace('./document?track=review#'+encodeURIComponent(state.scope.job));
          return;
        }
        const dialog=el('taskReviewExportDialog');
        if(!dialog.open)dialog.showModal();
        ScrDelivery.mount(el('taskReviewExportBody'),project);
      }catch(error){el('status').textContent=error.message;}
    }
    el('closeTaskReviewExport').onclick=()=>el('taskReviewExportDialog').close();
  window.renderProjectReview=renderProjectReview;
  window.openTaskReviewExport=openTaskReviewExport;
}
