'use strict';
const $ = id => document.getElementById(id);
const states = {held:'Held',waiting:'Waiting for Google Sheets',sending:'Sending to printer',sent:'Sent to printer',cancelled:'Canceled',review:'Needs review'};
const projects = ['Administrative/Office/Billing','Corporate/Retainer','Litigation','SEC','BIR','Special Project','Others'];
const fields = ['requester','clientName','other','caseTitle','caseNo','projectName','notes','document','color','paper','pages','copies'];
let key = location.hash.slice(1) || sessionStorage.getItem('session');
if (key) sessionStorage.setItem('session', key);
history.replaceState(null,'',location.pathname);
let jobs=[], directory=[], selected=null, previous='', busy=false, clearing=false, refreshRequest=null, demo=false, assignmentBlocked=false;
const drafts=new Map();
for (const type of projects) {
  const label=document.createElement('label'), input=document.createElement('input');
  input.type='radio';input.name='project';input.value=type;input.required=true;
  label.append(input,document.createTextNode(type));$('projects').append(label);
}
function radio(name) {return document.querySelector('input[name="'+name+'"]:checked')?.value || '';}
function setRadio(name,value) {document.querySelectorAll('input[name="'+name+'"]').forEach(el=>{el.checked=el.value===value;});}
async function api(body) {
  const res=await fetch('/api',{method:'POST',headers:{'Content-Type':'application/json',Authorization:'Bearer '+key},body:JSON.stringify(body)});
  if(res.status===403) throw Error('Open Print Logger from the desktop shortcut to reconnect.');
  const data=await res.json();
  if(!res.ok) throw Error(data.error || 'Print Logger could not process this request.');
  return data;
}
function note(id,message) {$(id).textContent=message;$(id).hidden=!message;}
function current() {return jobs.find(j=>j.id===selected);}
function statusText(job) {
  if(job.confirmationFor)return 'Confirm before printing';
  return job.waitingForPrinter?'Waiting for printer':states[job.state];
}
function readForm() {
  const form=Object.fromEntries(fields.map(k=>[k,$(k).value]));
  return {...form,requesterMode:radio('requesterMode'),project:radio('project')};
}
function conditions() {
  const p=radio('project'), person=radio('requesterMode')==='another';
  const rules={requester:person,other:p==='Others',caseTitle:p==='Litigation',caseNo:p==='Litigation',projectName:!!p && p!==projects[0] && p!=='Litigation'};
  for(const [id,show] of Object.entries(rules)){
    $(id==='requester'?'employeeField':id+'Field').hidden=!show;
    $(id).required=show; if(!show) $(id).value='';
  }
  $('office').hidden=p!==projects[0];
  const client=$('clientName');
  if(p===projects[0]) client.value='Office';
  else if(client.dataset.office==='true') client.value='';
  client.dataset.office=String(p===projects[0]);
  client.readOnly=p===projects[0] || current()?.state!=='held';
  enableSubmit();
}
function enableSubmit() {
  const job=current();
  if(job?.state==='held' && !job.pages && job.renderedImpressions) {
    const copies=Number($('copies').value), pages=$('pages');
    const derived=Number.isInteger(copies) && copies>0 && job.renderedImpressions%copies===0;
    if(derived) pages.value=job.renderedImpressions/copies;
    else if(pages.readOnly) pages.value='';
    pages.readOnly=derived;
    $('countsHint').textContent=job.renderedImpressions+' rendered pages in total. Confirm the copies to calculate pages per copy.';
  }
  $('submit').disabled=busy || assignmentBlocked || !!$('form').querySelector(':invalid');
}
$('form').addEventListener('input',enableSubmit);
$('form').addEventListener('change',conditions);
function enableClearFinished() {
  $('clearFinished').disabled=clearing || !jobs.some(j=>j.state==='sent'||j.state==='cancelled');
}
function list() {
  const nav=$('jobs');nav.replaceChildren();
  $('count').textContent=String(jobs.filter(j=>j.state==='held'||j.state==='waiting').length);
  enableClearFinished();
  for (const j of jobs) {
    const b=document.createElement('button'), title=document.createElement('strong'), status=document.createElement('small');
    b.type='button';b.className='job';b.setAttribute('aria-current',String(j.id===selected));
    title.textContent=j.saved?.document||j.document||'Untitled document';status.textContent=statusText(j);
    b.append(title,status);b.onclick=()=>{
      if(current()?.state==='held')drafts.set(selected,readForm());
      selected=j.id;previous='';render();$('title').focus();
    };nav.append(b);
  }
}
function render() {
  const j=current();
  const signature=JSON.stringify([selected,j?.state,j?.error,j?.owner,directory,assignmentBlocked,jobs.map(x=>[x.id,statusText(x)])]);
  if(signature===previous)return;
  const priorSelection=$('form').dataset.job;
  if(j?.state==='held'&&priorSelection===j.id&&previous) drafts.set(j.id,readForm());
  previous=signature;list();
  $('empty').hidden=!!j;$('detail').hidden=!j;
  if(!j){$('emptyText').textContent='Print to a managed Print Logger queue to start a log.';return;}
  $('form').dataset.job=j.id;
  const held=j.state==='held', saved=j.saved||{}, draft=held?(drafts.get(j.id)||saved):saved;
  $('title').textContent=saved.document||j.document||'Untitled document';$('title').tabIndex=-1;
  $('status').textContent=statusText(j);$('message').textContent=j.error || ({
    held:'Complete the log to release this document.',waiting:'Your form is saved locally. The document stays held until Google Sheets confirms.',
    sending:'The log is saved. Sending the document to the printer.',sent:demo?'Demo complete. The print job was simulated.':'Job sent. Check the printer for completed output.',
    cancelled:'This print job was canceled.',review:'Check the destination printer before reprinting.'
  })[j.state];
  $('owner').value=j.owner;$('printer').value=j.printer;
  $('date').value=j.processed?new Date(j.processed).toLocaleString():'Set on submission';
  setRadio('requesterMode',draft.requesterMode||(saved.requester && saved.requester!==j.owner?'another':'self'));
  setRadio('project',draft.project||'');
  $('clientName').dataset.office='false';
  const people=directory.slice();
  if(!held && saved.requester && !people.some(e=>e.email===saved.requesterEmail))
    people.push({name:saved.requester,email:saved.requesterEmail||saved.requester});
  $('requester').replaceChildren(new Option('Select an employee',''),...people.map(e=>new Option(e.name+' · '+e.email,e.email)));
  const suggestions=held?{pages:j.suggestedPages,copies:j.suggestedCopies}:{};
  for(const field of fields) $(field).value=draft[field]??j[field]??suggestions[field]??'';
  $('requester').value=(held && drafts.has(j.id))?draft.requester:(saved.requesterEmail||saved.requester||'');
  for(const id of ['pages','copies','paper']) $(id).readOnly=!!j[id]||!held;
  $('color').disabled=!!j.color||!held;
  for(const el of $('form').querySelectorAll('input[type=radio],textarea,#document,#requester,#other,#caseTitle,#caseNo,#projectName')) el.disabled=!held;
  const missing=['pages','copies'].filter(k=>!j[k]);
  $('countsHint').textContent=missing.length?'Confirm the selected '+missing.join(' and ')+' from the original print dialog. Enter pages per copy.':'Page and copy counts come from the print job.';
  $('submit').hidden=!held;$('cancel').hidden=!['held','waiting'].includes(j.state);$('retry').hidden=j.state!=='waiting';
  $('submit').textContent=j.confirmationFor?'Confirm and print':'Submit and print';
  $('footerText').textContent=demo?'Demo uses simulated Sheets and printer connections.':'Saved to Google Sheets before release';
  conditions();note('formError','');
}
function refresh() {
  if(!refreshRequest) refreshRequest=loadJobs().finally(()=>{refreshRequest=null;});
  return refreshRequest;
}
async function loadJobs(){
  try{const d=await api({action:'list'});jobs=d.jobs;directory=d.employees;demo=d.demo;assignmentBlocked=!!d.assignmentBlocked;$('demo').hidden=!demo;
    const version=d.buildInfo;
    const versionText=version?`Version: ${version.build} | ${version.version}`:'';
    note('appVersion',versionText);
    note('emptyVersion',versionText);
    note('warning',(d.warnings||[]).join(' '));
    if(!current()) selected=(jobs.find(j=>j.state==='held')||jobs[0])?.id||null;
    render();
  }catch(e){note('warning',e.message);$('emptyText').textContent='Waiting for the print service.';}
}
async function clearFinished() {
  if(clearing) return;
  clearing=true;enableClearFinished();
  $('queueStatus').textContent='';
  try {
    const {cleared}=await api({action:'clearFinished'});
    // Drain any poll started before the clear, then fetch the post-clear list.
    await refreshRequest;
    await refresh();
    $('queueStatus').textContent=cleared===1?'Cleared 1 job from the list.':
      cleared>1?`Cleared ${cleared} jobs from the list.`:'No finished jobs to clear.';
  } catch(e) {
    $('queueStatus').textContent=e.message;
  } finally {
    clearing=false;enableClearFinished();
  }
}
async function act(action){
  if(busy||!current())return;
  busy=true;for(const id of ['submit','cancel','retry'])$(id).disabled=true;
  const form=action==='submit'?readForm():undefined;
  if(form && current().confirmationFor)form.confirmPrevious=current().confirmationFor;
  const id=selected;
  try{
    await api({action,id,form});
    if(action==='submit')drafts.delete(id);
    previous='';await refresh();
  }
  catch(e){note('formError',e.message);}
  finally{busy=false;for(const id of ['cancel','retry'])$(id).disabled=false;enableSubmit();}
}
$('form').onsubmit=e=>{e.preventDefault();act('submit');};
$('cancel').onclick=()=>{$('confirm').showModal();$('keep').focus();};
$('keep').onclick=()=>$('confirm').close();
$('discard').onclick=()=>{$('confirm').close();act('cancel');};
$('retry').onclick=()=>act('retry');
$('clearFinished').onclick=clearFinished;
refresh();setInterval(refresh,2400);
