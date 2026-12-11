(() => {
  const slot = 'ttd-scr-preview';
  const fragment = /^#workbench=([A-Za-z0-9_-]{43})$/.exec(location.hash);
  const banner = document.getElementById('workbenchPreview');
  const request = async (action, body) => {
    const response = await fetch('./api/workbench-preview/' + action, {
      method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)
    });
    const reply = await response.json();
    if (!response.ok) throw Error(reply.detail || '联测操作失败');
    return reply;
  };
  if (fragment && banner) {
    history.replaceState(null, '', location.pathname + location.search);
    sessionStorage.removeItem(slot);
    banner.hidden = false;
    banner.textContent = '正在核对工作台的项目权限…';
    request('exchange', {token:fragment[1]}).then(context => {
      sessionStorage.setItem(slot, JSON.stringify(context));
      location.replace('./document#' + context.job);
    }).catch(error => { banner.textContent = error.message + '。请从配音工作台的 SCR 重新进入。'; });
    return;
  }
  if (!banner || !location.pathname.endsWith('/document')) return;
  let scope;
  try { scope = JSON.parse(sessionStorage.getItem(slot)); } catch { return; }
  if (!scope || location.hash !== '#' + scope.job) return;
  banner.hidden = false;
  banner.textContent = 'Stage 联测 · ' + scope.name + ' · 提交后由 REC 接收';
  window.workbenchPreview = {
    submit: revision => request('submit', {token:scope.token, job:scope.job, revision})
  };
})();
