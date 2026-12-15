const el = id => document.getElementById(id);
const uuid = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/;
const stageMode = document.body.dataset.workspaceMode !== 'employee';
const portal = stageMode ? 'https://script-ttd-studio' : location.origin;
const linkedEntry = location.pathname === '/scr-workspace/';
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
const rates = [['24000/1001', '23.976'], ['24', '24'], ['25', '25'], ['30000/1001', '29.97'], ['30', '30']];
let rows = [], project = null, selected = null, batch = false, busy = false;
let imports = [];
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
  selected = task;
  project = parent;
  batch = false;
  clearImport();
  const url = new URL(location.href);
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
function noMatches(state){
  return state.scr_analysis==='ready'&&state.segments>0&&state.matched===0&&state.pending>0;
}
function matchSummary(state){
  if(!state.segments)return '未识别到对白，请核对音轨后重试';
  if(noMatches(state))return '已识别 '+state.segments+' 段原声 · 未匹配到台词，请核对片源和项目类型';
  if(Number.isInteger(state.matched)&&state.matched+state.pending>0){
    return '已匹配 '+state.matched+' 句 · 待核对 '+state.pending+' 句';
  }
  return '已识别 '+state.segments+' 段原声';
}
function markEpisode(task,state){
  const label={queued:'排队中',transcribing:'分析中',failed:'分析失败',ready:state.segments&&!state.pending?'已完成':'待核对'}[state.scr_analysis]||'';
  episodeStates.set(task.id,label);
  const marker=el('tasks').querySelector('[data-task="'+CSS.escape(task.id)+'"]');
  if(marker&&!importRuns.has(task.id))marker.textContent=label&&task.id!==selected?' · '+label:'';
}
const samples=new Map();
function duration(seconds) {
  if(seconds<60)return Math.max(1,Math.ceil(seconds))+' 秒';
  return Math.ceil(seconds/60)+' 分钟';
}
function waiting(start, estimate) {
  const elapsed=(Date.now()-start)/1000;
  if(estimate>elapsed+2)return '这一步预计还需 '+duration(estimate-elapsed);
  return elapsed>=10?'已等待 '+duration(elapsed):'正在估算用时';
}
function analysisProgress(state) {
  const phase=state.scr_analysis_phase;
  const name={transcribe:'正在识别对白',translate:'正在翻译原声',match:'正在对照台本',save:'正在保存对照结果'}[phase]||'正在分析对白';
  const match=/(\d+)(?:[–-]\d+)?\s*\/\s*(\d+)\s*([段句])/.exec(state.scr_analysis_message||'');
  const current=Number(match?.[1]||0), total=Number(match?.[2]||0);
  const key=state.job, signature=[state.revision,phase,total].join('/');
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
  return name+progress+' · '+waiting(sample.start,sample.estimate);
}
function taskSummary(state) {
  if(state.scr_analysis!=='transcribing')samples.delete(state.job);
  const count=state.cues ? '台本 '+state.cues+' 条' : '暂无台词';
  if(!state.media)return count+' · 未附分析音视频';
  switch(state.scr_analysis){
    case 'queued': return '已排队，轮到本集后自动识别对白';
    case 'transcribing': return analysisProgress(state);
    case 'failed': return '对白分析失败 · '+(state.scr_analysis_message||'可在审校页重试');
    case 'ready': return matchSummary(state);
    case 'off': return count+' · 未启动对白分析';
    default: return count+' · 暂无分析状态，请在素材管理中核对';
  }
}
// Observe only visible active siblings, at most three requests per tick.
let siblingIndex=0;
setInterval(()=>{
  if(document.hidden||busy||batch||el('workspace').hidden||episodeDialog.open)return;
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
  let activeSince,previousPhase;
  async function check(){
    try{
      const state=await web('projects/'+task.id+'/processing',{cache:'no-store'});
      if(generation!==statusGeneration)return;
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
      const previous={failed:'上次导入失败',cancelled:'上次导入中断或已取消'}[state.state];
      const detail=task.ready ? taskSummary(state) : task.source_available ? '已有中央台本，尚未创建审校稿' :
        task.submitted!=null ? '已有交接记录，请恢复审校稿' : '尚未导入素材，暂无分析任务';
      reportTask(previous ? previous+' · '+detail : detail,!!previous||!task.ready||['queued','transcribing','failed'].includes(state.scr_analysis)||noMatches(state)||(state.media&&!state.segments));
      if(['queued','transcribing'].includes(state.scr_analysis))statusTimer=setTimeout(check,5000);
    }catch{
      if(generation!==statusGeneration)return;
      reportTask('暂时无法核对导入进度，请刷新后再导入',true);
      guardImport(true);
      statusTimer=setTimeout(check,10000);
    }
  }
  await check();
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
    marker.textContent=label&&item.id!==selected?' · '+label:'';
    marker.className='muted';
    button.append(marker);
    return button;
  }) : [empty('暂无获授权的任务')]));
  const task = lookup(selected);
  const importing = [...importRuns.values()].some(run => run.pending);
  el('open').target = importing ? '_blank' : '_self';
  el('episodes').hidden=batch||!project||project==='direct'||children(project).length<2||!children(project).some(item=>(item.ready||item.source_available)&&item.role!=='reader');
  el('episodes').disabled=busy;
  const destinations = tasks.filter(writable);
  el('batch').hidden = !project || (!destinations.length && root?.role !== 'owner') || batch;
  el('batch').disabled = busy;
  el('title').textContent = batch ? '批量导入台本' : task ? taskName(task) : '任务详情';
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
  el('mediaEntry').hidden=batch||!isTask(task)||!writable(task);
  el('mediaEntry').disabled = importRuns.get(task?.id)?.pending || false;
  el('import').hidden = !batch;
  void showTaskProgress(task);
  el('importHelp').textContent = '文件名中的 01、02 对应第一本、第二本。请在导入前核对每份素材所属的任务。';
  if (!batch && submitted != null && !task.ready) el('scopeStatus').textContent = '已有中央交接记录，原审校稿恢复后可继续编辑。';
}

function clearImport() {
  imports = [];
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
function episodeNumber(name) {
  const stem = name.normalize('NFKC').replace(/\.[^.]+$/, '');
  const explicit = stem.match(/(?:第\s*([0-9]{1,2})\s*[本集]|(?:EP|REEL|(?:^|[^a-z])R)[ _-]*(\d{1,2})(?!\d))/i);
  if (explicit) return Number(explicit[1] || explicit[2]);
  const tokens = Array.from(stem.matchAll(/(?:^|[\s_.（(《-])(\d{2})(?=$|[\s_.）)》-]|[^\x00-\x7F])/g));
  return tokens.length === 1 ? Number(tokens[0][1]) : 0;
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
    if (item.sequence === sequence) {item.pendingPreview = null; updateImportButton();}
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
  el('submitImport').disabled = busy || !pending.length || pending.some(waitingForImport);
}
function renderFiles() {
  const root = lookup(project);
  const tasks = project === 'direct' ? rows.filter(item => item.unit_kind && !item.parent_id) : [
    ...(root && !root.has_units ? [root] : []), ...children(project)
  ];
  if (el('files').files.length > 23) {
    clearImport();
    el('scopeStatus').textContent = '每批最多导入 23 份文稿。';
    return;
  }
  imports = Array.from(el('files').files, (file, index) => {
    const box = document.createElement('fieldset');
    box.className = 'file-settings';
    const name = document.createElement('legend');
    name.textContent = file.name;
    const grid = document.createElement('div');
    grid.className = 'settings-grid';
    const rate = document.createElement('select');
    rates.forEach(([value, label]) => rate.add(option(label + ' fps', value)));
    const start = document.createElement('input');
    start.required = true;
    start.maxLength = 11;
    start.pattern = '[0-9]{2}:[0-9]{2}:[0-9]{2}[:;][0-9]{2}';
    const target = document.createElement('select');
    const episode = episodeNumber(file.name);
    const stem = file.name.replace(/\.[^.]+$/, '');
    const taskNameForFile = episode && !/第\s*\d+\s*[集本]/.test(stem) ? '第' + String(episode).padStart(2, '0') + '集 · ' + stem : stem;
    const scenario = document.createElement('select');
    scenario.add(option('中文片配音', 'original'));
    scenario.add(option('外语片译制', 'foreign'));
    function inferScenario(name) { return /译制|翻译|中文配音|外语|dubbed/i.test(name) ? 'foreign' : 'original'; }
    scenario.value = inferScenario(file.name);
    let sceneChosen = false;
    const mode = document.createElement('select');
    mode.add(option('保留台本时间', 'auto'));
    mode.add(option('按原声语义对本', 'untimed'));
    const media = document.createElement('input');
    media.type = 'file';
    media.accept = '.mp4,.m4v,.mov,.webm,.mkv,.avi,.wav,.mp3,.m4a,.flac,.aac,.ogg';
    const mediaFirst=/\.(mp4|mov|mkv|m4v|webm|avi|wav|mp3|aac|ogg|m4a|flac)$/i.test(file.name);
    if(mediaFirst)media.accept='.txt,.doc,.docx,.pdf,.rtf,.odt,.xlsx,.xls,.csv,.srt,.md';
    const analysis = document.createElement('input');
    analysis.type = 'checkbox';
    const override = document.createElement('input');
    override.type = 'checkbox';
    const overrideField = field('手动指定帧率和起点', override, 'checkbox');
    overrideField.hidden = true;
    target.add(option('选择任务', ''));
    tasks.filter(writable).forEach(task => target.add(option(taskName(task), task.id)));
    if (root?.role === 'owner') target.add(option('新建任务 · ' + taskNameForFile, 'new'));
    if (episode) {
      const matches = tasks.filter(task => writable(task) && episodeNumber(task.name) === episode);
      if (matches.length === 1) target.value = matches[0].id;
      else if (!matches.length && root?.role === 'owner') target.value = 'new';
    }
    target.required = true;
    grid.append(field('导入目标', target, 'destination'));
    const reelIndex = episode > 0 && episode <= 23 ? episode - 1 : index;
    defaults(rate, start, lookup(target.value), reelIndex);
    const rateField = field('帧率', rate);
    const startField = field('起始时间码', start);
    const modeField = field('对本方式', mode, 'destination');
    const modeHint = document.createElement('small');
    modeHint.className = 'import-hint';
    modeField.append(modeHint);
    const foreignHint = document.createElement('p');
    foreignHint.className = 'destination import-hint';
    foreignHint.textContent = '沿用原台本时码，按原声核对。缺少出点时给出估算区间。';
    const analysisField = field('识别原声对白', analysis, 'checkbox');
    grid.append(field('项目类型', scenario, 'destination'), field(mediaFirst?'配套台本（可选）':'视频或音频（可选）', media, 'destination'),
      modeField, foreignHint, analysisField, overrideField, rateField, startField);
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
    box.append(name, grid, previewStatus, feedback, result);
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
    const item = {file, nas, taskNameForFile, scenario, mediaFirst, box, target, rate, start, mode, media, analysis, previewStatus,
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
      analysisField.hidden = !selectedMedia || (canAlign && (foreign || mode.value === 'untimed'));
      analysis.disabled = analysisField.hidden;
      overrideField.hidden = !selectedMedia || inheritedBase;
      const useSettings = !selectedMedia || inheritedBase || override.checked;
      rateField.hidden = startField.hidden = !useSettings;
      rate.disabled = start.disabled = !useSettings;
    }
    void sharedForTarget();
    nas.onchange=()=>{
      if(!mediaFirst&&nas.value)media.value='';
      batchRoute(false);
      updateMedia(true);previewImport(item);
    };
    updateMedia(true);
    scenario.onchange = () => { sceneChosen = true; updateMedia(true); previewImport(item); };
    override.onchange = () => updateMedia();
    media.onchange = () => {
      if(!mediaFirst)batchRoute(true);
      if (!sceneChosen) scenario.value = inferScenario(file.name + ' ' + (media.files[0]?.name || ''));
      updateMedia(true);
      previewImport(item);
    };
    analysis.onchange = () => { item.analysisTouched = true; };
    target.onchange = () => {
      void sharedForTarget();
      defaults(rate, start, lookup(target.value), reelIndex);
      updateMedia();
      previewImport(item);
    };
    rate.onchange = () => {
      if (rate.value !== '30000/1001') start.value = start.value.replace(';', ':');
      previewImport(item);
    };
    start.onchange = () => previewImport(item);
    mode.onchange = () => { updateMedia(); previewImport(item); };
    return item;
  });
  el('fileSettings').replaceChildren(...imports.map(item => item.box));
  imports.forEach(previewImport);
  updateImportButton();
}
function setBusy(value) {
  busy = value;
  for (const control of document.querySelectorAll('#projects button,#tasks button,#episodes,#refresh,#logout,#files,#cancelBatch,#openSharedScript')) control.disabled = value;
  for (const item of imports) item.box.disabled = value || item.done;
  updateImportButton();
}

el('openSharedScript').onclick = async () => {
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
el('files').onchange = renderFiles;
el('batch').onclick = () => { batch = true; clearImport(); draw(); };
el('cancelBatch').onclick = () => { batch = false; clearImport(); draw(); };
el('import').onsubmit = async event => {
  event.preventDefault();
  if (busy) return;
  const pending = imports.filter(item => !item.done);
  if (!pending.length || pending.some(waitingForImport)) return;
  const targets = pending.map(item => item.target.value === 'new' ? 'new:' + item.taskNameForFile.normalize('NFKC').toLowerCase() : item.target.value);
  if (targets.includes('') || new Set(targets).size !== targets.length) {
    el('scopeStatus').textContent = '请为每份文稿指定不同的任务。';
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
        form.append('scenario', item.scenario.value);
        if (media||item.nas.value) {
          if(item.nas.value)form.append('shared_media_id',item.nas.value);
          else form.append('media',media);
          form.append('analysis', String(item.scenario.value === 'foreign' && !!script || item.mode.value === 'untimed' || (!item.analysis.disabled && item.analysis.checked)));
        }
        if (target === 'new') {
          form.append('task_name', item.taskNameForFile);
        }
        item.result.textContent=item.nas.value?'服务器正在读取 NAS 素材…':media?'正在上传本机素材…':'正在导入台本…';
        const result = await web('projects/' + (target === 'new' ? project : target) + '/import', {method: 'POST', body: form});
        item.done = true;
        item.result.textContent = '已导入 ';
        const link = document.createElement('a');
        link.textContent = '打开台本';
        link.href = editorLink(result.job);
        item.result.append(link);
      } catch (error) { item.result.textContent = importError(error, false); }
    }
    el('scopeStatus').textContent = '已导入 ' + imports.filter(item => item.done).length + ' / ' + imports.length + ' 份。';
    await load({keepImport: true});
  } finally { setBusy(false); }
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
    : '选择音视频后自动匹配 NAS。异地仅播放可在审校页关联本机文件。';
  hint.hidden=el('importScript').files.length>1;
  el('sharedMediaStatus').hidden=!!sharedAsset;
  el('importMaterialHint').hidden=!!sharedAsset || el('importScript').files.length>1;
}
function clearSharedSelection() {
  sharedAsset = undefined;
  for (const input of el('sharedMediaChoices').querySelectorAll('input')) input.checked = false;
}
function showBookMedia(automatic) {
  for (const id of ['importVideo','importAudio']) el(id).closest('.material-row').hidden=automatic;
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
  sharedChoices=[]; loadingChoices=true; lookupFailed=false;
  mediaRoute();
  clearSharedSelection();
  el('sharedMediaPanel').hidden = false;
  el('refreshPool').disabled = true;
  if(refresh) el('singleSubmit').disabled = true;
  el('sharedMediaStatus').hidden=false;
  el('sharedMediaChoices').replaceChildren();
  const status = el('sharedMediaStatus');
  status.textContent = '正在读取当前任务的素材…';
  try {
    const result = await web('projects/' + task.id + '/shared-media',{cache:'no-store'});
    if (sequence !== sharedRequest || !singleDialog.open || (scrSettings?.task || singleTask)?.id !== task.id) return;
    sharedChoices=result.choices;
    status.textContent = sharedChoices.length ? '勾选一份视频或原声，无需上传。'
      : '当前任务暂无可用音视频。请在配音工作台的项目媒体中绑定素材并开放给 SCR，再刷新。';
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
        (item.available ? '' : '（服务器暂无法读取）');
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
    if(previouslySelected && !sharedAsset) status.textContent='原勾选素材已变化或不可用，请重新选择。';
    if((el('importScript').files.length>1 || scrSettings?.book_count && el('importScript').files.length) && !sharedAsset && !el('importVideo').files.length && !el('importAudio').files.length)showBookMedia(true);
  } catch (error) {
    if (sequence !== sharedRequest || !singleDialog.open) return;
    lookupFailed=true;
    status.textContent = '项目素材库读取失败，请刷新重试。';
  }finally{
    if(sequence===sharedRequest && singleDialog.open && (scrSettings?.task||singleTask)?.id===task.id){
      loadingChoices=false;
      el("refreshPool").disabled=false;
      if(refresh||previouslySelected||pickedMedia()||sharedAsset||el('importScript').files.length){
        autoSelectMedia();
        if(scrSettings)updateScrSettings();
        else void updateSingleImport();
      }else mediaRoute();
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


function setPlaybackActions(task) {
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

function openSingleImport(task, previous) {
  scrSettings = null;
  el('importScript').multiple=true;
  el('reanalyzeTask').hidden=true;
  singleTask = task;
  clearSharedSelection();
  setPlaybackActions(null);
  el('taskImportTitle').textContent = '导入审校素材';
  el('importScenarioField').hidden = el('importScenario').disabled = false;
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
  void updateSingleImport();
  singleDialog.showModal();
  void loadSharedMedia(task, previous?.sharedID);
}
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
    el('taskImportTitle').textContent = '素材管理';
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
    void loadSharedMedia(task, previous?.sharedID);
    el('singleStart').focus();
    el('singleStart').setSelectionRange(0, 2);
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
    label.textContent = !index && books>1 ? books+' 份台本' : !name ? '未选择'
      : (pending ? (shared ? 'NAS · ' : '待更换 · ') : (index && scrSettings.media_share ? scrSettings.media_share+' · ' : '当前 · '))+name;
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
  const dirty=startField.value!==scrSettings.origin;
  const changeMode=el('importScenario').value!==scrSettings.scenario;
  el('importScenarioField').hidden=!replacing&&!scrSettings.media_name;
  el('importScenario').disabled=processing||el('importScenarioField').hidden;
  el('singleRate').value=native ? sharedAsset.rate : scrSettings.rate;
  const retry=el('reanalyzeTask');
  retry.disabled=processing || replacing || dirty || !scrSettings.media_name;
  retry.title=processing?'正在分析':!scrSettings.media_name?'请先添加视频或音频':dirty||replacing?'请先保存修改':'使用当前台本和原声，保留人工修改';
  el('singleStart').disabled=processing || !!files[0] || !!native;
  el('timecodeHint').hidden = false;
  el('timecodeHint').textContent = replacing
    ? '更换后会按新素材重新识别和对本。系统保留旧素材和旧审校稿作为备份。'
    : scrSettings.script_clock?'填写视频第一帧对应的原文时间码。原文不变，早于首帧的台词无对应画面。'
    : '仅修改首帧时，台词在画面中的位置保持一致。';
  el('singleFeedback').textContent = '';
  el('singleSubmit').textContent = replacing ? '更换并分析' : '保存设置';
  if(files[0]){
    el('timecodeHint').textContent='原稿和人工修改会备份。新台本将作为新工作稿，不继承旧稿校对结果。';
    el('singleSubmit').textContent=(pickedMedia()||sharedAsset)?'更换台本和媒体并分析':scrSettings.media_name?'更换台本并分析':'更换台本';
  }
  el('singleSubmit').disabled = processing || (loadingChoices && !!pickedMedia()) || (!replacing && !dirty);
  if(!replacing&&changeMode&&scrSettings.media_name){
    el('timecodeHint').textContent=dirty?'请先保存首帧，再重新分析。':'点击「重新分析任务」按所选类型匹配，保留人工修改。';
  }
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
el('singleStart').oninput = () => {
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
  el('episodeHint').textContent=episodeRows.some(row=>row.checking)?'正在核对各集素材…':
    available.length?'请核对每集片源。提交期间请保留此页，后台接收后可关闭。':'当前没有可提交的任务，请查看各集状态。';
  const submit=el('submitEpisodes');
  submit.disabled=!count;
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
        (settings.scenario==='foreign'?'外语片译制':'中文片配音')+' · '+settings.media_name;
      tick.disabled=false;
    }else{
      const {choices}=await web(path+'/shared-media',{cache:'no-store'});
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
      if(usable.length===1)select.selectedIndex=1;
      select.onchange();
      if(usable.length>1)box.insertBefore(select,info);
    }
  }catch(error){episodeStatus(row,'核对失败 · '+error.message)}
}
el('episodes').onclick=async()=>{
  if(busy||episodeDialog.open)return;
  const generation=++episodeGeneration;
  const tasks=children(project).sort(byTaskTime);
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
async function submitAnalysis({id,revision,scenario}){
  const response=await fetch('./api/jobs/'+encodeURIComponent(id)+'/dialogue-analysis',
    {...post({revision,scenario}),redirect:'manual'});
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
el('submitEpisodes').onclick=()=>{
  const picked=episodeRows.filter(row=>row.tick.checked&&!row.tick.disabled&&!eligibleEpisode(row.task));
  if(!picked.length)return;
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
    await submitAnalysis({id,revision,scenario});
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
    const result = await web(path, {...post({id, revision, origin}), method:'PATCH'});
    el('scopeStatus').textContent = '起始时间码已保存 · ' + result.origin;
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
  button.onclick = () => el(button.dataset.pick).click();
}
for (const id of singleSlots) {
  el(id).onchange = () => {
    const accept=el(id).accept.split(',');
    if(Array.from(el(id).files).some(file=>!accept.some(ext=>file.name.toLowerCase().endsWith(ext)))){
      el(id).value='';
      if(scrSettings) updateScrSettings(); else void updateSingleImport();
      el('singleFeedback').textContent='文件类型不符，请选择'+el(id).labels[0].textContent+'文件。';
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
  mediaRoute();
  const sequence = ++previewSequence;
  previewRequest?.abort();
  const files = pickedFiles();
  const [script, video, audio] = files;
  const multiple=el('importScript').files.length>1;
  showBookMedia(multiple && !video && !audio && !sharedAsset);
  if(multiple && (video||audio||sharedAsset)){
    el('singleFeedback').textContent='分卷台本使用项目视频，请取消单个素材选择。';
    el('singleSubmit').disabled=true;
    return;
  }
  const hasMedia = !!(video || audio || sharedAsset);
  const scenario = el('importScenario').value;
  const foreign = scenario === 'foreign';
  el('importMaterials').disabled = !scenario;
  singleSlots.forEach((id, index) => {
    const label = el(id + 'Name');
    const shared = index && sharedAsset?.kind === (index === 1 ? 'video' : 'audio') ? sharedAsset.name : '';
    label.textContent = index===0 && el(id).files.length>1 ? el(id).files.length+' 份台本' : files[index]?.name || shared || '未选择';
    label.title = files[index]?.name || shared;
  });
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
  reportTask(run.message+suffix,true,run.action,run.handler);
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
      paintImport(run,'正在保存素材','',null,Date.now());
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
    paintImport(run, importRoute(form)+'…');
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
    if(script) source.script=script;
    for (const [field, value] of Object.entries({...source, origin, replace_id:id, replace_revision:revision})) form.append(field,value);
    if(script)appendBooks(form);
    startMediaImport(task, form, {replacement:true, autoOpen:false,
      retry:{scenario,file:script||media,localMedia:script && media,mediaSlot:video?'importVideo':'importAudio',books:Array.from(el('importScript').files), slot:script?'importScript':video ? 'importVideo' : 'importAudio', origin, sharedID:sharedAsset?.id}});
    return;
  }
  if (!singleTask || importRuns.get(singleTask.id)?.pending) return;
  const form = new FormData();
  if (script) {form.append('script', script);appendBooks(form);}
  if (sharedAsset) form.append('shared_media_id', sharedAsset.id);
  if (video || audio) form.append('media', video || audio);
  form.append('scenario', el('importScenario').value);
  form.append('mode', el('singleMode').value);
  form.append('rate', el('singleRate').disabled ? '' : el('singleRate').value);
  form.append('origin', el('singleStart').disabled ? '' : el('singleStart').value);
  const analysis = !!(video || audio || sharedAsset) && (el('importScenario').value === 'foreign' && !!script ||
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
    if(el('workspace').dataset.account && el('workspace').dataset.account!==state.account){
      if(episodeDialog.open)episodeDialog.close();
      importRuns.clear();samples.clear();episodeStates.clear();clearTimeout(statusTimer);++statusGeneration;reportTask('');
    }
    rows = state.projects;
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
    const panel=new URL(location.href);
    if(panel.searchParams.get('panel')==='material-settings'&&fromLink?.ready){
      panel.searchParams.delete('panel');
      history.replaceState(null,'',panel);
      await openScrSettings();
    }
    const legacy=wantedDelivery();
    if(legacy){
      const link=new URL(location.href);
      link.searchParams.set('task',legacy);link.searchParams.delete('delivery');
      history.replaceState(null,'',link);
      await openTaskReviewExport(legacy);
    }
  } catch (error) {
    if (error.status === 401) {
      statusGeneration++;clearTimeout(statusTimer);
      if(episodeDialog.open)episodeDialog.close();
      importRuns.clear();samples.clear();episodeStates.clear();clearTimeout(statusTimer);++statusGeneration;reportTask('');
      el('status').textContent = '';
      el('login').hidden = false;
      el('workspace').hidden = true;
      el('account').textContent = '';
      delete el('workspace').dataset.account;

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
    batch = false;
    clearImport();
    await load();
  } catch (error) { el('status').textContent = error.message; }
};
el('taskReviewExport').onclick=()=>{if(selected)void openTaskReviewExport(selected);};
el('refresh').onclick = async () => {
  for(const [id,run] of importRuns)if(!run.pending)importRuns.delete(id);
  await load({keepImport: true});
  if (!batch&&isTask(lookup(selected))) renderProjectReview(selected,true);
};
el('query').oninput = draw;
for(const kind of ['projects','tasks']){
  el('add'+kind).onclick=()=>{
    const parent=kind==='tasks'?project:null;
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
        await web('projects',post({id,parent,name:el('unitName').value.trim()}));
        dialog.hidden=true;await load({keepImport:true});
        if(lookup(id))choose(id,parent||id);
        else el('status').textContent='创建已提交，请刷新项目列表确认。';
      }catch(error){el('unitError').textContent=error.message;el('unitName').focus();}
      finally{submit.disabled=false;}
    };
    el('add'+kind).closest('h2').after(dialog);dialog.hidden=false;el('unitName').focus();
  };
}
document.addEventListener('DOMContentLoaded', () => void load(), {once:true});
