'use strict';
const state = {token:'', items:[], status:{}, dashboard:{}, runs:[], setup:{}, goals:[], output:'', filename:'zero-checklist.txt'};
const $ = (selector, root=document) => root.querySelector(selector);
const $$ = (selector, root=document) => [...root.querySelectorAll(selector)];
const kindNames = {grant:'지원사업',bounty:'유급 과업',coupon:'상품권 · 환급',event:'이벤트',saving:'비용 절감'};
const kindIcons = {grant:'◇',bounty:'⌘',coupon:'▱',event:'✧',saving:'↘'};
const decisions = {ready:'준비 가능',review:'추가 확인',blocked:'제외'};
const statusWords = {unknown:'미확인',eligible:'해당 · 입력 기준',ineligible:'불가',allowed:'허용 · 입력 기준',prohibited:'금지'};
function el(tag, text, className) {const item=document.createElement(tag);if(text!==undefined&&text!==null)item.textContent=String(text);if(className)item.className=className;return item;}
function clear(node) {node.replaceChildren();}
function money(value,currency='KRW') {if(value===null||value===undefined)return '미확인';const n=Number(value);return Number.isFinite(n)?new Intl.NumberFormat('ko-KR',{style:'currency',currency,maximumFractionDigits:currency==='KRW'?2:2}).format(n):'미확인';}
function badge(text,kind='neutral'){return el('span',text,`badge ${kind}`);}
function notice(text) {const n=$('#notice');n.textContent=text;n.hidden=!text;}
function dateLabel(value){return value?new Date(value).toLocaleString('ko-KR',{timeZone:'Asia/Seoul'}):'미확인';}
function showPage(name) {$$('.page').forEach(node=>{node.hidden=node.id!==`page-${name}`;node.classList.toggle('active',!node.hidden);});$$('.nav-link').forEach(node=>node.classList.toggle('active',node.dataset.page===name));$('#page-label').textContent={today:'오늘 할 일',overview:'대시보드',discover:'기회 탐색',plan:'실행 계획',ledger:'성과 · 비용'}[name];notice('');}
function openDialog(id){const dialog=$(id);if(!dialog.open)dialog.showModal();}
function safeLink(url,text){const link=el('a',text);try{const u=new URL(url);if(['https:','http:'].includes(u.protocol))link.href=u.href;}catch{}link.target='_blank';link.rel='noopener noreferrer';return link;}
async function api(path, options={}) {
  const headers={...(options.headers||{})};
  if(state.token)headers.Authorization=`Bearer ${state.token}`;
  if(options.body&&!(options.body instanceof FormData))headers['Content-Type']='application/json';
  const response=await fetch(`/api${path}`,{...options,headers});
  if(!response.ok){let message=`요청 실패 (${response.status})`;try{const data=await response.json();message=typeof data.detail==='string'?data.detail:Array.isArray(data.detail)?data.detail.map(e=>e.msg).join(' · '):message;}catch{}if(response.status===401)openDialog('#settings-dialog');throw new Error(message);}
  if(options.raw)return response;
  return response.json();
}
async function task(button,fn) {const original=button?.textContent;if(button){button.disabled=true;button.textContent='처리 중…';}notice('');$$('.dialog-error').forEach(n=>n.remove());try{await fn();}catch(error){const message=error.message||'요청을 완료하지 못했습니다.';const active=$$('dialog[open]').at(-1);if(active){const box=el('div',message,'result-note dialog-error');box.setAttribute('role','alert');active.prepend(box);active.scrollTop=0;}else notice(message);}finally{if(button){button.disabled=false;button.textContent=original;}}}
function empty(target,title,description,buttonLabel,action){clear(target);const box=el('div',null,'empty-state');box.append(el('div','⌁','empty-icon'),el('strong',title),el('p',description));if(buttonLabel){const button=el('button',buttonLabel,'secondary');button.onclick=action;box.append(button);}target.append(box);}
function renderOpportunity(item,compact=false){const card=el('article',null,'opportunity-card');card.tabIndex=0;card.setAttribute('role','button');card.setAttribute('aria-label',`${item.title} 상세 보기`);const info=el('div',null,'card-main');info.append(el('strong',item.title),el('p',`${kindNames[item.kind]} · ${item.source==='manual'?'직접 등록':item.source} · 자격 ${statusWords[item.eligibility]}`));const amount=el('div',null,'card-money');amount.append(el('strong',money(item.reward_amount,item.currency)),el('small',item.reward_amount===null?'보상 미확인':'보상 기준액'));card.append(el('span',kindIcons[item.kind]||'◇','card-kind'),info,amount);card.onclick=()=>showDetail(item.id);card.onkeydown=(event)=>{if(event.key==='Enter'||event.key===' '){event.preventDefault();showDetail(item.id);}};return card;}
function renderItems(){for(const [target,items]of[[$('#overview-items'),state.items.slice(0,4)],[$('#opportunity-list'),state.items]]){clear(target);if(items.length)items.forEach(item=>target.append(renderOpportunity(item)));else empty(target,'아직 가져온 기회가 없습니다.','공식 데이터 연결 또는 직접 등록으로 첫 기회를 추가하세요.','실제 공고 등록하기',()=>openDialog('#opportunity-dialog'));}$('#item-count').textContent=String(state.items.length);}
function renderConnections(){const target=$('#connector-status');clear(target);const rows=[['정부24 공공서비스','필요할 때 추가 연결',state.status.gov24_configured],['GitHub 공개 과업','저장소 목록 없이 탐색',state.status.github_public_discovery_available],['AI 분석 · 초안',state.status.llm_model_cheap||'무료 연결에서 자동 선택',state.setup.llm_ready],['작업 · 비용 기록','기본 로컬 기록 사용',state.status.local_telemetry_available]];rows.forEach(([name,detail,ready])=>{const row=el('div',null,'connection-row'),label=el('div',name,'connection-name');label.append(el('small',detail));row.append(label,badge(ready?'준비됨':'추가 연결',ready?'good':'neutral'));target.append(row);});$('#connection-badge').textContent='워크스페이스 연결';$('#connection-badge').className='badge good';}
function amountRow(name,value){const row=el('div',null,'amount-row');row.append(el('span',name),el('strong',value));return row;}
function renderDashboard(){const d=state.dashboard;$('#metric-opps').textContent=`${d.opportunity_count||0}건`;$('#metric-runs').textContent=`${d.run_count||0}회`;$('#metric-reward').textContent=money(d.reported_outcomes_by_currency?.KRW||'0');$('#metric-cost').textContent=money(d.costs?.measured_cost_krw||'0');const costs=$('#cost-summary');clear(costs);costs.append(amountRow('일일 한도',money(state.status.daily_budget_krw)),amountRow('오늘 사용 · 예약',money(d.costs?.daily_committed_krw)),amountRow('미확정 예약 비용',money(d.costs?.unresolved_reservations_krw)),amountRow('비용 미확인 호출',`${d.costs?.unknown_cost_calls||0}회`));const calls=$('#cost-calls');clear(calls);for(const charge of d.costs?.provider_reported_costs||[]){if(Number(charge.cost_usd)>0)costs.append(amountRow('제공자 보고 비용 · USD',money(charge.cost_usd,'USD')));}for(const guard of d.costs?.free_cost_guards||[]){costs.append(el('p',`무료 경로 중지 · ${guard.provider}에서 ${money(guard.cost_usd,'USD')} 비용 보고. 원장과 제공자 내역을 확인하세요.`,'result-note'));}if(!d.costs?.recent_calls?.length){calls.append(el('p','아직 모델 호출이 없습니다.','form-note'));return;}const table=el('table'),thead=el('thead'),tr=el('tr');['시각','모델','입력 / 출력 토큰','금액','상태'].forEach(x=>tr.append(el('th',x)));thead.append(tr);table.append(thead);const body=el('tbody');d.costs.recent_calls.forEach(call=>{const row=el('tr');[dateLabel(call.created_at),call.model,`${call.input_tokens??'—'} / ${call.output_tokens??'—'}`,call.cost_krw===null?`예약 ${money(call.reserved_krw)}`:money(call.cost_krw),call.status==='measured'?'사용량 확인':'비용 미확정'].forEach(x=>row.append(el('td',x)));body.append(row);});table.append(body);calls.append(table);}
async function refresh(){const [status,items,dashboard,runs,outcomes,setup,goals]=await Promise.all([api('/status'),api('/opportunities'),api('/dashboard'),api('/runs'),api('/outcomes'),api('/setup/status'),api('/goals')]);Object.assign(state,{status,items,dashboard,runs,setup,goals});renderConnections();renderItems();renderDashboard();renderOutcomes(outcomes);renderSetup();renderGoals();if(runs.length)renderPlan(runs[0]);else empty($('#plan-results'),'기회가 준비되면 계획을 실행하세요.','예산과 시간을 기준으로 조건을 검토합니다.');}
function output(title,content,filename='zero-result.txt'){state.output=typeof content==='string'?content:JSON.stringify(content,null,2);state.filename=filename;$('#output-title').textContent=title;$('#output-content').textContent=state.output;openDialog('#output-dialog');}
function download(content,type,filename){const blob=new Blob([content],{type});const a=document.createElement('a');a.href=URL.createObjectURL(blob);a.download=filename;document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(a.href),500);}
function actionButton(label,fn,primary=false){const button=el('button',label,primary?'primary':'secondary');button.type='button';button.onclick=()=>task(button,fn);return button;}
async function createChecklist(id){const result=await api(`/opportunities/${id}/checklist`,{method:'POST'});output('신청 준비 체크리스트',result.content,'zero-checklist.md');}
async function calendar(id){const response=await api(`/opportunities/${id}/deadline.ics`,{raw:true});download(await response.text(),'text/calendar;charset=utf-8','zero-deadline.ics');}
async function assist(id,mode){const result=await api(`/opportunities/${id}/assist`,{method:'POST',body:JSON.stringify({mode})});output(mode==='draft'?'AI 초안 · 독립 검토':'AI 근거 정리',result,'zero-ai-result.json');await refresh();}
function showDetail(id){const item=state.items.find(x=>x.id===id);if(!item)return;$('#detail-title').textContent=item.title;const body=$('#detail-body');clear(body);body.append(badge(kindNames[item.kind]),el('p',item.summary||'요약 정보가 없습니다.','detail-summary'),safeLink(item.source_url,'원문 열기 ↗'));const grid=el('div',null,'detail-grid');grid.append(amountRow('보상 기준액',money(item.reward_amount,item.currency)),amountRow('참가 자격',statusWords[item.eligibility]),amountRow('초기 자본',money(item.upfront_cost,item.currency)),amountRow('수수료',money(item.fee,item.currency)),amountRow('마감',dateLabel(item.deadline)),amountRow('자동화 허용',statusWords[item.automation_permission]));body.append(grid);const actions=el('div',null,'detail-actions');actions.append(actionButton('체크리스트 생성',()=>createChecklist(item.id),true),actionButton('AI 근거 정리',()=>assist(item.id,'checklist')),actionButton('AI 초안 · 검토',()=>assist(item.id,'draft')));if(item.deadline)actions.append(actionButton('마감 일정 저장',()=>calendar(item.id)));body.append(actions,el('p',state.status.llm_provider==='custom'?'사용자 연결 모델은 설정한 단가와 예산을 적용합니다. 체크리스트와 일정 파일은 로컬에서 생성합니다.':'AI 작업은 확인된 무료 경로와 호출 한도를 적용합니다. 체크리스트와 일정 파일은 로컬에서 생성합니다.','form-note'));item.evidence.forEach(source=>{const box=el('div',null,'evidence');box.append(safeLink(source.url,source.title),el('small',` · ${dateLabel(source.retrieved_at)} · ${source.source_kind}`),el('pre',source.excerpt||'본문 미확보'));body.append(box);});if(item.evidence.length)body.append(assessmentForm(item));if(item.kind==='coupon')body.append(couponForm(item));openDialog('#detail-dialog');}
function couponForm(item){const form=el('form');form.append(el('h3','입력한 정책으로 환불액 계산'));function field(label,name,type,value=''){const l=el('label',label),input=el('input');input.name=name;input.type=type;input.value=value;input.required=true;if(type==='number'){input.min='0';input.step='0.01';}l.append(input);form.append(l);return input;}field('환불 기준액','base','number',item.reward_amount??'');const rate=field('환불 비율 (%)','rate','number');rate.max='100';field('정책 원문 URL','url','url',item.source_url);field('정책의 적용 조건 원문','excerpt','text');field('해당 조건을 충족하는 이유','reason','text');const label=el('label','정책이 내 상품권에 적용됨을 직접 확인했습니다.','check-label'),check=el('input');check.type='checkbox';check.name='confirmed';label.prepend(check);form.append(label);const button=el('button','조건부 계산','secondary');button.type='submit';form.append(button);form.onsubmit=event=>{event.preventDefault();task(button,async()=>{const f=new FormData(form);const result=await api('/coupons/calculate',{method:'POST',body:JSON.stringify({base_amount:f.get('base'),refund_rate:String(Number(f.get('rate'))/100),currency:item.currency,policy_url:f.get('url'),policy_title:item.title,policy_excerpt:f.get('excerpt'),applicability_confirmed:check.checked,applicability_reason:f.get('reason')})});output('환불액 계산 · 실제 환불 아님',result);});};return form;}
function renderPlan(run){const target=$('#plan-results');clear(target);const title=el('div',null,'section-heading');title.append(el('h2','공통 엔진 검토 결과'),badge(`${dateLabel(run.created_at)}`));target.append(title);const stages=el('div',null,'steps-log');run.events.forEach(event=>stages.append(el('span',event.message,'step-chip')));target.append(stages);run.items.forEach(item=>{const card=el('article',null,'plan-item'),header=el('header');header.append(el('h3',item.title),badge(decisions[item.decision],{ready:'good',review:'warning',blocked:'danger'}[item.decision]));card.append(header);const reasons=el('ul',null,'reason-list');item.reasons.forEach(r=>reasons.append(el('li',r)));card.append(reasons,amountRow('조건부 예상 순가치',money(item.estimated_net_krw)));const buttons=el('div',null,'plan-steps');item.steps.filter(step=>step.executable).forEach(step=>{if(step.tool==='prepare_checklist')buttons.append(actionButton('체크리스트 준비',()=>createChecklist(item.opportunity_id)));if(step.tool==='export_calendar')buttons.append(actionButton('일정 파일 저장',()=>calendar(item.opportunity_id)));});buttons.append(actionButton('원문 · 세부사항',async()=>showDetail(item.opportunity_id)));card.append(buttons);target.append(card);});}
function renderOutcomes(items){const target=$('#outcomes-list');clear(target);if(!items.length){empty(target,'아직 기록한 성과가 없습니다.','실제로 받은 금액이나 확인한 절감액만 기록하세요.');return;}items.forEach(outcome=>{const v=outcome.request,item=state.items.find(x=>x.id===v.opportunity_id),row=el('div',null,'amount-row'),info=el('div');info.append(el('strong',item?.title||v.opportunity_id),el('p',`${dateLabel(v.received_at)} · 사용자 기록`,'form-note'));row.append(info,el('strong',money(v.amount,v.currency)));target.append(row);});}
$$('.nav-link').forEach(button=>button.onclick=()=>showPage(button.dataset.page));
$$('.close-dialog').forEach(button=>button.onclick=()=>button.closest('dialog').close());
$('#open-settings').onclick=()=>openDialog('#settings-dialog');
$('#overview-discover').onclick=()=>showPage('discover');
$('#overview-add').onclick=$('#add-opportunity').onclick=()=>openDialog('#opportunity-dialog');
$('#open-ocr').onclick=()=>openDialog('#ocr-dialog');
$('#refresh').onclick=()=>task($('#refresh'),refresh);
$('#settings-form').onsubmit=event=>{event.preventDefault();state.token=new FormData(event.target).get('token');task($('button[type=submit]',event.target),async()=>{await refresh();$('#settings-dialog').close();event.target.reset();});};
$('#opportunity-form').onsubmit=event=>{event.preventDefault();const form=event.target,f=new FormData(form);const payload={kind:f.get('kind'),title:f.get('title'),source_url:f.get('source_url'),summary:f.get('summary'),currency:f.get('currency'),eligibility:f.get('eligibility'),automation_permission:f.get('automation_permission'),eligibility_reasons:f.get('eligibility_reason')?[f.get('eligibility_reason')]:[]};for(const key of ['reward_amount','upfront_cost','fee','human_minutes'])payload[key]=f.get(key)===''?null:f.get(key);payload.deadline=f.get('deadline')?new Date(f.get('deadline')).toISOString():null;task($('button[type=submit]',form),async()=>{await api('/opportunities',{method:'POST',body:JSON.stringify(payload)});$('#opportunity-dialog').close();form.reset();await refresh();showPage('discover');notice('사용자가 제공한 실제 정보로 등록했습니다. 미확인 조건은 검토 대상으로 남겨둡니다.');});};
$('#discover-form').onsubmit=event=>{event.preventDefault();const form=event.target,f=new FormData(form);task($('button[type=submit]',form),async()=>{const source=f.get('source'),result=await api('/discover',{method:'POST',body:JSON.stringify({sources:source==='all'?['gov24','github']:[source],keyword:f.get('keyword'),page:Number(f.get('page')),per_page:20})});const notes=$('#discovery-results');clear(notes);result.results.forEach(r=>notes.append(el('div',`${r.source}: ${r.status==='ok'?`${r.opportunities.length}건 수집`:r.status==='not_configured'?'연결 미설정':'수집 실패'} · ${r.message}`,'result-note')));await refresh();});};
$('#plan-form').onsubmit=event=>{event.preventDefault();const form=event.target,f=new FormData(form);task($('button[type=submit]',form),async()=>{const result=await api('/runs',{method:'POST',body:JSON.stringify({max_upfront_krw:f.get('capital'),max_human_minutes:f.get('minutes'),time_value_per_hour_krw:f.get('hourly'),max_actions:Number(f.get('actions'))})});await refresh();renderPlan(result);});};
$('#ocr-form').onsubmit=event=>{event.preventDefault();task($('button[type=submit]',event.target),async()=>{const result=await api('/documents/ocr',{method:'POST',body:new FormData(event.target)});$('#ocr-dialog').close();output('로컬 OCR 결과',result,'zero-ocr.txt');});};
$('#download-output').onclick=()=>download(state.output,'text/plain;charset=utf-8',state.filename);
$('#record-outcome').onclick=()=>{if(!state.items.length){notice('성과와 연결할 실제 항목을 먼저 등록하세요.');return;}const select=$('#outcome-select');clear(select);state.items.forEach(item=>{const option=el('option',item.title);option.value=item.id;select.append(option);});openDialog('#outcome-dialog');};
$('#outcome-form').onsubmit=event=>{event.preventDefault();const form=event.target,f=new FormData(form),payload=Object.fromEntries(f);payload.received_at=new Date(payload.received_at).toISOString();payload.idempotency_key=crypto.randomUUID();task($('button[type=submit]',form),async()=>{await api('/outcomes',{method:'POST',body:JSON.stringify(payload)});$('#outcome-dialog').close();form.reset();await refresh();});};
task(null,bootstrap);

const stepNames={queued:'대기',running:'진행 중',succeeded:'완료',completed:'완료',ready:'준비됨',waiting_user:'내 확인 필요',failed:'실패',error:'확인 필요',skipped:'이번에는 생략',not_started:'시작 전'};
function stepBadge(status){return badge(stepNames[status]||'확인 중',['succeeded','completed','ready'].includes(status)?'good':['waiting_user','error','failed'].includes(status)?'warning':'neutral');}
function renderSetup(){
  const target=$('#setup-tasks');clear(target);
  if(!state.setup.tasks?.length){target.append(el('p','오늘 할 일을 실행하면 사용 가능한 연결과 모델을 자동으로 확인합니다.','form-note'));}
  for(const entry of state.setup.tasks||[]){const row=el('div',null,'setup-task'),body=el('div');body.append(el('strong',entry.title),el('p',entry.message||''));row.append(body,stepBadge(entry.status));target.append(row);}
  $('#connect-free').textContent=state.setup.llm_ready?'무료 AI 다시 연결':'무료 AI 연결';
  const next=$('#next-action');clear(next);
  const goal=state.goals[0];let action=goal?.next_action||state.setup.next_action;
  if(goal?.status==='waiting_user'&&state.setup.llm_ready&&goal.steps?.some(step=>step.id==='setup'&&step.status!=='succeeded'))action={id:'resume_goal',label:'연결을 마쳤습니다. 남은 AI 준비를 이어가세요.'};
  if(action){next.append(el('strong',action.label||'다음 단계 확인'),el('p',goal?.status==='waiting_user'?'이미 준비한 결과는 아래에 보관했습니다. 필요한 연결을 마치면 남은 단계부터 이어갑니다.':'필요한 연결만 확인하면 ZERO가 다음 단계를 처리합니다.','form-note'));
    if(action.id?.includes('openrouter')||action.id?.includes('connect_llm')||action.id==='choose_free_provider')next.append(actionButton('무료 AI 연결',connectFree,true));
    else if(['prepare','prepare_setup'].includes(action.id))next.append(actionButton('자동 준비 시작',()=>prepareWorkspace('auto'),true));
    else if(action.id==='inspect_costs')next.append(actionButton('비용 기록 확인',async()=>showPage('ledger')));
    else if(action.id==='resume_goal')next.append(actionButton('남은 작업 이어서 실행',()=>resumeGoal(goal.id),true));
    else if(action.id==='add_source')next.append(actionButton('공고 · 검색 결과 확인',async()=>showPage('discover')));
    else next.append(actionButton('준비 결과 확인',async()=>$('#goal-results').scrollIntoView({behavior:'smooth'})));
  }else{next.append(el('strong','맡길 준비가 되었습니다.'),el('p','관심 키워드를 입력하거나 비워두고 오늘 할 일을 실행하세요.','form-note'));}
}
function renderGoals(){
  const target=$('#goal-results');clear(target);
  if(!state.goals.length){empty(target,'아직 맡긴 작업이 없습니다.','위에서 실행하면 실제 탐색과 문서 준비 결과가 여기에 모입니다.');return;}
  for(const goal of state.goals.slice(0,5)){
    const card=el('article',null,'goal-card'),header=el('div',null,'goal-header'),heading=el('div');
    heading.append(el('h3',goal.request?.title||'오늘의 경제활동 준비'),el('small',dateLabel(goal.created_at)));header.append(heading,stepBadge(goal.status));card.append(header);
    const summary=goal.summary||{};card.append(el('p',`수집 ${summary.discovered_count||0}건 · 준비 ${summary.prepared_opportunities||0}건 · 결과물 ${summary.artifact_count||0}개`,'goal-summary'));
    const list=el('ol',null,'goal-step-list');for(const step of goal.steps||[]){const row=el('li'),body=el('div');body.append(el('strong',step.title),el('p',step.message||'실행 순서를 기다리고 있습니다.'));row.append(stepBadge(step.status),body);list.append(row);}card.append(list);
    const files=el('div',null,'goal-files');for(const artifact of goal.artifacts||[]){const item=state.items.find(x=>x.id===artifact.opportunity_id),name={checklist:'체크리스트',calendar:'마감 일정',assistance:'AI 초안 · 검토'}[artifact.kind]||'준비 결과';files.append(actionButton(`${name} · ${(item?.title||'과업').slice(0,38)}`,async()=>{const result=await api(`/artifacts/${artifact.id}`);output(name,artifact.kind==='assistance'?result:result.content??result,artifact.kind==='calendar'?'zero-deadline.ics':artifact.kind==='checklist'?'zero-checklist.md':'zero-ai-result.json');}));}card.append(files);
    if(['waiting_user','failed'].includes(goal.status))card.append(actionButton('남은 작업 이어서 실행',()=>resumeGoal(goal.id)));
    target.append(card);
  }
}
async function connectFree(){
  const pending=state.goals.find(goal=>['waiting_user','failed'].includes(goal.status));
  if(pending)sessionStorage.setItem('zero_pending_goal',pending.id);
  const result=await api('/setup/openrouter/start',{method:'POST'}),url=new URL(result.authorization_url);
  if(url.origin!=='https://openrouter.ai'||url.pathname!=='/auth')throw new Error('공식 로그인 주소를 확인하지 못했습니다.');
  window.location.assign(url.href);
}
async function withGoalProgress(work){
  let polling=false;
  const timer=setInterval(async()=>{if(polling)return;polling=true;try{state.goals=await api('/goals');renderGoals();}catch{}finally{polling=false;}},3000);
  try{await work();}finally{clearInterval(timer);await refresh();}
}
async function resumeGoal(id){await withGoalProgress(()=>api(`/goals/${id}/resume`,{method:'POST'}));}
async function prepareWorkspace(provider_preference){await api('/setup/prepare',{method:'POST',body:JSON.stringify({provider_preference})});await refresh();}
async function bootstrap(){
  await fetch('/api/session/local',{method:'POST',headers:{'X-Zero-Local':'1'}});
  await refresh();
  const params=new URLSearchParams(location.search),connection=params.get('connection');
  if(connection){history.replaceState(null,'',location.pathname);const pending=sessionStorage.getItem('zero_pending_goal');sessionStorage.removeItem('zero_pending_goal');if(connection==='connected'&&pending)await resumeGoal(pending);else if(connection!=='connected')notice('연결 확인이 끝나지 않았습니다. 자동 설정 상태에서 필요한 단계를 확인하세요.');}
}
$('#goal-form').onsubmit=event=>{event.preventDefault();const form=event.target,values=new FormData(form);task($('button[type=submit]',form),async()=>withGoalProgress(()=>api('/goals',{method:'POST',body:JSON.stringify({keyword:values.get('keyword'),max_items:Number(values.get('max_items')),idempotency_key:crypto.randomUUID()})})));};
$('#auto-setup').onclick=()=>task($('#auto-setup'),()=>prepareWorkspace('auto'));
$('#prefer-local').onclick=()=>task($('#prefer-local'),()=>prepareWorkspace('ollama'));
$('#connect-free').onclick=()=>task($('#connect-free'),connectFree);
$('#gov24-form').onsubmit=event=>{event.preventDefault();const form=event.target;task($('button[type=submit]',form),async()=>{const key=new FormData(form).get('key');form.reset();await api('/setup/gov24',{method:'POST',body:JSON.stringify({key})});await refresh();$('#settings-dialog').close();notice('정부24 연결 시험 결과를 자동 설정 상태에 반영했습니다.');});};

function assessmentForm(item){
 const details=el('details',null,'assessment-panel');details.append(el('summary','원문 대조 · 판단 결과 기록'));
 details.append(el('p','직접 확인한 원문과 수치를 기록하면 조건부 순가치 비교에 사용합니다. 출처가 공식 검증된 것으로 바뀌지는 않습니다. 모르는 값은 비워두세요.','form-note'));
 const form=el('form'),grid=el('div',null,'form-grid');
 const sourceLabel=el('label','인용할 원문','span-2'),select=el('select');select.name='evidence_index';item.evidence.forEach((e,index)=>{const option=el('option',e.title);option.value=String(index);select.append(option);});sourceLabel.append(select);grid.append(sourceLabel);
 const quoteLabel=el('label','금액이 명시된 원문 그대로','span-2'),quote=el('textarea');quote.name='source_quote';quote.required=true;quote.rows=3;quote.maxLength=6000;quote.value=item.evidence[0].excerpt.slice(0,6000);quoteLabel.append(quote);grid.append(quoteLabel);select.onchange=()=>{quote.value=item.evidence[Number(select.value)].excerpt.slice(0,6000);};
 const numberFields=[['보상 기준액','reward_amount',item.reward_amount],['지급 확률 (0~1, 추측 금지)','payout_probability',item.payout_probability],['초기 투입 비용','upfront_cost',item.upfront_cost],['수수료','fee',item.fee],['직접 할 일의 시간 (분)','human_minutes',item.human_minutes],['향후 Agent 실행 비용 추정 (원)','estimated_execution_cost_krw',item.estimated_execution_cost_krw]];
 for(const [label,name,value]of numberFields){const l=el('label',label),input=el('input');input.name=name;input.type='number';input.min='0';input.step='0.000001';input.value=value??'';if(name==='reward_amount')input.required=true;if(name==='payout_probability')input.max='1';l.append(input);grid.append(l);}
 function textField(label,name,value=''){const l=el('label',label,'span-2'),input=el('input');input.name=name;input.value=value;input.maxLength=1000;l.append(input);grid.append(l);}
 textField('지급 확률의 근거 (모르면 확률도 비워두기)','probability_reason',item.metadata?.human_assessment?.probability_reason||'');
 function choice(label,name,options,value){const l=el('label',label),s=el('select');s.name=name;for(const [v,t]of options){const o=el('option',t);o.value=v;s.append(o);}s.value=value;l.append(s);grid.append(l);}
 choice('참가 자격','eligibility',[['unknown','미확인'],['eligible','직접 확인 · 해당'],['ineligible','직접 확인 · 불가']],item.eligibility);
 choice('자동화 허용','automation_permission',[['unknown','미확인'],['allowed','원문상 허용 확인'],['prohibited','원문상 금지']],item.automation_permission);
 textField('자격 판단 근거','eligibility_reason',item.eligibility_reasons.join(' '));textField('자동화 허용·금지 판단 근거','automation_reason',item.metadata?.human_assessment?.automation_reason||'');
 form.append(grid);const checkLabel=el('label','원문과 적용 조건을 직접 대조했습니다.','check-label'),check=el('input');check.type='checkbox';check.required=true;checkLabel.prepend(check);form.append(checkLabel);const button=el('button','검토 결과 저장','secondary');button.type='submit';form.append(button);
 form.onsubmit=event=>{event.preventDefault();const payload=Object.fromEntries(new FormData(form));payload.evidence_index=Number(payload.evidence_index);payload.confirmed_against_source=check.checked;for(const [,name]of numberFields)if(payload[name]==='')payload[name]=null;task(button,async()=>{await api(`/opportunities/${item.id}/assessment`,{method:'POST',body:JSON.stringify(payload)});await refresh();showDetail(item.id);});};details.append(form);return details;
}
