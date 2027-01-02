const el = id => document.getElementById(id);
const uuid = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/;
const stageMode = document.body.dataset.workspaceMode !== 'employee';
const portal = stageMode ? 'https://script-ttd-studio' : location.origin;
const linkedEntry = location.pathname === '/scr-workspace/';
const notifyEmbedded = window.parent!==window &&
  new URLSearchParams(location.search).get('embed')==='notify' &&
  new URLSearchParams(location.search).get('panel')==='notify';
document.body.toggleAttribute('data-notify-embedded',notifyEmbedded);
const wantedTask = () => {
  const task = new URL(location.href).searchParams.get('task')||wantedDelivery();
  return uuid.test(task) ? task : null;
};
const wantedDelivery = () => {
  const task = new URL(location.href).searchParams.get('delivery');
  return uuid.test(task) ? task : null;
};
const employeeEntry = () => {
  const entry = new URL('/apps/dialogue-cue/sign-in', portal);
  const delivery = wantedDelivery();
  const task = wantedTask();
  if (delivery) entry.searchParams.set('delivery', delivery);
  else if (task) entry.searchParams.set('task', task);
  return entry;
};
el('company').href = employeeEntry().href;
el('company').hidden = stageMode && !linkedEntry;
el('legacy').hidden = !linkedEntry;
el('otherTools').hidden = !linkedEntry;
el('stageLogin').hidden = !stageMode;
el('demo').hidden = document.body.dataset.workspaceMode !== 'demo';

async function web(path, options) {
  const reply = await fetch('./api/scr/' + path, stageMode ? options : {...options, redirect: 'manual'});
  if (reply.type === 'opaqueredirect') {
    throw Object.assign(new Error('请使用企业微信重新登录'), {status: 401});
  }
  if (reply.status === 204) return null;
  const data = await reply.json().catch(() => ({}));
  if (!reply.ok) throw Object.assign(new Error(typeof data.detail === 'string' ? data.detail : '操作未完成，请重试'), {status: reply.status});
  return data;
}
const post = data => ({method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(data)});
const editorLink = job => './document#' + encodeURIComponent(job);
const lookup = id => rows.find(item => item.id === id);
const children = id => rows.filter(item => item.parent_id === id);
const createdAt = item => Number(item.created_at || item.edited_at || 0);
const editedAt = item => Math.max(createdAt(item), Number(item.edited_at || 0));
const byTaskTime = (left, right) => createdAt(left) - createdAt(right) || editedAt(left) - editedAt(right);
const isTask = item => item && (item.unit_kind || !item.has_units || item.job || item.submitted != null);
const writable = item => item && item.role !== 'reader' && !item.ready && item.submitted == null;
const mountedTask = item => item.parent_id || (item.unit_kind ? 'direct' : item.id);
let independentSupported = false;
const rates = [['24000/1001', '23.976'], ['24', '24'], ['25', '25'], ['30000/1001', '29.97'], ['30', '30']];
let rows = [], project = null, selected = null, batch = false, busy = false;
let imports = [];
let batchFiles = [];
const batchPositions = new Map();
const batchRemovedRows = new Set();
const batchZero = '00:00:00:00';
const batchTiming = {origin:batchZero,hourly:false};
const importRuns = new Map();

function itemButton(name, active, action) {
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'row';
  button.textContent = name;
  button.setAttribute('aria-pressed', String(active));
  button.disabled = busy;
  button.onclick = action;
  return button;
}
function empty(message) {
  const p = document.createElement('p');
  p.className = 'muted';
  p.textContent = message;
  return p;
}
function choose(task, parent) {
  el('newUnit').hidden=true;
  showProjectActions(false);
  closeBatchDialog();
  selected = task;
  project = parent;
  batch = false;
  clearImport();
  const url = new URL(location.href);
  url.searchParams.delete('usage');
  if (task) url.searchParams.set('task', task);
  else url.searchParams.delete('task');
  history.replaceState(null, '', url);
  draw();
}
function taskName(item) {
  return !item.unit_kind && item.has_units ? item.name + '（旧台本）' : item.name;
}
let statusGeneration=0, statusTimer;
function reportTask(message, attention=false, action='', handler=null) {
  el('dispatchFirst')?.remove();
  const box=el('taskProgress'), button=el('taskAction');
  el('importRuns').hidden=box.hidden=!message;
  box.toggleAttribute('data-attention',attention);
  if(el('taskMessage').textContent!==message)el('taskMessage').textContent=message;
  button.hidden=!action;
  button.textContent=action;
  button.onclick=handler;
}
// Keep short, neutral markers in the list. Only the selected task owns the status box.
const episodeStates=new Map();
let serverQueue=false;
const dispatchLabel={waiting:'排队中',reading:'读取素材',committing:'正在保存',failed:'提交失败',cancelled:'已取消'};
function dispatchActive(item){return ['waiting','reading','committing'].includes(item?.state)}
async function controlDispatch(task,ticket,action){
  try{await web('projects/'+task.id+'/dispatch',post({ticket,action}));await load({keepImport:true})}
  catch(error){if(selected===task.id)reportTask(error.message,true)}
}
function noMatches(state){
  return state.scr_scenario!=='video'&&state.scr_analysis==='ready'&&state.segments>0&&state.matched===0&&state.pending>0;
}
function matchSummary(state){
  if(!state.segments)return state.scr_scenario==='video'?'未识别到台词或歌词，请核对音轨后重试':'未识别到对白，请核对音轨后重试';
  if(state.scr_scenario==='video')return '已生成 '+(state.cues??state.segments)+' 句 · 可逐句核对时间码，角色可留空';
  if(noMatches(state))return '已识别 '+state.segments+' 段原声 · 未匹配到台词，请核对片源和项目类型';
  if(Number.isInteger(state.matched)&&state.matched+state.pending>0){
    return '已匹配 '+state.matched+' 句 · 待核对 '+state.pending+' 句';
  }
  return '已识别 '+state.segments+' 段原声';
}
function markEpisode(task,state){
  const label=dispatchActive(state.dispatch)?'排队中':state.dispatch?.state==='failed'&&!state.media?'提交失败':{queued:'排队中',transcribing:'分析中',failed:'分析失败',ready:state.segments&&!state.pending?'已完成':'待核对'}[state.scr_analysis]||'';
  episodeStates.set(task.id,label);
  const marker=el('tasks').querySelector('[data-task="'+CSS.escape(task.id)+'"]');
  if(marker&&!importRuns.has(task.id))marker.textContent=label&&task.id!==selected?' · '+label:'';
}
const samples=new Map();
function duration(seconds) {
  const whole=Math.max(1,Math.floor(seconds));
  if(whole<60)return whole+' 秒';
  return Math.floor(whole/60)+' 分钟'+(whole%60?' '+whole%60+' 秒':'');
}
function waiting(start, estimate) {
  const elapsed=(Date.now()-start)/1000;
  if(!Number.isFinite(elapsed))return '等待进度更新';
  if(estimate>elapsed+2)return '这一步预计还需 '+duration(estimate-elapsed);
  return elapsed>=1?'已等待 '+duration(elapsed):'正在处理';
}
function analysisProgress(state) {
  if(state.scr_analysis_message?.includes('转写进度已超过')){
    samples.delete(state.job);
    return state.scr_analysis_message.replace('MOSS 识别原声','对白识别');
  }
  const phase=state.scr_analysis_phase;
  const name={transcribe:state.scr_scenario==='video'?'正在识别台词或歌词':'正在识别对白',translate:'正在翻译原声',match:'正在对照台本',save:state.scr_scenario==='video'?'正在保存逐句时间码':'正在保存对照结果'}[phase]||'正在分析对白';
  const match=/(\d+)(?:[–-]\d+)?\s*\/\s*(\d+)\s*([段句])/.exec(state.scr_analysis_message||'');
  const current=Number(match?.[1]||0), total=Number(match?.[2]||0);
  const reel=/第 \d+\/\d+ 卷/.exec(state.scr_analysis_message||'')?.[0]||'';
  const key=state.job, signature=[state.revision,phase,reel,total].join('/');
  let sample=samples.get(key);
  // The server announces the start of each chunk. The first observation may be mid-chunk.
  if(!sample||sample.signature!==signature||sample.last>current){
    sample={signature,last:current,start:Date.now()};
    samples.set(key,sample);
  }
  if(current!==sample.last){
    if(!sample.baseline){sample.baseline=current;sample.at=Date.now()}
    else if(current>sample.baseline){
      const seconds=(Date.now()-sample.at)/1000/(current-sample.baseline);
      sample.estimate=(Date.now()-sample.start)/1000+seconds*(total-current+1);
    }
    sample.last=current;
  }
  const progress=match?' · 第 '+current+' / '+total+' '+match[3]:'';
  const age=Math.max(0,Date.now()/1000-state.scr_analysis_at);
  const wait=age>=120?'当前步骤已等待 '+duration(age)+' · 自动更新，无需重复提交':waiting(sample.start,sample.estimate);
  const detail=wait==='正在处理'?(age>=1?'本步已用 '+duration(age):''):wait;
  return (reel?reel+' · ':'')+name+progress+(detail?' · '+detail:'')+' · 可切换任务';
}
function taskSummary(state) {
  if(state.scr_analysis!=='transcribing')samples.delete(state.job);
  const count=state.cues ? '台本 '+state.cues+' 条' : '暂无台词';
  if(!state.media)return count+' · 未附分析音视频';
  switch(state.scr_analysis){
    case 'queued': {
      const elapsed=Math.max(0,Date.now()/1000-state.scr_analysis_at);
      return '后台已接收 · 已排队'+(elapsed>=1?' '+duration(elapsed):'')+' · 将自动开始识别，可关闭页面';
    }
    case 'transcribing': return analysisProgress(state);
    case 'failed': return (state.scr_scenario==='video'?'转写失败 · ':'对白分析失败 · ')+(state.scr_analysis_message||'可在审校页重试');
    case 'ready': return matchSummary(state);
    case 'off': return count+' · 未启动对白分析';
    default: return count+' · 暂无分析状态，请在素材管理中核对';
  }
}
// Observe only visible active siblings, at most three requests per tick.
let siblingIndex=0;
setInterval(()=>{
  if(seriesEnabled||document.hidden||busy||batch||el('workspace').hidden||episodeDialog.open)return;
  const active=rows.filter(task=>task.parent_id===project&&task.id!==selected&&!importRuns.has(task.id)
    &&['排队中','分析中'].includes(episodeStates.get(task.id)));
  for(let i=0;i<Math.min(3,active.length);i++){
    const task=active[siblingIndex++%active.length];
    web('projects/'+task.id+'/processing',{cache:'no-store'}).then(state=>{
      if(task===lookup(task.id)&&task.id!==selected&&state.job===task.job&&!importRuns.has(task.id))markEpisode(task,state);
    }).catch(()=>{});
  }
},15000);
function guardImport(active) {
  for(const id of ['openSharedScript','mediaEntry','editScrSettings'])el(id).disabled=active||busy;
  if(active)el('open').hidden=true;
}
async function reviewCandidate(task) {
  const route='projects/'+task.id+'/candidate', dialog=el('candidateReview');
  try {
    const info=await web(route,{cache:'no-store'});
    if(selected!==task.id)return;
    el('candidateTitle').textContent=[info.reason,info.script,info.name,info.changes.length+' 处变化'].filter(Boolean).join(' · ');
    const list=el('candidateList');list.replaceChildren();
    for(const change of info.changes){
      const line=document.createElement('p');
      line.style.whiteSpace='pre-wrap';
      line.textContent=(change.line?'第 '+change.line+' 行':'移除')+'　原稿　'+(change.old||'—')+'\n候选稿　'+(change.new||'—');
      list.append(line);
    }
    const message=el('candidateMessage');
    message.textContent=info.stale?'原稿有更新，请保留原稿后重新匹配':info.message||'采用前会备份原稿，不会提交至 REC。';
    const discard=el('discardCandidate'),adopt=el('adoptCandidate');
    discard.hidden=!info.editable;adopt.hidden=discard.hidden||info.stale||info.state!=='ready';
    const decide=async action=>{
      if(action==='discard'&&!confirm('保留原稿并结束本次候选核对？'))return;
      discard.disabled=adopt.disabled=true;
      try{await web(route,post({action,token:info.token}));dialog.close();await load({keepImport:true})}
      catch(e){message.textContent=e.message}
      finally{discard.disabled=adopt.disabled=false}
    };
    el('closeCandidate').onclick=()=>dialog.close();
    discard.onclick=()=>decide('discard');adopt.onclick=()=>decide('adopt');
    dialog.showModal();
  }catch(e){if(selected===task.id)reportTask(e.message,true)}
}
async function showTaskProgress(task) {
  clearTimeout(statusTimer);
  const generation=++statusGeneration;
  if(batch||!isTask(task)){reportTask('');return}
  const run=importRuns.get(task.id);
  if(run?.pending||run?.action){
    displayRun(run);
    guardImport(run.pending);
    return;
  }
  guardImport(true);
  reportTask('正在核对任务状态…');
  let activeSince,previousPhase,attempted=false;
  async function check(){
    try{
      const state=await web('projects/'+task.id+'/processing',{cache:'no-store',signal:AbortSignal.timeout?.(15000)});
      if(generation!==statusGeneration)return;
      task.dispatch=state.dispatch;
      if(state.auto_match && !attempted && task.role!=='reader' && task.submitted==null && !state.dispatch && !state.candidate){
        attempted=true;
        try{
          const receipt=await web('projects/'+task.id+'/auto-match',post({}));
          if(generation!==statusGeneration)return;
          if(['waiting','existing'].includes(receipt.state)){
            reportTask('已安排后台匹配，可继续工作',true);
            statusTimer=setTimeout(check,1200);return;
          }
        }catch{if(generation!==statusGeneration)return}
      }
      if(dispatchActive(state.dispatch)){
        const q=state.dispatch;
        const title={waiting:'后台已接收，排队中，可关闭页面',reading:'服务器正在核对台本和素材',committing:'正在保存并提交分析'}[q.state];
        guardImport(true);
        if(task.ready && state.job===task.job && q.state==='waiting')el('open').hidden=false;
        reportTask(title+' · '+waiting(q.created*1000),true,q.state==='committing'?'':'取消本集',()=>controlDispatch(task,q.ticket,'cancel'));
        if(q.state==='waiting'){
          const first=document.createElement('button');
          first.textContent='优先处理';first.onclick=()=>controlDispatch(task,q.ticket,'first');
          el('taskAction').before(first);first.id='dispatchFirst';
        }
        statusTimer=setTimeout(check,2500);return;
      }
      if(state.candidate){
        const c=state.candidate,busy=['transcribing','queued'].includes(c.state);
        guardImport(false);
        el('open').hidden=!task.ready;
        reportTask(busy?(c.message||'后台正在匹配')+' · 原稿可用':c.state==='ready'?'候选稿已完成，原稿尚未替换':c.message||'匹配失败，原稿已保留',true,busy?'':'核对候选稿',()=>reviewCandidate(task));
        if(busy)statusTimer=setTimeout(check,2500);
        return;
      }
      const active={uploading:'正在接收素材',preparing:'正在整理素材',committing:'正在保存任务'}[state.state];
      if(active){
        if(previousPhase!==active){activeSince=Date.now();previousPhase=active}
        reportTask(active+' · '+waiting(activeSince),true);
        guardImport(true);
        statusTimer=setTimeout(check,2500);
        return;
      }
      if(typeof state.ready!=='boolean')throw Error();
      if(state.ready!==Boolean(task.ready)||state.ready&&state.job!==task.job){
        task.ready=state.ready;
        if(state.ready)task.job=state.job;
        draw();return;
      }
      guardImport(false);
      markEpisode(task,state);
      el('open').hidden=!task.ready;
      if(task.role!=='reader' && task.submitted==null && (state.match_available||(!state.media && state.assignment_notice))){
        const failed=state.dispatch?.state==='failed';
        const message=failed ? state.dispatch.message : state.assignment_notice||(state.media&&state.segments?'已有转写，尚未关联台词，可重新匹配':state.scr_analysis==='failed'?state.scr_analysis_message||'上次分析未完成，可重试':'台本和原片已就绪，可先审校');
        reportTask(message,failed||!!state.assignment_notice,state.match_available?(state.media&&state.segments?'重新匹配':'开始匹配'):'',async()=>{
          const button=el('taskAction');
          button.disabled=true;
          try{
            const result=await web('projects/'+task.id+'/match',post({}));
            if(generation!==statusGeneration)return;
            reportTask(result.state==='busy'?'本集已在后台处理':'已加入匹配队列，可继续工作',true);
            clearTimeout(statusTimer);statusTimer=setTimeout(check,1200);
          }catch(error){
            if(generation===statusGeneration)reportTask(error.message,true);
          }finally{button.disabled=false}
        });
        statusTimer=setTimeout(check,5000);return;
      }
      const previous=state.dispatch?.state==='failed'&&!['queued','transcribing','ready'].includes(state.scr_analysis) ? state.dispatch.message : {failed:'上次导入失败',cancelled:'上次导入中断或已取消'}[state.state];
      const detail=task.ready ? taskSummary(state) : task.source_available ?
        (writable(task) ? '台本已就绪，可直接审校。需要对照画面或原声时，请先选配素材。' : '台本已分配，等待编辑者开始审校。') :
        task.submitted!=null ? '已有交接记录，请恢复审校稿' : '尚未导入素材，暂无分析任务';
      reportTask(previous ? previous+' · '+detail : detail,!!previous||(!task.ready&&!task.source_available)||['queued','transcribing','failed'].includes(state.scr_analysis)||noMatches(state)||(state.media&&!state.segments));
      if(['queued','transcribing'].includes(state.scr_analysis))statusTimer=setTimeout(check,5000);
    }catch(error){
      if(generation!==statusGeneration)return;
      if([401,403].includes(error.status)){
        reportTask('登录或授权已变化，请重新登录查看进度',true);
        guardImport(true);return;
      }
      reportTask('进度暂不可用 · 10 秒后自动重试查询，请勿重复导入',true);
      guardImport(true);
      statusTimer=setTimeout(check,10000);
    }
  }
  await check();
}

// Reuse the original task, import and review controls, including their permission and busy states.
// One read-only poll across accessible jobs. No polling operation submits work.
let seriesEnabled=false,activityRequest=0;
const activityLabel={transcribe:'正在转写',translate:'正在翻译',match:'正在对照',save:'正在保存'};
function describeActivity(entry){
 const state=entry.state;
 if(['failed','unavailable'].includes(state))return ['error',state==='failed'?'处理失败 · 查看原因':'状态暂不可用'];
 if(['queued','waiting','reading','committing','transcribing'].includes(state))
  return ['busy',state==='transcribing'?(activityLabel[entry.phase]||'分析中'):(dispatchLabel[state]||'排队中')];
 if(state==='cancelled')return ['muted','已取消'];
 if(entry.summary==='running')return ['busy','正在整理段落'];
 if(entry.summary==='failed')return ['error','段落总结未完成 · 可继续审校'];
 if(state==='ready')return entry.count?['done','已完成 · '+entry.count+' 句']:['error','未识别到台词'];
 return entry.summary==='done'?['done','段落总结已完成']:['muted',entry.job?'已有台本':'待导入'];
}
// Only task identifiers and progress are retained in this browser.
const batchActivity=new Map();
let batchStatusUnavailable=false;
function batchStorageKey(){
  const account=el('workspace').dataset.account;
  return account&&project?'scr.latest-batch.'+account+'.'+project:'';
}
function rememberBatch(accepted){
  const key=batchStorageKey();
  if(!key)return;
  try{localStorage.setItem(key,JSON.stringify([...new Set(accepted.map(item=>item.project))]))}catch{}
  renderBatchProgress();
}
function renderBatchProgress(){
  const box=el('batchProgress'),key=batchStorageKey();
  let ids=[];
  try{ids=key?JSON.parse(localStorage.getItem(key)||'[]'):[]}catch{}
  if(!Array.isArray(ids))ids=[];
  const tasks=ids.map(lookup).filter(task=>task&&(task.id===project||task.parent_id===project));
  box.hidden=!tasks.length;
  if(!tasks.length){el('batchProgressItems').replaceChildren();return}
  const counts={waiting:0,running:0,done:0,error:0,unknown:0};
  const list=tasks.map(task=>{
    const entry=batchActivity.get(task.id);
    let kind='unknown',label='等待状态更新';
    if(entry){
      [kind,label]=describeActivity(entry);
      if(entry.state==='ready'&&entry.count){
        kind='done';
        label='可审校 · '+entry.count+' 句'+(entry.summary==='running'?' · 正在整理段落':entry.summary==='failed'?' · 段落总结未完成':'');
      }
      if(kind==='busy')kind=['queued','waiting'].includes(entry.state)?'waiting':'running';
      else if(kind==='muted')kind='unknown';
    }
    counts[kind]++;
    const row=document.createElement('li');
    const jump=document.createElement('button');
    jump.type='button';jump.textContent=taskName(task);jump.onclick=()=>choose(task.id,project);
    const status=document.createElement('span');
    status.textContent=label+(entry?.progress?' '+entry.progress:'');
    row.append(jump,status);
    return row;
  });
  const heading='最近一批 · '+tasks.length+' 集 · 排队 '+counts.waiting+' · 处理中 '+counts.running+' · 已完成 '+counts.done+' · 异常 '+counts.error+
    (counts.unknown?' · 待更新 '+counts.unknown:'')+(batchStatusUnavailable?' · 正在重试查询':'');
  if(el('batchProgressSummary').textContent!==heading)el('batchProgressSummary').textContent=heading;
  // Refresh the expanded rows without interrupting a focused task button.
  if(!el('batchProgressItems').contains(document.activeElement))el('batchProgressItems').replaceChildren(...list);
}
// Refresh the existing task markers, including siblings that finished off-screen.
async function pollActivity(){
 if(!seriesEnabled||document.hidden||el('workspace').hidden)return;
 const token=++activityRequest;
 try{
  const data=await web('activity',{cache:'no-store'});
  if(token!==activityRequest||!seriesEnabled)return;
  batchStatusUnavailable=false;
  batchActivity.clear();
  for(const entry of data.items)batchActivity.set(entry.id,entry);
  renderBatchProgress();
  const markers=new Map([...el('tasks').querySelectorAll('[data-task]')].map(m=>[m.dataset.task,m]));
  for(const entry of data.items){
   const marker=markers.get(entry.id);
   if(!marker||importRuns.has(entry.id))continue;
   const [kind,status]=describeActivity(entry);
   const label=status+(entry.progress?' '+entry.progress:'');
   if(kind==='muted'&&entry.state!=='cancelled')continue;
   episodeStates.set(entry.id,label);
   const value=entry.id===selected?'':' · '+label;
   if(marker.textContent!==value)marker.textContent=value;
  }
 }catch(error){
  if(token!==activityRequest)return;
  if([401,403].includes(error.status))resetSeries();
  else {batchStatusUnavailable=true;renderBatchProgress()}
 }
}
function resetSeries(){
 ++activityRequest;seriesEnabled=false;episodeStates.clear();batchActivity.clear();batchStatusUnavailable=false;
 el('batchProgress').hidden=true;el('batchProgressItems').replaceChildren();
}
setInterval(pollActivity,15000);
document.addEventListener('visibilitychange',()=>{if(!document.hidden)void pollActivity()});

const flowNames={original:'中文片配音',foreign:'外语片译制',video:'音视频转文档'};
function configuredFlow(task){
  return task?.workflow?.type||lookup(task?.parent_id)?.workflow?.type||task?.inherited_type||'';
}
function activeFlow(task){
  return configuredFlow(task)||(task?.ready?task.draft_scenario:'')||'';
}
const assignedTask=item=>Boolean(item?.unit_kind||item?.parent_id);
let flowTarget=null;
function editFlow(item){
  if(!item)return;
  flowTarget=item;
  const single=assignedTask(item);
  el('flowTitle').textContent=item.name+(single?' · 修改任务类型':' · 项目默认类型');
  el('followFlow').hidden=!single||!item.workflow?.type;
  el('flowMessage').textContent=single?'只修改当前任务，保留已有稿件和录音记录。':'应用到跟随项目的任务，单独设置过的任务保留自己的类型。';
  for(const button of el('flowOptions').querySelectorAll('[data-kind]')){
    button.setAttribute('aria-pressed',String(button.dataset.kind===activeFlow(item)));
  }
  el('flowDialog').showModal();
}
async function saveFlow(item,type){
  if(!item||busy||el('flowDialog').dataset.saving)return;
  const message=el('flowDialog').open?el('flowMessage'):el('scopeStatus');
  el('flowDialog').dataset.saving='1';
  try{
    const next=await web('projects/'+item.id+'/workflow',post({type,revision:item.workflow?.revision||0}));
    item.workflow=next;
    if(el('flowDialog').open&&flowTarget===item)el('flowDialog').close();
    if(!type&&!configuredFlow(item)&&item.ready)await load({keepImport:true});
    else if(item.id===project||item.id===selected)draw();
  }catch(error){message.textContent=error.message}
  finally{delete el('flowDialog').dataset.saving}
}
el('flowEdit').onclick=()=>editFlow(lookup(selected)||lookup(project));
el('flowDefault').onclick=()=>editFlow(lookup(project));
el('flowClose').onclick=()=>el('flowDialog').close();
el('followFlow').onclick=()=>saveFlow(flowTarget,'');
for(const group of [el('flowChoices'),el('flowOptions')]){
  group.onclick=event=>{
    const value=event.target.closest('[data-kind]')?.dataset.kind;
    if(value)void saveFlow(group.id==='flowChoices'?lookup(project):flowTarget,value);
  };
}
function renderProjectOverview(root,tasks,visible){
  el('projectOverview').hidden=!visible;
  if(!visible)return;
  const counts=new Map();
  for(const task of tasks){
    const kind=activeFlow(task);
    const key=flowNames[kind]?kind:task.ready?'unavailable':'unset';
    counts.set(key,(counts.get(key)||0)+1);
  }
  const labels={...flowNames,unset:'待设置类型',unavailable:'暂无法读取类型'};
  const cards=[];
  for(const kind of ['foreign','original','video','unset','unavailable']){
    if(!counts.has(kind))continue;
    const card=document.createElement('li');
    card.dataset.kind=kind;
    const icon=el('flowChoices').querySelector('[data-kind="'+kind+'"] svg');
    if(icon){
      const symbol=document.createElement('span');
      symbol.className='flowSymbol';
      symbol.append(icon.cloneNode(true));
      card.append(symbol);
    }
    const label=document.createElement('strong'),count=document.createElement('span');
    label.textContent=labels[kind];
    count.textContent=counts.get(kind)+' 项';
    count.className='projectTypeCount';
    card.append(label,count);cards.push(card);
  }
  el('projectTypeCounts').replaceChildren(...cards);
  el('projectTaskCount').textContent=tasks.length+' 项任务';
  const defaultType=flowNames[root?.workflow?.type];
  el('projectTypeDefault').textContent=defaultType?'项目默认 · '+defaultType:'';
}
function renderFlow(root,task){
  const target=task||root,kind=activeFlow(target);
  const choose=!batch&&root?.role==='owner'&&!root.workflow?.type&&!task?.workflow?.type&&!task?.ready&&!task?.source_available&&!task?.job;
  el('flowChoices').hidden=!choose;
  el('flowEdit').hidden=!task||!assignedTask(task)||!['owner','editor'].includes(task.role);
  el('flowDefault').hidden=!!batch||root?.role!=='owner';
  el('flowDefault').disabled=busy;
  el('flowDefault').title=root?.workflow?.type?'项目默认 · '+flowNames[root.workflow.type]:'批量设置项目内任务类型';
  const unresolved=target?.ready?'暂无法读取类型':'未设置类型';
  el('flowName').textContent=flowNames[kind]||unresolved;
  const tile=el('flowChoices').querySelector('[data-kind="'+(kind||'original')+'"]');
  const mode=!configuredFlow(target)&&target?.draft_scenario?'当前稿件':
    assignedTask(target)?(target.workflow?.type?'单独设置':'跟随项目'):'项目默认';
  el('flowMode').textContent=kind?mode:'';
  el('flowSubtitle').textContent=kind?tile.querySelector('small').textContent:'';
  el('flowEdit').title=kind?mode+' · 修改当前类型':'设置任务类型';
  el('flowStrip').dataset.kind=kind||'original';
  el('flowIcon').replaceChildren(tile.querySelector('svg').cloneNode(true));
  el('flowProgress').textContent=task?.ready?'台本审校':task?.source_available?'已有分配台本':task?'待导入':'请选择或新建任务';
  el('flowStrip').hidden=!!batch||!target||!!(choose&&!importRuns.has(task?.id));
  // Move the live action, preserving its upload state, listeners and permissions.
  const go=el('open').parentElement;
  const entry=el('mediaEntry');
  if(!el('flowStrip').hidden&&!task?.ready&&!task?.source_available&&!entry.hidden){
    if(entry.parentElement!==go)go.append(entry);
  }else if(entry.parentElement===go)el('editScrSettings').after(entry);
  if(!batch&&task?.ready&&task.role!=='reader'&&kind)el('open').textContent='进入审校';
}

function draw() {
  const filter = el('query').value.trim().toLocaleLowerCase();
  const matches = item => item.name.toLocaleLowerCase().includes(filter);
  const roots = rows.filter(item => !item.unit_kind && (matches(item) || children(item.id).some(matches)));
  const lastProjectEdit = new Map(roots.map(item => [item.id,
    children(item.id).reduce((latest, task) => Math.max(latest, editedAt(task)), editedAt(item))
  ]));
  roots.sort((left, right) => lastProjectEdit.get(right.id) - lastProjectEdit.get(left.id) || createdAt(right) - createdAt(left));
  const loose = rows.filter(item => item.unit_kind && !item.parent_id && matches(item));
  const choices = roots.map(item => itemButton((item.role!=='owner'?'[分配] ':'')+item.name, item.id === project, () => {
    const tasks = children(item.id);
    const only = tasks.length === 1 ? tasks[0].id : tasks.length ? null : isTask(item) ? item.id : null;
    choose(only, item.id);
  }));
  if (loose.length) choices.push(itemButton('直接分配的任务', project === 'direct', () => choose(loose.length === 1 ? loose[0].id : null, 'direct')));
  el('projects').replaceChildren(...(choices.length ? choices : [empty(filter ? '没有匹配的项目或任务' : '暂无获授权的项目')]));
  const root = lookup(project);
  const tasks = (project === 'direct' ? loose : [...(root && isTask(root) ? [root] : []), ...children(project)]).sort(byTaskTime);
  const entries = tasks.filter(item => !filter || matches(item) || (root && matches(root)));
  el('tasks').replaceChildren(...(entries.length ? entries.map(item => {
    const run=importRuns.get(item.id);
    const label=run?.waiting?'待提交':run?.pending?'提交中':run?.action?'待核对':episodeStates.get(item.id);
    const button=itemButton(taskName(item), !batch && item.id === selected, () => choose(item.id, project));
    const marker=document.createElement('small');
    marker.dataset.task=item.id;
    marker.setAttribute('aria-live','polite');
    marker.textContent=label&&item.id!==selected?' · '+label:'';
    marker.className='muted';
    button.append(marker);
    return button;
  }) : [empty('暂无获授权的任务')]));
  const task = lookup(selected);
  const overview = !batch && !task && tasks.length>0;
  const needsProjectSetup=overview&&root?.role==='owner'&&!root.workflow?.type&&
    tasks.every(item=>!activeFlow(item)&&!item.ready&&!item.job&&!item.source_available);
  el('scriptSubtask').hidden=overview&&!needsProjectSetup;
  renderProjectOverview(root,tasks,overview);
  el('deleteProject').hidden=!(root?.can_delete);
  el('deleteTask').hidden=!(task?.can_delete && task.id!==root?.id);
  el('projectActions').hidden=el('deleteProject').hidden&&el('deleteTask').hidden;
  if(el('projectActions').hidden)showProjectActions(false);
  el('projectActionsToggle').disabled=busy;
  el('deleteProject').disabled=busy;
  el('deleteTask').disabled=busy;
  const importing = [...importRuns.values()].some(run => run.pending);
  el('open').target = importing ? '_blank' : '_self';
  el('episodes').hidden=!batch||!project||imports.some(item=>!item.done)||!tasks.some(item=>(item.ready||item.source_available)&&item.role!=='reader');
  el('submitImport').hidden=!el('episodes').hidden;
  el('batchTypeField').hidden=!root;
  el('batchType').disabled=root?.role!=='owner';
  el('batchNameField').hidden=root?.role!=='owner';
  if(batch)el('batchType').value=root?.workflow?.type||'';
  el('batchCount').textContent=batch&&imports.length?'已导入 '+imports.filter(item=>item.done).length+' / '+imports.length+' 份':'';

  el('episodes').disabled=busy;
  const destinations = tasks.filter(writable);
  el('batch').hidden = !project || (!destinations.length && root?.role !== 'owner') || batch;
  el('batch').disabled = busy;
  el('title').textContent = batch ? '批量导入与处理' : task ? taskName(task) : overview ? (root?.name || '直接分配的任务') : '任务详情';
  el('permission').textContent = batch ? (root?.name || '直接分配的任务') : task ? (task.role === 'reader' ? '仅查看' : '可编辑') : '请从任务栏选择任务。';
  const {submitted, adopted} = task || {};
  el('delivery').textContent = !batch && submitted != null ?
    (adopted === submitted ? 'REC 已采纳 · v' + adopted : '等待 REC 采纳 · v' + submitted) : '';
  el('open').hidden = batch || !task?.ready;
  el('openSharedScript').hidden = batch || !task?.source_available || !writable(task);
  el('openSharedScript').disabled = busy || !!importRuns.get(task?.id)?.pending;
  el('editScrSettings').hidden = batch || !task?.ready || (task.role === 'reader' && !task.job);
  el('editScrSettings').disabled = !!importRuns.get(task?.id)?.pending;
  renderProjectReview(!batch&&isTask(task)?task.id:null);
  el('addtasks').disabled=busy||root?.role!=='owner';
  if (task?.ready) {
    el('open').href = editorLink(task.job);
    el('open').textContent = task.role === 'reader' ? '查看台本' : '开始审校';
  }
  updateBoardSummary(!batch && isTask(task) ? task : null);
  renderBatchProgress();
  el('mediaEntry').textContent=task?.source_available&&!task.ready?'选配素材':activeFlow(task)==='video'?'导入音视频':'导入素材';
  el('mediaEntry').hidden=batch||!isTask(task)||!writable(task);
  el('mediaEntry').disabled = importRuns.get(task?.id)?.pending || false;
  el('import').hidden = !batch;
  renderFlow(root,task);
  void showTaskProgress(task);
  el('importHelp').textContent = '按 EP01、02 或第 1 集等字段对齐素材。点文件名可以检查导入目标、帧率和起始时间码。';
  if (!batch && submitted != null && !task.ready) el('scopeStatus').textContent = '已有中央交接记录，原审校稿恢复后可继续编辑。';
}

function clearImport() {
  imports = [];
  batchFiles = [];
  batchPositions.clear();
  batchRemovedRows.clear();
  Object.assign(batchTiming,{origin:batchZero,hourly:false});
  el('import').reset();
  el('fileSettings').replaceChildren();
  el('submitImport').disabled = true;
  el('scopeStatus').textContent = '';
}
function field(label, control, className) {
  const item = document.createElement('label');
  item.textContent = label;
  if (className) item.className = className;
  item.append(control);
  return item;
}
function option(label, value) {
  return new Option(label, value);
}
function seriesID(name) {
  const s=(name||'').normalize('NFKC');
  const season=s.match(/(?:^|[^a-z0-9])S(\d+)(?:[-_. ]+(?:EP?)?|EP?)(\d{1,3})(?!\d)/i);
  const episode=+(s.match(/第\s*(\d{1,3})\s*[集话]/)?.[1]||season?.[2]||0);
  const client=+(s.match(/(?:^|[^a-z0-9])EP?[ _.-]*0*(\d{1,3})(?!\d)/i)?.[1]||0);
  const reel=+(s.match(/(?:^|[^a-z0-9])R(?:EEL)?[ _.-]*(\d{1,3})(?!\d)/i)?.[1]||s.match(/第\s*(\d+)\s*本/)?.[1]||0);
  return {episode,client,reel,season:+(season?.[1]||0)};
}
function episodeNumber(name) {
  const stem = name.normalize('NFKC').replace(/\.[^.]+$/, '');
  const id=seriesID(stem);
  if(id.episode||id.client||id.reel)return id.episode||id.client;
  const tokens = Array.from(stem.matchAll(/(?:^|[\s_.（(《-])(\d{2})(?=$|[\s_.）)》-]|[^\x00-\x7F])/g));
  return tokens.length === 1 ? Number(tokens[0][1]) : 0;
}
const batchColumns = [
  {label:'文档',accept:'.txt,.doc,.docx,.pdf,.rtf,.odt,.xlsx,.xls,.csv,.srt,.pptx,.md'},
  {label:'视频',media:true,accept:'.mp4,.mov,.mkv,.m4v,.webm,.avi'},
  {label:'音频',media:true,accept:'.wav,.mp3,.aac,.ogg,.flac,.m4a'}
].map(column=>({...column,extensions:new Set(column.accept.split(','))}));
function batchColumn(file) {
  const extension=file.name.slice(file.name.lastIndexOf('.')).toLowerCase();
  return batchColumns.findIndex(column=>column.extensions.has(extension));
}
function batchGroups(files) {
  const ordered = [...files].sort((a,b)=>a.name.localeCompare(b.name,'zh-CN',{numeric:true,sensitivity:'base'}));
  const groups = new Map();
  for (const file of ordered) {
    const number = episodeNumber(file.name), season = seriesID(file.name).season;
    const key = number ? season+':'+number : file;
    if (!groups.has(key)) groups.set(key,{key,number,season,files:[]});
  }
  for(const file of ordered){
    const number=episodeNumber(file.name), season=seriesID(file.name).season;
    const origin=number ? season+':'+number : file;
    const assigned=batchPositions.get(file);
    const key=assigned?.key??origin;
    if(!groups.has(key))groups.set(key,{...assigned,files:[]});
    const group=groups.get(key);
    group.files.push({file,column:batchColumn(file),origin,group});
  }
  const result=[...groups.values()].filter(group=>group.files.length||!batchRemovedRows.has(group.key)).sort((a,b)=>
    Number(!a.number)-Number(!b.number)||a.season-b.season||a.number-b.number);
  const occupied = new Set(result.filter(group=>!group.season).map(group=>group.number));
  let next = 1;
  let hourOffset=0;
  for(const group of result){
    while(occupied.has(next))next++;
    const number=group.number||next++;
    const episode=String(number).padStart(2,'0');
    const season=group.season?'S'+String(group.season).padStart(2,'0'):'';
    group.label=group.number?(season?season+' · ':'')+'EP'+episode:'未识别 · '+episode;
    group.hourOffset=hourOffset;
    const counts=batchColumns.map((_,column)=>group.files.filter(entry=>entry.column===column).length);
    const used=[0,0,0];
    for(const entry of group.files){
      const type=group.files.length>1?' '+batchColumns[entry.column].label:'';
      const occurrence=counts[entry.column]>1?' '+String(++used[entry.column]).padStart(2,'0'):'';
      entry.suffix=(season?season+' EP':'')+episode+type+occurrence;
      entry.hourOffset=hourOffset;
    }
    if(group.files.length)hourOffset++;
  }
  return result;
}
function batchPositionPicker(groups, group, column, entry) {
  if(entry?.item.done)return null;
  const moves=[];
  for(const other of groups){
    if(other===group)continue;
    const entries=other.files.filter(candidate=>candidate.column===column);
    if(entry&&!entries.length)moves.push({group:other});
    for(const candidate of entries){
      if(!candidate.item.done)moves.push({group:other,entry:candidate});
    }
  }
  if(!moves.length)return null;
  const picker=document.createElement('select');
  picker.className='batchPosition';
  const label='调整绑定 · '+group.label+' '+batchColumns[column].label;
  picker.setAttribute('aria-label',entry ? label+' · '+entry.file.name : label);
  picker.title=label;
  picker.add(option('调整绑定',''));
  moves.forEach((move,index)=>{
    const position=entry ? (move.entry?'交换 ':'移至 ')+move.group.label : '从 '+move.group.label+' 移入';
    const name=move.entry ? ' · '+move.entry.file.name : ' · 空位';
    picker.add(option(position+name,String(index)));
  });
  picker.onchange=()=>{
    if(busy||!picker.value)return;
    const move=moves[Number(picker.value)];
    const place=(fileEntry,destination)=>{
      if(fileEntry.origin===destination.key)batchPositions.delete(fileEntry.file);
      else {
        const {key,number,season}=destination;
        batchPositions.set(fileEntry.file,{key,number,season});
      }
    };
    if(entry)place(entry,move.group);
    if(move.entry)place(move.entry,group);
    el('scopeStatus').textContent=entry&&move.entry?'已交换同列素材。':'已调整素材位置。';
    renderFiles();
    const current=imports.find(item=>item.file===(entry||move.entry).file);
    current?.cellContent.querySelector('.batchPosition')?.focus();
  };
  return picker;
}
function refreshBatchColumnType(){
  const name=flowNames[lookup(project)?.workflow?.type]||'跟随任务';
  for(const label of el('fileSettings').querySelectorAll('.batchColumnType'))label.textContent=name;
}
function batchTimingControls(){
  const panel=document.createElement('div');
  panel.className='batchColumnSettings';
  const base=document.createElement('input');
  base.setAttribute('aria-label','起始时间码');
  base.maxLength=11;
  base.value=batchTiming.origin;
  const hourly=document.createElement('input');
  hourly.type='checkbox';
  hourly.checked=batchTiming.hourly;
  hourly.setAttribute('aria-label','小时递增');
  panel.append(base,field('小时递增',hourly,'batchHourToggle'));
  const showTimes=()=>{
    for(const cell of el('fileSettings').querySelectorAll('[data-batch-time-offset]')){
      cell.textContent=startForBatchGroup(Number(cell.dataset.batchTimeOffset))||'请核对时间码';
    }
  };
  const update=()=>{
    batchTiming.hourly=hourly.checked;
    batchTiming.origin=base.value;
    showTimes();
    for(const item of imports){
      if(!item.done){item.updateMedia();void previewImport(item);}
    }
    updateImportButton();
  };
  hourly.onchange=base.onchange=update;
  base.oninput=()=>{
    batchTiming.origin=base.value;
    showTimes();
    updateImportButton();
  };
  hourly.dataset.batchClock=base.dataset.batchClock='';
  return panel;
}
function startForBatchGroup(offset,drop){
  const match=/^(\d{2})(:[0-5]\d:[0-5]\d[:;]\d{2})$/.exec(batchTiming.origin);
  if(!match)return '';
  const hour=Number(match[1])+(batchTiming.hourly?offset:0);
  if(hour>=24)return '';
  return String(hour).padStart(2,'0')+(drop?match[2].replace(/:(\d{2})$/,';$1'):match[2]);
}
function removeBatchRow(group,button){
  if(busy)return;
  const rowIndex=[...el('fileSettings').querySelectorAll('.batchRemoveRow')].indexOf(button);
  const removed=new Set(group.files.filter(entry=>!entry.item.done).map(entry=>entry.file));
  for(const item of imports){
    if(!removed.has(item.file))continue;
    item.pendingPreview?.abort();
    batchPositions.delete(item.file);
  }
  batchRemovedRows.add(group.key);
  batchFiles=batchFiles.filter(file=>!removed.has(file));
  el('scopeStatus').textContent=removed.size?'已从本批移除 '+removed.size+' 份素材。':'已移除空行。';
  renderFiles();
  draw();
  const remaining=el('fileSettings').querySelectorAll('.batchRemoveRow');
  const next=remaining[Math.min(rowIndex,remaining.length-1)]||el('fileSettings').querySelector('.batchColumnAdd');
  next?.focus({preventScroll:true});
}
function batchFileTable(groups) {
  const table=document.createElement('table');
  table.className='batchFileTable';
  table.setAttribute('aria-label','按集数核对素材');
  const header=table.createTHead().insertRow();
  batchColumns.forEach(({label,accept},column)=>{
    const heading=document.createElement('th');
    heading.scope='col';
    const top=document.createElement('div');
    top.className='batchMaterialTitle';
    const title=document.createElement('span');
    title.className='batchColumnTitle';
    title.textContent=label;
    const add=document.createElement('button');
    add.type='button';
    add.className='batchColumnAdd';
    add.setAttribute('aria-label','添加'+label);
    add.textContent='添加';
    const input=document.createElement('input');
    input.type='file';
    input.multiple=true;
    input.accept=accept;
    input.hidden=true;
    input.dataset.batchColumn=column;
    add.onclick=()=>input.click();
    input.onchange=()=>{
      const files=Array.from(input.files);
      input.value='';
      if(importBatchFiles(files,column)){
        el('fileSettings').querySelectorAll('.batchColumnAdd')[column].focus();
      }
    };
    const type=document.createElement('span');
    type.className='batchColumnType';
    top.append(title,add);
    heading.append(top,input,type);
    header.append(heading);
  });
  const timeHeading=document.createElement('th');
  timeHeading.scope='col';
  timeHeading.className='batchTimeHeading';
  const timeTitle=document.createElement('span');
  timeTitle.className='batchColumnTitle';
  timeTitle.textContent='起始时间码';
  timeHeading.append(timeTitle,batchTimingControls());
  header.append(timeHeading);
  for(const group of groups){
    const body=table.createTBody();
    const band=body.insertRow();
    const heading=document.createElement('th');
    heading.scope='rowgroup';
    heading.colSpan=batchColumns.length+1;
    const bandContents=document.createElement('div');
    bandContents.className='batchGroupBand';
    bandContents.append(group.label);
    if(!group.files.length||group.files.some(entry=>!entry.item.done)){
      const remove=document.createElement('button');
      remove.type='button';
      remove.className='batchRemoveRow';
      remove.textContent=group.files.some(entry=>entry.item.done)?'移除待导入':'移除';
      remove.setAttribute('aria-label',remove.textContent+' '+group.label+' 行');
      remove.onclick=()=>removeBatchRow(group,remove);
      bandContents.append(remove);
    }
    heading.append(bandContents);
    band.append(heading);
    const row=body.insertRow();
    batchColumns.forEach((_,column)=>{
      const cell=row.insertCell();
      const entries=group.files.filter(entry=>entry.column===column);
      if(!entries.length){
        cell.append('—');
        const picker=batchPositionPicker(groups,group,column);
        if(picker)cell.append(picker);
      }
      for(const entry of entries){
        entry.item.cellContent.querySelector('.batchPosition')?.remove();
        const picker=batchPositionPicker(groups,group,column,entry);
        if(picker)entry.item.cellContent.append(picker);
        cell.append(entry.item.cellContent);
      }
    });
    const time=row.insertCell();
    time.className='batchRowTime';
    if(group.files.length){
      time.dataset.batchTimeOffset=group.hourOffset;
      time.textContent=startForBatchGroup(group.hourOffset)||'请核对时间码';
    }else time.textContent='—';
  }
  return table;
}
function defaults(rate, start, task, index) {
  const base = task?.time_base;
  const value = base && (base.denominator === 1 ? String(base.numerator) : base.numerator + '/' + base.denominator);
  rate.value = value || '25';
  const hour = String(index + 1).padStart(2, '0');
  start.value = hour + (base?.drop_frame ? ':00:00;00' : ':00:00:00');
}
function importError(error, preview) {
  if (error.status === 401) return '登录已过期，请重新登录后再导入。';
  if (error.status === 413) return preview ? '台本文件过大，请检查大小后重试。' : '素材文件过大，无法上传。';
  if (!error.status) return '与台本审校的连接中断，请检查网络后重试。';
  if (error.message !== '操作未完成，请重试') return error.message;
  if (error.status === 403) return '当前入口或账号无法处理此请求，请从工作台重新打开。';
  return (preview ? '台本预检失败' : '导入失败') + '（' + error.status + '），请重试。';
}
function previewSummary(result, explicitOrigin) {
  if (!result.before_origin) return '台本已就绪 · ' + result.total + ' 条对白';
  const first = result.first_early;
  const base = explicitOrigin ? '素材起点' : '预览起点';
  return result.before_origin + ' / ' + result.total + ' 条对白早于' + base + ' ' + result.origin +
    '，无法按原时码定位。首处为第 ' + first.line + ' 行（' + first.time + '）。请核对片卷和起始时间码。';
}
async function previewImport(item) {
  item.pendingPreview?.abort();
  const sequence = ++item.sequence;
  item.previewError.textContent = '';
  item.retryPreview.hidden = true;
  item.cellStatus.textContent = '';
  if(item.mediaFirst&&!item.media.files.length){
    item.previewStatus.textContent='媒体已就绪';item.valid=true;
    if(!item.analysisTouched)item.analysis.checked=true;
    updateImportButton();return;
  }
  const form = new FormData();
  for (const [key, value] of Object.entries({
    script: item.mediaFirst?item.media.files[0]:item.file, mode: item.mode.value, rate: item.rate.value, origin: item.start.value
  })) form.append(key, value);
  item.previewStatus.textContent = '';
  item.previewError.textContent = '正在检查台本…';
  item.cellStatus.textContent = '正在检查';
  item.valid = false;
  updateImportButton();
  const controller = item.pendingPreview = new AbortController();
  const deadline = setTimeout(() => controller.abort(), 30000);
  try {
    const result = await web('import-preview', {method:'POST', body:form, signal:controller.signal});
    if (item.sequence !== sequence) return;
    item.previewStatus.textContent = previewSummary(result, !item.start.disabled);
    if (!item.analysisTouched) item.analysis.checked = item.scenario.value === 'foreign' || result.kind !== 'timed';
    item.valid = result.total > 0 && !(result.before_origin >= result.total);
    item.previewError.textContent = item.valid ? '' : '没有可定位的对白，请核对片卷、起始时间码或导入模式。';
  } catch (error) {
    if (item.sequence === sequence) {
      item.previewError.textContent = controller.signal.aborted ? '台本预检超时，请重试。' : importError(error, true);
      item.retryPreview.hidden = false;
    }
  } finally {
    clearTimeout(deadline);
    if (item.sequence === sequence) {
      item.pendingPreview = null;
      item.cellStatus.textContent = item.valid ? '' : '请检查文件设置';
      updateImportButton();
    }
  }
}
// A browser File has no absolute path. Only resolve among this task's SCR references.
// The server rechecks the revision, assignment and registered digest during import.
function sameMediaName(choice,file) {
  return choice.name.normalize() === file.name.normalize();
}
function matchMedia(choices,file) {
  const named = choices.filter(choice => sameMediaName(choice,file));
  const matches = named.filter(choice => file.size > 0 && choice.size === file.size &&
    file.lastModified > 0 && choice.modified_ms === file.lastModified);
  if (matches.length === 1 && matches[0].available && named.every(choice=>choice.available)) {
    return {asset:matches[0], hint:'已匹配 NAS · 服务器直读，浏览器不上传音视频。'};
  }
  if (named.some(choice=>!choice.available)) return {hint:'同名共享素材暂不可读，请核对。'};
  if (matches.length > 1) return {hint:'多个卷或音轨匹配，请指定共享素材。'};
  if (named.length) return {hint:'同名素材的文件信息不一致，请核对版本。'};
  return {hint:'未匹配到当前任务的共享素材。'};
}
function confirmUpload(files) {
  if(!files.length)return true;
  const names=files.map(file=>file.name).join('、');
  return confirm('未使用 NAS 直读。继续会经浏览器整份上传，是否继续？\n'+names);
}
function waitingForImport(item) {
  return !item.valid || (item.matching && (item.mediaFirst || item.media.files.length > 0));
}
function updateImportButton() {
  const pending = imports.filter(item => !item.done);
  el('submitImport').disabled = busy || !pending.length || pending.some(item=>waitingForImport(item)||!item.validColumnTime())||(lookup(project)?.role==='owner'&&!lookup(project)?.workflow?.type);
}
function suggestedBatchTarget(entry, tasks, root) {
  const {file,group,origin}=entry;
  const adjusted=group.key!==origin;
  const id=adjusted ? {episode:group.number,season:group.season} : seriesID(file.name);
  const episode=adjusted ? group.number : episodeNumber(file.name);
  if(episode){
    const matches=tasks.filter(task=>{
      if(!writable(task))return false;
      const other=seriesID(task.name);
      if(id.season&&other.season&&id.season!==other.season)return false;
      if(id.client&&other.client&&id.client!==other.client)return false;
      if(id.episode&&other.episode)return id.episode===other.episode;
      if(id.client&&other.client)return true;
      return episodeNumber(task.name)===episode;
    });
    if(matches.length===1)return matches[0].id;
    return !matches.length&&root?.role==='owner' ? 'new' : '';
  }
  // A reel-only file can belong to the current project.
  if(!adjusted&&id.reel&&root&&!root.has_units&&writable(root)&&batchFiles.length===1&&!root.ready)return root.id;
  return root?.role==='owner' ? 'new' : '';
}
function renderFiles() {
  const root = lookup(project);
  const tasks = project === 'direct' ? rows.filter(item => item.unit_kind && !item.parent_id) : [
    ...(root && !root.has_units ? [root] : []), ...children(project)
  ];
  const groups=batchGroups(batchFiles);
  const previous=new Map(imports.map(item=>[item.file,item]));
  const retarget=[];
  const retime=[];
  imports = groups.flatMap(group=>group.files).map(entry => {
    const {file,column,suffix}=entry;
    const existing=previous.get(file);
    if(existing){
      if(!existing.done){
        existing.suffix=suffix;
        existing.taskNameForFile=batchTaskName(existing.stem,suffix);
        const create=existing.target.querySelector('[value=new]');
        if(create)create.textContent='新建任务 · '+existing.taskNameForFile;
        if(existing.hourOffset!==entry.hourOffset){
          existing.hourOffset=entry.hourOffset;
          existing.updateMedia();
          retime.push(existing);
        }
        if(existing.groupKey!==entry.group.key){
          existing.groupKey=entry.group.key;
          existing.originalTarget=suggestedBatchTarget(entry,tasks,root);
          if(!existing.manualTarget&&!(el('batchName').value.trim()&&create)){
            retarget.push(existing);
          }
        }
      }
      entry.item=existing;
      return existing;
    }
    const box = document.createElement('fieldset');
    box.className = 'file-settings';
    const details=document.createElement('details');
    const name=document.createElement('summary');
    name.textContent=file.name;
    name.title=file.name;
    details.append(name,box);
    const grid = document.createElement('div');
    grid.className = 'settings-grid';
    const rate = document.createElement('select');
    rates.forEach(([value, label]) => rate.add(option(label + ' fps', value)));
    const start = document.createElement('input');
    start.required = true;
    start.maxLength = 11;
    start.pattern = '[0-9]{2}:[0-9]{2}:[0-9]{2}[:;][0-9]{2}';
    const target = document.createElement('select');
    const stem = file.name.replace(/\.[^.]+$/, '');
    const taskNameForFile=batchTaskName(stem,suffix);
    const scenario = document.createElement('select');
    for(const kind of ['foreign','original','video'])scenario.add(option(flowNames[kind],kind));
    const inheritType=()=>activeFlow(lookup(target.value))||lookup(project)?.workflow?.type||'original';
    const mode = document.createElement('select');
    mode.add(option('保留台本时间', 'auto'));
    mode.add(option('按原声语义对本', 'untimed'));
    const media = document.createElement('input');
    media.type = 'file';
    media.accept = '.mp4,.m4v,.mov,.webm,.mkv,.avi,.wav,.mp3,.m4a,.flac,.aac,.ogg';
    const mediaFirst=batchColumns[column].media===true;
    if(mediaFirst)media.accept='.txt,.doc,.docx,.pdf,.rtf,.odt,.xlsx,.xls,.csv,.srt,.md';
    const analysis = document.createElement('input');
    analysis.type = 'checkbox';
    const override = document.createElement('input');
    override.type = 'checkbox';
    const overrideField = field('手动指定帧率', override, 'checkbox');
    overrideField.hidden = true;
    target.add(option('选择任务', ''));
    tasks.filter(writable).forEach(task => target.add(option(taskName(task), task.id)));
    if (root?.role === 'owner') target.add(option('新建任务 · ' + taskNameForFile, 'new'));
    const originalTarget=suggestedBatchTarget(entry,tasks,root);
    target.value=el('batchName').value.trim()&&root?.role==='owner' ? 'new' : originalTarget;
    target.required = true;
    scenario.value=inheritType();
    grid.append(field('导入目标', target, 'destination'));
    const reel=seriesID(file.name).reel;
    const reelIndex = reel>0&&reel<=23 ? reel-1 : 0;
    defaults(rate, start, lookup(target.value), reelIndex);
    const rateField = field('帧率', rate);
    start.hidden=true;
    const modeField = field('对本方式', mode, 'destination');
    const modeHint = document.createElement('small');
    modeHint.className = 'import-hint';
    modeField.append(modeHint);
    const foreignHint = document.createElement('p');
    foreignHint.className = 'destination import-hint';
    foreignHint.textContent = '沿用原台本时码，按原声核对。缺少出点时给出估算区间。';

    const typeField=field('任务类型',scenario,'destination');
    typeField.hidden=true;
    grid.append(typeField, field(mediaFirst?'配套台本（可选）':'视频或音频（可选）', media, 'destination'),
      modeField, foreignHint, overrideField, rateField, start);
    const result = document.createElement('output');
    const previewStatus = document.createElement('output');
    const feedback = document.createElement('div');
    feedback.className = 'import-feedback';
    const previewError = document.createElement('p');
    previewError.setAttribute('role', 'status');
    const retryPreview = document.createElement('button');
    retryPreview.type = 'button';
    retryPreview.textContent = '重试台本预检';
    retryPreview.hidden = true;
    feedback.append(previewError, retryPreview);
    box.append(grid, previewStatus, feedback);
    const cellContent=document.createElement('div');
    const cellStatus=document.createElement('output');
    cellContent.append(details,cellStatus,result);
    const nas=document.createElement('select');
    const nasField=field('项目素材库 · 服务器直读 NAS',nas,'destination');
    nasField.hidden=true;
    media.parentElement.before(nasField);
    const routeHint=document.createElement('p');
    routeHint.className='destination import-hint';
    routeHint.setAttribute('role','status');
    if(mediaFirst)nasField.after(routeHint);
    else media.parentElement.after(routeHint);
    let requestNo=0, candidates=[], lookupFailed=false;
    function batchRoute(auto) {
      const picked=mediaFirst?file:media.files[0];
      routeHint.hidden=!picked&&!nas.value;
      if (item.matching) {
        routeHint.textContent='正在匹配 NAS 素材…';
        return;
      }
      const match=picked && matchMedia(candidates,picked);
      if(auto)nas.value=match?.asset?.id || '';
      routeHint.textContent=nas.value ? (auto?match.hint:'服务器直读 NAS，浏览器不上传音视频。')
        : !target.value?'请先选择任务。':lookupFailed?'共享目录暂不可读，上传前请核对。'
        : match?.asset?'已选本机上传，提交前需确认。':(match?.hint||'')+'整份上传前会请你确认。';
    }
    async function sharedForTarget(){
      const id=target.value, current=++requestNo;
      nasField.hidden=true;nas.replaceChildren(new Option('不使用共享素材',''));
      candidates=[];
      lookupFailed=false;
      item.matching=!!id && id!=='new';
      batchRoute(true);
      updateImportButton();
      if(!item.matching)return;
      try{
        const result=await web('projects/'+id+'/shared-media',{cache:'no-store'});
        if(requestNo!==current||!box.isConnected||item.done)return;
        for(const choice of result.choices){
          if(mediaFirst&&!sameMediaName(choice,file))continue;
          candidates.push(choice);
          const entry=new Option(sharedLabel(choice)+(choice.available?'':'（不可读取）'),choice.id);
          entry.disabled=!choice.available;
          nas.add(entry);
        }
        nasField.hidden=nas.length<2;
      }catch{
        if(requestNo===current)lookupFailed=true;
      }finally{
        if(requestNo===current&&box.isConnected&&!item.done){
          item.matching=false;
          batchRoute(true);
          updateImportButton();
        }
      }
    }
    scenario.disabled=true;
    const item = {file, column, hourOffset:entry.hourOffset, nas, stem, suffix, details, cellContent, cellStatus, groupKey:entry.group.key, originalTarget, taskNameForFile, scenario, mediaFirst, box, target, rate, start, mode, media, analysis, previewStatus,
      previewError, retryPreview, result, sequence:0, valid:false, done:false, analysisTouched:false};
    retryPreview.onclick = () => previewImport(item);
    function updateMedia(resetMode = false) {
      const selectedMedia = !!nas.value || mediaFirst || !!media.files.length;
      const canAlign = selectedMedia && (!mediaFirst || !!media.files.length);
      const foreign = scenario.value === 'foreign';
      const inheritedBase = !!lookup(target.value)?.time_base;
      modeField.hidden = !canAlign || foreign;
      foreignHint.hidden = !canAlign || !foreign;
      if (!canAlign || resetMode || foreign) mode.value = 'auto';
      mode.options[1].textContent = '按对白辅助定位';
      modeHint.textContent = mode.value === 'untimed'
        ? '先保留已有时码，缺少时码的台词可按对白辅助定位。'
        : '沿用台本已有时间码。';
      media.parentElement.hidden=scenario.value==='video';
      if(scenario.value==='video'&&mediaFirst)media.value='';
      const inherited=!selectedMedia||inheritedBase;
      if(!override.checked)defaults(rate,start,lookup(target.value),reelIndex);
      const groupStart=startForBatchGroup(item.hourOffset,lookup(target.value)?.time_base?.drop_frame);
      if(groupStart)start.value=groupStart;
      overrideField.hidden=false;
      typeField.hidden=scenario.value===(lookup(project)?.workflow?.type||'original');
      rateField.hidden=!override.checked;
      rate.disabled=!(inherited||override.checked);
    }
    item.validColumnTime=()=>{
      const code=startForBatchGroup(item.hourOffset,lookup(target.value)?.time_base?.drop_frame);
      // The server probes media rates that are unavailable until upload.
      const [numerator,denominator=1]=(rate.disabled?'30':rate.value).split('/').map(Number);
      return !!code&&Number(code.slice(-2))<Math.ceil(numerator/denominator)&&
        (!code.includes(';')||rate.disabled||rate.value==='30000/1001');
    };
    item.updateMedia=updateMedia;
    void sharedForTarget();
    nas.onchange=()=>{
      if(!mediaFirst&&nas.value)media.value='';
      batchRoute(false);
      updateMedia(true);previewImport(item);
    };
    updateMedia(true);
    override.onchange = () => { updateMedia(); void previewImport(item); };
    media.onchange = () => {
      if(!mediaFirst)batchRoute(true);
      updateMedia(true);
      previewImport(item);
    };
    analysis.onchange = () => { item.analysisTouched = true; };
    item.applyTarget = value => {
      target.value=value;
      scenario.value=inheritType();
      void sharedForTarget();
      updateMedia();
      previewImport(item);
    };
    target.onchange = () => {
      item.manualTarget=true;
      item.applyTarget(target.value);
    };
    rate.onchange = () => {
      updateMedia();
      previewImport(item);
    };
    mode.onchange = () => { updateMedia(); previewImport(item); };
    entry.item=item;
    return item;
  });
  el('fileSettings').replaceChildren(batchFileTable(groups));
  refreshBatchColumnType();
  for(const item of retime)void previewImport(item);
  for(const item of retarget){
    if(item.target.value!==item.originalTarget)item.applyTarget(item.originalTarget);
  }
  imports.filter(item=>!previous.has(item.file)).forEach(previewImport);
  updateImportButton();
}
function setBusy(value) {
  busy = value;
  for (const control of document.querySelectorAll('#projects button,#tasks button,#addprojects,#episodes,#projectActionsToggle,#logout,#files,.batchColumnAdd,.batchPosition,.batchRemoveRow,[data-batch-clock],#cancelBatch,#openSharedScript,#deleteProject,#deleteTask')) control.disabled = value;
  for (const item of imports) item.box.disabled = value || item.done;
  updateImportButton();
}

async function openTaskScript() {
  const task = lookup(selected);
  if (busy || !task?.source_available || !writable(task) || importRuns.get(task.id)?.pending) return;
  const keepImports = [...importRuns.values()].some(run => run.pending);
  setBusy(true);
  el('scopeStatus').textContent = '正在打开任务台本…';
  try {
    const {job} = await web('projects/' + task.id + '/open', post({}));
    if (!keepImports) {
      location.assign(editorLink(job));
      return;
    }
    task.job = job;
    task.ready = true;
    el('scopeStatus').textContent = '台本已就绪，可以打开审校。';
    draw();
  } catch (error) {
    el('scopeStatus').textContent = error.message;
  } finally {
    setBusy(false);
  }
};
function batchTaskName(stem,suffix){
  const name=el('batchNameField').hidden?'':el('batchName').value.trim();
  return name ? name+' '+suffix : stem;
}
function importBatchFiles(files,column=null){
  if(busy||!files.length)return false;
  const accepted=files.filter(file=>{
    const kind=batchColumn(file);
    return kind!==-1&&(column===null||column===kind);
  });
  if(!accepted.length){
    el('scopeStatus').textContent='请选择此入口支持的素材格式。';
    return false;
  }
  const identity=file=>JSON.stringify([file.name,file.size,file.lastModified]);
  const next=new Map((column===null?[]:batchFiles).map(file=>[identity(file),file]));
  for(const file of accepted)if(!next.has(identity(file)))next.set(identity(file),file);
  if(next.size>23){
    el('scopeStatus').textContent='每批最多导入 23 份素材。';
    return false;
  }
  if(column===null){
    for(const item of imports)item.pendingPreview?.abort();
    imports=[];
    batchPositions.clear();
    batchRemovedRows.clear();
  }
  batchFiles=[...next.values()];
  el('scopeStatus').textContent=accepted.length<files.length?'已跳过此入口不支持的文件。':'';
  renderFiles();
  draw();
  return true;
}
el('files').accept=batchColumns.map(column=>column.accept).join(',');
el('files').onchange=()=>{
  importBatchFiles(Array.from(el('files').files));
  el('files').value='';
};
el('batchName').oninput=()=>{
  const named=!!el('batchName').value.trim();
  for(const item of imports){
    if(item.done)continue;
    item.taskNameForFile=batchTaskName(item.stem,item.suffix);
    const create=item.target.querySelector('[value=new]');
    if(!create)continue;
    create.textContent='新建任务 · '+item.taskNameForFile;
    const next=named?'new':item.originalTarget;
    if(!item.manualTarget&&item.target.value!==next)item.applyTarget(next);
  }
  updateImportButton();
};
const batchDialog=el('batchDialog');
let batchFilePicker=null, batchPickerTimer;
batchDialog.addEventListener('click',event=>{
  if(!event.target.matches('input[type="file"]'))return;
  clearTimeout(batchPickerTimer);
  batchFilePicker=event.target;
},true);
function settleBatchFilePicker(){
  clearTimeout(batchPickerTimer);
  batchPickerTimer=setTimeout(()=>{batchFilePicker=null;},300);
}
for(const event of ['cancel','change']){
  batchDialog.addEventListener(event,evt=>{
    if(evt.target===batchFilePicker)settleBatchFilePicker();
  },true);
}
window.addEventListener('focus',()=>{
  if(batchFilePicker)settleBatchFilePicker();
});
function closeBatchDialog(){
  if(!batchDialog.open)return;
  clearTimeout(batchPickerTimer);
  batchFilePicker=null;
  batchDialog.close();
  el('taskDetail').querySelector('#scriptSubtask .task-stage-body').append(el('scopeStatus'));
}
el('batch').onclick=()=>{
  if(busy||el('batchDialog').open)return;
  batch=true;clearImport();renderFiles();draw();
  el('import').querySelector('footer').before(el('scopeStatus'));
  el('batchDialog').showModal();
};
batchDialog.oncancel=event=>{
  if(event.target!==batchDialog)return;
  event.preventDefault();
  if(!busy&&!batchFilePicker)el('cancelBatch').click();
};
el('batchType').onchange=async()=>{
  const root=lookup(project),kind=el('batchType').value;
  if(!kind||root?.role!=='owner')return;
  el('batchType').disabled=true;
  try{
    root.workflow=await web('projects/'+root.id+'/workflow',post({type:kind,revision:root.workflow?.revision||0}));
    for(const item of imports){
      if(item.done)continue;
      item.scenario.value=activeFlow(lookup(item.target.value))||kind;
      item.updateMedia(true);
      void previewImport(item);
    }
    refreshBatchColumnType();
    el('scopeStatus').textContent='';
  }catch(error){
    el('batchType').value=root.workflow?.type||'';
    el('scopeStatus').textContent=error.message;
  }finally{el('batchType').disabled=false;updateImportButton()}
};
el('cancelBatch').onclick = () => { if(!busy){closeBatchDialog();batch=false;clearImport();draw()} };
el('import').onsubmit = async event => {
  event.preventDefault();
  if (busy) return;
  const pending = imports.filter(item => !item.done);
  if (!pending.length || pending.some(item=>waitingForImport(item)||!item.validColumnTime()) || (lookup(project)?.role==='owner'&&!lookup(project)?.workflow?.type)) return;
  const targets = pending.map(item => item.target.value === 'new' ? 'new:' + item.taskNameForFile.normalize('NFKC').toLowerCase() : item.target.value);
  const invalidSettings=pending.find(item=>!item.start.checkValidity()||!item.target.checkValidity());
  if(invalidSettings){
    invalidSettings.details.open=true;
    (invalidSettings.start.validity.valid ? invalidSettings.target : invalidSettings.start).reportValidity();
    el('scopeStatus').textContent='请核对文件的导入目标和起始时间码。';
    return;
  }
  if (targets.includes('') || new Set(targets).size !== targets.length || pending.some(item=>item.target.value==='new'&&item.taskNameForFile.length>120)) {
    el('scopeStatus').textContent = '请核对任务名称和导入目标。每份文件对应一个任务，名称最多 120 字。';
    return;
  }
  const uploads=pending.filter(item=>!item.nas.value).map(item=>item.mediaFirst?item.file:item.media.files[0]).filter(Boolean);
  if(!confirmUpload(uploads))return;
  setBusy(true);
  el('scopeStatus').textContent = '正在导入台本…';
  try {
    for (const item of pending) {
      const target = item.target.value;
      try {
        item.result.textContent = '';
        const form = new FormData();
        const script=item.mediaFirst?item.media.files[0]:item.file,media=item.mediaFirst?item.file:item.media.files[0];
        if(script)form.append('script',script);
        form.append('rate', item.rate.disabled ? '' : item.rate.value);
        form.append('origin', item.start.disabled ? '' : item.start.value);
        form.append('mode', item.mode.value);
        form.append('defer_analysis','true');
        form.append('scenario', item.scenario.value);
        if (media||item.nas.value) {
          if(item.nas.value)form.append('shared_media_id',item.nas.value);
          else form.append('media',media);
          form.append('analysis','false');
        }
        if (target === 'new') {
          form.append('task_name', item.taskNameForFile);
        }
        item.result.textContent=item.nas.value?'服务器正在读取 NAS 素材…':media?'正在上传本机素材…':'正在导入台本…';
        const result = await web('projects/' + (target === 'new' ? project : target) + '/import', {method: 'POST', body: form});
        item.done = true;
        item.importedProject=result.project||target;
        item.importedJob=result.job;
        item.result.textContent = '已导入 ';
        const link = document.createElement('a');
        link.textContent = '打开台本';
        link.href = editorLink(result.job);
        item.result.append(link);
      } catch (error) { item.result.textContent = importError(error, false); }
    }
    el('scopeStatus').textContent = '已导入 ' + imports.filter(item => item.done).length + ' / ' + imports.length + ' 份。';
    await load({keepImport: true});

  } finally {
    setBusy(false);
    renderFiles();
    if(imports.length&&imports.every(item=>item.done))el('episodes').focus();
  }
};

const singleDialog = el('taskImportDialog');
const singleSlots = ['importScript', 'importVideo', 'importAudio'];
let singleTask, previewSequence = 0, analysisTouched = false, semanticDefault = false;
let previewRequest, scrSettings;
rates.forEach(([value, label]) => el('singleRate').add(option(label + ' fps', value)));
function appendBooks(form) {
  for (const file of Array.from(el('importScript').files).slice(1)) form.append('extra_scripts',file);
}
const pickedFiles = () => singleSlots.map(id => el(id).files[0]);
let sharedAsset, sharedRequest = 0, sharedChoices=[], loadingChoices=false, lookupFailed=false;
function sharedLabel(choice) {
  const type=({video:'视频',audioA:'音轨 A',audio:'音轨 B'})[choice.field] || '素材';
  return 'R'+choice.reel+' · '+type+' · '+choice.name;
}
const pickedMedia = () => el('importVideo').files[0]||el('importAudio').files[0];
function autoSelectMedia() {
  const file=pickedMedia();
  if(!file || loadingChoices || lookupFailed)return;
  const {asset}=matchMedia(sharedChoices,file);
  if(!asset)return;
  const input=el('sharedMediaChoices').querySelectorAll('input')[sharedChoices.indexOf(asset)];
  if(!input||input.disabled)return;
  clearSharedSelection();
  sharedAsset=asset;
  el('sharedMediaPanel').open=true;
  input.checked=true;
  // Reuse the same mutually exclusive form state as a manual selection.
  el('importVideo').value=el('importAudio').value='';
}
function mediaRoute() {
  const file=pickedMedia();
  const hint=el('mediaRoute');
  hint.textContent=sharedAsset ? '已选 NAS · R'+sharedAsset.reel+' · 服务器直读，浏览器不上传音视频。'
    : file ? (loadingChoices?'正在匹配 NAS 素材…':lookupFailed?'共享目录暂不可读，上传前请核对。'
      :matchMedia(sharedChoices,file).hint+'整份上传前会请你确认。')
    : '选文件后自动匹配 NAS，上传前会请你确认。';
  hint.hidden=el('importScript').files.length>1;
  el('sharedMediaStatus').hidden=!!sharedAsset;
  el('importMaterialHint').hidden=!!sharedAsset || el('importScript').files.length>1;
}
function clearSharedSelection() {
  sharedAsset = undefined;
  for (const input of el('sharedMediaChoices').querySelectorAll('input')) input.checked = false;
}
function refreshMediaName(){
  const video=el('importVideoName'),audio=el('importAudioName');
  const allocated=video.querySelector('.allocated')||audio.querySelector('.allocated');
  video.hidden=video.textContent==='未选择'&&(audio.textContent!=='未选择');
  audio.hidden=audio.textContent==='未选择';
  if(!allocated&&audio.textContent!=='未选择')video.hidden=true;
}
function showAssignedLink(id){
  const label=el(id+'Name');
  if(!label||label.textContent!=='未选择'||sharedAsset||pickedMedia())return;
  const kind=id==='importVideo'?'video':'audio';
  const candidates=sharedChoices.filter(a=>a.kind===kind);
  if(!candidates.length)return;
  const ready=candidates.filter(a=>a.available);
  const choose=document.createElement('button');
  choose.type='button';choose.className='allocated';
  choose.textContent=!ready.length?'已分配 · 暂不可用':ready.length===1?'选用已分配的'+(kind==='video'?'原片':'原声'):'选择已分配素材（'+ready.length+'）';
  choose.disabled=!ready.length;
  choose.title=candidates.map(a=>a.name).join('\n');
  choose.onclick=()=>{
    const i=sharedChoices.indexOf(ready[0]);
    const box=el('sharedMediaChoices').querySelectorAll('input')[i];
    if(!box || box.disabled)return;
    el('sharedMediaPanel').open=true;
    if(ready.length===1)box.click();
    else {box.scrollIntoView({block:'nearest'});box.focus()}
  };
  label.replaceChildren(choose);
}
function showBookMedia(automatic) {
  el('importMediaRow').hidden=automatic;
  el('importMaterialHint').hidden=automatic||!!sharedAsset;
  for (const label of el('sharedMediaChoices').children) {
    label.hidden=automatic && label.dataset.kind!=='video';
    label.querySelector('input').hidden=automatic;
  }
}
el('refreshPool').onclick = () => {
  const task = scrSettings?.task || singleTask;
  if(task) void loadSharedMedia(task, sharedAsset?.id, true);
};
async function loadSharedMedia(task, previouslySelected, refresh=false) {
  showBookMedia(false);
  const sequence = ++sharedRequest;
  for(const id of ['importVideo','importAudio']){
    if(el(id+'Name').querySelector('.allocated'))el(id+'Name').textContent='未选择';
  }
  sharedChoices=[]; loadingChoices=true; lookupFailed=false;
  mediaRoute();
  clearSharedSelection();
  el('sharedMediaPanel').hidden = false;
  if(!refresh)el('sharedMediaPanel').open=!scrSettings||!!previouslySelected;
  el('refreshPool').disabled = true;
  if(refresh || (!scrSettings&&task.source_available)) el('singleSubmit').disabled = true;
  el('sharedMediaStatus').hidden=false;
  el('sharedMediaChoices').replaceChildren();
  const status = el('sharedMediaStatus');
  status.textContent = '正在读取当前任务的素材…';
  try {
    const result = await web('projects/' + task.id + '/shared-media',{cache:'no-store'});
    if (sequence !== sharedRequest || !singleDialog.open || (scrSettings?.task || singleTask)?.id !== task.id) return;
    sharedChoices=result.choices;
    if(!sharedChoices.some(item=>item.available))el('sharedMediaPanel').open=true;
    if(!scrSettings && task.source_available){
      task.assignedScript=result.script_name||'';
      void updateSingleImport();
    }
    const empty={unassigned:'此任务尚未分配素材，请在项目媒体中勾选 SCR 并保存。',no_role:'已登记素材，尚未分配给台本审校。请勾选 SCR 后保存。',unsupported:'已分配素材，当前格式无法播放，请核对视频格式。'};
    status.textContent = sharedChoices.length ? (sharedChoices.some(v=>v.available)?'勾选视频或原声，服务器直读，无需上传。':'已分配，服务器暂时无法使用。请核对下方文件。')
      : empty[result.availability] ? empty[result.availability]
      : '当前任务暂无可用音视频。可更换音视频，或在项目媒体分配给 SCR 后刷新。';
    const choices = el('sharedMediaChoices');
    const pictures=result.choices.filter(v=>v.kind==='video').sort((a,b)=>a.origin.localeCompare(b.origin));
    if(!refresh && !scrSettings && !previouslySelected && pictures.length && !el('importVideo').files.length && !el('importAudio').files.length){
      const first=pictures[0];
      const uniform=pictures.every(v=>v.clockLabel===first.clockLabel);
      if(!task.time_base && uniform){
        const rate=rates.find(([,label])=>label===String(first.clockLabel).split(' ')[0]);
        if(rate)el('singleRate').value=rate[0];
      }
      if(first.origin)el('singleStart').value=first.origin;
      el('sharedMediaStatus').textContent=uniform ? '按项目视频自动匹配 · '+pictures.length+' 卷' : '视频帧率不同，请核对';
      if(pictures.length>1)el('importMaterialHint').textContent='台本可多选，无需逐卷勾选视频。';
      void updateSingleImport();
    }
    for (const item of result.choices) {
      const label = document.createElement('label');
      const input = document.createElement('input');
      const name = document.createElement('span');
      input.type = 'checkbox';
      input.disabled = !item.available;
      name.textContent = sharedLabel(item) +
        (item.available ? '' : '（'+(item.reason||'服务器暂无法读取')+'）');
      if(item.share){
        const info=document.createElement('small');
        info.textContent=[item.share,item.origin,item.clockLabel].filter(Boolean).join(' · ');
        name.append(info);
      }
      input.checked = !pickedMedia() && item.available && item.id === previouslySelected;
      if (input.checked) sharedAsset = item;
      input.onchange = () => {
        const enabled = input.checked;
        clearSharedSelection();
        input.checked = enabled;
        if (enabled) {
          sharedAsset = item;
          el('importVideo').value = el('importAudio').value = '';
          if (!scrSettings && item.origin) el('singleStart').value = item.origin;
        }
        if (scrSettings) updateScrSettings();
        else void updateSingleImport();
      };
      label.dataset.kind=item.kind;
      label.append(input, name);
      choices.append(label);
    }
    if(previouslySelected && !sharedAsset){
      el('sharedMediaPanel').open=true;
      status.textContent='原勾选素材已变化或不可用，请重新选择。';
    }
    if((el('importScript').files.length>1 || scrSettings?.book_count && el('importScript').files.length) && !sharedAsset && !el('importVideo').files.length && !el('importAudio').files.length)showBookMedia(true);
  } catch (error) {
    if (sequence !== sharedRequest || !singleDialog.open) return;
    lookupFailed=true;
    el('sharedMediaPanel').open=true;
    status.textContent = '项目素材库读取失败，请刷新重试。';
  }finally{
    if(sequence===sharedRequest && singleDialog.open && (scrSettings?.task||singleTask)?.id===task.id){
      loadingChoices=false;
      el("refreshPool").disabled=false;
      if(refresh||previouslySelected||pickedMedia()||sharedAsset||el('importScript').files.length||(!scrSettings&&task.source_available)){
        autoSelectMedia();
        if(scrSettings)updateScrSettings();
        else void updateSingleImport();
      }else {
        mediaRoute();
        for(const id of ['importVideo','importAudio'])showAssignedLink(id);
        refreshMediaName();
      }
    }
  }
}


// An announcement changes the reference for collaborators, never the open task's media.
let pinSession = 0;
el('managePins').onclick = async () => {
  const settings = scrSettings, dialog = el('pinDialog');
  if (!settings?.board_versions || dialog.open || settings.task.id !== selected) return;
  const step = ++pinSession, id = settings.task.id, api = 'projects/'+id+'/bulletin';
  const current = () => step === pinSession && dialog.open && settings === scrSettings && selected === id;
  const section = el('pinSection'), version = el('pinVersion'), options = el('pinOptions');
  const apply = el('pinApply'), cancel = el('pinCancel'), message = el('pinMessage');
  let confirming = false, saving = false, groups = [];
  const file = entry => 'v'+entry.version+' · '+entry.folder+' / '+entry.name;
  const group = () => groups.find(s => s.key === section.value);
  const target = () => group().history.find(v => v.version === (version.value === 'auto' ? group().latest : Number(version.value)));
  const impact = '仅更新协作者看到的项目公告。当前任务素材和 NAS 文件保持不变。';
  function review(check) {
    const s = group(), entry = target();
    confirming = check;
    version.disabled = section.disabled = check;
    version.parentElement.hidden = section.parentElement.hidden = check;
    el('pinCurrent').textContent = (check ? s.label+' · ' : '')+'当前'+(s.pinned?'锁定':'跟随')+' · '+file(s.history.find(v=>v.version === s.current));
    cancel.textContent = check ? '返回' : '关闭';
    apply.textContent = check ? '确认更换' : '更换公告版本';
    apply.disabled = entry.version === s.current && s.pinned === (version.value !== 'auto');
    el('pinTarget').textContent = (check ? '更换为 · ' : '')+file(entry) + (entry.note ? '\n'+entry.note : '');
    message.removeAttribute('aria-busy');
    message.toggleAttribute('data-warning',check);
    message.textContent = check ? (version.value === 'auto' ? '恢复跟随最新版本？' : '锁定此版本？')+'确认后对项目协作者生效。当前任务素材不变。' : impact;
    if (check) cancel.focus();
  }
  function choose() {
    const s = group();
    version.replaceChildren(new Option('跟随最新 · v'+s.latest,'auto'),
      ...s.history.map(v => new Option('锁定 v'+v.version+' · '+v.name,String(v.version))));
    version.value = s.pinned ? String(s.current) : 'auto';
    review(false);
  }
  function finish(text) {
    options.hidden = apply.hidden = true;
    confirming = false;
    cancel.disabled = false;
    cancel.textContent = '关闭';
    message.removeAttribute('data-warning');
    message.setAttribute('aria-busy',String(text === '正在读取项目公告…'));
    message.textContent = text;
  }
  cancel.onclick = () => confirming ? review(false) : dialog.close();
  dialog.oncancel = event => {
    if (saving || confirming) event.preventDefault();
    if (confirming && !saving) review(false);
  };
  section.onchange = choose;
  version.onchange = () => review(false);
  el('pinTask').textContent = settings.task.name;
  finish('正在读取项目公告…');
  dialog.showModal();
  try {
    const data = await web(api,{cache:'no-store'});
    if (!current()) return;
    if (data.project !== id || !data.canEdit) return finish('没有更换该项目公告版本的权限。');
    groups = data.sections.filter(s => Number.isInteger(s.latest)).map(s => ({
      ...s,history:s.history.filter(v => v.folder && v.name && Number.isInteger(v.version))
    })).filter(s => [s.latest,s.current].every(n => s.history.some(v => v.version === n)));
    if (!groups.length) return finish('项目公告暂无可指定的文件版本。请先在项目素材库登记文件。');
    section.replaceChildren(...groups.map(s => new Option(s.label,s.key)));
    options.hidden = apply.hidden = false;
    choose();
  } catch (error) {
    if (current()) finish(error.message);
    return;
  }
  apply.onclick = async () => {
    if (!current() || saving || apply.disabled) return;
    if (!confirming) return review(true);
    const s = group(), entry = target(), pinned = version.value !== 'auto';
    saving = apply.disabled = cancel.disabled = true;
    message.setAttribute('aria-busy','true');
    message.textContent = '正在更新公告…';
    try {
      const result = await web(api+'/note',post({section:s.key,version:entry.version,pinned,
        pinRevision:s.pinRevision || 0,latest:s.latest,revision:entry.noteRevision || 0,note:entry.note || ''}));
      if (!current()) return;
      const saved = result.sections?.find(item => item.key === s.key);
      if (result.project !== id || saved?.current !== entry.version || saved.pinned !== pinned)
        return finish('未核实公告更新结果，请重新打开核对。');
      finish('项目公告已'+(pinned?'锁定':'恢复跟随最新版本')+' · '+file(entry)+'。当前任务素材未更换。');
    } catch (error) {
      if (current()) finish(error.status === 409 ? '公告或素材已变化，请重新打开核对。' : '未能确认更新结果，请重新打开核对。'+error.message);
    } finally {
      saving = false;
    }
  };
};


el('morePlayback').onclick=()=>{
  const open=el('morePlayback').getAttribute('aria-expanded')==='true';
  el('morePlayback').setAttribute('aria-expanded',String(!open));
  el('morePlayback').textContent=open?'播放设置':'收起播放设置';
};
function setPlaybackActions(task) {
  el('morePlayback').setAttribute('aria-expanded','false');
  el('morePlayback').textContent='播放设置';
  const local = el('localPlayback');
  const reels = el('manageReels');
  const reader = task?.role === 'reader';
  el('managePins').hidden = !task || reader || !scrSettings?.board_versions;
  el('singleImport').hidden = reader;
  el('closePlayback').hidden = !reader;
  local.hidden = !task?.job;
  reels.hidden = reader || !task?.job;
  local.removeAttribute('href');
  reels.removeAttribute('href');
  if (task?.job) {
    local.href = './document?panel=local#' + encodeURIComponent(task.job);
    local.target = el('open').target;
    if (!reader) reels.href = './document?panel=media#' + encodeURIComponent(task.job);
  }
}

// Same material controls and upload state for every flow. Never mutate a saved asset on deselect.
function materialHeading(task,kind,manage){
  singleDialog.dataset.kind=kind||'original';
  delete singleDialog.dataset.fixedSource;
  el('morePlayback').hidden=true;
  const icon=kind&&el('flowChoices').querySelector('[data-kind="'+kind+'"] svg');
  el('materialIcon').replaceChildren(...(icon?[icon.cloneNode(true)]:[]));
  el('taskImportTitle').textContent=manage?'项目素材管理':'导入素材';
  el('materialContext').textContent=[lookup(task.parent_id)?.name,taskName(task)].filter(Boolean).join(' / ');
}
function materialRows(task,kind,settings){
  materialHeading(task,kind,!!settings);
  const video=kind==='video',hasScript=el('importScript').files.length>0;
  const audio=el('importAudio').files.length||sharedAsset?.kind==='audio'||(!pickedMedia()&&!sharedAsset&&/\.(mp3|m4a|wav|flac|aac|ogg)$/i.test(settings?.media_name||''));
  el('originCaption').textContent=audio?'音频起始时间码':'画面首帧时间码';
  el('importScriptRow').hidden=video&&!hasScript;
  const busy=settings&&['queued','transcribing'].includes(settings.analysis);
  el('morePlayback').hidden=true;
  const protectedMedia=video&&settings&&(settings.source_frozen||settings.transcript_rows>0);
  const mayRelink=protectedMedia&&!settings.source_frozen&&settings.can_keep_cut&&/\.(mp4|mov|mkv|m4v|webm|avi)$/i.test(settings.media_name||'');
  el('importMedia').accept=mayRelink?el('importVideo').accept:el('importVideo').accept+','+el('importAudio').accept;
  el('importMedia').disabled=!!(protectedMedia&&!mayRelink);
  for(const id of ['importMedia','importScript']){
    const media=id==='importMedia',row=el(id).closest('.material-row'),pick=row.querySelector('[data-pick]');
    const pending=media?!!(pickedMedia()||sharedAsset):hasScript;
    const current=settings&&(media?settings.media_name:settings.script_name||settings.script_source);
    const verb=pending?'重选':current?'更换':'选择';
    const label=verb+(media?'音视频':'文档');
    pick.textContent=verb==='更换'?verb:label;
    pick.setAttribute('aria-label',label);
    pick.disabled=media?el('importMedia').disabled:video;
    row.querySelector('.undoPick').hidden=!pending;
  }
  for(const [i,id] of singleSlots.entries()){
    el(id+'Name').dataset.pending=String(!!el(id).files.length||!!(i&&sharedAsset?.kind===(i===1?'video':'audio')));
  }
  if(settings&&video){
    el('importScenarioField').hidden=true;
    if(protectedMedia){
      singleDialog.dataset.fixedSource=mayRelink?'picture':audio?'audio':'video';
      if(audio)el('morePlayback').hidden=false;
      if(settings.source_frozen)el('reanalyzeTask').hidden=true;
    }
  }
  if(!settings){
    el('importMaterialHint').textContent=video?'选择一份视频或音频，逐句生成带时间码的台本或歌词。角色可留空。':
      kind==='foreign'?'可先导入原文或双语台本。配上原声后，按已有时码核对原文与译文。':
      kind==='original'?'可先导入中文台本。配上原声后，可按对白辅助定位。':'选择任务类型后导入素材，分卷台本可多选。';
  }else if(!video&&!busy&&!settings.book_count&&!settings.allow_books){
    el('importMaterialHint').textContent=kind==='foreign'?'可更换译制台本或原声。重新分析时核对原文、译文与原声，保留人工修改。':'可更换中文台本或原声。重新分析时按对白核对时间码，保留人工修改。';
  }else if(video){
    el('importMaterialHint').hidden=false;
    el('importMaterialHint').textContent=busy?'正在转写，完成后可管理素材。':settings.source_frozen?'台本已确认或交接，更换片源请新建任务。':
      protectedMedia?'已生成 '+settings.transcript_rows+' 行。更换原声请新建任务。'+(mayRelink?' 同剪辑、同原声的视频可保留匹配。':''):'更换转写来源后将重新识别台词或歌词。';
    if(protectedMedia&&!mayRelink)el('importMaterials').disabled=true;
    if(!busy&&protectedMedia&&!pickedMedia()&&!sharedAsset)el('timecodeHint').textContent='调整起点只会平移时间码，原声中的位置不变。';
    if(protectedMedia&&(pickedMedia()||sharedAsset)&&!(mayRelink&&!el('keepCutRow').hidden&&el('keepCut').checked)){
      el('singleSubmit').disabled=true;
      el('singleFeedback').textContent=mayRelink&&!el('keepCutRow').hidden?'请确认剪辑与原声一致，再保留匹配。':'已有转写稿，更换原声请新建任务。';
    }
  }
}

function openSingleImport(task, previous) {
  scrSettings = null;
  el('importScript').multiple=true;
  el('sheetField').hidden=true;
  el('sheetZero').disabled=el('clockMode').disabled=true;
  el('reanalyzeTask').hidden=true;
  singleTask = task;
  clearSharedSelection();
  setPlaybackActions(null);
  el('taskImportTitle').textContent = '素材管理';
  el('importScenarioField').hidden = el('importScenario').disabled = false;
  el('importScenario').querySelector('[value="video"]').disabled=!!task.source_available;
  el('importMaterials').hidden = false;
  el('importScriptRow').hidden = false;
  el('currentScrMedia').hidden = true;
  el('importMaterialHint').textContent = '分卷台本可多选，自动对应项目视频。';
  el('timecodeHint').hidden = true;
  el('singleSubmit').textContent = '导入并打开';
  el('singleImport').reset();
  analysisTouched = false;
  semanticDefault = false;
  defaults(el('singleRate'), el('singleStart'), task, 0);
  if (previous) {
    previous.files.forEach((file, index) => {
      if (!file) return;
      const transfer = new DataTransfer();
      for(const f of index===0 && previous.books?.length ? previous.books : [file]) transfer.items.add(f);
      el(singleSlots[index]).files = transfer.files;
    });
    for (const [id, value] of Object.entries(previous.settings)) {
      if (typeof value === 'boolean') el(id).checked = value;
      else el(id).value = value;
    }
    analysisTouched = true;
    semanticDefault = previous.settings.importScenario === 'foreign' && !!previous.files[0] &&
      previous.files.slice(1).some(Boolean);
  }
  if(!previous&&activeFlow(task)&&!(task.source_available&&activeFlow(task)==='video'))el('importScenario').value=activeFlow(task);
  void updateSingleImport();
  singleDialog.showModal();
  void loadSharedMedia(task, previous?.sharedID);
}
el('openSharedScript').onclick=openTaskScript;
el('mediaEntry').onclick = () => {
  const task = lookup(selected);
  if (writable(task) && isTask(task)) openSingleImport(task, importRuns.get(task.id)?.retry);
};
el('editScrSettings').onclick = () => void openScrSettings();
async function openScrSettings(previous) {
  const task = lookup(selected);
  if (!task?.ready || singleDialog.open || importRuns.get(task.id)?.pending) return;
  if (task.role === 'reader') {
    if (!task.job) return;
    scrSettings = singleTask = null;
    materialHeading(task,activeFlow(task),true);
    setPlaybackActions(task);
    singleDialog.showModal();
    return;
  }
  const button = el('editScrSettings');
  const path = 'projects/' + task.id + '/timecode';
  button.disabled = true;
  el('scopeStatus').textContent = '';
  try {
    const settings = await web(path);
    if (selected !== task.id || singleDialog.open) return;
    scrSettings = {...settings, path, task};
    el('importScript').multiple=!!settings.allow_books;
    clearSharedSelection();
    el('singleImport').reset();
    el('taskImportTitle').textContent = '素材管理';
    setPlaybackActions(task);
    const processing = ['queued','transcribing'].includes(settings.analysis);
    el('importScenarioField').hidden=false;
    el('importScenario').options[0].textContent='请选择项目类型';
    el('importScenario').required=true;
    el('importScenario').disabled=processing;
    el('importScenario').value=previous?.scenario||settings.scenario||'original';
    scrSettings.scenarioChosen=!!previous?.scenario;
    el('importMaterials').hidden = false;
    el('importMaterials').disabled = processing;
    el('importScriptRow').hidden = false;
    el('reanalyzeTask').hidden=false;
    el('currentScrMedia').hidden = true;
    el('importMaterialHint').textContent = processing
      ? '原声正在处理，完成后可更换素材。' : '可同时选择台本和一份视频或原声。重新分析会保留人工修改。';
    if(!processing && settings.book_count)el('importMaterialHint').textContent='更换单卷时，请保留文件名中的卷号。';
    if(!processing && settings.allow_books)el('importMaterialHint').textContent='可一次选入多份分卷台本。';
    el('singleSettings').hidden = el('singleRateField').hidden = el('singleStartField').hidden = false;
    for (const id of ['singleModeField','singleModeHint','singleAnalysisField','singleOverrideField','singleRetry']) el(id).hidden = true;
    el('singleRate').value = settings.rate;
    el('singleRate').disabled = true;
    delete el('singleStart').dataset.beforeMovie;
    const zero=settings.sheet_zero;
    el('clockMode').value=settings.clock_mode||(!zero||zero===settings.origin?'picture':/^00:00:00[:;]00$/.test(zero)?'playback':'offset');
    scrSettings.savedMode=el('clockMode').value;
    el('sheetZero').value=zero||settings.origin;
    el('sheetZero').dataset.manual=scrSettings.savedMode==='offset'?zero:'';
    el('singleStart').value = settings.origin;
    el('singleStart').disabled = processing;
    if (previous?.file && !processing) {
      const transfer = new DataTransfer();
      for(const f of previous.books?.length ? previous.books : [previous.file])transfer.items.add(f);
      el(previous.slot).files = transfer.files;
      if(previous.localMedia){
        const media=new DataTransfer();
        media.items.add(previous.localMedia);
        el(previous.mediaSlot).files=media.files;
      }
      el('singleStart').value = previous.origin;
    }
    updateScrSettings();
    if (processing) el('singleSubmit').disabled = true;
    singleDialog.showModal();
    if(!['audio','video'].includes(singleDialog.dataset.fixedSource))void loadSharedMedia(task, previous?.sharedID);
    else {++sharedRequest;loadingChoices=false;sharedChoices=[];el('sharedMediaPanel').hidden=true}
    if(singleDialog.scrollHeight<=singleDialog.clientHeight&&new URL(location.href).searchParams.get('focus')==='timecode'){
      el('singleStart').focus({preventScroll:true});
      el('singleStart').setSelectionRange(0, 2);
    }
  } catch (error) {
    if (selected === task.id) el('scopeStatus').textContent = error.message;
  } finally {
    button.disabled = false;
  }
}

async function previewBookChange(settings,file,sequence) {
  const form=new FormData();
  form.append('script',file);
  form.append('media_project',settings.task.id);
  form.append('book_revision',settings.revision);
  el('singleSubmit').disabled=true;
  el('singleFeedback').textContent='正在核对分卷…';
  try {
    const result=await web('import-preview',{method:'POST',body:form});
    if(sequence!==previewSequence || scrSettings!==settings)return;
    el('singleSubmit').textContent='更换 '+result.reel;
    el('singleFeedback').textContent=result.reel+' · 修改 '+result.changed+' 句 · 新增 '+result.added+' 句 · 移除 '+result.removed+' 句';
    el('singleSubmit').disabled=false;
  } catch(error) {
    if(sequence===previewSequence && scrSettings===settings)el('singleFeedback').textContent=error.message;
  }
}
el('keepCut').onchange=updateScrSettings;
function updateScrSettings() {
  mediaRoute();
  const sequence=++previewSequence;
  const books=el('importScript').files.length;
  showBookMedia(books>1 || !!scrSettings.book_count && books===1);
  const files = pickedFiles();
  for (const [index, id] of singleSlots.entries()) {
    const projectScript = scrSettings.script_source ? scrSettings.script_title || scrSettings.task.name : '';
    const current=index===0 ? scrSettings.script_name || projectScript : scrSettings.media_name || '';
    const slot=index===0?'importScript':/\.(mp4|mov|mkv|m4v|webm|avi)$/i.test(current)?'importVideo':'importAudio';
    const shared = index && sharedAsset?.kind === (index === 1 ? 'video' : 'audio') ? sharedAsset.name : '';
    const name=files[index]?.name || shared || (slot===id && (!index || (!files[1] && !files[2] && !sharedAsset)) ? current : '');
    const pending = !!files[index] || !!shared;
    const label = el(id + 'Name');
    label.dataset.pending=String(pending);
    label.textContent = !index && books>1 ? books+' 份文档' : !name ? '未选择'
      : (pending ? (shared ? 'NAS · ' : '待更换 · ') : (index && scrSettings.media_share ? scrSettings.media_share+' · ' : '当前 · '))+name;
    if(index && !name)showAssignedLink(id);
    if(!index && name && !pending){
      label.textContent=name;
      if(scrSettings.script_source){
        const detail=document.createElement('small');
        detail.textContent=[scrSettings.script_name ? '' : '仅有任务名',scrSettings.script_revision ? '导入时项目 v'+scrSettings.script_revision : '',scrSettings.script_rows+' 条'].filter(Boolean).join(' · ');
        label.append(detail);
      }
    }
    el(id + 'Name').title = name;
  }
  refreshMediaName();
  const replacing = files.some(Boolean) || !!sharedAsset;
  const processing=['queued','transcribing'].includes(scrSettings.analysis);
  const native = sharedAsset?.relative;
  const startField=el('singleStart');
  if(native){
    if(!startField.hasAttribute('data-before-movie'))startField.dataset.beforeMovie=startField.value;
    startField.value=sharedAsset.origin;
  }else if(startField.hasAttribute('data-before-movie')){
    startField.value=startField.dataset.beforeMovie;
    delete startField.dataset.beforeMovie;
  }
  el('sheetField').hidden=!scrSettings.script_clock||!scrSettings.sheet_zero||replacing;
  const clockMode=el('clockMode').value;
  const custom=clockMode==='offset';
  el('offsetField').hidden=!custom;
  el('clockMode').disabled=processing||el('sheetField').hidden;
  el('sheetZero').disabled=el('clockMode').disabled||!custom;
  if(!custom)el('sheetZero').value=clockMode==='picture'?startField.value:startField.value.includes(';')?'00:00:00;00':'00:00:00:00';
  const dirty=startField.value!==scrSettings.origin||(!el('sheetField').hidden&&(el('sheetZero').value!==scrSettings.sheet_zero||clockMode!==scrSettings.savedMode));
  const changeMode=el('importScenario').value!==scrSettings.scenario;
  el('importScenarioField').hidden=!replacing&&!scrSettings.media_name;
  el('importScenario').querySelector('[value="video"]').disabled=scrSettings.scenario!=='video';
  el('importScenario').disabled=scrSettings.scenario==='video'||processing||el('importScenarioField').hidden;
  el('singleRate').value=native ? sharedAsset.rate : scrSettings.rate;
  const retry=el('reanalyzeTask');
  retry.disabled=processing || replacing || dirty || !scrSettings.media_name;
  retry.title=processing?'正在分析':!scrSettings.media_name?'请先添加视频或音频':dirty||replacing?'请先保存修改':'使用当前台本和原声，保留人工修改';
  el('singleStart').disabled=processing || !!files[0] || !!native;
  el('timecodeHint').hidden = false;
  el('timecodeHint').textContent = replacing
    ? '更换后会按新素材重新识别和对本。系统保留旧素材和旧审校稿作为备份。'
    : !el('sheetField').hidden ? ({
      picture:'台本按画面上的时间码定位。首帧填画面起始读数，原文不变。',
      playback:'台本从视频第 0 秒起算，画面首帧用于工程定位。原文不变。',
      offset:'例如首帧对应台本 00:00:30:00，台本 00:00:35:00 就在视频第 5 秒。原文不变。'
    })[clockMode]
    : '仅修改首帧时，台词在画面中的位置保持一致。';
  el('singleFeedback').textContent = '';
  const picture=sharedAsset?.kind==='video'?sharedAsset.id:files[1];
  el('keepCutRow').hidden=!(scrSettings.can_keep_cut && picture && !files[0] && !changeMode && !dirty);
  if(el('keepCutRow').hidden || scrSettings.lastPicture!==picture)el('keepCut').checked=false;
  scrSettings.lastPicture=picture;
  el('singleSubmit').textContent = el('keepCut').checked?'更换画面并保留匹配':replacing ? '更换并分析' : '保存设置';
  if(files[0]){
    el('timecodeHint').textContent='保留原稿，按新台本核对变化。人工修改有冲突时暂停替换。';
    el('singleSubmit').textContent=(pickedMedia()||sharedAsset)?'更换台本和媒体并分析':scrSettings.media_name?'更换台本并分析':'更换台本';
  }
  el('singleSubmit').disabled = processing || (loadingChoices && !!pickedMedia()) || (!replacing && !dirty);
  if(!replacing&&changeMode&&scrSettings.media_name){
    el('timecodeHint').textContent=dirty?'请先保存首帧，再重新分析。':'点击「重新分析任务」按所选类型匹配，保留人工修改。';
  }
  if(replacing && !files[0] && scrSettings.media_name && scrSettings.savedMode!=='picture'){
    el('timecodeHint').textContent='旧稿保留原对点。新片源默认按画面时间码定位，请在采用前核对。';
  }
  materialRows(scrSettings.task,el('importScenario').value,scrSettings);
  if(native){
    el('timecodeHint').textContent='按片源 '+sharedAsset.clockLabel+' 审校，台本时间从首帧起算。'+(sharedAsset.example||'')+'录音工程帧率需另行核对。';
    if(books){
      el('singleSubmit').disabled=true;
      el('singleFeedback').textContent='此视频对应当前台本，请勿同时更换台本。';
    }
  }
  if((books>1 || (books && scrSettings.book_count)) && (pickedMedia()||sharedAsset)){
    showBookMedia(false);
    el('singleSubmit').disabled=true;
    el('singleFeedback').textContent='分卷台本使用项目播放列表，请取消单个素材选择。';
    return;
  }
  if(!processing && files[0] && scrSettings.book_count){
    el('timecodeHint').textContent='只更换对应卷，保留其他卷和原稿备份。';
    void previewBookChange(scrSettings,files[0],sequence);
  }
}
el('clockMode').onchange=()=>{
  if(el('clockMode').value==='offset' && el('sheetZero').dataset.manual)el('sheetZero').value=el('sheetZero').dataset.manual;
  updateScrSettings();
};
el('sheetZero').oninput=el('singleStart').oninput = event => {
  if(event.target===el('sheetZero'))el('sheetZero').dataset.manual=event.target.value;
  if (scrSettings && !el('closeTaskImport').disabled) updateScrSettings();
};
singleDialog.addEventListener('cancel', event => {
  if (el('closeTaskImport').disabled) event.preventDefault();
});

// A batch is an explicit selection of existing work drafts, never a filename match.
window.addEventListener('beforeunload',event=>{
  if([...importRuns.values()].some(run=>run.pending&&run.episode)){
    event.preventDefault();
    event.returnValue=true;
  }
});
const episodeDialog=el('episodeDialog');
let episodeRows=[], episodeGeneration=0;
function updateEpisodes(){
  const available=episodeRows.filter(row=>!row.tick.disabled);
  const count=available.filter(row=>row.tick.checked).length;
  const all=el('allEpisodes');
  all.disabled=!available.length||episodeRows.some(row=>row.checking);
  all.checked=count>0&&count===available.length;
  all.indeterminate=count>0&&count<available.length;
  el('episodeHint').textContent=episodeRows.some(row=>row.checking)?'正在核对 '+episodeRows.length+' 集素材…':
    available.length?(serverQueue?'服务器接收后即可关页。已完成的集数会保留。':'请核对每集片源。提交期间请保留此页，后台接收后可关闭。'):'当前没有可提交的任务，请查看各集状态。';
  el('episodeTitle').textContent='核对集数 · '+episodeRows.length+' 集';
  const submit=el('submitEpisodes');
  submit.disabled=!count||episodeRows.some(row=>row.checking);
  submit.textContent=count?'提交 '+count+' 集分析':'提交后台分析';
}
function episodeStatus(row,text){
  row.info.textContent=text;
  row.tick.checked=false;
  row.tick.disabled=true;
  updateEpisodes();
}
function eligibleEpisode(task){
  if(task.role==='reader')return '仅查看';
  if(task.submitted!=null)return '已提交，跳过';
  if(!task.ready&&!task.source_available)return '请先导入台本';
  if(importRuns.get(task.id)?.pending)return '已在处理';
  return '';
}
function checkEpisode(task,state){
  if(state.candidate)return '已有候选稿';
  if(dispatchActive(state.dispatch))return dispatchLabel[state.dispatch.state];
  if(['uploading','preparing','committing'].includes(state.state))return '正在导入素材';
  if(!task.ready&&task.source_available&&!state.ready)return '';
  if(!state.ready||state.job!==task.job)return '任务已变化，请刷新';
  if(state.scr_analysis==='queued')return '已在后台排队';
  if(state.scr_analysis==='transcribing')return '正在分析';
  if(state.scr_analysis==='ready'&&state.segments)return matchSummary(state);
  return '';
}
async function inspectEpisode(row){
  const {task,info,tick,box}=row;
  const reason=eligibleEpisode(task);
  if(reason)return episodeStatus(row,reason);
  const path='projects/'+task.id;
  try{
    const state=await web(path+'/processing',{cache:'no-store'});
    if(!box.isConnected)return;
    markEpisode(task,state);
    const skip=checkEpisode(task,state);
    if(skip)return episodeStatus(row,skip);
    const settings=row.settings=state.ready?await web(path+'/timecode',{cache:'no-store'}):null;
    if(settings&&(settings.id!==task.job||settings.revision!==state.revision))return episodeStatus(row,'台本已更新，请刷新');
    if(settings?.media_name&&state.media){
      info.textContent=(state.scr_analysis==='failed'?'上次失败，可重试 · ':'')+
        (flowNames[settings.scenario]||'未设置类型')+' · '+settings.media_name;
      tick.disabled=false;
      if(serverQueue&&state.scr_analysis==='off')tick.checked=true;
    }else{
      const {choices}=await web(path+'/shared-media',{cache:'no-store'});
      if(serverQueue && state.reel_set){
        row.asset={id:state.reel_set,name:'全部分卷'};
        tick.disabled=false;tick.checked=true;
        info.textContent='按项目分配逐卷识别，共 '+choices.filter(v=>v.kind==='video').length+' 卷';
        return;
      }
      const usable=choices.filter(choice=>choice.available);
      if(!usable.length)return episodeStatus(row,'缺少可读音视频，请在素材管理中关联');
      const select=row.select=document.createElement('select');
      select.setAttribute('aria-label',task.name+' 的音视频');
      select.add(new Option('选择本集音视频',''));
      for(const item of usable)select.add(new Option(sharedLabel(item),item.id));
      select.onchange=()=>{
        row.asset=usable.find(item=>item.id===select.value);
        tick.disabled=!row.asset;
        if(tick.disabled)tick.checked=false;
        info.textContent=row.asset?[row.asset.name,row.asset.relative||!settings?row.asset.clockLabel:settings.rate+' fps',
          settings?'首帧 '+(row.asset.relative?row.asset.origin:settings.origin):'将打开中央台本，沿用工程首帧'].filter(Boolean).join(' · '):'先核对本集片源，再勾选';
        updateEpisodes();
      };
      const id=seriesID(settings?.script_name||task.name);
      const named=usable.filter(asset=>{
        const media=seriesID(asset.name);
        if(media.season&&id.season&&media.season!==id.season)return false;
        if(media.episode&&id.episode&&media.episode!==id.episode)return false;
        if(media.reel&&id.reel&&media.reel!==id.reel)return false;
        return id.client&&media.client?id.client===media.client:!!id.episode&&id.episode===media.episode;
      });
      if(usable.length===1){
        const media=seriesID(usable[0].name);
        if((id.client&&media.client&&id.client!==media.client)||(id.episode&&media.episode&&id.episode!==media.episode)
          ||(id.season&&media.season&&id.season!==media.season)||(id.reel&&media.reel&&id.reel!==media.reel))
          return episodeStatus(row,'片号或分集冲突，保留原绑定，请核对');
        select.selectedIndex=1;
      }else if(named.length===1)select.value=named[0].id;
      select.onchange();
      if(serverQueue&&row.asset&&named.length===1&&state.scr_analysis!=='failed')tick.checked=true;
      if(usable.length>1)box.insertBefore(select,info);
    }
  }catch(error){episodeStatus(row,'核对失败 · '+error.message)}
}
el('episodes').onclick=async()=>{
  if(busy||episodeDialog.open)return;
  const generation=++episodeGeneration;
  const root=lookup(project);
  const complete=new Set(imports.filter(item=>item.done).map(item=>item.importedProject));
  const candidates=[...(root&&!root.has_units?[root]:[]),...children(project)];
  const tasks=candidates.filter(task=>!complete.size||complete.has(task.id)).sort(byTaskTime);
  const list=el('episodeList');
  list.replaceChildren();
  episodeRows=tasks.map(task=>{
    const box=document.createElement('article'),label=document.createElement('label');
    const tick=document.createElement('input'),info=document.createElement('span');
    tick.type='checkbox';tick.disabled=true;tick.onchange=updateEpisodes;
    label.append(tick,taskName(task));
    info.textContent='正在核对素材…';
    box.append(label,info);list.append(box);
    return {task,box,tick,info,checking:true};
  });
  updateEpisodes();
  episodeDialog.showModal();
  const queue=episodeRows.slice();
  async function inspectNext(){
    while(queue.length&&generation===episodeGeneration){
      const row=queue.shift();
      await inspectEpisode(row);
      row.checking=false;
      if(generation===episodeGeneration)updateEpisodes();
    }
  }
  await Promise.all(Array.from({length:3},inspectNext));
};
el('closeEpisodes').onclick=()=>episodeDialog.close();
episodeDialog.onclose=()=>{++episodeGeneration;episodeRows=[];el('episodeList').replaceChildren()};
el('allEpisodes').onchange=()=>{
  for(const row of episodeRows)if(!row.tick.disabled)row.tick.checked=el('allEpisodes').checked;
  updateEpisodes();
};
async function submitAnalysis({id,revision,scenario,force=false}){
  const response=await fetch('./api/jobs/'+encodeURIComponent(id)+'/dialogue-analysis',
    {...post({revision,scenario,...(force?{force}: {})}),redirect:'manual'});
  const status=await response.json().catch(()=>({}));
  if(!response.ok||!status.scr_analysis)throw new Error(status.detail||'未能提交分析，请刷新后重试');
  return status;
}
async function submitEpisode(row){
  const {task,asset,run}=row;
  let settings=row.settings;
  const active=()=>importRuns.get(task.id)===run&&run.pending;
  if(!active())return;
  paintImport(run,'正在核对本集台本和素材','');
  try{
    const path='projects/'+task.id;
    let state=await web(path+'/processing',{cache:'no-store'});
    if(!active())return;
    if(!settings){
      if(state.ready||checkEpisode(task,state))throw Error('任务已变化，请重新核对');
      const {job}=await web(path+'/open',post({}));
      if(!active())return;
      Object.assign(task,{job,ready:true});
      settings=await web(path+'/timecode',{cache:'no-store'});
      state=await web(path+'/processing',{cache:'no-store'});
      if(!active())return;
      if(state.media||settings.id!==job)throw Error('已关联素材，请重新核对');
    }
    const reason=checkEpisode(task,state);
    if(reason)throw Error(reason);
    if(state.revision!==settings.revision||!!state.media!==!!settings.media_name)throw Error('台本或素材已变化，请重新核对');
    if(asset){
      const form=new FormData();
      form.append('shared_media_id',asset.id);
      form.append('origin',asset.relative?asset.origin:settings.origin);
      form.append('replace_id',settings.id);
      form.append('replace_revision',settings.revision);
      paintImport(run,'正在提交 NAS 素材','取消导入',()=>void cancelSingleImport(run));
      await runSingleImport(run,form);
    }else{
      const status=await submitAnalysis(settings);
      if(active()){
        importRuns.delete(task.id);
        markEpisode(task,status);
      }
    }
  }catch(error){
    if(!active())return;
    run.pending=false;
    paintImport(run,error.message,'重新核对',()=>el('episodes').click());
  }finally{
    if(lookup(task.id)&&!busy)draw();
  }
}
el('submitEpisodes').onclick=async()=>{
  const picked=episodeRows.filter(row=>row.tick.checked&&!row.tick.disabled&&!eligibleEpisode(row.task));
  if(!picked.length)return;
  if(serverQueue){
    const items=picked.map(({task,asset,settings})=>({project:task.id,asset:asset?.id||'',job:settings?.id,revision:settings?.revision}));
    el('submitEpisodes').disabled=true;
    el('episodeHint').textContent='正在提交，请稍候…';
    try{
      const reply=await web('episodes',post({items}));
      const accepted=reply.items.filter(r=>r.state!=='busy');
      if(!accepted.length)throw Error('任务已更新或正在处理，请重新核对');
      const skipped=items.length-accepted.length;
      for(const r of accepted){
        episodeStates.set(r.project,'排队中');
        if(r.state!=='existing')batchActivity.set(r.project,{state:'queued'});
      }
      rememberBatch(accepted);
      void pollActivity();
      if(skipped){
        el('episodeHint').textContent='后台已接收 '+accepted.length+' 集，另 '+skipped+' 集状态变化，请重新核对';
        for(const row of picked)if(accepted.some(r=>r.project===row.task.id)){row.tick.disabled=true;row.tick.checked=false;row.info.textContent='后台已接收'}
        el('submitEpisodes').disabled=true;
        draw();return;
      }
      episodeDialog.close();
      choose(accepted[0].project,project);
      reportTask('后台已接收 '+accepted.length+' 集 · 可离开，处理完成后再回来审校',true);
    }catch(error){el('episodeHint').textContent=error.message;el('submitEpisodes').disabled=false}
    return;
  }
  episodeDialog.close();
  for(const row of picked){
    const {task,asset}=row;
    const run=row.run={task,asset,episode:true,replacement:true,pending:true,waiting:true,retry:{sharedID:asset?.id}};
    importRuns.set(task.id,run);
    paintImport(run,'等待提交后台，请保持此页打开','移出队列',()=>{
      if(importRuns.get(task.id)!==run||!run.waiting)return;
      importRuns.delete(task.id);
      draw();
    });
  }
  rememberBatch(picked.map(row=>({project:row.task.id})));
  choose(picked[0].task.id,project);
  // Separate dispatch lanes so NAS verification never delays an already attached episode.
  async function drain(queue){
    while(queue.length){
      const row=queue.shift();
      row.run.waiting=false;
      await submitEpisode(row);
    }
  }
  for(const remote of [false,true]){
    const queue=picked.filter(row=>!!row.asset===remote);
    void drain(queue);void drain(queue);
  }
};

const reanalyzeConfirm=el('reanalyzeConfirm');
el('reanalyzeTask').onclick=()=>{
  if(!scrSettings||el('reanalyzeTask').disabled||reanalyzeConfirm.open)return;
  el('reanalyzeSummary').textContent=scrSettings.task.name+' · '+el('importScenario').selectedOptions[0].textContent;
  el('forceField').hidden=!scrSettings.can_rematch||scrSettings.scenario==='video';
  el('forceTranscribe').checked=false;
  el('reanalyzeImpact').textContent=scrSettings.scenario==='video'?'生成逐句转写文档并分析角色。已有原声转写和人工修改会保留。':scrSettings.can_rematch?'默认复用已有转写重新匹配。先核对候选稿，再决定是否采用。':'使用当前素材识别原声并匹配台本。';
  reanalyzeConfirm.showModal();
};
el('cancelReanalysis').onclick=()=>reanalyzeConfirm.close();
el('confirmReanalysis').onclick=async()=>{
  if(!reanalyzeConfirm.open)return;
  reanalyzeConfirm.close();
  const button=el('reanalyzeTask');
  if(!scrSettings||button.disabled)return;
  const {id,revision}=scrSettings;
  const scenario=el('importScenario').value;
  button.disabled=el('closeTaskImport').disabled=el('importMaterials').disabled=el('singleStart').disabled=true;
  el('singleFeedback').textContent='正在提交分析…';
  try {
    const result=await submitAnalysis({id,revision,scenario,force:el('forceTranscribe').checked});
    if(result.candidate){singleDialog.close();draw();return}
    el('singleFeedback').textContent='分析已提交，正在打开台本审校…';
    location.assign(editorLink(id));
  } catch(error){
    button.disabled=false;
    el('singleFeedback').textContent=error.message;
  } finally {
    el('closeTaskImport').disabled=el('importMaterials').disabled=el('singleStart').disabled=false;
  }
};

async function submitTimecode() {
  const {path, id, revision} = scrSettings;
  const input = el('singleStart');
  const origin = input.value;
  const save = el('singleSubmit');
  const cancel = el('closeTaskImport');
  save.disabled = cancel.disabled = input.disabled = true;
  try {
    const result = await web(path, {...post({id, revision, origin,...(el('sheetField').hidden?{}:{sheet_zero:el('sheetZero').value,clock_mode:el('clockMode').value})}), method:'PATCH'});
    el('scopeStatus').textContent = '对时设置已保存 · 画面首帧 ' + result.origin;
    singleDialog.close();
  } catch (error) {
    el('singleFeedback').textContent = error.message;
  } finally {
    save.disabled = cancel.disabled = input.disabled = false;
  }
}

el('closeTaskImport').onclick = () => singleDialog.close();
singleDialog.addEventListener('close', () => {
  if (singleDialog.open) return;
  setPlaybackActions(null);
  previewSequence++;
  previewRequest?.abort();
});

for (const button of el('importMaterials').querySelectorAll('[data-pick]')) {
  const id=button.dataset.pick;
  const actions=document.createElement('div'),undo=document.createElement('button');
  actions.className='materialActions';
  undo.type='button';undo.className='undoPick';undo.textContent='撤销';undo.hidden=true;
  undo.setAttribute('aria-label','撤销本次'+el(id).labels[0].textContent+'选择');
  button.before(actions);actions.append(undo,button);
  undo.onclick=()=>{
    el(id).value='';
    if(id==='importMedia'){el('importVideo').value=el('importAudio').value='';clearSharedSelection()}
    if(scrSettings)updateScrSettings();else void updateSingleImport();
  };
  button.onclick = () => el(id).click();
}
// Route a single selection to the existing validation, NAS matching and upload paths.
el('importMedia').onchange=()=>{
  const picker=el('importMedia'),file=picker.files[0];
  if(!file)return;
  picker.value='';
  const ext='.'+file.name.split('.').pop().toLowerCase();
  const target=['importVideo','importAudio'].map(el).find(field=>field.accept.split(',').includes(ext));
  if(!target||!picker.accept.split(',').includes(ext)){
    el('singleFeedback').textContent=singleDialog.dataset.fixedSource==='picture'?'仅可更换同剪辑视频。':'请选择支持的音视频文件。';
    return;
  }
  const transfer=new DataTransfer();
  transfer.items.add(file);
  target.files=transfer.files;
  target.dispatchEvent(new Event('change',{bubbles:true}));
};
for (const id of singleSlots) {
  el(id).onchange = () => {
    const accept=el(id).accept.split(',');
    if(Array.from(el(id).files).some(file=>!accept.some(ext=>file.name.toLowerCase().endsWith(ext)))){
      el(id).value='';
      if(scrSettings) updateScrSettings(); else void updateSingleImport();
      el('singleFeedback').textContent='文件类型不符，请选择'+(id==='importScript'?'文档':'音视频')+'文件。';
      return;
    }
    if (el(id).files.length && id !== 'importScript') clearSharedSelection();
    if(scrSettings && el(id).files.length){
      if(id==='importScript' && el('singleStart').value!==scrSettings.origin){
        el(id).value='';
        updateScrSettings();
        el('singleFeedback').textContent='请先保存或还原起始时间码，再更换台本。';
        return;
      }

    }
    if (id !== 'importScript' && el(id).files.length) el(id === 'importVideo' ? 'importAudio' : 'importVideo').value = '';
    if(id!=='importScript')autoSelectMedia();
    if (scrSettings) updateScrSettings();
    else void updateSingleImport();
  };
}
for (const id of ['importScenario','singleMode','singleOverride','singleRate','singleStart','singleAnalysis']) {
  el(id).onchange = () => {
    if (scrSettings) {
      if(id==='importScenario'){scrSettings.scenarioChosen=true;updateScrSettings()}
      return;
    }
    if (id === 'singleAnalysis') { analysisTouched = true; return; }
    if (id === 'importScenario') analysisTouched = false;
    if (id === 'singleRate' && el(id).value !== '30000/1001') el('singleStart').value = el('singleStart').value.replace(';', ':');
    void updateSingleImport();
  };
}
el('singleRetry').onclick = () => void updateSingleImport();

async function updateSingleImport() {
  el("keepCutRow").hidden=true;
  mediaRoute();
  const sequence = ++previewSequence;
  previewRequest?.abort();
  const files = pickedFiles();
  const [script, video, audio] = files;
  const multiple=el('importScript').files.length>1;
  showBookMedia(multiple && !video && !audio && !sharedAsset);
  if(multiple && (video||audio||sharedAsset)){
    materialRows(singleTask,el('importScenario').value,null);
    el('singleFeedback').textContent='分卷台本使用项目视频，请取消单个素材选择。';
    el('singleSubmit').disabled=true;
    return;
  }
  const hasMedia = !!(video || audio || sharedAsset);
  const scenario = el('importScenario').value;
  const foreign = scenario === 'foreign';
  const fromVideo=scenario==='video';
  const assigned=!!singleTask?.source_available && !script&&!fromVideo;
  el('importScriptRow').hidden=fromVideo&&!script;
  materialRows(singleTask,scenario,null);
  el('importMaterials').disabled=false;
  el('importScenario').required=!assigned;
  el('importScenario').options[0].textContent=assigned?'自动识别（沿用台本设置）':'请选择项目类型';
  el('importScenarioField').hidden=assigned&&!hasMedia;
  el('singleSubmit').textContent=assigned?(hasMedia?'确认分配并分析':'确认并打开台本'):'导入并打开';
  singleSlots.forEach((id, index) => {
    const label = el(id + 'Name');
    const shared = index && sharedAsset?.kind === (index === 1 ? 'video' : 'audio') ? sharedAsset.name : '';
    label.textContent = index===0 && el(id).files.length>1 ? el(id).files.length+' 份文档' : files[index]?.name || shared || '未选择';
    if(index)showAssignedLink(id);
    if(index===0 && assigned)label.textContent=singleTask.assignedScript || singleTask.name+'（任务台本）';
    label.title = label.textContent;
  });
  refreshMediaName();
  const align = !!script && hasMedia;
  if (!align || foreign || semanticDefault !== (align && foreign)) el('singleMode').value = 'auto';
  semanticDefault = align && foreign;
  el('singleMode').options[1].textContent = '按对白辅助定位';
  const retime = el('singleMode').value === 'untimed';
  el('singleSettings').hidden = !scenario || (!script && !hasMedia);
  el('singleModeField').hidden = !align || foreign;
  el('singleModeHint').hidden = !align;
  el('singleModeHint').textContent = foreign
    ? '沿用原台本时码，按原声核对。缺少出点时给出估算区间。'
    : retime ? '先保留已有时码，缺少时码的台词可按对白辅助定位。' : '沿用台本已有时间码。';
  const showAnalysis = hasMedia && !(align && (foreign || retime));
  el('singleAnalysis').disabled = el('singleAnalysisField').hidden = !showAnalysis;
  const inherited = !!singleTask?.time_base;
  el('singleOverrideField').hidden = !hasMedia || inherited;
  const useTimeBase = !hasMedia || inherited || el('singleOverride').checked;
  el('singleRate').disabled = el('singleStart').disabled = el('singleRateField').hidden = el('singleStartField').hidden = !useTimeBase;
  el('singleRetry').hidden = true;
  el('singleSubmit').disabled = true;
  const feedback = el('singleFeedback');
  feedback.textContent = '';
  if(fromVideo){
    el('singleSubmit').textContent='音视频转文档';
    el('singleAnalysis').checked=true;
    el('singleAnalysisField').hidden=true;
    if(script||[audio,video,sharedAsset].filter(Boolean).length>1){
      feedback.textContent='请只保留一份视频、音频或歌曲。';
      return;
    }
  }
  if(assigned){
    el('importMaterialHint').hidden=true;
    el('singleSettings').hidden=true;
    el('singleSubmit').disabled=loadingChoices;
    feedback.textContent=hasMedia?'为当前任务分配素材，保留已分配的台本。':'可直接打开台本，或选择视频、原声进行对本。';
    return;
  }
  if (!scenario || (!script && !hasMedia)) return;
  if (!script) {
    if (!analysisTouched) el('singleAnalysis').checked = true;
    feedback.textContent = sharedAsset || loadingChoices ? '' : '素材可导入';
    el('singleSubmit').disabled = loadingChoices && !!pickedMedia();
    return;
  }
  const form = new FormData();
  form.append('script', script);
  appendBooks(form);
  if(singleTask?.id)form.append('media_project',singleTask.id);
  form.append('mode', el('singleMode').value);
  form.append('rate', el('singleRate').value);
  form.append('origin', el('singleStart').value);
  feedback.textContent = '正在检查台本…';
  previewRequest = new AbortController();
  try {
    const result = await web('import-preview', {method:'POST', body:form, signal:previewRequest.signal});
    if (sequence !== previewSequence) return;
    if (!analysisTouched) el('singleAnalysis').checked = foreign || result.kind !== 'timed';
    feedback.textContent = (result.books?.length ? result.books.join('、')+' · ' : '') + previewSummary(result, !el('singleStart').disabled);
    el('singleSubmit').disabled = loadingChoices && !!pickedMedia();
  } catch (error) {
    if (sequence !== previewSequence) return;
    feedback.textContent = importError(error, true);
    el('singleRetry').hidden = false;
  }
}

function displayRun(run) {
  clearTimeout(statusTimer);
  const suffix=run.clock?' · '+waiting(run.clock,run.estimate):'';
  reportTask(run.message+suffix+(run.pending&&!run.cancelling?' · 请保持此页打开':''),true,run.action,run.handler);
  if(run.clock)statusTimer=setTimeout(()=>displayRun(run),5000);
}
function paintImport(run, message, action, callback, clock, estimate) {
  Object.assign(run,{message,clock,estimate});
  if(action!==undefined)Object.assign(run,{action,handler:callback});
  if(!batch&&selected===run.task.id&&importRuns.get(selected)===run)displayRun(run);
}
function importRoute(form) {
  if(form.has('shared_media_id'))return form.has('script')?'上传台本 · 音视频由服务器直读 NAS':'服务器直读 NAS';
  if(!form.has('media'))return '上传台本';
  return form.has('script')?'从本机上传台本和音视频':'从本机上传音视频';
}
function uploadSingleImport(run, form) {
  return new Promise((resolve, reject) => {
    const xhr = run.xhr = new XMLHttpRequest();
    xhr.open('POST', './api/scr/projects/' + run.task.id + '/import');
    xhr.responseType = 'json';
    const remote=form.has('shared_media_id');
    const started=Date.now();
    let last = -5;
    xhr.upload.onprogress = event => {
      if (!event.lengthComputable || run.cancelling || remote) return;
      const percent = Math.min(99, Math.floor(100 * event.loaded / event.total));
      if (percent >= last + 5) {
        last = percent;
        const elapsed=(Date.now()-started)/1000;
        const eta=elapsed>=2&&percent>=3?elapsed*event.total/event.loaded:undefined;
        paintImport(run, importRoute(form)+' · ' + percent + '%',undefined,null,started,eta);
      }
    };
    xhr.upload.onload = () => {
      if(!run.cancelling&&!run.preparing)paintImport(run,remote?'服务器正在接收 NAS 读取请求':'正在整理素材',undefined,null,Date.now());
    };
    xhr.onload = () => {
      if (xhr.status === 201 && xhr.response?.job) resolve(xhr.response);
      else reject(Object.assign(new Error(xhr.response?.detail || '操作未完成，请重试'), {
        status: xhr.status === 200 ? 401 : xhr.status
      }));
    };
    xhr.onerror = xhr.onabort = () => reject(new Error('素材传输中断'));
    xhr.send(form);
  });
}

function finishSingleImport(run, message, result) {
  if (!run.pending) return;
  run.pending = false;
  run.xhr = null;
  clearTimeout(run.poll);
  if(importRuns.get(run.task.id)!==run)return;
  if (!result) {
    paintImport(run, message, run.replacement ? '重新选择素材' : '重新导入', () => {
      choose(run.task.id, mountedTask(run.task));
      if (run.replacement) void openScrSettings(run.retry);
      else if (writable(lookup(run.task.id))) openSingleImport(lookup(run.task.id), run.retry);
    });
    if(selected===run.task.id)draw();
    return;
  }
  importRuns.delete(run.task.id);
  if(result.analysis||run.analysis)markEpisode(run.task,{scr_analysis:'queued'});
  if (run.autoOpen && ![...importRuns.values()].some(item=>item.pending) && selected === run.task.id && !singleDialog.open) location.assign(editorLink(result.job));
  else {draw();void load({keepImport:true})}
  if (run.replacement && selected===run.task.id) renderProjectReview(selected,true);
}

async function cancelSingleImport(run) {
  if (!run.pending || run.cancelling) return;
  run.cancelling = true;
  paintImport(run, '正在确认取消…', '');
  // The operation creation request may still be in flight.
  if (!run.path) return;
  await sendImportCancellation(run);
}

async function sendImportCancellation(run) {
  try {
    const state = await web(run.path + '/cancel', {method:'POST'});
    if (state.state === 'cancelled') {
      const xhr = run.xhr;
      finishSingleImport(run, '导入已取消');
      xhr?.abort();
    } else if (state.state === 'ready') {
      finishSingleImport(run, '', state.result);
    } else if (state.state === 'failed') {
      finishSingleImport(run, state.detail || '导入失败，请重试');
    } else {
      paintImport(run, '正在保存素材…', '');
    }
  } catch (error) {
    if (!run.pending) return;
    run.cancelling = false;
    paintImport(run, '取消尚未确认 · ' + importError(error, false), '取消导入', () => void cancelSingleImport(run));
  }
}

async function checkTicket(run,remote){
  if(!run.pending||run.cancelling||importRuns.get(run.task.id)!==run)return;
  try{
    const state=await web(run.path,{cache:'no-store'});
    if(!run.pending||run.cancelling||importRuns.get(run.task.id)!==run)return;
    if(state.state==='committing'){
      run.preparing=true;
      paintImport(run,'正在保存素材','',null,run.message==='正在保存素材'?run.clock:Date.now());
      return;
    }
    if(state.state==='preparing'&&!run.preparing){
      run.preparing=true;
      // Only the approved share has a measured verification rate.
      const estimate=remote&&run.asset?.relative?run.asset.size/80000000:undefined;
      paintImport(run,remote?'正在校验 NAS 素材':'正在整理素材',undefined,null,Date.now(),estimate);
    }
  }catch{/* The upload response remains authoritative. */}
  if(run.pending)run.poll=setTimeout(()=>void checkTicket(run,remote),5000);
}
async function runSingleImport(run, form) {
  try {
    const path = 'projects/' + run.task.id + '/imports';
    const ticket = await web(path, {method:'POST'});
    if(importRuns.get(run.task.id)!==run)return;
    run.path = path + '/' + ticket.run;
    if (run.cancelling) {
      await sendImportCancellation(run);
      if (run.pending) finishSingleImport(run, '导入未开始');
      return;
    }
    form.append('run', ticket.run);
    paintImport(run, importRoute(form)+'…',undefined,null,Date.now());
    const heartbeat=setInterval(()=>void web(run.path+'/heartbeat',{method:'POST'}).catch(()=>{}),30000);
    let result;
    run.poll=setTimeout(()=>void checkTicket(run,form.has('shared_media_id')),1200);
    try{result=await uploadSingleImport(run, form)}finally{clearInterval(heartbeat);clearTimeout(run.poll)}
    finishSingleImport(run, '', result);
  } catch (error) {
    if (!run.pending) return;
    if (run.path) {
      try {
        // A lost upload response can race the state change after saving.
        let state = await web(run.path);
        while (run.pending && ['preparing','committing'].includes(state.state)) {
          if (!run.cancelling) paintImport(run, '正在整理素材',undefined,null,run.clock||Date.now());
          await new Promise(resolve => setTimeout(resolve, 1500));
          if (!run.pending) return;
          state = await web(run.path);
        }
        if (state.state === 'ready') { finishSingleImport(run, '', state.result); return; }
        if (state.state === 'cancelled') { finishSingleImport(run, '导入已取消'); return; }
        if (state.state === 'failed') { finishSingleImport(run, state.detail || importError(error, false)); return; }
        if (state.state === 'uploading') {
          state = await web(run.path + '/cancel', {method:'POST'});
          if (state.state === 'ready') { finishSingleImport(run, '', state.result); return; }
          if (state.state !== 'cancelled') { finishSingleImport(run, '导入状态待确认，请刷新任务'); return; }
        }
      } catch {
        finishSingleImport(run, '导入状态待确认，请刷新任务');
        return;
      }
    }
    finishSingleImport(run, run.cancelling ? '导入未开始' : importError(error, false));
  }
}

// The shared script becomes an editable draft only on confirmation. Never
// create a media-only job over it, even when the user picks a local file.
async function assignToScript(task,media,video){
  if(!media&&!sharedAsset){
    singleDialog.close();
    await openTaskScript();
    return;
  }
  const confirm=el('singleSubmit'),cancel=el('closeTaskImport');
  const asset=sharedAsset, scenario=el('importScenario').value;
  const fields=[cancel,confirm,el('importMaterials'),el('importScenario')];
  fields.forEach(control=>control.disabled=true);
  el('singleFeedback').textContent='正在核对任务台本…';
  const path='projects/'+task.id;
  let opened=false;
  try{
    const {job}=await web(path+'/open',post({}));
    opened=true;
    const [settings,state]=await Promise.all(['timecode','processing'].map(route=>web(path+'/'+route,{cache:'no-store'})));
    if(task!==lookup(selected)||!singleDialog.open || settings.id!==job || settings.revision!==1 ||
       state.revision!==settings.revision || state.job!==job || settings.media_name || state.media ||
       checkEpisode({...task,ready:true,job},state))throw Error('任务有变化，请重新核对素材。');
    Object.assign(task,{ready:true,job});
    const origin=asset?.origin||settings.origin;
    const form=new FormData();
    if(asset)form.append('shared_media_id',asset.id);
    else form.append('media',media);
    if(scenario)form.append('replacement_scenario',scenario);
    form.append('origin',origin);
    form.append('replace_id',job);
    form.append('replace_revision',settings.revision);
    startMediaImport(task,form,{replacement:true,autoOpen:false,
      retry:{scenario,file:media,slot:video?'importVideo':'importAudio',origin,sharedID:asset?.id}});
  }catch(error){
    if(opened){
      singleDialog.close();
      await load({keepImport:true});
      el('scopeStatus').textContent='台本已打开，素材未分配。'+error.message;
    }else el('singleFeedback').textContent=error.message;
  }finally{
    fields.forEach(control=>control.disabled=false);
  }
}
el('singleImport').onsubmit = event => {
  event.preventDefault();
  if (el('singleSubmit').disabled) return;
  const upload=pickedMedia();
  if(upload && (loadingChoices||sharedAsset||!confirmUpload([upload])))return;
  const files = pickedFiles();
  const [script, video, audio] = files;
  if (scrSettings) {
    const media = video || audio;
    if (!media && !script && !sharedAsset) {
      void submitTimecode();
      return;
    }
    const {task, id, revision} = scrSettings;
    const origin = el('singleStart').value;
    const form = new FormData();
    const source = sharedAsset ? {shared_media_id:sharedAsset.id} : media ? {media} : {};
    const scenario=scrSettings.scenarioChosen?el('importScenario').value:'';
    if(scenario)source.replacement_scenario=scenario;
    if(!el('keepCutRow').hidden && el('keepCut').checked)source.same_cut='true';
    if(script) source.script=script;
    for (const [field, value] of Object.entries({...source, origin, replace_id:id, replace_revision:revision})) form.append(field,value);
    if(script)appendBooks(form);
    startMediaImport(task, form, {replacement:true, autoOpen:false,
      retry:{scenario,file:script||media,localMedia:script && media,mediaSlot:video?'importVideo':'importAudio',books:Array.from(el('importScript').files), slot:script?'importScript':video ? 'importVideo' : 'importAudio', origin, sharedID:sharedAsset?.id}});
    return;
  }
  if (!singleTask || importRuns.get(singleTask.id)?.pending) return;
  if(singleTask.source_available&&!script&&el('importScenario').value!=='video'){
    void assignToScript(singleTask,video||audio,video);
    return;
  }
  const form = new FormData();
  if (script) {form.append('script', script);appendBooks(form);}
  if (sharedAsset) form.append('shared_media_id', sharedAsset.id);
  if (video || audio) form.append('media', video || audio);
  form.append('scenario', el('importScenario').value);
  form.append('mode', el('singleMode').value);
  form.append('rate', el('singleRate').disabled ? '' : el('singleRate').value);
  form.append('origin', el('singleStart').disabled ? '' : el('singleStart').value);
  const analysis = !!(video || audio || sharedAsset) && (el('importScenario').value === 'video' || el('importScenario').value === 'foreign' && !!script ||
    el('singleMode').value === 'untimed' || (!el('singleAnalysis').disabled && el('singleAnalysis').checked));
  form.append('analysis', String(analysis));
  const settings = Object.fromEntries(['importScenario','singleMode','singleRate','singleStart','singleOverride','singleAnalysis']
    .map(id => [id, el(id).type === 'checkbox' ? el(id).checked : el(id).value]));
  startMediaImport(singleTask, form, {analysis, autoOpen:true, retry:{files,books:Array.from(el('importScript').files),settings,sharedID:sharedAsset?.id}});
};

function startMediaImport(task, form, options) {
  if (importRuns.get(task.id)?.pending) return;
  const run={task,pending:true,asset:sharedAsset,...options};
  importRuns.set(task.id,run);
  paintImport(run, importRoute(form)+'…', '取消导入', () => void cancelSingleImport(run));
  if(singleDialog.open)singleDialog.close();
  draw();
  return runSingleImport(run, form);
}
for (const event of ['pointerdown','keydown']) {
  el('workspace').addEventListener(event, () => {
    for (const run of importRuns.values()) run.autoOpen = false;
  }, {capture:true});
}

async function load({keepImport = false} = {}) {
  try {
    const state = await web('projects');
    if(notifyEmbedded){
      rows=state.projects;
      const task=lookup(wantedTask());
      if(!isTask(task)||!['owner','editor'].includes(task.role)){
        showEmbeddedNotifyError('当前账号无权查看该任务的协作通知。');
        return;
      }
      el('workspace').dataset.account=state.account;
      selected=task.id;
      await showBulletin(null,true);
      return;
    }
    if(el('workspace').dataset.account && el('workspace').dataset.account!==state.account){
      if(episodeDialog.open)episodeDialog.close();
      importRuns.clear();samples.clear();episodeStates.clear();clearTimeout(statusTimer);++statusGeneration;reportTask('');
    }
    if(el('workspace').dataset.account!==state.account)resetSeries();
    rows = state.projects;
    serverQueue=state.server_queue===true;
    independentSupported=state.series_support===true;
    for(const task of rows)if(dispatchActive(task.dispatch))episodeStates.set(task.id,'排队中');
    const fromLink = lookup(wantedTask());
    if (fromLink && isTask(fromLink)) {
      selected = fromLink.id;
      project = mountedTask(fromLink);
    } else if (project && project !== 'direct' && !lookup(project)) {
      project = selected = null;
    }
    el('account').textContent = state.name;
    el('workspace').dataset.account = state.account;
    el('logout').hidden = false;
    el('login').hidden = true;
    el('workspace').hidden = false;
    el('status').textContent = wantedTask() && !fromLink ? '该任务尚未授权或已移除。' : '';
    if (!keepImport) clearImport();
    draw();
    seriesEnabled=!!state.series_support;
    if(seriesEnabled)void pollActivity();
    const panel=new URL(location.href);
    if(panel.searchParams.get('panel')==='material-settings'&&fromLink?.ready){
      panel.searchParams.delete('panel');
      history.replaceState(null,'',panel);
      await openScrSettings();
    }
    const targetPanel=panel.searchParams.get('panel');
    if(['bulletin','notify'].includes(targetPanel)&&fromLink&&!el('projectBoard').open){
      panel.searchParams.delete('panel');
      history.replaceState(null,'',panel);
      void showBulletin(null,targetPanel==='notify');
    }
    const legacy=wantedDelivery();
    if(legacy){
      const link=new URL(location.href);
      link.searchParams.set('task',legacy);link.searchParams.delete('delivery');
      history.replaceState(null,'',link);
      await openTaskReviewExport(legacy);
    }
  } catch (error) {
    if(notifyEmbedded){showEmbeddedNotifyError(error.message);return;}
    if (error.status === 401) {
      statusGeneration++;clearTimeout(statusTimer);
      if(episodeDialog.open)episodeDialog.close();
      importRuns.clear();samples.clear();episodeStates.clear();clearTimeout(statusTimer);++statusGeneration;reportTask('');
      el('status').textContent = '';
      el('login').hidden = false;
      el('workspace').hidden = true;
      el('account').textContent = '';
      resetSeries();delete el('workspace').dataset.account;

      el('taskReviewExportDialog').close();
      el('logout').hidden = true;
    } else el('status').textContent = error.message;
  }
}
if (stageMode) {
  async function login(button, values) {
    button.disabled = true;
    el('loginStatus').textContent = '';
    try { await web('login', post(values)); await load(); }
    catch (error) { el('loginStatus').textContent = error.message; }
    finally { button.disabled = false; }
  }
  el('demo').onclick = () => login(el('demo'), {demo: true});
  el('stageLogin').onsubmit = async event => {
    event.preventDefault();
    await login(event.submitter, Object.fromEntries(new FormData(event.target)));
    event.target.reset();
  };
}
el('logout').onclick = async () => {
  if (!stageMode) { location.assign(portal + '/logout'); return; }
  try {
    await web('logout', post({}));
    rows = [];
    project = selected = null;
    closeBatchDialog();
    batch = false;
    clearImport();
    await load();
  } catch (error) { el('status').textContent = error.message; }
};
el('taskReviewExport').onclick=()=>{if(selected)void openTaskReviewExport(selected);};
const projectActions=el('projectActions'), projectActionsToggle=el('projectActionsToggle'), projectActionsPanel=el('projectActionsPanel');
function showProjectActions(open){
  projectActionsPanel.hidden=!open;
  projectActionsToggle.setAttribute('aria-expanded', String(open));
}
projectActionsToggle.onclick=()=>showProjectActions(projectActionsPanel.hidden);
document.addEventListener('pointerdown',event=>{
  if(!projectActions.contains(event.target))showProjectActions(false);
});
projectActions.addEventListener('focusout',event=>{
  if(!projectActions.contains(event.relatedTarget))showProjectActions(false);
});
projectActions.addEventListener('keydown',event=>{
  if(event.key!=='Escape'||projectActionsPanel.hidden)return;
  event.preventDefault();
  event.stopPropagation();
  showProjectActions(false);
  projectActionsToggle.focus();
});
const projectDeleteDialog=el('projectDeleteDialog');
let deleteTarget=null;
function confirmProjectDeletion(item,isProject){
  if(busy||!item?.can_delete)return;
  deleteTarget=item.id;
  el('projectDeleteTitle').textContent=isProject?'删除项目':'删除任务';
  el('projectDeleteDescription').textContent=isProject
    ? '删除「'+item.name+'」及其下任务？原始素材会保留。'
    : '删除「'+item.name+'」？原始素材会保留。';
  el('projectDeleteError').textContent='';
  showProjectActions(false);
  projectActionsToggle.focus();
  projectDeleteDialog.showModal();
  el('projectDeleteCancel').focus();
}
el('deleteProject').onclick=()=>confirmProjectDeletion(lookup(project),true);
el('deleteTask').onclick=()=>confirmProjectDeletion(lookup(selected),false);
el('projectDeleteCancel').onclick=()=>projectDeleteDialog.close();
projectDeleteDialog.oncancel=event=>{if(busy)event.preventDefault();};
el('projectDeleteConfirm').onclick=async()=>{
  const target=lookup(deleteTarget);
  if(busy||!target?.can_delete)return;
  const cancel=el('projectDeleteCancel'),confirm=el('projectDeleteConfirm');
  setBusy(true);
  cancel.disabled=confirm.disabled=true;
  try{
    const {deleted}=await web('projects/'+target.id+'/delete',post({}));
    const removed=new Set(deleted);
    rows=rows.filter(item=>!removed.has(item.id));
    for(const id of removed)importRuns.delete(id);
    projectDeleteDialog.close();
    if(removed.has(project))choose(null,null);
    else if(removed.has(selected))choose(null,project);
    await load({keepImport:true});
    el('status').textContent='已删除「'+target.name+'」。';
  }catch(error){el('projectDeleteError').textContent=error.message;}
  finally{
    cancel.disabled=confirm.disabled=false;
    setBusy(false);
    draw();
  }
};
el('query').oninput = draw;
for(const kind of ['projects','tasks']){
  el('add'+kind).onclick=()=>{
    const parent=kind==='tasks'?project:null;
    const independent=independentSupported&&kind==='projects';
    const bytes=crypto.getRandomValues(new Uint8Array(16));
    bytes[6]=(bytes[6]&15)|64;bytes[8]=(bytes[8]&63)|128;
    const hex=Array.from(bytes,x=>x.toString(16).padStart(2,'0')).join('');
    const id=[hex.slice(0,8),hex.slice(8,12),hex.slice(12,16),hex.slice(16,20),hex.slice(20)].join('-');
    const dialog=el('newUnit');
    el('unitLabel').textContent=parent?'任务名称':'项目名称';
    el('unitName').placeholder=el('unitLabel').textContent;el('unitName').value='';
    el('unitError').textContent='';
    dialog.querySelector('form').onsubmit=async event=>{
      if(event.submitter?.value==='cancel'){event.preventDefault();dialog.hidden=true;return;}
      event.preventDefault();
      const submit=event.submitter;submit.disabled=true;
      try{
        await web('projects',post({id,parent,name:el('unitName').value.trim(),...(independent?{independent}: {})}));
        dialog.hidden=true;await load({keepImport:true});
        if(lookup(id)){choose(parent?id:null,parent||id);if(!parent)el('batch').click()}
        else el('status').textContent='创建已提交，请刷新项目列表确认。';
      }catch(error){el('unitError').textContent=error.message;el('unitName').focus();}
      finally{submit.disabled=false;}
    };
    const heading=el('add'+kind).closest('h2');
    (heading.closest('.taskHeadingBar')||heading).after(dialog);
    dialog.hidden=false;el('unitName').focus();
  };
}
document.addEventListener('DOMContentLoaded', () => void load(), {once:true});

// The board reads the same project heads as REC. History rows never select a version.
const boardPanel=el('projectBoard'),boardContent=el('boardRows'),boardMessage=el('boardStatus');
let boardRequest=0;
function boardNode(tag,text,cls){
  const node=document.createElement(tag);
  node.textContent=text;
  if(cls)node.className=cls;
  return node;
}
function boardDate(t){
  return t==null?'':new Date(t*1000).toLocaleString('zh-CN',{year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false});
}
// Show registration age, independent of file modification and subsequent notes.
let ageTimer;
function refreshVersionAges(){
  clearTimeout(ageTimer);
  if(!boardPanel.open)return;
  const now=Date.now();
  let delay=60000;
  for(const time of boardContent.querySelectorAll('time.versionAge')){
    const delta=Math.max(0,now-Date.parse(time.dateTime));
    const minutes=Math.floor(delta/60000);
    const value=minutes<1?'刚刚':minutes<60?minutes+' 分钟前':
      minutes<1440?Math.floor(minutes/60)+' 小时前':Math.floor(minutes/1440)+' 天前';
    if(time.textContent!==value)time.textContent=value;
    delay=Math.min(delay,60000-delta%60000);
  }
  if(boardContent.querySelector('time.versionAge'))ageTimer=setTimeout(refreshVersionAges,delay+50);
}
function versionAge(stamp){
  if(!Number.isFinite(stamp)||!Number.isFinite(new Date(stamp*1000).getTime())){
    return boardNode('span','时间未记录','versionAge');
  }
  const time=boardNode('time','','versionAge');
  time.dateTime=new Date(stamp*1000).toISOString();
  time.title='版本登记时间 · '+boardDate(stamp);
  return time;
}
const boardIcons={
  camera:'M2 6.5H8L8.7 4H15.3L16 6.5H22V20H2Z M15.75 13a3.75 3.75 0 1 1-7.5 0 3.75 3.75 0 1 1 7.5 0',
  edit:'M14 5l5 5 M4 20l5-1 12-12-5-5L4 14z',
  folder:'M3 5h7l2 3h9v12H3z',
  inbox:'M3 5h6l2 3h10v12H3z M12 10v7 M9 14l3 3 3-3',
  outbox:'M3 5h6l2 3h10v12H3z M12 17v-7 M9 13l3-3 3 3',
  script:'M6 3h9l4 4v14H5V3h1 M14 3v5h5 M9 12h6 M9 16h5',
  picture:'M3 5h18v14H3z M7 5v14 M17 5v14 M3 10h4 M3 14h4 M17 10h4 M17 14h4',
  audio:'M3 10v4 M7 6v12 M12 3v18 M17 7v10 M21 10v4',
  qc:'M12 3l8 3v6q0 6-8 9-8-3-8-9V6z M8 12l3 3 5-6',
  clock:'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0 M12 6v6l4 2',
  more:'M9 6l6 6-6 6', refresh:'M20 11a8 8 0 1 0-2 7 M20 4v7h-7',
  send:'M3 10l18-7-7 18-3-8z M11 13L21 3', close:'M6 6l12 12 M18 6L6 18',
  archive:'M3 4h18v5H3z M5 9v11h14V9 M10 13h4'
};
function boardIcon(symbol){
  const ns='http://www.w3.org/2000/svg',icon=document.createElementNS(ns,'svg'),line=document.createElementNS(ns,'path');
  for(const [k,v] of Object.entries({viewBox:'0 0 24 24',fill:'none',stroke:'currentColor','stroke-width':'1.8','stroke-linejoin':'round','stroke-linecap':'round','aria-hidden':'true'}))icon.setAttribute(k,v);
  line.setAttribute('d',boardIcons[symbol]);icon.append(line);return icon;
}
for(const [id,key] of [['boardRefresh','refresh'],['boardNotify','send'],['boardClose','close']])el(id).prepend(boardIcon(key));
const checkedBoards=new Map();
el('boardRefresh').onclick=()=>showBulletin();
const channels=[
  {key:'INPUT',label:'客户提供',tone:'rec',icon:'inbox'},
  {key:'internal',label:'内部协作',tone:'mix',icon:'folder'},
  {key:'OUTPUT',label:'团队输出',tone:'scr',icon:'outbox'}
];
function folderItems(data){
  const groups={INPUT:[],OUTPUT:[],internal:[]};
  for(const section of data.sections){
    const active=section.history.find(h=>h.version===section.current);
    if(!active?.folder)continue;
    const [root,...sub]=active.folder.split('/');
    const flow=root==='INPUT'||root==='OUTPUT'?root:'internal';
    groups[flow].push({section,active,folder:sub.join(' / ')||root});
  }
  return groups;
}
// Only registered versions of the same file slot can be selected for the bulletin.
function versionFields(data,changed){
  const rows=el('noteFiles'),collect=[];
  rows.replaceChildren();
  if(!data)return ()=>[];
  for(const {section,active} of Object.values(folderItems(data)).flat()){
    if(!Number.isInteger(section.latest))continue;
    const items=section.history.filter(v=>v.folder&&Number.isInteger(v.version));
    const block=boardNode('div','','noteAsset');
    const title=boardNode('span'),select=boardNode('select'),note=boardNode('textarea');
    select.setAttribute('aria-label',section.label+' 公告版本');
    select.add(new Option('跟随最新 · v'+section.latest,'auto'));
    for(const v of items)select.add(new Option('锁定 v'+v.version+'　'+v.folder+' / '+v.name,String(v.version)));
    select.value=section.pinned?String(section.current):'auto';
    note.maxLength=500;note.rows=1;note.placeholder='添加备注';
    note.setAttribute('aria-label',section.label+' 版本备注');
    const drafts=new Map();
    let selected=active;
    function display(){
      title.textContent=selected.folder+' / '+selected.name;
      note.value=drafts.get(selected.version)??selected.note??'';
      select.title=title.textContent;
    }
    display();
    select.onchange=()=>{
      drafts.set(selected.version,note.value);
      selected=items.find(v=>v.version===(select.value==='auto'?section.latest:Number(select.value)));
      display();changed();
    };
    note.oninput=changed;
    collect.push(()=>{
      const pinned=select.value!=='auto',text=note.value.trim();
      if(pinned===!!section.pinned&&selected.version===section.current&&text===(selected.note||''))return null;
      return {section:section.key,version:selected.version,pinned,pinRevision:section.pinRevision||0,
        latest:section.latest,revision:selected.noteRevision||0,note:text};
    });
    block.append(title,select,note);rows.append(block);
  }
  return ()=>collect.map(read=>read()).filter(Boolean);
}
function noteCell(data,section,active){
  const general=section.key==='_announcement';
  const editable=data.canEdit!==false&&['owner','editor','manager'].includes(lookup(data.project)?.role);
  const field=boardNode(editable?'button':'span',active.note||(editable?'添加备注':'—'),'fileNote'+(active.note?'':' blankNote'));
  if(!editable)return field;
  field.type='button';
  if(general){
    field.className='editAnnouncement';field.textContent='编辑公告';field.title='编辑公告';
  }else{
    field.title=active.note?'编辑版本备注':'添加版本备注';
    field.setAttribute('aria-label',field.title+' '+active.name+' v'+active.version+(active.note?' '+active.note:''));
    field.append(boardIcon('edit'));
  }
  field.onclick=event=>{
    event.preventDefault();
    event.stopPropagation();
    const dialog=el('noteDialog'),input=el('noteText'),message=el('noteMessage');
    const save=el('noteSave'),cancel=el('noteCancel'),epoch=boardRequest;
    el('noteTitle').textContent=general?'编辑公告':'版本备注';
    save.textContent=general?'保存公告':'保存备注';
    input.setAttribute('aria-label',general?'项目说明':'版本备注');
    input.placeholder=general?'填写项目成员需要了解的事项':'这版改了哪里？使用时要注意什么？';
    el('noteFile').textContent=general?taskName(lookup(data.project)):active.folder+'/'+active.name+' · v'+active.version;
    message.textContent=general?'保存后项目成员可见，原文件不变。':'保存在本版公告中，企微卡片预览也会显示。';
    input.value=active.note||'';
    const versions=versionFields(general?data:null,()=>update());
    const update=()=>{save.disabled=input.value.trim()===(active.note||'')&&!versions().length;};
    input.oninput=update;
    update();
    cancel.onclick=()=>dialog.close();
    dialog.oncancel=e=>{if(cancel.disabled)e.preventDefault();};
    save.onclick=async()=>{
      if(epoch!==boardRequest||data.project!==selected)return;
      el('noteFiles').disabled=true;
      input.disabled=save.disabled=cancel.disabled=true;
      message.textContent='正在保存…';
      const body={section:section.key,version:active.version,revision:active.noteRevision||0,note:input.value.trim()};
      try{
        const changes=versions();
        const batch=changes.length>0;
        if(batch&&input.value.trim()!==(active.note||''))changes.unshift(body);
        const updated=await web('projects/'+data.project+'/bulletin/note',post(batch?{changes}:body));
        if(updated?.project!==data.project||!Array.isArray(updated.sections))throw Error('保存结果未确认，请刷新核对');
        dialog.close();
        if(epoch===boardRequest&&selected===data.project&&boardPanel.open){
          const open=[...boardContent.querySelectorAll('details[open]')].map(node=>node.dataset.section);
          const scroll=boardPanel.scrollTop;
          await showBulletin({...updated,working_assets:updated.working_assets??data.working_assets});
          for(const node of boardContent.querySelectorAll('details'))node.open=open.includes(node.dataset.section);
          boardPanel.scrollTop=scroll;
        }
      }catch(error){message.textContent=error.message;}
      finally{el('noteFiles').disabled=false;input.disabled=cancel.disabled=false;update();}
    };
    dialog.showModal();
    input.focus();
  };
  return field;
}
// Render only registered fields; sizing uses the same font and width as the final pass.
// Scaled from the same AppLogo.png as the native workbench title bar.
function workbenchLogo(){
  const logo=new Image();
  logo.className='imMark';
  logo.alt='';
  logo.src='./scr-app-logo.png';
  return logo;
}
async function handoffImage(title,files,supplement=''){
  const logo=workbenchLogo();
  try{await logo.decode();}catch{throw Error('工作台图标加载失败，未复制快照。请刷新后重试。');}
  const canvas=document.createElement('canvas'),ctx=canvas.getContext('2d');
  const ink='#1d3531',muted='#566c68',teal='#166558',summary=files.length>1;
  const reels=[...new Set(files.map(f=>f.reel).filter(Boolean))].sort((a,b)=>a-b);
  if(reels.length&&!/卷|\bR\d+\b/i.test(title))title+=' · '+reels.map(n=>'R'+n).join('、');
  function font(size,weight){ctx.font=weight+' '+size+'px system-ui,sans-serif';}
  function lines(text,width,size,weight){
    font(size,weight);
    const rows=[];
    for(const para of text.split(/\r?\n/)){
      let line='';
      for(const part of para){
        if(line&&ctx.measureText(line+part).width>width){rows.push(line);line='';}
        line+=part;
      }
      rows.push(line);
    }
    return rows;
  }
  function write(text,x,y,color,size,weight=400){
    font(size,weight);ctx.fillStyle=color;ctx.fillText(text,x,y+size);
  }
  function box(x,y,w,h,r,color){
    ctx.fillStyle=color;ctx.beginPath();ctx.roundRect(x,y,w,h,r);ctx.fill();
  }
  function icon(path,x,y,color,scale=1){
    ctx.save();ctx.translate(x,y);ctx.scale(scale,scale);ctx.strokeStyle=color;
    ctx.lineWidth=1.9;ctx.lineJoin=ctx.lineCap='round';ctx.stroke(new Path2D(path));ctx.restore();
  }
  // Match the 356 pt mobile card while keeping a 960 px PNG for the clipboard.
  const width=356,scale=960/width;
  // Shared PNGs use the light appearance, independent of the sender's theme.
  const style=getComputedStyle(boardPanel);
  function divider(y,x=0){ctx.fillStyle='#e0e8e5';ctx.fillRect(x,y,width-2*x,1);}
  function right(text,x,top,color,size,weight=400){
    ctx.textAlign='right';write(text,x,top,color,size,weight);ctx.textAlign='left';
  }
  function paragraph(rows,x,top,leading,color,size,weight){
    for(const line of rows){
      write(line,x,top,color,size,weight);
      top+=leading;
    }
    return top;
  }
  // Measure everything first. A long name or note must not silently disappear from the image.
  function begin(height){
    if(height*scale>15000)throw Error('快照过长，请减少勾选的文件，分批复制。');
    canvas.width=960;canvas.height=Math.ceil(height*scale);ctx.scale(scale,scale);
    ctx.fillStyle='#edf2f3';ctx.fillRect(0,0,width,height+1);
    box(0,0,width,height,13,'white');
    ctx.strokeStyle='#e0e8e5';ctx.lineWidth=1;ctx.stroke();
    ctx.drawImage(logo,18,17,26,26);
  }
  if(summary){
    const heading=lines(title,320,26,500);
    const extra=supplement?lines(supplement,320,19,400):[];
    let y=73+heading.length*35+(extra.length?extra.length*28+12:0);
    const blocks=files.map((f,index)=>{
      const start=y,version='v'+f.version;
      const channel=channels.find(c=>c.key===f.flow);
      const sameFolder=index>0&&files[index-1].folder===f.folder;
      font(16,400);
      const path=sameFolder?[]:lines(f.folder.split('/').join(' / '),264-ctx.measureText(channel.label).width,17,400);
      font(18,400);
      const names=lines(f.name,290-ctx.measureText(version).width,21,600);
      const note=f.note?lines(f.note,300,18,400):[];
      const bar=path.length?12+path.length*24:1;
      y+=bar+12+names.length*29+(note.length?6+note.length*27:0)+19;
      return {channel,start,version,path,names,note,bar,end:y};
    });
    begin(y+55);
    write('TTD 配音工作台',52,19,muted,16,400);
    write('项目公告',182,19,ink,16,400);
    box(254,16,84,28,5,'#fbe7b7');
    write('SCR 台本',261,19,'#74501c',15,400);
    paragraph(heading,title.startsWith('《')?6:18,58,35,ink,26,500);
    paragraph(extra,18,66+heading.length*35,28,ink,19,400);
    // One fill covers the folder and every file under it, including wrapped notes.
    for(let i=0;i<blocks.length;){
      const block=blocks[i++];
      while(i<blocks.length&&!blocks[i].path.length)i++;
      const bg=style.getPropertyValue('--folder-'+block.channel.key+'-fill').trim();
      box(18,block.start,320,blocks[i-1].end-block.start-8,8,bg);
    }
    for(const {channel,start,version,path,names,note,bar} of blocks){
      if(path.length){
        const color=style.getPropertyValue('--folder-'+channel.key).trim();
        icon(boardIcons[channel.icon],28,start+7,color,.84);
        paragraph(path,56,start+5,24,color,17,400);
        right(channel.label,328,start+6,color,16);
      }else divider(start-4,28);
      const top=start+bar+12;
      right(version,328,top+3,'#737d86',18);
      const bottom=paragraph(names,28,top,29,ink,21,600);
      paragraph(note,28,bottom+6,27,'#45525d',18,400);
    }
    divider(y);
    const time=new Date().toLocaleTimeString('zh-CN',{hour:'2-digit',minute:'2-digit',hour12:false});
    write('共 '+files.length+' 份文件',18,y+16,muted,15);
    write('· '+time,117,y+16,muted,15);
    right('查看项目公告',310,y+15,teal,16,400);
    icon(boardIcons.more,317,y+16,teal,.92);
  }else{
    const f=files[0],stamp=f.stamp?boardDate(f.stamp):'';
    const subject=f.subject?.trim();
    const titleText=!f.submitted?'文件已登记':/^第 *[0-9]+ *场补录$/.test(subject)?subject+'已提交':'文件已提交';
    const heading=lines(titleText,320,27,500);
    const project=lines(title,320,20,400);
    const note=[f.note,supplement].filter(Boolean).flatMap(text=>lines(text,320,20,400));
    const fields=[['文件',f.name],['目录',f.folder.split('/').join(' / ')],['版本','v'+f.version]]
      .map(([label,value])=>[label,lines(value,250,19,400)]);
    font(16,400);
    const author=f.author?.trim()?lines(f.author.trim(),stamp?310-ctx.measureText(stamp).width:320,16,400):[];
    const details=78+heading.length*38+3+project.length*29+(note.length?16+note.length*30:0)+18;
    const bottom=details+16+fields.reduce((height,[,value])=>height+value.length*28+10,0)+8;
    begin(bottom+(author.length||stamp?28+Math.max(1,author.length)*24:0));
    write('项目公告',53,15,ink,22,400);
    box(254,16,84,28,5,'#fbe7b7');
    write('SCR 台本',261,19,'#74501c',15,400);
    divider(62,18);
    let y=paragraph(heading,18,78,38,ink,27,500);
    y=paragraph(project,title.startsWith('《')?9:18,y+3,29,muted,20,400);
    paragraph(note,18,y+16,30,'#45525d',20,400);
    divider(details,18);
    y=details+16;
    for(const [label,value] of fields){
      write(label,18,y,muted,19);
      y=paragraph(value,88,y,28,label==='版本'?'#737d86':ink,19,400)+10;
    }
    if(author.length||stamp){
      divider(bottom);
      paragraph(author,18,bottom+14,24,muted,16,400);
      if(stamp)right(stamp,338,bottom+14,muted,16);
    }
  }
  return new Promise((resolve,reject)=>canvas.toBlob(blob=>blob?resolve(blob):reject(Error('生成快照失败，请重试。')),'image/png'));
}

function snapshotButton(data,selection,feedback){
  const button=boardNode('button','','snapshot');
  button.type='button';
  button.title='复制交接快照';
  button.setAttribute('aria-label',button.title);
  button.append(boardIcon('camera'));
  button.append(button.title);
  button.onclick=async e=>{
    e.preventDefault();e.stopPropagation();
    const id=data.project,epoch=boardRequest,task=lookup(id);
    const valid=()=>boardPanel.open&&epoch===boardRequest&&id===selected&&button.isConnected&&!el('boardCard').hidden;
    if(!valid()||!task||task.role==='reader'||boardContent.dataset.copying)return;
    const {files,supplement}=selection();
    if(!files.length)return;
    boardContent.dataset.copying='1';

    feedback.textContent='正在核对…';
    try{
      const image=(async()=>{
        const current=await web('projects/'+id+'/bulletin',{cache:'no-store'});
        if(!valid())throw Error('操作已取消');
        if(current.project!==id||JSON.stringify(data.sections)!==JSON.stringify(current.sections)){
          await showBulletin();
          boardMessage.textContent='公告有更新，请核对后再复制';
          throw Error('公告有更新');
        }
        const result=await handoffImage(taskName(task),files,supplement);
        if(!valid())throw Error('操作已取消');
        return result;
      })();
      // Initiate clipboard access within the click gesture, including on Safari.
      try{
        await navigator.clipboard.write([new ClipboardItem({'image/png':image})]);
        if(valid())feedback.textContent='快照已复制，可粘贴到企微。';
      }catch{
        const blob=await image;
        if(!valid())return;
        const dialog=document.createElement('dialog'),photo=new Image(),close=boardNode('button','关闭');
        dialog.className='snapshotPreview';photo.src=URL.createObjectURL(blob);photo.alt=button.title;
        close.onclick=()=>dialog.close();
        dialog.onclose=()=>{URL.revokeObjectURL(photo.src);dialog.remove();};
        dialog.append(boardNode('p','浏览器未能自动复制，请右键或长按图片复制。'),photo,close);
        boardPanel.append(dialog);dialog.showModal();
        feedback.textContent='请手动复制快照。';
      }
    }catch(error){if(valid())feedback.textContent=error.message;}
    finally{delete boardContent.dataset.copying;}
  };
  return button;
}

let folderMode=true;
// Measure the actual label centres. Notes, history and wrapped names can all change row height.
const folderLayout=new ResizeObserver(entries=>{
  const groups=new Set(entries.map(e=>e.target.closest('.flow')));
  for(const group of groups){
    if(!group?.isConnected)continue;
    const svg=group.querySelector('.folderTree'),rect=group.getBoundingClientRect();
    const icon=group.querySelector('.flowTitle svg').getBoundingClientRect();
    const x=icon.x+icon.width/2-rect.x;
    const labels=Array.from(group.querySelectorAll('summary .item'),el=>el.getBoundingClientRect());
    const mid=box=>box.y+box.height/2-rect.y;
    const trunk=document.createElementNS(svg.namespaceURI,'path');
    let path='M'+x+' '+(icon.bottom-rect.y-2)+' V'+mid(labels.at(-1));
    const dots=labels.map(box=>{
      const dot=document.createElementNS(svg.namespaceURI,'circle'),end=box.x-rect.x-9;
      path+=' M'+x+' '+mid(box)+' H'+end;
      dot.setAttribute('cx',end);dot.setAttribute('cy',mid(box));dot.setAttribute('r',3);
      return dot;
    });
    trunk.setAttribute('d',path);
    svg.replaceChildren(trunk,...dots);
  }
});
function renderBoard(data){
  if(data.project===summaryTask?.id){++summarySequence;fillBoardSummary(data);}
  folderLayout.disconnect();
  boardContent.replaceChildren();
  const switcher=boardNode('div','','modes');
  for(const [title,mode] of [['文件夹',true],['按类型',false]]){
    const button=boardNode('button',title);
    button.setAttribute('aria-pressed',String(mode===folderMode));
    button.onclick=()=>{folderMode=mode;renderBoard(data);boardPanel.scrollTop=0;};
    switcher.append(button);
  }
  const groups=folderItems(data);
  const count=Object.values(groups).reduce((n,rows)=>n+rows.length,0);
  const bar=boardNode('div','','modeBar');
  bar.append(switcher);
  if(data.canEdit===true&&['owner','editor','manager'].includes(lookup(data.project)?.role)){
    bar.append(noteCell(data,{key:'_announcement'},{...data.announcement,version:0}));
  }
  if(folderMode)bar.append(boardNode('span','已登记 '+count+' 项 · 文件只读'));
  boardContent.append(bar);
  if(data.announcement?.note)boardContent.append(boardNode('p',data.announcement.note,'announcementText'));
  const view=boardMediaView(data);
  if(!folderMode){drawVersions(data,view);return;}
  const bySlot=new Map(view.flatMap(({rows})=>rows.map(row=>[row.section.key,row])));
  const folderSlots=new Set(Object.values(groups).flat().map(({section})=>section.key));
  const standalone=view.flatMap(({label,rows})=>label==='其他'?[]:rows
    .filter(row=>!folderSlots.has(row.section.key)&&(row.visible||row.pending))
    .map(row=>({label:row.section.label,row})));
  if(standalone.length){
    const list=boardNode('div','','workingAssets');
    for(const {label,row} of standalone){
      const line=boardNode('div','','latest');
      line.append(boardNode('strong',label));
      appendBoardVersion(line,row);
      list.append(line);
    }
    boardContent.append(list);
  }
  if(!count){
    boardContent.append(boardNode('p','暂无带文件夹信息的素材，已有记录可在「按类型」查看。','emptyFolders'));
    return;
  }
  for(const channel of channels){
    const rows=groups[channel.key];
    if(!rows.length)continue;
    const group=boardNode('section','','flow');
    const title=boardNode('h3','','flowTitle '+channel.tone);
    title.append(boardIcon(channel.icon));
    if(channel.key!=='internal')title.append(boardNode('b',channel.key));
    title.append(boardNode('span',channel.label),boardNode('small',rows.length+' 项'));
    group.append(title);
    const head=boardNode('div','','head');
    for(const text of ['文件夹',rows.some(r=>r.section.pinned)?'公告版本':'当前登记版本','版本备注','登记时间','版本记录'])head.append(boardNode('span',text));
    group.append(head);
    for(const {section,active,folder} of rows){
      const details=document.createElement('details'),summary=document.createElement('summary');
      const item=boardNode('span','','item');
      item.textContent=folder;
      const version=boardNode('span','','latest boardVersion');
      const display=bySlot.get(section.key);
      appendBoardVersion(version,display.visible?display:{...display,visible:active,status:'已登记'});
      details.dataset.section=section.key;
      const note=noteCell(data,section,active);
      const records=boardNode('span',section.history.length+' 条','history');
      records.append(boardIcon('more'));
      summary.append(item,version,note,versionAge(active.stamp),records);
      const trail=boardNode('div','','trail');
      for(const entry of section.history){
        const row=boardNode('div','','past '+(entry===active?'used':''));
        row.append(boardNode('strong',entry===active?(section.pinned?'公告锁定':'当前登记'):'v'+entry.version+'　'+(entry.version===section.latest?'最新登记 · ':'')+entry.name),
          boardNode('small',[entry.folder,entry.author,boardDate(entry.stamp),
            entry===active&&entry.note&&entry.noteAuthor&&entry.noteAuthor+' 备注',
            entry===active&&entry.note&&boardDate(entry.noteStamp)].filter(Boolean).join(' · ')));
        if(entry.note&&entry!==active){
          row.append(boardNode('div',entry.note,'pastNote'),boardNode('small',
            [entry.noteAuthor&&entry.noteAuthor+' 备注',boardDate(entry.noteStamp)].filter(Boolean).join(' · ')));
        }
        trail.append(row);
      }
      details.append(summary,trail);group.append(details);
    }
    const tree=document.createElementNS('http://www.w3.org/2000/svg','svg');
    tree.setAttribute('class','folderTree');
    tree.setAttribute('aria-hidden','true');
    tree.style.fill='var(--folder-'+channel.key+')';
    group.append(tree);
    boardContent.append(group);
    for(const item of group.querySelectorAll('.flowTitle,.head,details,summary,.item'))folderLayout.observe(item);
  }
  refreshVersionAges();
  if(data.sections.some(s=>s.history.length&&!s.history.some(h=>h.version===s.current&&h.folder))){
    boardContent.append(boardNode('p','台本采纳、质检及未关联目录的记录见「按类型」。','flowNote'));
  }
}
function folderMessage(data,name,url){
  const groups=folderItems(data),fields=[],files=[];
  for(const {key,label,tone} of channels){
    for(const {section,active} of groups[key]){
      // Compare within one binding, even if other bindings used intervening revision numbers.
      const prior=section.history.find(h=>h.version<active.version);
      const old=prior&&prior.name!=='已移除'?prior:null;
      const sameContent=old?.fingerprint&&old.fingerprint===active.fingerprint;
      const sameLocation=old&&old.name===active.name&&old.folder===active.folder;
      const current='v'+active.version+'  '+active.name;
      // History stays in the project board. Only the active file and its own note are shared.
      const status=!old?'首次登记':sameContent?(sameLocation?'文件未变':'路径变更'):
        !old.folder||sameLocation&&(!old.fingerprint||!active.fingerprint)?'请核对':'';
      const note=active.note?.trim()||'';
      const info=[active.folder,'当前 '+current,note&&'备注 '+note,status].filter(Boolean);
      fields.push({keyname:label,value:info.join('\n')});
      files.push({heading:label,tone,folder:active.folder,current,note,status,
        submitted:section.submitted!=null&&section.submitted===active.version,
        subject:active.title??section.label?.split(' · ').at(-1),flow:key,
        reel:Number(section.label?.match(/^R([1-9]\d*)\b/)?.[1]),
        name:active.name,version:active.version,author:active.author,stamp:active.stamp});
    }
  }
  if(!fields.length)return bulletinMessage(data,name,url);
  const action='请按当前版本核对文件。';
  const template={card_type:'text_notice',source:{desc:'TTD 配音工作台'},main_title:{title:'项目公告 · '+name,desc:'文件版本核对 · '+files.length+' 项'},
    sub_title_text:action,horizontal_content_list:fields,card_action:{type:1,url:url.href}};
  return {data,template,projectName:name,text:['项目公告',name,...fields.map(f=>f.keyname+'\n'+f.value),action,url.href].join('\n'),files};
}
function drawFileComparison(files){
  const list=boardNode('div','','imFiles');
  for(const file of files){
    const item=boardNode('div','','imFile '+file.tone);
    const heading=boardNode('label','','imFolder');
    heading.append(boardIcon('folder'),boardNode('b',file.folder),boardNode('small',file.heading));
    item.append(heading);
    const line=boardNode('div','','imCurrent');
    line.append(boardNode('span','当前'),boardNode('span',file.current));
    item.append(line);
    const toggle=boardNode('input','','shareToggle');
    toggle.type='checkbox';toggle.checked=true;toggle.setAttribute('aria-label',file.name);
    heading.prepend(toggle);
    const note=boardNode('div','',file.note?'imFileNote':'imBlank');
    const field=boardNode('span',file.note,'shareNote');
    field.contentEditable='plaintext-only';
    field.setAttribute('role','textbox');
    field.setAttribute('aria-label',file.name+' 本次备注');
    note.append(boardNode('b','备注'),field);
    item.append(note);
    if(file.status)item.append(boardNode('span',file.status,'imStatus'));
    list.append(item);
  }
  return list;
}
function mediaGroups(data){
  const groups=new Map(['台本','视频','音频','其他'].map(label=>[label,[]]));
  for(const section of data.sections||[]){
    const active=section.history?.find(v=>v.version===section.current)||section.history?.[0];
    const type=section.key+' '+section.label;
    const file=active?.name||'';
    const local=section.key==='scr'&&data.working_assets?.find(asset=>asset.name===file&&!asset.assigned);
    if(local){groups.get(local.kind==='audio'?'音频':'视频').push(section);continue;}
    const key=/script|subtitle|台本|字幕/i.test(type)||/\.(docx?|txt|srt|xlsx?|ass|vtt)$/i.test(file)?'台本':
      /audio|音轨|音频|原声|对白轨/i.test(type)||/\.(wav|m4a|aiff?|flac|mp3)$/i.test(file)?'音频':
      /video|画面|视频|原片/i.test(type)||/\.(mov|mp4|mxf|mkv|webm)$/i.test(file)?'视频':'其他';
    groups.get(key).push(section);
  }
  return groups;
}
function boardMediaView(data){
  const groups=mediaGroups(data);
  const assets=(data.working_assets||[]).filter(asset=>asset.name);
  const kinds={台本:'script',视频:'video',音频:'audio'};
  const result=[];
  const used=new Set();
  const knownFingerprint=(a,b)=>a?.fingerprint&&b?.fingerprint;
  const sameFile=(a,b)=>a?.name===b?.name&&(!knownFingerprint(a,b)||a.fingerprint===b.fingerprint);
  for(const [label,sections] of groups){
    const kind=kinds[label],working=assets.filter(asset=>asset.kind===kind&&!asset.assigned);
    const rows=sections.map(section=>{
      const current=section.history?.find(item=>item.version===section.current);
      const pending=section.key==='script'&&section.submitted!=null&&section.submitted!==section.current;
      const published=section.key==='script'&&assets.find(asset=>asset.kind==='script'&&asset.assigned);
      const mediaSlot=section.key.includes(':')&&Array.isArray(current?.roles);
      const assigned=Boolean(published||mediaSlot&&current.roles.length&&current.name!=='已移除');
      const official=published||current;
      let workingCopy;
      if(assigned){
        const reel=section.label.match(/^R\d+\b/i)?.[0];
        const compatible=working.filter(asset=>!used.has(asset)&&(!reel||!asset.reel||reel===asset.reel));
        workingCopy=compatible.find(asset=>sameFile(asset,official));
        if(!workingCopy&&(section.key==='script'||kind==='video'&&!section.key.endsWith(':qcVideo')||kind==='audio')&&
            compatible.length===1&&sections.filter(row=>row.history?.some(item=>item.version===row.current&&
              Array.isArray(item.roles)&&item.roles.length&&!row.key.endsWith(':qcVideo'))).length<=1){
          workingCopy=compatible[0];
        }
      }else if(section.key==='script'||section.key==='scr'){
        workingCopy=working.find(asset=>!used.has(asset));
      }
      if(workingCopy)used.add(workingCopy);
      const legacy=current?.name==='已移除'?null:current;
      const fallback=section.key==='scr'&&legacy&&(!data.working_assets||!working.length)?legacy:null;
      const visible=assigned?official:workingCopy||(!mediaSlot?(section.key==='scr'?fallback:legacy):null);
      return {section,current,pending,visible,
        status:assigned?'分配':workingCopy||fallback&&data.working_assets||section.key==='script'&&visible?'使用中':'',
        previous:assigned&&workingCopy&&!sameFile(workingCopy,official)?workingCopy:null};
    });
    for(const item of working.filter(asset=>!used.has(asset))){
      rows.push({section:{key:'working-'+kind+'-'+rows.length,label:item.reel?item.reel+' · '+label:label,history:[]},
        visible:item,status:'使用中'});
    }
    result.push({label,rows});
  }
  return result;
}
function appendBoardVersion(node,row,withNote=false){
  const {visible,status,previous,section,pending}=row;
  if(status)node.append(boardNode('span',status,'chip '+(status==='分配'?'scr':'')));
  if(visible){
    if(visible.version!=null)node.append(boardNode('b',(section.pinned?'锁定 ':'')+'v'+visible.version));
    node.append(boardNode('span',visible.name,'boardVersionName'));
    if(withNote&&visible.note)node.append(boardNode('span',visible.note));
  }else if(!pending)node.append(boardNode('span','暂无素材'));
  if(previous)node.append(boardNode('span','当前使用 · '+previous.name,'workingVersion'));
  if(pending)node.append(boardNode('span','待采纳 v'+section.submitted,'chip qc'));
}
function drawVersions(data,view){
  const script=data.sections.find(item=>item.key==='script');
  const pending=script?.submitted!=null&&script.submitted!==script.current;
  const stale=data.sections.some(item=>item.stale);
  if(pending||stale){
    const note=boardNode('div','','callout');
    note.append(boardIcon('clock'),boardNode('strong',pending?'台本 v'+script.submitted+' 待采纳':'QC 待复核'),
      boardNode('span',pending?'请录音师在 REC 核对改动'+(script.current!=null?'，当前仍使用 v'+script.current:''):'项目已有更新，请质检人员复核。'));
    boardContent.append(note);
  }
  const header=boardNode('div','','head');
  for(const title of ['分项','当前使用','协作岗位','版本记录'])header.append(boardNode('span',title));
  boardContent.append(header);
  for(const {label:groupName,rows} of view){
    if(!rows.length&&groupName==='其他')continue;
    boardContent.append(boardNode('h3',groupName+(rows.length?'':' · 暂无素材'),'mediaGroup'));
    for(const row of rows){
    const {section,current}=row;
    const {key,label,history}=section;
    const kind=key==='script'?'script':key==='qc'?'qc':key==='edition'?'archive':/音轨/.test(label)?'audio':'picture';
    const tone={script:'scr',audio:'mix',picture:'rec',archive:'neutral',qc:'qc'}[kind];
    const details=document.createElement('details'),summary=document.createElement('summary');
    const badge=boardNode('span','','badge '+tone),title=boardNode('span','','item');
    badge.append(boardIcon(kind));title.append(badge,boardNode('span',label));
    const active=boardNode('span','','latest');
    appendBoardVersion(active,row);
    if(section.stale)active.append(boardNode('span','待复核','chip qc'));
    const roles=boardNode('span','','latest');
    const desks=key==='script'?['SCR','REC']:key==='qc'?['QC']:current?.roles||[];
    for(const role of desks)roles.append(boardNode('span',role,'chip '+role.toLowerCase()));
    if(!desks.length)roles.textContent=key==='edition'?'负责人':'—';
    const count=boardNode('span',history.length+' 条','history');count.append(boardIcon('more'));
    summary.append(title,active,roles,count);
    const trail=boardNode('div','','trail');
    for(const item of history){
      const inUse=item.version===section.current;
      const row=boardNode('div','','past '+(inUse?'used':item.name==='待采纳'?'pending':''));
      const meta=[item.author,boardDate(item.stamp),item.origin,item.fingerprint,
        item.adopter&&item.adopter+' 采纳',boardDate(item.adopted_at)];
      row.append(boardNode('strong','v'+item.version+'　'+(inUse?(section.pinned?'公告锁定':'当前使用'):(item.version===section.latest?'最新登记 · ':'')+item.name)),
        boardNode('small',meta.filter(Boolean).join(' · ')));
      trail.append(row);
    }
    if(!history.length)trail.append(boardNode('p','暂无版本记录'));
    if(current?.folder)trail.prepend(noteCell(data,section,current));
    details.append(summary,trail);boardContent.append(details);
    }
  }
}
// Render a read-only IM preview from the same version snapshot. No recipients, NAS paths or script text.
function bulletinMessage(data,name,url){
  const script=data.sections.find(s=>s.key==='script');
  const review=data.sections.find(s=>s.key==='qc');
  const pending=script?.submitted!=null&&script.submitted!==script.current;
  const current=script?.current;
  const source=script?.history.find(row=>row.version===script.submitted);
  const headline=pending?'台本更新':review?.stale?'质检待复核':'项目版本公告';
  const action=pending?'请录音师在 REC 核对改动后采纳。':review?.stale?'请质检人员核对最新台本和素材。':'请按项目公告中的当前版本协作。';
  const fields=[];
  if(current!=null)fields.push(['当前台本','v'+current]);
  if(pending)fields.push(['待采纳','v'+script.submitted]);
  if(!pending&&data.media)fields.push(['项目素材','v'+data.media]);
  if(review?.stale)fields.push(['QC','待复核']);
  const text=['项目公告',name,headline,...fields.map(([label,value])=>label+' '+value),action,url.href].join('\n');
  const template={card_type:'text_notice',source:{desc:'TTD 配音工作台'},main_title:{title:'项目公告 · '+name,desc:headline},
    sub_title_text:action,horizontal_content_list:fields.map(([keyname,value])=>({keyname,value})),
    card_action:{type:1,url:url.href}};
  return {template,text,projectName:name,source:pending?source:null,pending};
}
function drawNotification(card,message,validate,desk=null,fromDesk=false){
  const title=fromDesk?"SCR 台本 · 项目公告":"项目公告";
  const {template,source,pending}=message;
  const box=boardNode('div','','imBox'),body=boardNode('div','','imBody');
  const brand=boardNode('div','','imBrand'),mark=workbenchLogo();
  brand.append(mark,template.source.desc,boardNode('span','SCR 台本','chip scr'));
  if(source?.stamp)brand.append(boardNode('time',boardDate(source.stamp).slice(5)));
  const meta=boardNode('div',template.main_title.desc,'imMeta');
  if(source?.author)meta.append('· '+source.author+'提交');
  if(notifyEmbedded){
    const heading=boardNode('div','','imHeading');
    heading.append(boardNode('div','SCR 台本','imBrand'),
      boardNode('div','台本审校交接','imHeadline'),boardNode('div',message.projectName,'imName'));
    body.append(heading,meta);
  }else body.append(brand,boardNode('div','项目公告','imHeadline'),boardNode('div',message.projectName,'imName'),meta);
  if(message.files){
    body.append(drawFileComparison(message.files));
  }else{
    const compare=boardNode('div','','imCompare');
    for(const row of template.horizontal_content_list){
      const field=boardNode('div','',row.keyname==='当前台本'?'scr':row.keyname==='项目素材'?'rec':'qc');
      field.append(boardNode('small',row.keyname),boardNode('strong',row.value));
      compare.append(field);
    }
    if(pending&&compare.childElementCount===2)compare.append(boardIcon('more'));
    if(compare.childElementCount)body.append(compare);
  }
  const target=boardNode('div','','imTarget');
  if(pending)target.append(boardNode('span','REC','chip rec'));
  target.append(template.sub_title_text);body.append(target);
  const link=boardNode('a','查看项目公告','imAction');link.href=template.card_action.url;link.append(boardIcon('more'));
  if(notifyEmbedded){link.target='_blank';link.rel='noopener';}
  box.append(body,link);
  const notice=boardNode('small','复制后，在企微中选择联系人或群聊。','imNotice');
  notice.setAttribute('role','status');
  const copy=boardNode('button','复制到剪贴板','imCopy');
  let getText=()=>message.text,hasSelection=()=>true;
  if(!message.files){
    const note=boardNode('textarea','','shareExtra');
    note.rows=2;note.placeholder='补充说明（选填）';
    note.setAttribute('aria-label','补充说明');
    target.before(note);
    getText=()=>[title,...message.text.split('\n').slice(1,-1),note.value.trim(),link.href].filter(Boolean).join('\n');
  }
  copy.type='button';
  copy.onclick=async()=>{
    copy.disabled=true;
    try{
      if(!await validate()||card.hidden||!copy.isConnected)return;
      try{
        await navigator.clipboard.writeText(getText());
        notice.textContent='已复制，请在企微粘贴发送。';
      }catch{
        notice.style.whiteSpace='pre-wrap';
        notice.textContent='无法自动复制，请手动复制下方内容。\n'+getText();
      }
    }catch(e){notice.textContent=e.message}
    finally{copy.disabled=!hasSelection()}
  };
  card.replaceChildren(box,notice,copy);
  if(message.files){
    const controls=boardNode('div','','shareControls');
    const all=boardNode('button','全选'),none=boardNode('button','清空');
    controls.append(all,none);
    meta.after(controls);
    const extra=boardNode('textarea','','shareExtra');
    extra.rows=2;extra.placeholder='补充说明（选填）';
    extra.setAttribute('aria-label','补充说明');
    const attach=boardNode('input','','shareToggleDesk');
    attach.type='checkbox';
    if(desk){
      const include=boardNode('label','','shareInclude');
      include.append(attach,'附上本次版本通知');
      target.before(include);
      for(const toggle of body.querySelectorAll('.shareToggle'))toggle.checked=false;
    }
    target.before(extra);
    const items=Array.from(body.querySelectorAll('.imFile'),(row,i)=>({
      row,file:message.files[i],toggle:row.querySelector('.shareToggle'),field:row.querySelector('.shareNote')
    }));
    const selection=()=>({
      files:items.filter(item=>item.toggle.checked).map(({file,field})=>({...file,note:field.innerText.trim()})),
      supplement:[desk&&attach.checked?desk.text.split('\n').slice(2,-1).join('\n'):'',extra.value.trim()].filter(Boolean).join('\n')
    });
    getText=()=>{
      const {files,supplement}=selection();
      const entries=files.map(f=>[f.heading,f.folder,'当前 '+f.current,f.note&&'备注 '+f.note,f.status].filter(Boolean).join('\n'));
      return [title,message.projectName,...entries,supplement,template.sub_title_text,link.href].filter(Boolean).join('\n');
    };
    hasSelection=()=>items.some(item=>item.toggle.checked);
    const snapshot=snapshotButton(message.data,selection,notice);
    const actions=boardNode('div','','shareActions');
    copy.textContent='复制文字';actions.append(copy,snapshot);card.append(actions);
    function update(){
      const count=items.filter(item=>item.toggle.checked).length;
      meta.textContent='已选 '+count+' / '+items.length+' 份文件';
      copy.disabled=snapshot.disabled=!count;
      notice.textContent=count?'只修改本次通知，不改项目备注。':'请至少选择一份文件。';
      for(const {row,toggle,field} of items){
        row.classList.toggle('unshared',!toggle.checked);
        field.contentEditable=toggle.checked?'plaintext-only':'false';
      }
    }
    for(const [button,checked] of [[all,true],[none,false]]){
      button.type='button';button.onclick=()=>{for(const {toggle} of items)toggle.checked=checked;update();};
    }
    body.oninput=event=>{
      if(event.target.classList.contains('shareToggle'))update();
      else if(hasSelection())notice.textContent='只修改本次通知，不改项目备注。';
    };
    update();
  }
  card.hidden=false;
}
function togglePreview(enabled){
  el('boardCard').hidden=!enabled;
  el('boardTitle').textContent=enabled?'通知协作':'项目公告';
  el('boardStatus').hidden=enabled;
  el('boardNotify').replaceChildren(boardIcon(enabled?'more':'send'),enabled?'返回公告':'通知协作者');
  boardPanel.scrollTop=0;
}

let summaryTask=null, summarySequence=0;
function fillBoardSummary(data){
  const box=el('taskBoardSummary');
  box.replaceChildren();
  if(!data.working_assets&&!data.announcement?.note&&!data.sections?.length){
    box.append(boardNode('p','暂无公告内容','muted'));return;
  }
  if(data.announcement?.note)box.append(boardNode('p',data.announcement.note));
  for(const {label,rows} of boardMediaView(data)){
    const files=rows.filter(row=>row.visible||row.pending);
    if(!files.length&&label==='其他')continue;
    const line=boardNode('p','','fileSummary');
    const content=boardNode('span','','summaryVersion');
    line.append(boardNode('span',label),content);
    if(files.length)appendBoardVersion(content,files[0],true);
    else content.textContent='暂无素材';
    if(files.length>1){
      const more=boardNode('button','另有 '+(files.length-1)+' 项');
      more.type='button';more.onclick=()=>{folderMode=false;showBulletin()};
      line.append(more);
    }
    box.append(line);
  }
}
async function updateBoardSummary(task){
  el('taskBoard').hidden=!task;
  el('taskNotify').hidden=!task||!['owner','editor'].includes(task.role);
  if(task===summaryTask)return;
  summaryTask=task;
  const serial=++summarySequence, box=el('taskBoardSummary');
  box.replaceChildren();
  if(!task)return;
  box.append(boardNode('p','正在读取公告…','muted'));
  try{
    const data=await web('projects/'+task.id+'/bulletin',{cache:'no-store'});
    if(serial!==summarySequence)return;
    if(data.project!==task.id)throw Error();
    fillBoardSummary(data);
  }catch{
    if(serial===summarySequence)box.replaceChildren(boardNode('p','公告暂时无法读取，展开重试','muted'));
  }
}
function showEmbeddedNotifyError(text){
  el('boardTitle').textContent='通知协作';
  boardMessage.textContent=text;
  el('boardRefresh').hidden=true;
  el('boardNotify').hidden=true;
  if(!boardPanel.open)boardPanel.showModal();
  window.parent.postMessage('scr-notify-ready',location.origin);
}
async function showBulletin(snapshot=null,direct=false){
  const id=selected,task=lookup(id),epoch=++boardRequest;
  if(!task)return;
  const valid=()=>boardPanel.open&&epoch===boardRequest&&id===selected;
  const check=el('boardCheck'),note=el('checkNote'),context=el('workspace').dataset.account+'|'+id;
  check.disabled=true;note.textContent='';
  boardContent.replaceChildren();
  togglePreview(false);el('boardNotify').hidden=true;
  boardMessage.textContent='正在读取…';
  if(!boardPanel.open)boardPanel.showModal();
  if(notifyEmbedded){
    el('boardTitle').textContent='通知协作';
    window.parent.postMessage('scr-notify-ready',location.origin);
  }
  const api='projects/'+id+'/';
  try{
    const data=snapshot??await web(api+'bulletin',{cache:'no-store'});
    if(!valid())return;
    boardMessage.textContent=taskName(task);

    if(data.project!==id)throw Error('项目已切换，请重新打开公告');
    renderBoard(data);
    const signatureFor=value=>JSON.stringify([value.sections,value.announcement,value.working_assets]);
    const signature=signatureFor(data);
    function showCheck(){
      const done=checkedBoards.get(context)===signature;
      check.disabled=done;check.textContent=done?'已核对':'我已核对';
      note.textContent=done?'仅本窗口已核对，项目版本保持不变。':'核对仅在当前窗口有效，不会切换版本。';
    }
    showCheck();
    check.onclick=async()=>{
      check.disabled=true;
      try{
        const latest=await web(api+'bulletin',{cache:'no-store'});
        if(!valid())return;
        if(latest.project!==id||signature!==signatureFor(latest)){
          await showBulletin();boardMessage.textContent='版本有变化，请核对最新公告';return;
        }
        checkedBoards.set(context,signature);showCheck();
      }catch(e){if(valid()){note.textContent=e.message;check.disabled=false;}}
    };
    const notify=el('boardNotify');
    notify.hidden=!['owner','editor'].includes(task.role);
    notify.disabled=false;
    notify.onclick=async()=>{
      const card=el('boardCard');
      if(!card.hidden){togglePreview(false);return;}
      notify.disabled=true;
      try{
        const current=await web(api+'bulletin',{cache:'no-store'});
        if(!valid())return;
        if(current.project!==id||signature!==signatureFor(current)){await showBulletin();boardMessage.textContent='公告已更新，请重新核对后再通知';return;}
        const url=new URL('./',location.href);
        url.searchParams.set('task',id);url.searchParams.set('panel','bulletin');
        const validate=async()=>{
          const latest=await web(api+'bulletin',{cache:'no-store'});
          if(!valid()||card.hidden)return false;
          if(latest.project===id&&signature===signatureFor(latest))return true;
          await showBulletin();
          boardMessage.textContent='公告已更新，请重新核对后再复制';
          return false;
        };
        const name=taskName(task),files=folderMessage(data,name,url);
        const desk=folderMode&&!direct?null:bulletinMessage(data,name,url);
        const pages=new Map();
        function renderNotice(choosing){
          if(pages.has(choosing)){
            card.replaceChildren(...pages.get(choosing));
            return;
          }
          drawNotification(card,choosing?files:desk,validate,choosing?desk:null,direct);
          if(desk&&files.files){
            const label=choosing?'返回版本通知':'项目公告 · 选择文件';
            const switcher=boardNode('button',label,'shareBoard');
            switcher.type='button';
            switcher.onclick=()=>{
              const draft=card.querySelector('.shareExtra')?.value||'';
              renderNotice(!choosing);
              const note=card.querySelector('.shareExtra');
              if(note)note.value=draft;
              boardPanel.scrollTop=0;
            };
            if(choosing)card.prepend(switcher);
            else card.querySelector('.imTarget').after(switcher);
            pages.set(choosing,Array.from(card.childNodes));
          }
        }
        renderNotice(folderMode&&!direct);
        togglePreview(true);
      }catch(e){if(valid())boardMessage.textContent=e.message;}
      finally{if(valid())notify.disabled=false;}
    };
    if(direct&&!notify.hidden)notify.click();
  }catch(e){if(valid())boardMessage.textContent=e.message;}
}
el('viewBoard').onclick=()=>{folderMode=false;showBulletin()};
el('taskNotify').onclick=()=>showBulletin(null,true);
el('boardClose').onclick=()=>boardPanel.close();
boardPanel.addEventListener('close',()=>{if(notifyEmbedded)window.parent.postMessage('scr-notify-close',location.origin);folderLayout.disconnect();clearTimeout(ageTimer);boardRequest++;folderMode=true;boardContent.replaceChildren();el('boardCard').replaceChildren();});
