(function () {
  const tableFormats=new Set(['csv','tsv','xlsx','xls','ods']);
  const timingHeader=/时间|time|\b(in|out|start|end)\b|时码|入点|出点|时间码/i;
  const dialogueHeader=/^(?:(?:中文|译文)?台词(?:原文|内容)?|原台词|(?:中文)?对白|对话|正文|文本|字幕文本|dialogue|line|text)$/i;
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
  function setup(container,job) {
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
    return {table,header,dialogueColumn:cells.findIndex(cell=>dialogueHeader.test(cell.trim()))};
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
      const end=document.createElement('span');
      end.style.display='block';end.textContent=match[3];
      text.replaceWith(match[1],separator,end);
    }
  }
  function roleCell(lineNode,header){
    const index=header?.split('\t').findIndex(label=>/^((?:中文)?角色名?|人物|说话人|role|speaker|character)$/i.test(label.trim()));
    return index>=0?lineNode.children[index]:null;
  }
  function roleLabel(cell){
    const badge=document.createElement('span');badge.className='bookRole';
    badge.append(...Array.from(cell.childNodes).filter(part=>!part.classList?.contains('sourceSheetDelimiter')));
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
  function filterSource(root,header){
    if(!header)return;
    const nodes=[...root.querySelectorAll('.sourceSheetRow')],head=nodes.find(n=>n.classList.contains('sourceSheetHeader'));
    if(head)return filterRoles(root,roleCell(head,header),nodes.filter(n=>n!==head&&roleCell(n,header)).map(n=>[n,n.dataset.filterRole||roleCell(n,header).textContent.trim()]));
  }
  window.scrSourceTable={setup,positions,cells,roleCell,roleLabel,roleFilter,filterSource,filterRoles};
})();
