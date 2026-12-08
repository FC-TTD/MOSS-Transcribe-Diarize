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
const isTask = item => item && (item.unit_kind || !item.has_units || item.job || item.submitted != null);
const writable = item => item && item.role !== 'reader' && !item.ready && item.submitted == null;
const mountedTask = item => item.parent_id || (item.unit_kind ? 'direct' : item.id);
const rates = [['24000/1001', '23.976'], ['24', '24'], ['25', '25'], ['30000/1001', '29.97'], ['30', '30']];
let rows = [], project = null, selected = null, batch = false, busy = false;
let imports = [];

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
function draw() {
  const filter = el('query').value.trim().toLocaleLowerCase();
  const matches = item => item.name.toLocaleLowerCase().includes(filter);
  const roots = rows.filter(item => !item.unit_kind && (matches(item) || children(item.id).some(matches)));
  const loose = rows.filter(item => item.unit_kind && !item.parent_id && matches(item));
  const choices = roots.map(item => itemButton((item.role!=='owner'?'[分配] ':'')+item.name, item.id === project, () => {
    const tasks = children(item.id);
    const only = tasks.length === 1 ? tasks[0].id : tasks.length ? null : isTask(item) ? item.id : null;
    choose(only, item.id);
  }));
  if (loose.length) choices.push(itemButton('直接分配的任务', project === 'direct', () => choose(loose.length === 1 ? loose[0].id : null, 'direct')));
  el('projects').replaceChildren(...(choices.length ? choices : [empty(filter ? '没有匹配的项目或任务' : '暂无获授权的项目')]));
  const root = lookup(project);
  const tasks = project === 'direct' ? loose : [...(root && isTask(root) ? [root] : []), ...children(project)];
  const entries = tasks.filter(item => !filter || matches(item) || (root && matches(root)));
  el('tasks').replaceChildren(...(entries.length ? entries.map(item => itemButton(taskName(item), !batch && item.id === selected, () => choose(item.id, project))) : [empty('暂无获授权的任务')]));
  const task = lookup(selected);
  const destinations = tasks.filter(writable);
  el('batch').hidden = !project || (!destinations.length && root?.role !== 'owner') || batch;
  el('batch').disabled = busy;
  el('title').textContent = batch ? '批量导入台本' : task ? taskName(task) : '任务详情';
  el('permission').textContent = batch ? (root?.name || '直接分配的任务') : task ? (task.role === 'reader' ? '仅查看' : '可编辑') : '请从任务栏选择任务。';
  const {submitted, adopted} = task || {};
  el('delivery').textContent = !batch && submitted != null ?
    (adopted === submitted ? 'REC 已接收 · v' + adopted : '等待 REC 接收 · v' + submitted) : '';
  el('open').hidden = batch || !task?.ready;
  renderProjectReview(!batch&&isTask(task)?task.id:null);
  el('addtasks').disabled=busy||root?.role!=='owner';
  if (task?.ready) {
    el('open').href = editorLink(task.job);
    el('open').textContent = task.role === 'reader' ? '查看台本' : '开始审校';
  }
  el('mediaEntry').hidden=batch||!isTask(task)||!writable(task);
  el('import').hidden=!batch&&!el('taskImportDialog').open;
  el('files').multiple = batch;
  el('cancelBatch').hidden = !batch;
  el('submitImport').textContent = batch ? '确认批量导入' : '导入并打开';
  el('importHelp').textContent = batch ? '文件名中的 01、02 对应第一本、第二本。请在导入前核对每份素材所属的任务。' : '沿用已有任务的录音帧率。空白任务默认 25 fps、01:00:00:00，可手动调整。';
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
  const explicit = stem.match(/(?:第\s*([0-9]{1,2})\s*[本集]|(?:EP|REEL)[ _-]*(\d{1,2})(?!\d))/i);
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
async function previewImport(item) {
  const sequence = ++item.sequence;
  item.previewError.textContent = '';
  item.retryPreview.hidden = true;
  if(item.mediaFirst&&!item.media.files.length){
    item.preview.replaceChildren();item.previewStatus.parentElement.hidden=true;item.previewStatus.textContent='媒体已就绪';item.valid=true;
    if(!item.analysisTouched)item.analysis.checked=true;
    updateImportButton();return;
  }
  const form = new FormData();
  for (const [key, value] of Object.entries({
    script: item.mediaFirst?item.media.files[0]:item.file, mode: item.mode.value, rate: item.rate.value, origin: item.start.value
  })) form.append(key, value);
  item.previewStatus.parentElement.hidden = true;
  item.previewError.textContent = '正在检查台本…';
  item.preview.replaceChildren();
  item.valid = false;
  updateImportButton();
  try {
    const result = await web('import-preview', {method:'POST', body:form});
    if (item.sequence !== sequence) return;
    const kinds = {timed:'有时间码台本', mixed:'混排台本', untimed:'无时间码剧本'};
    item.previewStatus.textContent = kinds[result.kind] + ' · ' + result.total + ' 条对白';
    if (!item.analysisTouched) item.analysis.checked = item.scenario.value === 'foreign' || result.kind !== 'timed';
    for (const row of result.rows) {
      const entry = document.createElement('li');
      const context = document.createElement('strong');
      context.textContent = [row.scene, row.role, [row.source_in,row.source_out].filter(Boolean).join(' – ')].filter(Boolean).join(' · ');
      const spoken = document.createElement('span');
      spoken.textContent = row.text || '待补台词';
      const issue = document.createElement('small');
      issue.textContent = row.issue;
      entry.append(context, spoken, issue);
      item.preview.append(entry);
    }
    item.valid = true;
    item.previewError.textContent = '';
    item.previewStatus.parentElement.hidden = false;
  } catch (error) {
    if (item.sequence === sequence) {
      item.previewError.textContent = importError(error, true);
      item.retryPreview.hidden = false;
    }
  } finally {
    if (item.sequence === sequence) updateImportButton();
  }
}
function updateImportButton() {
  const pending = imports.filter(item => !item.done);
  el('submitImport').disabled = busy || !pending.length || pending.some(item => !item.valid);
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
    name.textContent = batch?file.name:'素材设置';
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
    if (batch) {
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
    } else target.add(option('', selected));
    defaults(rate, start, lookup(target.value), batch && episode > 0 && episode <= 23 ? episode - 1 : index);
    const rateField = field('帧率', rate);
    const startField = field('起始时间码', start);
    const modeField = field('对本方式', mode, 'destination');
    const modeHint = document.createElement('small');
    modeHint.className = 'import-hint';
    modeField.append(modeHint);
    const analysisField = field('识别原声对白', analysis, 'checkbox');
    grid.append(field('项目类型', scenario, 'destination'), field(mediaFirst?'配套台本（可选）':'原片视频或原声音频（可选）', media, 'destination'),
      modeField, analysisField, overrideField, rateField, startField);
    const result = document.createElement('output');
    const details = document.createElement('details');
    const previewStatus = document.createElement('summary');
    const preview = document.createElement('ol');
    preview.className = 'import-preview';
    details.open = !batch&&!mediaFirst;
    details.append(previewStatus, preview);
    const feedback = document.createElement('div');
    feedback.className = 'import-feedback';
    const previewError = document.createElement('p');
    previewError.setAttribute('role', 'status');
    const retryPreview = document.createElement('button');
    retryPreview.type = 'button';
    retryPreview.textContent = '重试台本预检';
    retryPreview.hidden = true;
    feedback.append(previewError, retryPreview);
    box.append(name, grid, details, feedback, result);
    const item = {file, taskNameForFile, scenario, mediaFirst, box, target, rate, start, mode, media, analysis, override, previewStatus, preview,
      previewError, retryPreview, result, sequence:0, valid:false, done:false, analysisTouched:false};
    retryPreview.onclick = () => previewImport(item);
    function updateMedia(resetMode = false) {
      const selectedMedia = mediaFirst || !!media.files.length;
      const canAlign = selectedMedia && (!mediaFirst || !!media.files.length);
      const foreign = scenario.value === 'foreign';
      const inheritedBase = !!lookup(target.value)?.time_base;
      modeField.hidden = !canAlign;
      if (!canAlign || resetMode) mode.value = canAlign && foreign ? 'untimed' : 'auto';
      mode.options[1].textContent = foreign ? '按原声语义对本' : '按对白重新定位';
      modeHint.textContent = mode.value === 'untimed'
        ? foreign
          ? 'MOSS 转写原声后，按语义匹配台本原句，时间作为导演核对的建议。'
          : '识别原声对白，用实际对白的时间辅助定位台词。'
        : '沿用台本已有时间码。';
      analysisField.hidden = !selectedMedia || (canAlign && (foreign || mode.value === 'untimed'));
      analysis.disabled = analysisField.hidden;
      overrideField.hidden = !selectedMedia || inheritedBase;
      const useSettings = !selectedMedia || inheritedBase || override.checked;
      rateField.hidden = startField.hidden = !useSettings;
      rate.disabled = start.disabled = !useSettings;
    }
    updateMedia(true);
    scenario.onchange = () => { sceneChosen = true; updateMedia(true); previewImport(item); };
    override.onchange = () => updateMedia();
    media.onchange = () => {
      if (!sceneChosen) scenario.value = inferScenario(file.name + ' ' + (media.files[0]?.name || ''));
      updateMedia(true);
      previewImport(item);
    };
    analysis.onchange = () => { item.analysisTouched = true; };
    target.onchange = () => {
      defaults(rate, start, lookup(target.value), batch && episode > 0 && episode <= 23 ? episode - 1 : index);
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
  for (const control of document.querySelectorAll('#projects button,#tasks button,#refresh,#logout,#files,#cancelBatch')) control.disabled = value;
  for (const item of imports) item.box.disabled = value || item.done;
  updateImportButton();
}
const taskImportDialog=el('taskImportDialog');
el('mediaEntry').onclick=()=>{
  const task=lookup(selected);
  if(writable(task)&&isTask(task)){
    el('taskImportFields').append(el('import'),el('scopeStatus'));
    el('import').hidden=false;
    taskImportDialog.showModal();
  }
};
el('closeTaskImport').onclick=()=>{if(!busy)taskImportDialog.close();};
taskImportDialog.addEventListener('cancel',e=>{if(busy)e.preventDefault();});
taskImportDialog.addEventListener('close',()=>{
  el('importHome').append(el('import'));
  el('importHome').after(el('scopeStatus'));
  clearImport();draw();
});
el('files').onchange = renderFiles;
el('batch').onclick = () => { batch = true; clearImport(); draw(); };
el('cancelBatch').onclick = () => { batch = false; clearImport(); draw(); };
el('import').onsubmit = async event => {
  event.preventDefault();
  if (busy) return;
  const pending = imports.filter(item => !item.done);
  if (!pending.length || pending.some(item => !item.valid)) return;
  const targets = pending.map(item => item.target.value === 'new' ? 'new:' + item.taskNameForFile.normalize('NFKC').toLowerCase() : item.target.value);
  if (targets.includes('') || new Set(targets).size !== targets.length) {
    el('scopeStatus').textContent = '请为每份文稿指定不同的任务。';
    return;
  }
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
        if (media) {
          form.append('media',media);
          form.append('analysis', String(item.mode.value === 'untimed' || (!item.analysis.disabled && item.analysis.checked)));
        }
        if (target === 'new') {
          form.append('task_name', item.taskNameForFile);
        }
        const result = await web('projects/' + (target === 'new' ? project : target) + '/import', {method: 'POST', body: form});
        item.done = true;
        if (!batch) { location.assign(editorLink(result.job)); return; }
        item.result.textContent = '已导入 ';
        const link = document.createElement('a');
        link.textContent = '打开台本';
        link.href = editorLink(result.job);
        item.result.append(link);
      } catch (error) { item.result.textContent = importError(error, false); }
    }
    el('scopeStatus').textContent = '已导入 ' + imports.filter(item => item.done).length + ' / ' + imports.length + ' 份。';
    if (batch) await load({keepImport: true});
  } finally { setBusy(false); }
};

async function load({keepImport = false} = {}) {
  try {
    const state = await web('projects');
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
    const legacy=wantedDelivery();
    if(legacy){
      const link=new URL(location.href);
      link.searchParams.set('task',legacy);link.searchParams.delete('delivery');
      history.replaceState(null,'',link);
      await openTaskReviewExport(legacy);
    }
  } catch (error) {
    if (error.status === 401) {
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
    dialog.querySelector('form').onsubmit=async event=>{
      if(event.submitter?.value==='cancel'){event.preventDefault();dialog.hidden=true;return;}
      event.preventDefault();
      const submit=event.submitter;submit.disabled=true;
      try{
        await web('projects',post({id,parent,name:el('unitName').value.trim()}));
        dialog.hidden=true;await load();choose(id,parent||id);
      }catch(error){dialog.hidden=true;el('status').textContent=error.message;}
      finally{submit.disabled=false;}
    };
    el('add'+kind).closest('h2').after(dialog);dialog.hidden=false;el('unitName').focus();
  };
}
load();
