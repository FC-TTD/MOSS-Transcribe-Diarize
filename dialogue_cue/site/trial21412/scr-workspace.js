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
  el('tasks').replaceChildren(...(entries.length ? entries.map(item => itemButton(taskName(item), !batch && item.id === selected, () => choose(item.id, project))) : [empty('暂无获授权的任务')]));
  const task = lookup(selected);
  const importing = [...importRuns.values()].some(run => run.pending);
  el('open').target = importing ? '_blank' : '_self';
  for (const run of importRuns.values()) {
    if (run.link) run.link.target = el('open').target;
  }
  const destinations = tasks.filter(writable);
  el('batch').hidden = !project || (!destinations.length && root?.role !== 'owner') || batch;
  el('batch').disabled = busy;
  el('title').textContent = batch ? '批量导入台本' : task ? taskName(task) : '任务详情';
  el('permission').textContent = batch ? (root?.name || '直接分配的任务') : task ? (task.role === 'reader' ? '仅查看' : '可编辑') : '请从任务栏选择任务。';
  const {submitted, adopted} = task || {};
  el('delivery').textContent = !batch && submitted != null ?
    (adopted === submitted ? 'REC 已接收 · v' + adopted : '等待 REC 接收 · v' + submitted) : '';
  el('open').hidden = batch || !task?.ready;
  el('openSharedScript').hidden = batch || !task?.source_available || !writable(task);
  el('openSharedScript').disabled = busy || !!importRuns.get(task?.id)?.pending;
  el('editScrSettings').hidden = batch || !task?.ready || task.role === 'reader';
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
    grid.append(field('项目类型', scenario, 'destination'), field(mediaFirst?'配套台本（可选）':'原片视频或原声音频（可选）', media, 'destination'),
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
    const item = {file, taskNameForFile, scenario, mediaFirst, box, target, rate, start, mode, media, analysis, previewStatus,
      previewError, retryPreview, result, sequence:0, valid:false, done:false, analysisTouched:false};
    retryPreview.onclick = () => previewImport(item);
    function updateMedia(resetMode = false) {
      const selectedMedia = mediaFirst || !!media.files.length;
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
  for (const control of document.querySelectorAll('#projects button,#tasks button,#refresh,#logout,#files,#cancelBatch,#openSharedScript')) control.disabled = value;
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
          form.append('analysis', String(item.scenario.value === 'foreign' && !!script || item.mode.value === 'untimed' || (!item.analysis.disabled && item.analysis.checked)));
        }
        if (target === 'new') {
          form.append('task_name', item.taskNameForFile);
        }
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
const pickedFiles = () => singleSlots.map(id => el(id).files[0]);
let sharedAsset, sharedRequest = 0;
function clearSharedSelection() {
  sharedAsset = undefined;
  for (const input of el('sharedMediaChoices').querySelectorAll('input')) input.checked = false;
}
async function loadSharedMedia(task, previouslySelected) {
  const sequence = ++sharedRequest;
  clearSharedSelection();
  el('sharedMediaPanel').hidden = true;
  el('sharedMediaChoices').replaceChildren();
  el('sharedMediaStatus').textContent = '';
  try {
    const result = await web('projects/' + task.id + '/shared-media');
    if (sequence !== sharedRequest || !singleDialog.open || (scrSettings?.task || singleTask)?.id !== task.id) return;
    const choices = el('sharedMediaChoices');
    for (const item of result.choices) {
      const label = document.createElement('label');
      const input = document.createElement('input');
      const name = document.createElement('span');
      input.type = 'checkbox';
      input.disabled = !item.available;
      name.textContent = 'R' + item.reel + ' · ' +
        ({video:'视频',audioA:'音轨 A',audio:'音轨 B'}[item.field]) + ' · ' + item.name +
        (item.available ? '' : '（服务器暂无法读取）');
      input.checked = item.available && item.id === previouslySelected;
      if (input.checked) sharedAsset = item;
      input.onchange = () => {
        const enabled = input.checked;
        clearSharedSelection();
        input.checked = enabled;
        if (enabled) {
          sharedAsset = item;
          el('importVideo').value = el('importAudio').value = '';
          if (scrSettings) el('importScript').value = '';
        }
        if (scrSettings) updateScrSettings();
        else void updateSingleImport();
      };
      label.append(input, name);
      choices.append(label);
    }
    el('sharedMediaPanel').hidden = !result.choices.length;
    if (sharedAsset) {
      if (scrSettings) updateScrSettings();
      else void updateSingleImport();
    }
  } catch (error) {
    if (sequence !== sharedRequest || !singleDialog.open || error.status === 404) return;
    el('sharedMediaPanel').hidden = false;
    el('sharedMediaStatus').textContent = '共享素材暂时无法读取，关闭重开可重试。';
  }
}


function openSingleImport(task, previous) {
  scrSettings = null;
  el('reanalyzeTask').hidden=true;
  singleTask = task;
  clearSharedSelection();
  el('manageReels').hidden=true;
  el('taskImportTitle').textContent = '导入审校素材';
  el('importScenarioField').hidden = el('importScenario').disabled = false;
  el('importMaterials').hidden = false;
  el('importScriptRow').hidden = false;
  el('currentScrMedia').hidden = true;
  el('importMaterialHint').textContent = '视频和音频任选其一，至少选择一份素材。';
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
      transfer.items.add(file);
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
  if (!task?.ready || task.role === 'reader' || importRuns.get(task.id)?.pending) return;
  const button = el('editScrSettings');
  const path = 'projects/' + task.id + '/timecode';
  button.disabled = true;
  el('scopeStatus').textContent = '';
  try {
    const settings = await web(path);
    if (selected !== task.id || singleDialog.open) return;
    scrSettings = {...settings, path, task};
    clearSharedSelection();
    el('singleImport').reset();
    el('taskImportTitle').textContent = '素材管理';
    el('manageReels').hidden=!task.job;
    el('manageReels').href='./document?panel=media#'+encodeURIComponent(task.job);
    el('importScenarioField').hidden = el('importScenario').disabled = true;
    const processing = ['queued','transcribing'].includes(settings.analysis);
    el('importMaterials').hidden = false;
    el('importMaterials').disabled = processing;
    el('importScriptRow').hidden = false;
    el('reanalyzeTask').hidden=false;
    el('currentScrMedia').hidden = true;
    el('importMaterialHint').textContent = processing
      ? '原声正在处理，完成后可更换素材。' : '每次可更换一份台本、视频或音频。重新分析会保留人工修改。';
    el('singleSettings').hidden = el('singleRateField').hidden = el('singleStartField').hidden = false;
    for (const id of ['singleModeField','singleModeHint','singleAnalysisField','singleOverrideField','singleRetry']) el(id).hidden = true;
    el('singleRate').value = settings.rate;
    el('singleRate').disabled = true;
    el('singleStart').value = settings.origin;
    el('singleStart').disabled = processing;
    if (previous?.file && !processing) {
      const transfer = new DataTransfer();
      transfer.items.add(previous.file);
      el(previous.slot).files = transfer.files;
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

function updateScrSettings() {
  const files = pickedFiles();
  for (const [index, id] of singleSlots.entries()) {
    const current=index===0 ? scrSettings.script_name || '' : scrSettings.media_name || '';
    const slot=index===0?'importScript':/\.(mp4|mov|mkv|m4v|webm|avi)$/i.test(current)?'importVideo':'importAudio';
    const shared = index && sharedAsset?.kind === (index === 1 ? 'video' : 'audio') ? sharedAsset.name : '';
    const name=files[index]?.name || shared || (slot===id && (!index || (!files[1] && !files[2] && !sharedAsset)) ? current : '');
    el(id + 'Name').textContent = name || '未选择';
    el(id + 'Name').title = name;
  }
  const replacing = files.some(Boolean) || !!sharedAsset;
  const dirty=el('singleStart').value!==scrSettings.origin;
  const processing=['queued','transcribing'].includes(scrSettings.analysis);
  const retry=el('reanalyzeTask');
  retry.disabled=processing || replacing || dirty || !scrSettings.media_name;
  retry.title=processing?'正在分析':!scrSettings.media_name?'请先添加视频或音频':dirty||replacing?'请先保存修改':'使用当前台本和原声，保留人工修改';
  el('singleStart').disabled=processing || !!files[0];
  el('timecodeHint').hidden = false;
  el('timecodeHint').textContent = replacing
    ? '更换后会按新素材重新识别和对本。系统保留旧素材和旧审校稿作为备份。'
    : '仅修改首帧时，台词在画面中的位置保持一致。';
  el('singleFeedback').textContent = '';
  el('singleSubmit').textContent = replacing ? '更换并分析' : '保存设置';
  if(files[0]){
    el('timecodeHint').textContent='原稿和人工修改会备份。新台本将作为新工作稿，不继承旧稿校对结果。';
    el('singleSubmit').textContent=scrSettings.media_name?'更换台本并分析':'更换台本';
  }
  el('singleSubmit').disabled = processing || (!replacing && !dirty);
}
el('singleStart').oninput = () => {
  if (scrSettings && !el('closeTaskImport').disabled) updateScrSettings();
};
singleDialog.addEventListener('cancel', event => {
  if (el('closeTaskImport').disabled) event.preventDefault();
});

const reanalyzeConfirm=el('reanalyzeConfirm');
el('reanalyzeTask').onclick=()=>{
  if(!scrSettings||el('reanalyzeTask').disabled||reanalyzeConfirm.open)return;
  el('reanalyzeSummary').textContent=scrSettings.task.name;
  reanalyzeConfirm.showModal();
};
el('cancelReanalysis').onclick=()=>reanalyzeConfirm.close();
el('confirmReanalysis').onclick=async()=>{
  if(!reanalyzeConfirm.open)return;
  reanalyzeConfirm.close();
  const button=el('reanalyzeTask');
  if(!scrSettings||button.disabled)return;
  const {id,revision,scenario}=scrSettings;
  button.disabled=el('closeTaskImport').disabled=el('importMaterials').disabled=el('singleStart').disabled=true;
  el('singleFeedback').textContent='正在提交分析…';
  try {
    const response=await fetch('./api/jobs/'+encodeURIComponent(id)+'/dialogue-analysis',
      {...post({revision,scenario}),redirect:'manual'});
    const status=await response.json().catch(()=>({}));
    if(!response.ok||!status.scr_analysis)throw new Error(status.detail||'未能提交分析，请刷新后重试');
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
  previewSequence++;
  previewRequest?.abort();
});

for (const button of el('importMaterials').querySelectorAll('[data-pick]')) {
  button.onclick = () => el(button.dataset.pick).click();
}
for (const id of singleSlots) {
  el(id).onchange = () => {
    if (el(id).files.length && (id !== 'importScript' || scrSettings)) clearSharedSelection();
    if(scrSettings && el(id).files.length){
      if(id==='importScript' && el('singleStart').value!==scrSettings.origin){
        el(id).value='';
        updateScrSettings();
        el('singleFeedback').textContent='请先保存或还原起始时间码，再更换台本。';
        return;
      }
      for(const other of singleSlots)if(other!==id)el(other).value='';
    }
    if (id !== 'importScript' && el(id).files.length) el(id === 'importVideo' ? 'importAudio' : 'importVideo').value = '';
    if (scrSettings) updateScrSettings();
    else void updateSingleImport();
  };
}
for (const id of ['importScenario','singleMode','singleOverride','singleRate','singleStart','singleAnalysis']) {
  el(id).onchange = () => {
    if (scrSettings) return;
    if (id === 'singleAnalysis') { analysisTouched = true; return; }
    if (id === 'importScenario') analysisTouched = false;
    if (id === 'singleRate' && el(id).value !== '30000/1001') el('singleStart').value = el('singleStart').value.replace(';', ':');
    void updateSingleImport();
  };
}
el('singleRetry').onclick = () => void updateSingleImport();

async function updateSingleImport() {
  const sequence = ++previewSequence;
  previewRequest?.abort();
  const files = pickedFiles();
  const [script, video, audio] = files;
  const hasMedia = !!(video || audio || sharedAsset);
  const scenario = el('importScenario').value;
  const foreign = scenario === 'foreign';
  el('importMaterials').disabled = !scenario;
  singleSlots.forEach((id, index) => {
    const label = el(id + 'Name');
    const shared = index && sharedAsset?.kind === (index === 1 ? 'video' : 'audio') ? sharedAsset.name : '';
    label.textContent = files[index]?.name || shared || '未选择';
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
    feedback.textContent = sharedAsset ? '将使用项目里的同一份素材' : '素材可导入';
    el('singleSubmit').disabled = false;
    return;
  }
  const form = new FormData();
  form.append('script', script);
  form.append('mode', el('singleMode').value);
  form.append('rate', el('singleRate').value);
  form.append('origin', el('singleStart').value);
  feedback.textContent = '正在检查台本…';
  previewRequest = new AbortController();
  try {
    const result = await web('import-preview', {method:'POST', body:form, signal:previewRequest.signal});
    if (sequence !== previewSequence) return;
    if (!analysisTouched) el('singleAnalysis').checked = foreign || result.kind !== 'timed';
    feedback.textContent = previewSummary(result, !el('singleStart').disabled);
    el('singleSubmit').disabled = false;
  } catch (error) {
    if (sequence !== previewSequence) return;
    feedback.textContent = importError(error, true);
    el('singleRetry').hidden = false;
  }
}

function paintImport(run, message, action, callback) {
  if (run.message.textContent !== message) run.message.textContent = message;
  if (action !== undefined) {
    run.button.hidden = !action;
    run.button.textContent = action;
    run.button.onclick = callback;
  }
}

function uploadSingleImport(run, form) {
  return new Promise((resolve, reject) => {
    const xhr = run.xhr = new XMLHttpRequest();
    xhr.open('POST', './api/scr/projects/' + run.task.id + '/import');
    xhr.responseType = 'json';
    let last = -5;
    xhr.upload.onprogress = event => {
      if (!event.lengthComputable || run.cancelling) return;
      const percent = Math.min(99, Math.floor(100 * event.loaded / event.total));
      if (percent >= last + 5) {
        last = percent;
        paintImport(run, '阶段 1 · 上传素材 · ' + percent + '%');
      }
    };
    xhr.upload.onload = () => { if (!run.cancelling) paintImport(run, '阶段 2 · 整理素材…'); };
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
  if (!result) {
    draw();
    paintImport(run, message, run.replacement ? '重新选择素材' : '重新导入', () => {
      choose(run.task.id, mountedTask(run.task));
      if (run.replacement) void openScrSettings(run.retry);
      else if (writable(lookup(run.task.id))) openSingleImport(lookup(run.task.id), run.retry);
    });
    return;
  }
  run.retry = null;
  paintImport(run, run.replacement ? (result.replaced ? '素材已更换' : '设置已保存') : '素材已导入', '');
  const link = run.link = document.createElement('a');
  link.href = editorLink(result.job);
  link.textContent = '打开台本';
  link.className = 'primary';
  run.element.append(link);
  draw();
  if (run.autoOpen && link.target !== '_blank' && selected === run.task.id && !singleDialog.open) location.assign(link.href);
  else void load({keepImport:true});
  if (run.replacement ? result.analysis : run.analysis) void watchImportedAnalysis(run, result.job);
  if (run.replacement && selected===run.task.id) renderProjectReview(selected,true);
}

async function watchImportedAnalysis(run, job) {
  const done = run.replacement ? '素材已更换' : '素材已导入';
  const labels = {queued:'等待识别原声', transcribing:'正在识别原声',
    failed:'对白分析失败，可打开台本重试', ready:'对白分析完成'};
  paintImport(run, done + ' · 等待识别原声');
  while (run.element.isConnected && !el('workspace').hidden) {
    try {
      const response = await fetch('./api/jobs/' + encodeURIComponent(job) + '/dialogue-analysis', {redirect:'manual'});
      if (!response.ok) break;
      const status = await response.json();
      const {scr_analysis:state, scr_analysis_message:message} = status;
      const detail = state==='transcribing' && message ? CueTools.recognitionLabel(message) : labels[state];
      const progress = detail ? CueTools.analysisStage(status) + detail : '';
      paintImport(run, progress && run.replacement ? done + ' · ' + progress : progress || done);
      if (state === 'failed' && message) run.message.title = message;
      if (state !== 'queued' && state !== 'transcribing') return;
    } catch { break; }
    await new Promise(resolve => setTimeout(resolve, 5000));
  }
  paintImport(run, done + ' · 打开台本查看识别进度');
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

async function runSingleImport(run, form) {
  try {
    const path = 'projects/' + run.task.id + '/imports';
    const ticket = await web(path, {method:'POST'});
    run.path = path + '/' + ticket.run;
    if (run.cancelling) {
      await sendImportCancellation(run);
      if (run.pending) finishSingleImport(run, '导入未开始');
      return;
    }
    form.append('run', ticket.run);
    paintImport(run, '阶段 1 · 上传素材…');
    const result = await uploadSingleImport(run, form);
    finishSingleImport(run, '', result);
  } catch (error) {
    if (!run.pending) return;
    if (run.path) {
      try {
        // A lost upload response can race the state change after saving.
        let state = await web(run.path);
        while (run.pending && ['preparing','committing'].includes(state.state)) {
          if (!run.cancelling) paintImport(run, '阶段 2 · 整理素材…');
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
    const source = script ? {script} : sharedAsset ? {shared_media_id:sharedAsset.id} : {media};
    for (const [field, value] of Object.entries({...source, origin, replace_id:id, replace_revision:revision})) form.append(field,value);
    startMediaImport(task, form, {replacement:true, autoOpen:false,
      retry:{file:script||media, slot:script?'importScript':video ? 'importVideo' : 'importAudio', origin, sharedID:sharedAsset?.id}});
    return;
  }
  if (!singleTask || importRuns.get(singleTask.id)?.pending) return;
  const form = new FormData();
  if (script) form.append('script', script);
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
  startMediaImport(singleTask, form, {analysis, autoOpen:true, retry:{files,settings,sharedID:sharedAsset?.id}});
};

function createRun(task, options) {
  const element = document.createElement('article');
  element.className = 'import-run';
  const notice = document.createElement('div');
  const title = document.createElement('strong');
  title.textContent = task.name;
  const message = document.createElement('p');
  message.setAttribute('role','status');
  const button = document.createElement('button');
  button.type = 'button';
  notice.append(title, message);
  element.append(notice, button);
  const run = {task, element, message, button, pending:true, ...options};
  const previous = importRuns.get(run.task.id);
  if (previous) previous.element.replaceWith(element);
  else el('importRuns').prepend(element);
  importRuns.set(run.task.id, run);
  el('importRuns').hidden = false;
  return run;
}
function startMediaImport(task, form, options) {
  if (importRuns.get(task.id)?.pending) return;
  const run=createRun(task,options);
  paintImport(run, '阶段 1 · 准备上传…', '取消导入', () => void cancelSingleImport(run));
  singleDialog.close();
  draw();
  void runSingleImport(run, form);
}
for (const event of ['pointerdown','keydown']) {
  el('workspace').addEventListener(event, () => {
    for (const run of importRuns.values()) run.autoOpen = false;
  }, {capture:true});
}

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
