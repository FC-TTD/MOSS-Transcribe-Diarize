(function () {
  const tableFormats=new Set(['csv','tsv','xlsx','xls','ods']);
  const timingHeader=/时间|time|\b(in|out|start|end)\b|时码|入点|出点|时间码/i;
  const dialogueHeader=/^(?:(?:中文|译文)?台词(?:原文|内容)?|原台词|(?:中文)?对白|对话|正文|文本|字幕文本|dialogue|line|text|dialog|original dialogue|original|原文|原文台词|外文台词|英文台词|英文对白)$/i;
  function isTable(job) {
    return tableFormats.has(job.source_format) || ['timed','mixed'].includes(job.scr_source_type) ||
      (job.lines.some(line=>line.includes('\t')) && job.rows.some(row=>row.source_values));
  }
  function positions(line) {
    const boundaries=[];
    [...line].forEach((character,offset)=>{if(character==='\t')boundaries.push(offset,offset+1);});
    return boundaries;
  }
  // Keep source characters (including the separator) for selection and annotation offsets.
  const pair=/^(\s*\d{1,2}:\d{2}:\d{2}(?:[:;]\d{2})?)(\s*[-–—~～至]\s*)(\d{1,2}:\d{2}:\d{2}(?:[:;]\d{2})?\s*)$/;
  // Central scripts store the verbatim dialogue in lines and its other source
  // fields separately. Keep the annotation/selection nodes on the original offsets.
  const projections=new WeakMap();
  function centralSheet(container,job){
    const rows=new Map();
    for(const row of [...job.rows,...(job.other_rows||[])]){
      const source=job.scr_scenario==='video'&&!row.spans
        ? {text:job.lines[row.line],role:row.role||(!row.bound_role?row.video_hint?.name:''),anonymous:!row.role,candidate:!row.role&&!row.bound_role&&!!row.video_hint?.name,in:row.in,out:row.out}
        :row.source_values;
      if(row.added||!source||rows.has(row.line)||(source.text!==job.lines[row.line]&&!row.inline_time))continue;
      rows.set(row.line,source);
    }
    const header='时间码\t角色\t台词';
    const grid=container.querySelector('#manuscriptText')||container;
    projections.set(grid,rows);
    container.classList.add('sourceSheet');
    container.style.setProperty('--source-cols','minmax(7.4rem,1fr) minmax(6rem,1fr) minmax(9rem,4fr)');
    return {table:true,header,dialogueColumn:2};
  }
  function centralCells(root,header,rows,bind){
    const labels=document.createElement('div');
    labels.className='sourceSheetRow sourceSheetHeader';
    for(const value of header.split('\t')){
      const el=document.createElement('span');el.className='sourceSheetCell';el.textContent=value;labels.append(el);
    }
    const nodes=Array.from(root.querySelectorAll('.sourceSheetRow'));
    const first=nodes.findIndex((_,i)=>rows.has(i));
    for(const [index,line] of nodes.entries()){
      const source=rows.get(index);
      if(!source)continue;
      const wrapper=document.createElement('span');
      wrapper.className='sourceSheetRow';
      wrapper.dataset.sheetRow=String(index+1);
      const at=document.createElement('span'),role=document.createElement('span');
      at.className='sourceSheetCell sourceTimecode';
      for(const time of [source.in&&source.out?source.in+"-":source.in,source.out]){
        if(!time)continue;
        const part=document.createElement('span');part.style.display='block';part.textContent=time;at.append(part);
      }
      if(!at.childNodes.length)at.textContent='—';
      role.className='sourceSheetCell';role.textContent=source.role||(source.anonymous?'':'未注明角色');
      if(source.candidate){role.classList.add('videoHintRole');role.title='候选角色，待确认'}
      line.before(wrapper);
      if(index===first)wrapper.before(labels);
      line.classList.remove('sourceSheetRow');
      line.classList.add('sourceSheetCell','sourceDialogueCell');
      line.firstElementChild?.classList.remove('sourceSheetCell','sourceFullRow');
      wrapper.append(at,role,line);
      const mark=line.querySelector('[data-cue]');
      const target=mark||line.querySelector('[data-cue-index]');
      if(target&&bind)bind(role,Number(target.dataset.cue??target.dataset.cueIndex),wrapper);
      const start=mark&&source.in&&window.parent!==window?parent.scriptFrame?.(source.in):null;
      if(Number.isFinite(start)){
        const seek=()=>parent.seekScriptTime(start,Number(mark.dataset.cue));
        if(start<0){
          at.title='早于视频首帧，无对应画面';
          mark.addEventListener('click',event=>{
            if(!event.ctrlKey&&!event.shiftKey&&!event.metaKey)seek();
          });
        }
        at.style.cursor='pointer';
        at.title=at.title||'按原文入点定位视频';
        at.tabIndex=0;at.setAttribute('role','button');
        at.onclick=seek;
        at.onkeydown=e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();at.click()}};
      }
    }
  }
  function setup(container,job) {
    projections.delete(container.querySelector('#manuscriptText')||container);
    if((job.scr_scenario==='video'||job.source_format==='project'||job.scr_project_source_revision!=null)&&!job.lines.some(line=>line.includes('\t'))){
      return centralSheet(container,job);
    }
    const table=isTable(job);
    container.classList.toggle('sourceSheet',table);
    const count=Math.max(1,...job.lines.map(line=>line.split('\t').length));
    const header=job.lines.find(line=>line.includes('\t')&&line.split('\t').some(cell=>dialogueHeader.test(cell.trim())));
    const cells=header?.split('\t')||[];
    let reclaimed=0,roleColumn=-1;
    const weights=Array.from({length:count},(_,column)=>{
      const label=cells[column]||'';
      if(dialogueHeader.test(label.trim()))return 'minmax(8rem,4fr)';
      if(timingHeader.test(label)){
        const lengths=job.lines.filter(line=>line.includes('\t')).map(line=>(line.split('\t')[column]||'').trim().length);
        const characters=Math.max(6, ...lengths);
        const values=job.lines.map(line=>(line.split('\t')[column]||'').trim());
        if(values.some(value=>pair.test(value))){
          const width=Math.min(32,Math.max(8,...values.map(value=>{
            const match=value.match(pair);
            return match?Math.max(match[1].length,match[3].length):value.length;
          })));
          reclaimed+=8*(Math.min(32,characters)-width);
          return (width*8+18)+'px';
        }
        return (Math.min(characters,32)*8+18)+'px';
      }
      if(/角色|人物|speaker|character|role/i.test(label)){
        roleColumn=column;
        return 'minmax('+Math.max(88,[...label.trim()].length*16+40)+'px,1fr)';
      }
      if(!header&&column===count-1)return 'minmax(8rem,3fr)';
      return 'minmax(4.2rem,1fr)';
    });
    if(roleColumn>=0&&reclaimed>0){
      const minimum=Math.max(88,[...cells[roleColumn].trim()].length*16+40);
      weights[roleColumn]='minmax('+(minimum+reclaimed)+'px,1fr)';
    }
    if(table&&job.lines.some(line=>line.includes('\t')))container.style.setProperty('--source-cols',weights.join(' '));
    else container.style.removeProperty('--source-cols');
    const chinese=cells.findIndex(cell=>/^(?:中文台词|中文对白|译文台词)$/.test(cell.trim()));
    return {table,header,dialogueColumn:chinese>=0?chinese:cells.findIndex(cell=>dialogueHeader.test(cell.trim()))};
  }
  function cells(lineNode,line,number,header) {
    lineNode.classList.add('sourceSheetRow');
    lineNode.dataset.sheetRow=number;
    lineNode.classList.toggle('sourceSheetHeader',line===header);
    if(!line.includes('\t')) {
      const cell=document.createElement('span');
      cell.className='sourceSheetCell sourceFullRow';
      cell.append(...lineNode.childNodes);
      lineNode.append(cell);
      return;
    }
    const original=Array.from(lineNode.childNodes);
    let cell,column=0;
    const labels=header?.split('\t')||[];
    function addCell() {
      cell=document.createElement('span');
      cell.className='sourceSheetCell';
      if(dialogueHeader.test(labels[column]?.trim()||''))cell.classList.add('sourceDialogueCell');
      if(line!==header&&timingHeader.test(labels[column]||''))cell.classList.add('sourceTimecode');
      column++;
      lineNode.append(cell);
    }
    addCell();
    for(const piece of original) {
      if(piece.nodeType!==Node.TEXT_NODE || !piece.textContent.includes('\t')) {
        cell.append(piece);
        continue;
      }
      const values=piece.textContent.split('\t');
      piece.remove();
      for(const [index,value] of values.entries()) {
        if(index) {
          const divider=document.createElement('span');
          divider.className='sourceSheetDelimiter';
          divider.textContent='\t';
          cell.append(divider);
          addCell();
        }
        cell.append(value);
      }
    }
    for(const node of lineNode.querySelectorAll('.sourceTimecode')){
      const text=node.firstChild;
      const match=text?.nodeType===Node.TEXT_NODE&&text.data.match(pair);
      if(!match)continue;
      const separator=document.createElement('span');
      separator.className='sourceSheetDelimiter';
      separator.textContent=match[2];
      node.classList.add('sourceClockPair');
      const end=document.createElement('span');
      end.style.display='block';end.textContent=match[3];
      text.replaceWith(match[1],separator,end);
    }
  }
  function roleCell(lineNode,header){
    const index=header?.split('\t').findIndex(label=>/^((?:中文)?角色名?|人物|说话人|role|speaker|character)$/i.test(label.trim()));
    return index>=0?lineNode.children[index]:null;
  }
  // A projected role is always an interactive source badge, including blank roles.
  // Keep the original spelling in the sheet. The dialog edits the assigned role.
  function roleLabel(cell){
    const badge=document.createElement('span');badge.className='bookRole';
    badge.append(...Array.from(cell.childNodes).filter(part=>!part.classList?.contains('sourceSheetDelimiter')));
    if(!badge.textContent.trim())badge.textContent='未注明角色';
    cell.prepend(badge);return badge;
  }
  const filters=new WeakMap();
  function roleFilter(header,roles){
    const wrap=document.createElement('label');wrap.className='roleFilterIcon';
    const select=document.createElement('select');select.className='roleFilter';select.setAttribute('aria-label','按角色筛选');
    select.add(new Option('全部角色',''));for(const role of roles)select.add(new Option(role,role));
    const sync=()=>{wrap.dataset.active=String(Boolean(select.value));wrap.title='筛选角色 · '+(select.value||'全部角色')};
    select.addEventListener('change',sync);wrap.onclick=e=>e.stopPropagation();wrap.append(select);header.append(wrap);sync();return select;
  }
  function filterRoles(root,header,rows){
    if(!header)return;
    const counts=new Map();
    for(const [,role] of rows)if(role)counts.set(role,(counts.get(role)||0)+1);
    const available=[...counts.keys()].sort((a,b)=>counts.get(b)-counts.get(a)||a.localeCompare(b,'zh'));
    const select=roleFilter(header,available);
    select.value=available.includes(filters.get(root))?filters.get(root):'';
    const apply=()=>{filters.set(root,select.value);for(const [node,role] of rows)node.classList.toggle('roleFiltered',Boolean(select.value)&&role!==select.value)};
    select.onchange=apply;select.dispatchEvent(new Event('change'));
    return select;
  }
  // Capture only bracketed clocks. Stage directions and ordinary numbers are text.
  const clock=/[（(]\s*(?:(\d{1,2})[:：])?([0-5]?\d)[:：]([0-5]\d)(?:[;:：](\d{2}))?\s*[）)]/gu;
  function filterSource(root,header,bind){
    if(projections.has(root))centralCells(root,header,projections.get(root),bind);
    // Preserve original text and offsets for annotations, even when a cue spans multiple marks.
    const walk=document.createTreeWalker(root,NodeFilter.SHOW_TEXT),parts=[];
    while(walk.nextNode()){
      const part=walk.currentNode;
      if(part.parentElement.closest('.sourceDialogueCell,[data-cue],[data-cue-index]')&&
         !part.parentElement.closest('.inlineSentence'))parts.push(part);
    }
    for(const part of parts){
      const cell=part.parentElement.closest('[data-cue],[data-cue-index],.sourceDialogueCell');
      const matches=Array.from(part.data.matchAll(clock));
      if(!matches.length)continue;
      const fragment=document.createDocumentFragment();
      fragment.append(part.data.slice(0,matches[0].index));
      for(const [n,match] of matches.entries()){
        if(n||part.data.slice(0,match.index).trim()||part.previousSibling||cell.previousSibling?.matches?.('[data-cue],[data-cue-index]')){
          const br=document.createElement('br');br.className='inlineTimeBreak';fragment.append(br);
        }
        const span=document.createElement('span');
        span.className='inlineSentence';span.dataset.clock=match[0];
        span.textContent=part.data.slice(match.index,matches[n+1]?.index);
        fragment.append(span);
      }
      part.replaceWith(fragment);
      if(!cell.dataset.sentenceEvents){
        cell.dataset.sentenceEvents='1';
        cell.addEventListener('click',event=>{
          const token=event.target.closest('.inlineSentence')?.dataset.clock;
          if(!token||event.shiftKey||event.metaKey||event.ctrlKey||!getSelection().isCollapsed)return;
          if(cell.hasAttribute('data-cue')&&parent!==window)parent.seekInlineSentence?.(Number(cell.dataset.cue),token,true);
          else if(cell.hasAttribute('data-cue-index'))window.seekInlineSentence?.(Number(cell.dataset.cueIndex),token,false);
        });
      }
    }
    if(!header)return;
    const nodes=[...root.querySelectorAll('.sourceSheetRow')],head=nodes.find(n=>n.classList.contains('sourceSheetHeader'));
    if(head)return filterRoles(root,roleCell(head,header),nodes.filter(n=>n!==head&&roleCell(n,header)).map(n=>[n,n.dataset.filterRole||roleCell(n,header).textContent.trim()]));
  }
  window.scrSourceTable={clock,setup,positions,cells,roleCell,roleLabel,roleFilter,filterSource,filterRoles};
})();
