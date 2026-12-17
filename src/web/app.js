'use strict';

// Offline, dependency-free client. Every route and verification value comes
// from the local API; the SVG is a view of topology.json, not an extra solver.
const $ = id => document.getElementById(id);
const SVG_NS = 'http://www.w3.org/2000/svg';
const strategies = {
  srlg_disjoint: {name: '共享风险分离', short: '管道不交', description: '避免共享物理风险'},
  edge_disjoint: {name: '仅链路分离', short: '链路不交', description: '允许共用管道'},
  shortest_two: {name: '两条最快路径', short: '最快双路', description: '不加分离约束'}
};
const actions = {plan: '保护规划', audit: '基线核查', fail: '故障推演', clarify: '待澄清'};
const examples = {
  plan: '请规划从校本部到灾备中心的双路由，带宽1000 Mbps，每条时延不超过10 ms。',
  audit: '核查 A 到 H 的最低时延链路分离方案是否共管道，带宽1000 Mbps，时延上限10 ms。',
  fail: '从 A 到 H，带宽1000 Mbps，每条时延不超过10 ms，推演 R1 中心共享管道失效后的双路由保护情况。',
  infeasible: '请规划从校本部到灾备中心的管道分离双路由，带宽1000 Mbps，每条时延不超过7 ms。'
};
const state = {topology:null, nodes:new Map(), edges:new Map(), risks:new Map(), response:null,
  strategy:null, selectedRisk:null, selectedEdge:null, playback:null, controller:null,
  busy:false, inputMode:'language', activePanel:'paths', modelReady:null};

function element(tag, className, text) {
  const e = document.createElement(tag);
  if (className) e.className = className;
  if (text !== undefined && text !== null) e.textContent = String(text);
  return e;
}
function svgElement(tag, attrs = {}, text) {
  const e = document.createElementNS(SVG_NS, tag);
  for (const [k,v] of Object.entries(attrs)) e.setAttribute(k, String(v));
  if (text !== undefined) e.textContent = String(text);
  return e;
}
function show(id, visible = true) { $(id).classList.toggle('hidden', !visible); }
function number(value, decimals = 3) {
  return Number.isFinite(Number(value)) ? Number(value).toLocaleString('zh-CN', {maximumFractionDigits:decimals}) : '—';
}
function site(id) { const n = state.nodes.get(id); return n ? `${id} ${n.label}` : String(id ?? '—'); }
function riskName(id) { return state.risks.get(id)?.label || id; }
function currentResult() {
  return state.response?.alternatives?.[state.strategy] || (state.response?.result?.strategy === state.strategy ? state.response.result : null);
}
function currentCases() { return currentResult()?.fault_replay?.cases || []; }
function currentFailure() { return currentCases().find(c => c.srlg === state.selectedRisk) || null; }
function notice(text, type = 'warning') {
  $('message').className = `message ${type}`;
  $('message').textContent = text;
}
let toastTimer;
function toast(text) { clearTimeout(toastTimer); $('toast').textContent = text; show('toast'); toastTimer=setTimeout(()=>show('toast',false),2700); }

async function api(path, options = {}) {
  const r = await fetch(path, {...options, cache:'no-store', headers:{'Content-Type':'application/json',...options.headers}});
  let data;
  try { data = await r.json(); } catch (_) { throw new Error('服务返回了无法读取的响应。请确认从本地服务地址打开本页面。'); }
  if (!r.ok || data.ok === false) throw new Error(data.error || `请求失败（HTTP ${r.status}）`);
  return data;
}
async function loadHealth() {
  try {
    const h = await api('/api/health');
    state.modelReady = !!h.model_ready;
    $('model-status').className = `model-status ${h.model_ready ? 'ready' : 'offline'}`;
    $('model-status').replaceChildren(element('i'), document.createTextNode(h.model_ready ? `${h.model || '本地模型'} · 就绪` : '模型未就绪 · 可直接填参数'));
  } catch (_) {
    state.modelReady = false;
    $('model-status').className = 'model-status offline';
    $('model-status').replaceChildren(element('i'), document.createTextNode('本地服务未连接'));
  }
}
async function loadTopology() {
  try {
    const t = await api('/api/topology');
    if (!Array.isArray(t.nodes) || !Array.isArray(t.edges)) throw new Error('拓扑数据缺少节点或链路字段。');
    state.topology = t;
    state.nodes = new Map(t.nodes.map(n => [n.id,n]));
    state.edges = new Map(t.edges.map(e => [e.id,e]));
    state.risks = new Map((t.srlgs || []).map(r => [r.id,r]));
    $('topology-count').textContent = `${t.nodes.length} 站点 / ${t.edges.length} 链路`;
    $('network-title').textContent = '校园光纤教学合成拓扑';
    for (const field of ['src','dst']) {
      $(field).replaceChildren(...t.nodes.map(n => {const o=element('option',null,site(n.id));o.value=n.id;return o;}));
    }
    if (state.nodes.has('A')) $('src').value='A';
    $('dst').value=state.nodes.has('H') ? 'H' : t.nodes.at(-1)?.id;
    $('risk').replaceChildren(...(t.srlgs || []).map(r=>{const o=element('option',null,`${r.id} · ${r.label}`);o.value=r.id;return o;}));
    $('graph-context').textContent = '教学合成拓扑，非真实设施图。点选链路查看参数与共享风险组。';
    show('graph-loading',false);
    renderGraph();
  } catch (e) {
    $('graph-loading').replaceChildren(element('span',null,'拓扑加载失败，请启动本地服务后刷新页面。'));
    notice(e.message, 'error');
    $('solve-button').disabled=true;
    $('ask-button').disabled=true;
  }
}
function setInputMode(mode) {
  state.inputMode=mode;
  for(const name of ['language','manual']) {
    $(`tab-${name}`).classList.toggle('active',name===mode);
    $(`tab-${name}`).setAttribute('aria-selected',String(name===mode));
    show(`${name}-form`,name===mode);
  }
}
function updateCounter() { $('query-count').textContent = `${$('query').value.length} / 500`; }
function setBusy(busy, mode) {
  state.busy=busy;
  $('ask-button').disabled=busy || !state.topology;
  $('solve-button').disabled=busy || !state.topology;
  show('request-state',busy);
  $('request-title').textContent = mode==='llm' ? '本地模型正在理解需求' : '正在运行确定性求解器';
  $('request-detail').textContent = mode==='llm' ? '参数提取 → 工具求解 → 独立核查' : '枚举候选路径并验证共享风险';
  $('ask-button').querySelector('span').textContent = busy && mode==='llm' ? '处理中…' : '开始规划';
  $('solve-button').querySelector('span').textContent = busy && mode==='manual' ? '求解中…' : '运行求解器';
  $('language-form').setAttribute('aria-busy',String(busy));
  $('manual-form').setAttribute('aria-busy',String(busy));
}
function setBanner(tone, title, detail, metric = '', symbol = null) {
  $('plan-banner').className=`plan-banner ${tone}`;
  $('banner-title').textContent=title;
  $('banner-detail').textContent=detail;
  $('banner-metric').textContent=metric;
  $('plan-banner').querySelector('.banner-symbol').textContent=symbol || ({good:'✓',warning:'!',bad:'×',neutral:'—'}[tone]);
}
function clearRun() {
  stopReplay();
  state.response=null;state.strategy=null;state.selectedRisk=null;state.selectedEdge=null;
  show('result-empty');show('result-content',false);show('message',false);show('intent-section',false);show('edge-inspector',false);show('graph-risk-strip',false);
  $('run-label').textContent='';$('export-json').disabled=true;$('print-report').disabled=true;
  renderGraph();
}
async function submit(path, payload, mode) {
  if(state.busy) return;
  clearRun(); setBusy(true,mode);
  setBanner('neutral','正在生成与核查方案',mode==='llm'?'本地模型负责提取需求；路径与保护结果由工具计算。':'直接使用已填写参数，求解全部三种策略。');
  state.controller=new AbortController();
  let timedOut=false;
  const timeout=setTimeout(()=>{timedOut=true;state.controller?.abort();},180000);
  try {
    const response=await api(path,{method:'POST',body:JSON.stringify(payload),signal:state.controller.signal});
    state.response=response;
    state.strategy=response.result?.strategy || null;
    state.selectedRisk=response.result?.selected_failure?.srlg || (response.intent?.action==='fail' ? response.intent.risk : null);
    $('export-json').disabled=false;$('print-report').disabled=false;
    renderIntent(response.intent);
    show('result-empty',false);show('result-content');
    $('run-label').textContent=response.run_id ? `RUN ${response.run_id}` : '';
    if(response.status==='clarify') {
      notice(response.answer || '请补充完整的端点、带宽和时延要求。');
      setBanner('warning','需求需要补充',response.answer || '尚未运行规划工具，补充参数后可再次提交。');
      $('strategy-switch').replaceChildren();$('route-list').replaceChildren();$('shared-risk-note').replaceChildren();
      $('answer').textContent=response.answer || '';
      $('replay-count').textContent='';
      renderReplay();renderTrace();setResultPanel('trace');renderGraph();
      return;
    }
    if(!response.result) throw new Error('服务未返回求解结果。');
    setResultPanel(response.intent?.action==='fail'?'replay':'paths');
    renderAllResults();
  } catch (e) {
    const message=e.name==='AbortError' ? (timedOut?'本次请求超过180秒。可改用直接填参数，或检查本地模型状态。':'已取消等待本次响应。') : e.message;
    notice(message,e.name==='AbortError'?'warning':'error');
    setBanner('neutral','本次未生成方案',message);
    loadHealth();
  } finally {
    clearTimeout(timeout);state.controller=null;setBusy(false,mode);
  }
}
function renderIntent(intent) {
  if(!intent) return;
  const fields=[['任务',actions[intent.action]||intent.action],['端点',`${site(intent.src)} → ${site(intent.dst)}`],['带宽',intent.bw==null?'待补充':`${number(intent.bw)} Mbps`],['时延上限',intent.limit==null?'待补充':`${number(intent.limit)} ms / 路径`]];
  if(intent.risk) fields.push(['故障风险组',`${intent.risk} ${riskName(intent.risk)}`]);
  $('intent-fields').replaceChildren(...fields.flatMap(([k,v])=>[element('dt',null,k),element('dd',null,v)]));
  show('intent-section');
  for(const k of ['src','dst','bw','limit']) if(intent[k]!=null) $(k).value=intent[k];
  if(['plan','audit','fail'].includes(intent.action)) $('action').value=intent.action;
  if(intent.risk) $('risk').value=intent.risk;
  show('risk-field',$('action').value==='fail');
}
function setResultPanel(panel) {
  state.activePanel=panel;
  document.querySelectorAll('.result-tabs button').forEach(b=>{const on=b.dataset.panel===panel;b.classList.toggle('active',on);b.setAttribute('aria-selected',String(on));});
  for(const name of ['paths','replay','trace']) show(`${name}-panel`,name===panel);
  if(panel!=='replay') stopReplay();
}
function renderStrategies() {
  $('strategy-switch').replaceChildren();
  const alternatives=state.response?.alternatives || {};
  for(const [key,definition] of Object.entries(strategies)) {
    const result=alternatives[key] || (state.response?.result?.strategy===key ? state.response.result:null);
    if(!result) continue;
    const b=element('button',`strategy-button ${state.strategy===key?'active':''}`);
    b.type='button';b.setAttribute('aria-pressed',String(state.strategy===key));
    b.append(element('strong',null,definition.name));
    const desc=element('span','strategy-desc');
    const good=result.fault_replay?.protected_all_srlgs===true;
    desc.append(element('span',result.status==='ok'?(good?'pass':'fail'):'fail',result.status==='ok'?(good?'全部风险组通过':'存在共因失效'):'当前约束不可行'));
    if(result.objective) desc.append(element('span','strategy-cost',`max ${number(result.objective.max_latency_ms)} ms`));
    b.append(desc);
    b.addEventListener('click',()=>{
      stopReplay();state.strategy=key;state.selectedEdge=null;
      if(!result.fault_replay?.cases?.some(c=>c.srlg===state.selectedRisk)) state.selectedRisk=null;
      renderAllResults();
    });
    $('strategy-switch').append(b);
  }
}
function renderBanner() {
  const r=currentResult();if(!r) return;
  const strategy=strategies[state.strategy]?.name || state.strategy;
  if(r.status!=='ok') {
    const extra=r.minimum_limit_ms!=null?` 在保持带宽时，时延上限至少需 ${number(r.minimum_limit_ms)} ms。`:'';
    setBanner('bad','当前约束下未找到可行双路由',`${strategy}：${r.message || '请检查输入约束。'}${extra}`);
    return;
  }
  const f=currentFailure();
  const replay=r.fault_replay;
  if(f) {
    setBanner(f.service_survives?'good':'bad',`${f.srlg} 失效 · ${f.service_survives?'业务保持可用':'两条路由同时中断'}`,`${riskName(f.srlg)}：${f.failed_edge_ids.join('、')} 失效。当前显示「${strategy}」方案。`,`${f.surviving_routes.length} / ${r.paths.length} 路存活`);
  } else if(replay?.protected_all_srlgs) {
    setBanner('good','双路由通过单风险组失效验证',`当前「${strategy}」方案。逐组断开任一 SRLG，至少保留一条路由。`,`${replay.passed} / ${replay.total} 组通过`);
  } else {
    const shared=r.audit?.shared_srlgs || [];
    setBanner('warning','路径可行，但存在共因中断风险',shared.length?`两路共用 ${shared.join('、')}。链路分离不能替代共享物理风险分离。`:'部分风险组失效会同时中断两条路径。',replay?`${replay.passed} / ${replay.total} 组通过`:'');
  }
}
function renderRoutes() {
  const r=currentResult();$('route-list').replaceChildren();$('shared-risk-note').replaceChildren();
  if(!r || r.status!=='ok') {
    $('route-list').append(element('p','unavailable-result',r?.message || '补充需求后将显示路径。'));
    return;
  }
  r.paths.forEach((path,i)=>{
    const row=element('div',`route-row ${i===1?'backup':''}`);
    row.append(element('div','route-identity',i===0?'主路由':'备路由'));
    const body=element('div');const chain=element('div','route-chain');
    path.nodes.forEach((node,j)=>{if(j) chain.append(element('i',null,'→'));const n=element('span',null,site(node));chain.append(n);});
    body.append(chain,element('div','route-risks',`${path.hops} 跳 · ${path.edge_ids.join(' / ')} · 风险组 ${path.srlgs.join(' / ')}`));
    const values=element('div','route-numbers');
    for(const [v,label] of [[`${number(path.latency_ms)} ms`,'单程时延'],[`${number(path.bottleneck_mbps)} Mbps`,'路径瓶颈']]) {const cell=element('div',null,v);cell.append(element('small',null,label));values.append(cell);}
    row.append(body,values);$('route-list').append(row);
  });
  const a=r.audit;
  if(a) {
    const shared=a.shared_srlgs || [];
    const label=shared.length?`共享风险组 ${shared.map(x=>`${x}（${riskName(x)}）`).join('、')}；共用链路 ${a.shared_edge_ids?.length ? a.shared_edge_ids.join('、'):'无'}。可在失效回放中验证。`:'两条路径无共享风险组；带宽与单程时延约束已通过工具复核。';
    $('shared-risk-note').append(element('p',`shared-note ${shared.length?'warning':''}`,label));
  }
}
function renderReplay() {
  const cases=currentCases();const selected=currentFailure();
  $('risk-list').replaceChildren();$('graph-risk-buttons').replaceChildren();show('graph-risk-strip',cases.length>0);
  $('replay-count').textContent=cases.length?String(cases.length):'';
  for(const c of cases) {
    const b=element('button',`risk-chip ${c.service_survives?'':'fail'} ${state.selectedRisk===c.srlg?'active':''}`,c.srlg);
    b.type='button';b.title=`${riskName(c.srlg)} · ${c.service_survives?'业务存活':'业务中断'}`;
    b.setAttribute('aria-pressed',String(state.selectedRisk===c.srlg));
    b.setAttribute('aria-label',`${c.srlg} ${riskName(c.srlg)}，${c.service_survives?'业务存活':'业务中断'}`);
    b.append(element('span',null,c.service_survives?'✓':'×'));
    b.addEventListener('click',()=>{stopReplay();selectRisk(state.selectedRisk===c.srlg?null:c.srlg);});
    $('risk-list').append(b);
    const quick=element('button',`quick-risk ${c.service_survives?'':'fail'} ${state.selectedRisk===c.srlg?'active':''}`,c.srlg);
    quick.type='button';quick.title=b.title;quick.setAttribute('aria-label',b.getAttribute('aria-label'));quick.setAttribute('aria-pressed',String(state.selectedRisk===c.srlg));
    quick.addEventListener('click',()=>{stopReplay();selectRisk(state.selectedRisk===c.srlg?null:c.srlg);});
    $('graph-risk-buttons').append(quick);
  }
  for(const id of ['prev-risk','next-risk','play-replay']) $(id).disabled=!cases.length;
  const detail=$('replay-detail');detail.replaceChildren();detail.className='replay-detail';
  if(!cases.length) {detail.append(element('p',null,'当前没有可回放的双路由方案。'));return;}
  if(!selected) {
    const r=currentResult().fault_replay;
    detail.append(element('h3',null,`${r.passed} / ${r.total} 个风险组失效时业务可用`),element('p',null,'选择上方风险组，在拓扑上查看同时失效的链路与存活路径。未经过当前路径的风险组也包含在完整验证中。'));
    return;
  }
  detail.classList.add(selected.service_survives?'good':'bad');
  detail.append(element('h3',null,`${selected.srlg} · ${riskName(selected.srlg)} ${selected.service_survives?'— 业务可用':'— 业务中断'}`));
  detail.append(element('p',null,`同时失效链路：${selected.failed_edge_ids.map(id=>{const e=state.edges.get(id);return e?`${id}（${e.source}–${e.target}）`:id;}).join('、')}`));
  const alive=element('div','survival-lines');
  selected.route_survives.forEach((v,i)=>alive.append(element('span',v?'alive':'dead',`${v?'✓':'×'} ${i===0?'主路由':'备路由'}${v?'存活':'中断'}`)));
  detail.append(alive);
}
function selectRisk(risk) {
  state.selectedRisk=risk;
  renderReplay();renderBanner();renderGraph();
}
function stepRisk(direction) {
  const cases=currentCases();if(!cases.length) return;
  const i=cases.findIndex(c=>c.srlg===state.selectedRisk);
  const next=i===-1?(direction>0?0:cases.length-1):(i+direction+cases.length)%cases.length;
  selectRisk(cases[next].srlg);
}
function stopReplay() { if(state.playback) clearInterval(state.playback);state.playback=null;$('play-replay').textContent='自动回放'; }
function togglePlayback() {
  if(state.playback) {stopReplay();return;}
  if(!currentCases().length) return;
  if(!state.selectedRisk) stepRisk(1);
  state.playback=setInterval(()=>stepRisk(1),2000);
  $('play-replay').textContent='暂停回放';
}
function renderTrace() {
  const response=state.response;
  if(!response) return;
  const meta=[['执行模式',response.mode==='llm'?'本地模型 + 工具':'直接调用工具'],['总耗时',`${number(response.elapsed_ms)} ms`],['运行编号',response.run_id || '—']];
  if(response.mode==='llm' && response.usage) meta.push(['Tokens',`${number(response.usage.prompt_tokens)} 输入 / ${number(response.usage.completion_tokens)} 输出`]);
  $('run-metadata').replaceChildren(...meta.map(([label,value])=>{const x=element('span',null,label);x.append(element('strong',null,value));return x;}));
  $('trace-list').replaceChildren(...(response.trace || []).map((t,i)=>{
    const li=element('li');const desc=element('div');desc.append(element('strong',null,t.step),element('p',null,t.detail));
    li.append(element('span','trace-num',String(i+1).padStart(2,'0')),desc,element('span','trace-time',`${number(t.ms)} ms`));return li;
  }));
  const r=currentResult();
  $('diagnostics-data').textContent=JSON.stringify({strategy:state.strategy,request:r?.request,objective:r?.objective,failure_code:r?.failure_code,diagnostics:r?.diagnostics,raw_model_intent:response.raw_intent,validated_intent:response.intent},null,2);
}
function renderAllResults() {
  renderStrategies();renderRoutes();renderReplay();renderTrace();renderBanner();renderGraph();
  const r=currentResult();
  if(state.strategy===state.response.result?.strategy) $('answer').textContent=state.response.answer || '';
  else {
    const name=strategies[state.strategy]?.name;
    $('answer').textContent=r?.status==='ok'?`当前查看「${name}」：在相同端点、带宽与时延约束下，较慢一路为 ${number(r.objective.max_latency_ms)} ms，${r.fault_replay.passed} / ${r.fault_replay.total} 个单风险组失效场景通过。`:`当前查看「${name}」：${r?.message || '无可用结果'}。`;
  }
}

// Curved strokes keep long physical links distinct from intermediate sites.
// Their curvature is visual only; all metrics remain the API's edge values.
function edgeGeometry(edge) {
  const a=state.nodes.get(edge.source),b=state.nodes.get(edge.target);
  if(!a || !b) return null;
  let cx=(a.x+b.x)/2,cy=(a.y+b.y)/2;
  const dx=b.x-a.x,dy=b.y-a.y,len=Math.hypot(dx,dy);
  const otherNodes=state.topology.nodes.filter(n=>n.id!==a.id&&n.id!==b.id);
  const crossesNode=otherNodes.some(n=>{
    const t=((n.x-a.x)*dx+(n.y-a.y)*dy)/(len*len);
    return t>.06 && t<.94 && Math.hypot(n.x-a.x-t*dx,n.y-a.y-t*dy)<30;
  });
  if(crossesNode) {
    const sign=cy<(state.topology.canvas?.height || 380)/2 ? -1:1;
    // Pick the shortest bend with a clear margin from every intermediate
    // node. A fixed bend direction can accidentally pass through another site.
    const offsets=[sign*65,sign*120,sign*180,sign*240,-sign*65,-sign*120,-sign*180];
    const clearance=(candidate)=>Math.min(...otherNodes.map(n=>{
      let minimum=Infinity;
      for(let k=1;k<40;k++) {
        const u=k/40,v=1-u;
        const x=v*v*a.x+2*v*u*cx+u*u*b.x;
        const y=v*v*a.y+2*v*u*candidate+u*u*b.y;
        minimum=Math.min(minimum,Math.hypot(x-n.x,y-n.y));
      }
      return minimum;
    }));
    const chosen=offsets.find(offset=>clearance(cy+offset)>=30);
    cy+=chosen??offsets.reduce((best,x)=>clearance(cy+x)>clearance(cy+best)?x:best,offsets[0]);
  }
  // A long diagonal may graze an intermediate site: the same obstruction
  // rule above sends it into the free space between the upper/lower rows.
  const d=`M ${a.x} ${a.y} Q ${cx} ${cy} ${b.x} ${b.y}`;
  const mx=.25*a.x+.5*cx+.25*b.x,my=.25*a.y+.5*cy+.25*b.y;
  return {d,mx,my,dx,dy};
}
function renderGraph() {
  if(!state.topology) return;
  const svg=$('network-graph'),t=state.topology;
  svg.setAttribute('viewBox',`0 0 ${t.canvas?.width || 680} ${t.canvas?.height || 380}`);
  svg.replaceChildren(svgElement('title',{},'校园光纤双路由规划：蓝色主路由，橙色备路由，红色虚线表示当前失效链路'));
  const paths=currentResult()?.paths || [];
  const failed=currentFailure();const failedIds=new Set(failed?.failed_edge_ids || []);
  const routeSets=paths.map(p=>new Set(p.edge_ids));
  const layers={base:svgElement('g'),routes:svgElement('g'),labels:svgElement('g'),hits:svgElement('g'),nodes:svgElement('g'),failure:svgElement('g')};
  for(const edge of t.edges) {
    const g=edgeGeometry(edge);if(!g) continue;
    const onRoutes=routeSets.map((set,i)=>set.has(edge.id)?i:-1).filter(i=>i>=0);
    const selected=state.selectedEdge===edge.id;
    const broken=failedIds.has(edge.id);
    layers.base.append(svgElement('path',{d:g.d,class:'edge-path',stroke:selected?'#839db4':'#cbd5df','stroke-width':selected?4:1.8,opacity:paths.length&&!onRoutes.length?.65:1}));
    for(const routeIndex of onRoutes) {
      const dead=failed && failed.route_survives[routeIndex]===false;
      layers.routes.append(svgElement('path',{d:g.d,class:'edge-path',stroke:routeIndex===0?'#1764c0':'#e78b25','stroke-width':onRoutes.length>1?(routeIndex===0?6.5:3.3):4.3,opacity:broken?.18:dead?.34:1,'stroke-dasharray':onRoutes.length>1&&routeIndex===1?'8 5':'none'}));
    }
    if(broken) {
      layers.failure.append(svgElement('path',{d:g.d,class:'edge-path',stroke:'#b6393d','stroke-width':3,'stroke-dasharray':'6 5'}));
      layers.failure.append(svgElement('path',{d:`M ${g.mx-4} ${g.my-4} l 8 8 M ${g.mx+4} ${g.my-4} l -8 8`,class:'failure-cross'}));
    }
    if($('show-labels').checked) {
      let lx=g.mx,ly=g.my-8;
      if(Math.abs(g.dx)<30) {lx+=25;ly+=2;}
      if(t.nodes.some(n=>Math.abs(lx-n.x)<44 && Math.abs(ly-(n.y+35))<19)) ly+=30;
      layers.labels.append(svgElement('text',{x:lx,y:ly,class:`edge-label ${onRoutes.length?'on-route':''}`},`${edge.id} · ${number(edge.latency_ms)} ms`));
    }
    const hit=svgElement('path',{d:g.d,class:'edge-hit',tabindex:'0',role:'button','aria-label':`${edge.id}，${site(edge.source)}至${site(edge.target)}，时延${edge.latency_ms}毫秒，带宽${edge.bandwidth_mbps}兆比特每秒`});
    hit.addEventListener('mouseenter',event=>showEdgeTooltip(edge,event));
    hit.addEventListener('mousemove',event=>positionTooltip(event));
    hit.addEventListener('mouseleave',()=>show('graph-tooltip',false));
    hit.addEventListener('click',()=>inspectEdge(edge.id));
    hit.addEventListener('keydown',event=>{if(event.key==='Enter'||event.key===' '){event.preventDefault();inspectEdge(edge.id);}});
    layers.hits.append(hit);
  }
  const request=currentResult()?.request || {};
  const source=request.source,target=request.target;
  for(const n of t.nodes) {
    const endpoint=n.id===source||n.id===target;
    const group=svgElement('g',{class:`graph-node ${endpoint?'endpoint':''}`,tabindex:'0',role:'button','aria-label':site(n.id)});
    group.append(svgElement('circle',{cx:n.x,cy:n.y,r:16.5}));
    group.append(svgElement('text',{x:n.x,y:n.y,class:'node-letter'},n.id));
    group.append(svgElement('text',{x:n.x,y:n.y+35,class:'node-label'},n.label));
    if(endpoint) group.append(svgElement('text',{x:n.x,y:n.y-24,class:'node-role'},n.id===source?'起点':'终点'));
    const select=()=>{show('graph-tooltip',false);$('graph-context').textContent=`${site(n.id)} · 相邻链路：${t.edges.filter(e=>e.source===n.id||e.target===n.id).map(e=>e.id).join('、')}。可在左侧参数表单设置起终点。`;};
    group.addEventListener('click',select);
    group.addEventListener('keydown',e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();select();}});
    layers.nodes.append(group);
  }
  svg.append(layers.base,layers.routes,layers.failure,layers.labels,layers.hits,layers.nodes);
  show('selection-clear',!!state.selectedEdge || !!state.selectedRisk);
  if(state.selectedEdge) renderEdgeInspector();
}
function showEdgeTooltip(edge,event) {
  $('graph-tooltip').textContent=`${edge.id}  ${site(edge.source)} ↔ ${site(edge.target)}\n时延 ${number(edge.latency_ms)} ms · 带宽 ${number(edge.bandwidth_mbps)} Mbps\n${edge.srlgs.map(r=>`${r} ${riskName(r)}`).join(' / ')}`;
  show('graph-tooltip');positionTooltip(event);
}
function positionTooltip(event) {
  const box=$('graph-container').getBoundingClientRect();const tip=$('graph-tooltip');
  const left=Math.min(Math.max(8,event.clientX-box.left+15),box.width-tip.offsetWidth-8);
  const top=Math.min(Math.max(4,event.clientY-box.top-20),box.height-tip.offsetHeight-8);
  tip.style.left=`${left}px`;tip.style.top=`${top}px`;
}
function inspectEdge(id) {state.selectedEdge=state.selectedEdge===id?null:id;show('graph-tooltip',false);renderGraph();renderEdgeInspector();}
function renderEdgeInspector() {
  const edge=state.edges.get(state.selectedEdge);show('edge-inspector',!!edge);if(!edge) return;
  $('edge-inspector').replaceChildren(element('strong',null,`${edge.id} · ${site(edge.source)} ↔ ${site(edge.target)}`),element('span',null,`${number(edge.bandwidth_mbps)} Mbps / ${number(edge.latency_ms)} ms`),element('span',null,edge.srlgs.map(r=>`${r} ${riskName(r)}`).join('、')));
}
function resetView() {
  stopReplay();state.selectedRisk=null;state.selectedEdge=null;show('edge-inspector',false);show('graph-tooltip',false);
  $('graph-context').textContent='教学合成拓扑，非真实设施图。点选链路查看参数与共享风险组。';
  renderGraph();renderReplay();renderBanner();
}
function exportReport() {
  if(!state.response) return;
  const report={application:'纤路 · 校园光纤双路由保护规划',exported_at:new Date().toISOString(),selected_strategy:state.strategy,selected_failure:currentFailure(),viewed_result:currentResult(),response:state.response,topology:state.topology};
  const blob=new Blob([JSON.stringify(report,null,2)],{type:'application/json;charset=utf-8'});
  const url=URL.createObjectURL(blob),a=element('a');a.href=url;a.download=`纤路规划报告_${state.response.run_id || Date.now()}.json`;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
  toast('已导出当前方案、故障场景与完整执行记录');
}

$('tab-language').addEventListener('click',()=>setInputMode('language'));
$('tab-manual').addEventListener('click',()=>setInputMode('manual'));
$('query').addEventListener('input',updateCounter);
document.querySelectorAll('[data-example]').forEach(b=>b.addEventListener('click',()=>{setInputMode('language');$('query').value=examples[b.dataset.example];updateCounter();$('query').focus();show('message',false);}));
$('language-form').addEventListener('submit',event=>{event.preventDefault();const query=$('query').value.trim();if(!query){$('query').focus();return;}submit('/api/ask',{query},'llm');});
$('manual-form').addEventListener('submit',event=>{
  event.preventDefault();
  if($('src').value===$('dst').value) {notice('起点和终点不能相同，请选择两个不同站点。');$('dst').focus();return;}
  submit('/api/solve',{action:$('action').value,src:$('src').value,dst:$('dst').value,bw:Number($('bw').value),limit:Number($('limit').value),risk:$('action').value==='fail'?$('risk').value:null},'manual');
});
$('action').addEventListener('change',()=>show('risk-field',$('action').value==='fail'));
$('swap').addEventListener('click',()=>{const source=$('src').value;$('src').value=$('dst').value;$('dst').value=source;});
$('cancel-request').addEventListener('click',()=>state.controller?.abort());
document.querySelectorAll('.result-tabs button').forEach(b=>b.addEventListener('click',()=>setResultPanel(b.dataset.panel)));
$('show-labels').addEventListener('change',renderGraph);
$('reset-view').addEventListener('click',resetView);
$('selection-clear').addEventListener('click',resetView);
$('prev-risk').addEventListener('click',()=>{stopReplay();stepRisk(-1);});
$('next-risk').addEventListener('click',()=>{stopReplay();stepRisk(1);});
$('play-replay').addEventListener('click',togglePlayback);
$('fullscreen').addEventListener('click',async()=>{try{if(document.fullscreenElement) await document.exitFullscreen();else await $('graph-container').requestFullscreen();}catch(_){toast('当前浏览器不支持全屏，可使用浏览器缩放查看。');}});
$('export-json').addEventListener('click',exportReport);
$('print-report').addEventListener('click',()=>{stopReplay();window.print();});
document.addEventListener('visibilitychange',()=>{if(document.hidden)stopReplay();});
window.addEventListener('beforeprint',stopReplay);
updateCounter();
Promise.allSettled([loadTopology(),loadHealth()]);
