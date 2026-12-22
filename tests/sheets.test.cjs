// Test the supplied Apps Script handler with an in-memory Sheet and real HMACs.
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const crypto = require('node:crypto');
const assert = require('node:assert/strict');
const secret = 's'.repeat(48);
const key = crypto.randomUUID();
const office = 'Administrative/Office/Billing';
const sid = 'S-1-5-21-100';
const props = {PRINT_LOG_SECRET:secret, SPREADSHEET_ID:'log', COPY_SCAN_SOURCE_ID:'copy-scan-source'};
function makeSheet(rows) {
  let hidden = false;
  let filter = null;
  return {
    rows, getLastRow:()=>rows.length, getMaxRows:()=>1000, getMaxColumns:()=>26, setFrozenRows(){},setName(){return this;},
    getSheetId:()=>243, setColumnWidth(){}, isSheetHidden:()=>hidden, hideSheet(){hidden=true;}, getFilter:()=>filter,
    appendRow(row){rows.push(Array.from(row));},
    deleteRows(start,count){rows.splice(start-1,count);},
    getRange(r,c,h,w) {
      const values = ()=>Array.from({length:h},(_,i)=>Array.from({length:w},(_,j)=>rows[r+i-1]?.[c+j-1]??''));
      const range = {
        getValues:values,getDisplayValues:()=>values().map(row=>row.map(String)),getValue:()=>rows[r-1]?.[c-1]??'',
        setNumberFormat(){return this;}, setFontWeight(){return this;}, setBackground(){return this;}, setNote(){return this;},
        createFilter(){filter={}; return filter;}, setValue(value){return this.setValues([[value]]);}, setValues(matrix){
          matrix.forEach((row,i)=>{if(!rows[r+i-1])rows[r+i-1]=[];row.forEach((v,j)=>{rows[r+i-1][c+j-1]=v;});});
          return this;
        },
        createTextFinder(id){return {matchEntireCell(){return this;},findNext(){
          const i=rows.findIndex(row=>row[0]===id);return i<0?null:{getRow:()=>i+1};}};}
      };
      return range;
    }
  };
}
const log = makeSheet([]), staff = makeSheet([]), links = makeSheet([]);
const books = {log:{getSheetByName:()=>log},directory:{getSheetByName:name=>name==='Device Accounts'?links:staff,getId:()=>'directory',getUrl:()=>'test'}};
const ctx = {
  console:{warn(){},log(){}},
  ContentService:{MimeType:{JSON:'json'},createTextOutput(text){return {setMimeType(){return JSON.parse(text);}};}},
  PropertiesService:{getScriptProperties(){return {getProperties:()=>({...props}),getProperty:k=>props[k],setProperty:(k,v)=>{props[k]=v;},
    setProperties:values=>Object.assign(props,values),deleteProperty:k=>delete props[k]};}},
  Utilities:{getUuid:()=>crypto.randomUUID(),computeHmacSha256Signature:(text,key)=>[...crypto.createHmac('sha256',key).update(text).digest()],
    DigestAlgorithm:{SHA_256:'sha256'},computeDigest:(algo,text)=>[...crypto.createHash(algo).update(text).digest()],
    base64Decode:s=>Buffer.from(s,'base64'),newBlob:b=>({getDataAsString:()=>b.toString(),getBytes:()=>Buffer.from(b)})},
  LockService:{getScriptLock(){let locked=false;return {waitLock(){locked=true;},hasLock:()=>locked,releaseLock(){locked=false;}};}},
  SpreadsheetApp:{create:()=>books.directory,openById:id=>books[id],flush(){}}
};
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(path.join(__dirname,'../google-sheets/Code.gs'),'utf8'),ctx);
vm.runInContext(fs.readFileSync(path.join(__dirname,'../google-sheets/SharpTally.gs'),'utf8'),ctx);
vm.runInContext(fs.readFileSync(path.join(__dirname,'../google-sheets/SharpCopyScan.gs'),'utf8'),ctx);
vm.runInContext(fs.readFileSync(path.join(__dirname,'../google-sheets/SharpDaily.gs'),'utf8'),ctx);
ctx.setupEmployeeDirectory();ctx.setupEmployeeDirectory();
assert.equal(props.EMPLOYEE_SPREADSHEET_ID,'directory');
assert.equal(staff.rows.length,1);
staff.rows.push(['Ana Reyes','ana@example.org','TRUE','',''],['Ben Cruz','ben@example.org','','',''],
                ['Former Staff','gone@example.org','FALSE','','']);
function pcKey(device){return crypto.createHmac('sha256',secret).update('printlogger/workstation/v1/'+device).digest('hex');}
function post(obj,signingKey=pcKey('PC-A'),device='PC-A') {
  const data=Buffer.from(JSON.stringify(obj)).toString('base64');
  const time=String(Math.floor(Date.now()/1000));
  const signature=crypto.createHmac('sha256',signingKey).update(time+'.'+data).digest('hex');
  return ctx.doPost({postData:{contents:JSON.stringify({device,time,data,signature})}});
}
const read = {action:'workstationDirectory'};
assert.equal(post(read,'wrong').ok,false);
assert.equal(post(read).members.length,2);
links.rows[0][0]='Incorrect header';
assert.equal(post(read).code,'DIRECTORY_SETUP');
assert.equal(post(read,'wrong').code,undefined);
links.rows[0][0]='Workstation';
links.rows.push(['PC-A','ana@example.org',sid,'OFFICE/old'],['Ana Reyes','ana@example.org']);
assert.equal(post(read).assignment.state,'unassigned');
assert.equal(post({action:'enroll',sid,account:'OFFICE/u',name:'Ana Reyes',email:'ana@example.org'}).ok,false);
const registration={action:'assignEmployee',email:'ana@example.org',adminAccount:'OFFICE/admin'};
assert.equal(post({...registration,email:'gone@example.org'}).ok,false);
assert.equal(post({...registration,adminAccount:''}).ok,false);
const first = post(registration).assignment;
assert.equal(first.name,'Ana Reyes');
assert.equal(post(registration).assignment.assignmentId,first.assignmentId);
assert.equal(post(read).assignment.assignmentId,first.assignmentId);
assert.equal(links.rows[3][0],'PC-A');
assert.equal(links.rows[3][4],'OFFICE/admin');
const fromB=obj=>post(obj,pcKey('PC-B'),'PC-B');
assert.equal(post(read,pcKey('PC-A'),'PC-B').ok,false);
assert.equal(fromB(read).assignment.state,'unassigned');
const second = fromB(registration).assignment;
assert.notEqual(second.assignmentId,first.assignmentId);
const job={jobId:key,status:'Logged',pages:3,copies:2,notes:'=SUM(A1)',caseNo:'0001',project:'SEC',
    clientName:'Acme',owner:'Ana Reyes',ownerEmail:'ana@example.org',assignmentId:first.assignmentId,requester:'Ben Cruz',requesterEmail:'ben@example.org'};
assert.equal(post({...job,clientName:'  '}).code,'EDIT_FORM');
assert.equal(post({...job,requesterEmail:'gone@example.org'}).code,'EDIT_FORM');
assert.equal(log.rows.length,0);
assert.equal(post(job).ok,true);
assert.equal(post(job).ok,true);
assert.equal(log.rows.length,2);
assert.equal(log.rows[1][8],'0001');
assert.equal(log.rows[1][16],"'=SUM(A1)");
assert.equal(log.rows[1][21],'Acme');
assert.equal(post({...job,status:'Sent to printer'}).ok,true);
assert.equal(post(job).ok,false);
assert.equal(log.rows[1][19],'Sent to printer');
// Upgrade exactly the original 21 columns while retaining existing rows.
log.rows.forEach(row=>row.splice(21));
assert.equal(post({...job,jobId:crypto.randomUUID(),project:office,clientName:'forged'}).ok,true);
assert.equal(log.rows[0][21],'Client Name');
assert.equal(log.rows[1][0],key);
assert.equal(log.rows[2][21],'Office');
const separate={...job,jobId:crypto.randomUUID(),assignmentId:second.assignmentId,device:'PC-A'};
assert.equal(fromB(separate).ok,true);
assert.equal(log.rows[3][25],'PC-B');
assert.equal(fromB({...separate,status:'Sent to printer'}).ok,true);
assert.equal(log.rows[3][19],'Sent to printer');
assert.equal(post({...separate,status:'Canceled'}).ok,false);
assert.equal(fromB({...job,jobId:crypto.randomUUID()}).code,'EDIT_FORM');
staff.rows[1][2]='FALSE';
assert.equal(post(read).assignment.state,'inactive');
assert.match(post({...job,jobId:crypto.randomUUID()}).message,/does not exist or is inactive/);
const replacement = post({...registration,email:'ben@example.org'}).assignment;
assert.equal(replacement.name,'Ben Cruz');
assert.equal(links.rows[3][0],'PC-A');
assert.notEqual(replacement.assignmentId,first.assignmentId);
assert.equal(post({...job,jobId:crypto.randomUUID(),owner:'Ben Cruz',ownerEmail:'ben@example.org'}).code,'EDIT_FORM');
assert.equal(post({...job,jobId:crypto.randomUUID(),owner:'Ben Cruz',ownerEmail:'ben@example.org',assignmentId:replacement.assignmentId}).ok,true);
assert.equal(log.rows[1][3],'Ana Reyes');
const hash = text => crypto.createHash('sha256').update(text).digest('hex');
const setupCode = 'a'.repeat(64), proof = 'b'.repeat(64);
function enroll(device,setupCode,proof) {
  return ctx.doPost({postData:{contents:JSON.stringify({action:'provisionWorkstation',device,setupCode,proof})}});
}
assert.equal(enroll('PC-NEW',setupCode,proof).code,'SETUP_DISABLED');
props.PRINT_LOG_SETUP_CODE_HASH = hash(setupCode);
assert.equal(enroll('PC-NEW','c'.repeat(64),proof).code,'SETUP_REJECTED');
assert.equal(enroll('PC-A',setupCode,proof).code,'DEVICE_REGISTERED');
const newA = enroll('PC-NEW',setupCode,proof);
assert.equal(newA.ok,true);
assert.match(newA.secret,/^[a-f0-9]{64}$/);
assert.notEqual(newA.secret,pcKey('PC-NEW'));
assert.equal(enroll('PC-NEW',setupCode,proof).secret,newA.secret);
assert.equal(enroll('PC-NEW',setupCode,'d'.repeat(64)).code,'DEVICE_REGISTERED');
const newB = enroll('PC-OTHER',setupCode,proof);
assert.equal(newB.ok,true);
assert.notEqual(newB.secret,newA.secret);
assert.equal(post(read,newA.secret,'PC-OTHER').ok,false);
assert.equal(post(read,newA.secret,'PC-NEW').assignment.state,'unassigned');
assert.equal(post({...registration,email:'ben@example.org'},newA.secret,'PC-NEW').ok,true);
delete props.PRINT_LOG_SETUP_CODE_HASH;
assert.equal(enroll('PC-LATE',setupCode,proof).code,'SETUP_DISABLED');
assert.equal(post(read,newA.secret,'PC-NEW').assignment.state,'active');
assert.equal(post(read).assignment.state,'active');
const taxJob={...job,jobId:crypto.randomUUID(),project:'BIR',projectName:'Tax filing',clientName:'Acme',
  owner:'Ben Cruz',ownerEmail:'ben@example.org',assignmentId:replacement.assignmentId};
assert.equal(post(taxJob).ok,true);
assert.equal(log.rows.at(-1)[4],'BIR');
assert.equal(log.rows.at(-1)[21],'Acme');
console.log('Sheets tests passed for office enrollment, workstation assignments, handover, migration, and idempotent delivery.');

const priorTally = {time:1000,accounts:[['Ana printer',100],['Ben Cruz',34],['Retired Sharp user',25]]};
const laterTally = {time:7000,accounts:[['Ana printer',106],['Ben Cruz',4],['Unknown Sharp user',2]]};
const sharpJob = (email,name,workstation,status,date,pages,copies) => {
  const cells = Array(26).fill('');
  Object.assign(cells,{3:name,11:'Sharp Office',14:pages,15:copies,19:status,
    20:new Date(date).toISOString(),22:email,25:workstation});
  return cells;
};
const tallyRows = [
  sharpJob('ana@example.org','Ana Reyes','PC-A','Sent to printer',2000,3,2),
  sharpJob('ana@example.org','Ana Reyes','PC-B','Sent to printer',3000,10,1),
  sharpJob('ana@example.org','Ana Reyes','PC-A','Sent to printer',1000,10,1),
  sharpJob('ana@example.org','Ana Reyes','PC-A','Canceled',3000,10,1),
  sharpJob('ben@example.org','Ben Cruz','PC-A','Sent to printer',7000,2,2),
  sharpJob('cora@example.org','Cora Cruz','PC-A','Sent to printer',7003,2,1),
  sharpJob('dina@example.org','Dina Cruz','PC-A','Sent to printer',5000,2,1)
];
const tallySetup = [['Ana printer','ana@example.org','','Sharp Office','PC-A']];
const tally = ctx.sharpReconcile(laterTally,priorTally,tallyRows,tallySetup);
const rowFor = name => Array.from(tally.rows.find(row=>row[0]===name));
assert.deepEqual(rowFor('Ana printer'),['Ana printer','Ana Reyes',106,6,6,0,'Matched']);
assert.deepEqual(rowFor('Ben Cruz'),['Ben Cruz','Ben Cruz',4,'',4,'','Counter decreased']);
assert.deepEqual(rowFor('Unknown Sharp user'),['Unknown Sharp user','',2,'','','','Baseline, Map account']);
assert.deepEqual(rowFor('Retired Sharp user'),['Retired Sharp user','',0,'','','','Account missing, Map account']);
assert.deepEqual(rowFor(''),['','Dina Cruz','','',2,'','No Sharp account linked']);
assert.equal(tally.mismatches,0);
assert.throws(()=>ctx.sharpAccounts([['Ana',2],['ana',3]]),/Duplicate/);
const baseline = ctx.sharpReconcile(laterTally,null,tallyRows,tallySetup);
assert.equal(baseline.rows.every(row=>row[3]==='' && row[4]===''),true);

const tallyCall = (syncKey,payload={id:'not-a-snapshot'}) => {
  const data = Buffer.from(JSON.stringify(payload)).toString('base64');
  const time = String(Math.floor(Date.now()/1000));
  const signature = crypto.createHmac('sha256',syncKey).update(time+'.'+data).digest('hex');
  return ctx.doPost({postData:{contents:JSON.stringify({device:'PC-A',scope:'sharp-tally',time,data,signature})}});
};
const tallySigningKey = crypto.createHmac('sha256',pcKey('PC-A')).update('printlogger/sharp-tally/v1').digest('hex');
assert.equal(tallyCall(tallySigningKey).message,'Invalid snapshot identifier.');
assert.equal(tallyCall(pcKey('PC-A')).message,undefined);
assert.equal(post(read,tallySigningKey).ok,false);
const sharpTabs = new Map([['Print Log',log]]);
books.log.getSheetByName = name=>sharpTabs.get(name);
books.log.insertSheet = name=>{const sheet = makeSheet([]); sharpTabs.set(name,sheet); return sheet;};
books.log.getUrl = ()=> 'https://docs.google.com/spreadsheets/d/log/edit';
const stamp = Date.now()-5000;
const firstSnapshot = {id:crypto.randomUUID(),serial:'SHARP0123',capturedAt:new Date(stamp).toISOString(),
                       accounts:[['Ana Reyes',100]]};
assert.equal(tallyCall(tallySigningKey,firstSnapshot).baseline,true);
assert.equal(tallyCall(tallySigningKey,firstSnapshot).ok,true);
assert.equal(sharpTabs.get('Sharp Snapshots').rows.length,2);
const matched = sharpJob('ana@example.org','Ana Reyes','PC-A','Sent to printer',stamp+2000,3,2);
matched[11]='SHARP MX-M356NV PCL6';
log.rows.push(matched);
const nextSnapshot = {...firstSnapshot,id:crypto.randomUUID(),capturedAt:new Date(stamp+4000).toISOString(),
                      accounts:[['Ana Reyes',106]]};
const liveTally = tallyCall(tallySigningKey,nextSnapshot);
assert.equal(liveTally.baseline,false);
assert.equal(liveTally.mismatches,0);
assert.deepEqual(Array.from(sharpTabs.get('Sharp Reconciliation').rows[6]),
                 ['Ana Reyes','Ana Reyes',106,6,6,0,'Matched']);
assert.equal(sharpTabs.get('Sharp Snapshots').isSheetHidden(),true);
assert.equal(post(read).ok,true);

ctx.Utilities.formatDate = value=>new Date(value.getTime()+8*3600000).toISOString().slice(0,10);
const formHeads = ['Timestamp','Email Address','DATE PROCESSED:','REQUESTED BY','PROCESSED BY','CLIENT','PROJECT TYPE',
  'PROJECT DETAILS','DOCUMENT NAME','TRANSACTION','PAPER SIZE','INK TYPE','NO OF PAGES:','NO. OF COPIES',
  'TOTAL NO. OF PAGES','NOTES','Score','PROCESSED IN:'];
const formRecord = (date,transaction,pages,copies,total) => {
  const row=Array(18).fill('');
  Object.assign(row,{0:46364.4,2:date,4:'Ana Reyes',5:'General office',9:transaction,12:pages,
    13:copies,14:total,17:'SHARP MXN-356NV'});
  return row;
};
const copyForm = [
  formHeads,formRecord(46362,'Photocopying',2,2,4),formRecord(46363,'Printing',4,1,4),
  formRecord(46363,'Photocopying',2,4,8),formRecord('12/8/2026','Scanning',3,'',''),
  formRecord('12/40/2026','Scanning',100,1,100)
];
const filtered = ctx.copyScanFormRows(copyForm,'Asia/Kuching');
assert.deepEqual(Array.from(filtered,r=>[r.day,r.kind,r.total,r.row]),[
  ['2026-12-07','photocopying',8,4],['2026-12-08','scanning',3,5]
]);
const beforeMeters = ctx.copyScanMeterRows([['Ana Sharp',10,4],['Other',5,3]]);
const afterMeters = ctx.copyScanMeterRows([['Ana Sharp',18,7],['Other',4,4]]);
const compareCopy = ctx.copyScanCompare(afterMeters,beforeMeters,filtered,new Map([['ana sharp','Ana Reyes']]));
assert.deepEqual(Array.from(compareCopy.find(r=>r[0]==='Ana Sharp')),['Ana Sharp','Ana Reyes',18,7,8,3,8,3,'Counts agree']);
assert.deepEqual(Array.from(compareCopy.find(r=>r[0]==='Other')),['Other','',4,4,'',1,'','','Copy counter decreased, No form entry or account alias']);
books['copy-scan-source'] = {
  getSheetByName:()=>makeSheet(copyForm),getSpreadsheetTimeZone:()=> 'Asia/Kuching'
};
const copySnapshot = {...firstSnapshot,id:crypto.randomUUID(),mode:'copy-scan',accounts:[['Ana Reyes',14,4]]};
const copySync = tallyCall(tallySigningKey,copySnapshot);
assert.equal(copySync.baseline,true);
assert.equal(copySync.formRows,2);
assert.equal(tallyCall(tallySigningKey,copySnapshot).ok,true);
assert.equal(sharpTabs.get('Sharp Copy Scan Snapshots').rows.length,2);
assert.equal(sharpTabs.get('Sharp Snapshots').rows.length,3);
assert.deepEqual(Array.from(sharpTabs.get('Copy & Scan Log').rows.slice(1),row=>[row[2],row[8],row[9]]),
                 [['Photocopying',8,4],['Scanning',3,5]]);

// Only combined reads can close a daily interval. A late form belongs to its processed day.
const dailyReading = (day,...counts)=>['id','2026-12-'+day+'T10:00:00.000Z','SHARP0123',
  JSON.stringify([['Ana Sharp',...counts]])];
const dailyPrint = [dailyReading(10,10),dailyReading(11,13),dailyReading(12,16),dailyReading(14,22)];
const dailyCopy = [dailyReading(10,20,30),dailyReading(11,28,32),dailyReading(14,28,32)];
const dailyJob = sharpJob('ana@example.org','Ana Reyes','PC-B','Sent to printer',Date.parse(dailyPrint[1][1]),3,1);
const dailyForms = [
  ['2026-12-11','2026-12-14T01:00:00Z','Photocopying','Ana Reyes','','SHARP MXN-356NV',4,2,8,42],
  ['2026-12-11','2026-12-11T01:00:00Z','Scanning','Ana Reyes','','SHARP MXN-356NV',2,1,2,43],
  ['2026-12-11','2026-12-11T01:00:00Z','Scanning','Ana Reyes','','Other printer',9,1,9,44]
];
const dailySetup = [['Ana Sharp','ana@example.org','','Sharp Office','']];
const reviewDaily = copies=>ctx.sharpDailyReview('SHARP0123',dailyPrint,copies,[dailyJob],dailyForms,dailySetup);
assert.equal(reviewDaily([]).lastPaired,null);
assert.equal(reviewDaily(dailyCopy.slice(0,1)).intervals.length,0);
const periods = reviewDaily(dailyCopy).intervals;
assert.equal(periods.length,2);
assert.equal(periods[0].print[0][6],'Matched');
assert.equal(periods[0].copyScan[0][8],'Counts agree');
assert.deepEqual(Array.from(periods[0].lateRows),[42]);
assert.equal(periods[1].from,dailyPrint[1][1]);
assert.equal(periods[1].through,dailyPrint[3][1]);
assert.equal(periods[1].print[0][5],9);
assert.equal(periods[1].copyScan[0][6],'');

const candidate={version:'20261204-120000000',url:'https://example.org/20261204/setup.exe',size:100,sha256:'a'.repeat(64)};
const poll={action:'productionUpdate',supportsPrompt:true};
const pilot={...candidate,version:'20261206-120000000',requireConsent:true,displayVersion:'Pilot',changelog:['Pilot fix.']};
const stagePilot=(device,release)=>{props.PRINT_LOG_DEVICE_CANDIDATE=JSON.stringify({device,release});};
for (const device of ['', '*', 'PC-A,PC-B', ['PC-A']]) {
  stagePilot(device,pilot);
  assert.throws(()=>ctx.approveDeviceRelease(),/workstation ID/);
}
stagePilot('PC-A',{...pilot,size:0});
assert.throws(()=>ctx.approveDeviceRelease(),/manifest/);
stagePilot('PC-A',pilot);
assert.equal(post(poll).release,null);
ctx.approveDeviceRelease();
assert.equal(props.PRINT_LOG_PRODUCTION_RELEASE,undefined);
assert.deepEqual(post(poll).release,pilot);
assert.deepEqual(post(poll).release,pilot); // Installer rechecks approval.
assert.equal(post({action:'productionUpdate'}).release,null);
assert.equal(fromB({...poll,device:'PC-A'}).release,null);
assert.equal(post(poll,pcKey('PC-B'),'PC-A').ok,false);
assert.throws(()=>ctx.approveDeviceRelease(),/newer/);
props.PRINT_LOG_CANDIDATE_RELEASE=JSON.stringify(candidate);
ctx.approveProductionRelease();
assert.deepEqual(post(poll).release,pilot);
assert.deepEqual(fromB(poll).release,candidate);
delete props['PRINT_LOG_DEVICE_RELEASE_PC-A'];
assert.deepEqual(post({action:'productionUpdate'}).release,candidate);
stagePilot('PC-B',candidate);
assert.throws(()=>ctx.approveDeviceRelease(),/newer/);
stagePilot('PC-B',pilot);
ctx.approveDeviceRelease();
assert.deepEqual(fromB(poll).release,pilot);
assert.deepEqual(post(poll).release,candidate);
assert.throws(()=>ctx.approveProductionRelease(),/newer/);
assert.equal(post({action:'productionUpdate'},'invalid').ok,false);
const interactive = {...candidate,version:'20261207-120000000',requireConsent:true,displayVersion:'v1.2',changelog:['Clear finished jobs.']};
props.PRINT_LOG_CANDIDATE_RELEASE=JSON.stringify({...interactive,changelog:[42]});
assert.throws(()=>ctx.approveProductionRelease(),/changelog/);
props.PRINT_LOG_CANDIDATE_RELEASE=JSON.stringify(interactive);
ctx.approveProductionRelease();
assert.deepEqual(fromB(poll).release,interactive); // Newer production supersedes the pilot.
assert.equal(post({action:'productionUpdate'}).release,null);
assert.deepEqual(post({action:'productionUpdate',supportsPrompt:true}).release,interactive);
ctx.sendOnlineTest();
assert.equal(post({action:'productionUpdate',supportsPrompt:true}).notice,null);
const notices={action:'productionUpdate',supportsPrompt:true,supportsNotice:true};
const {notice}=post(notices);
assert.equal(notice.message,'this is a online test');
assert.equal(fromB(notices).notice.id,notice.id);
const ack={action:'acknowledgeOnlineTest',id:notice.id};
assert.equal(post(ack).ok,true);
assert.equal(post(ack).ok,true);
assert.equal(post(notices).notice,null);
assert.equal(fromB(notices).notice.id,notice.id);
ctx.showOnlineTestResults();

ctx.setupUpdatePublisher();
const publisherKey=props.PRINT_LOG_PUBLISHER_KEY;
ctx.setupUpdatePublisher();
assert.equal(props.PRINT_LOG_PUBLISHER_KEY,publisherKey);
function publishRequest(request, key=publisherKey, time=String(Math.floor(Date.now()/1000))) {
  const data=Buffer.from(JSON.stringify(request)).toString('base64');
  const signature=crypto.createHmac('sha256',key).update('publisher.v1.'+time+'.'+data).digest('hex');
  return ctx.doPost({postData:{contents:JSON.stringify({scope:'publisher',time,data,signature})}});
}
const inventory=publishRequest({action:'listDevices'});
assert.ok(inventory.devices.includes('PC-A') && inventory.devices.includes('PC-B'));
const release={...interactive, version:'20261211-010000000'};
const specific={action:'publish', scope:'devices', devices:['PC-A','PC-C'], release};
for (const bad of [{...specific,scope:'all'}, {...specific,devices:[]}, {...specific,devices:['*']},
                   {...specific,scope:'fleet'}, {...specific,release:{...release,size:0}}])
  assert.equal(publishRequest(bad).ok,false);
assert.equal(publishRequest(specific,pcKey('PC-A')).ok,false);
assert.equal(publishRequest(specific,publisherKey,'1000000000').ok,false);
assert.deepEqual(post(poll).release,interactive);
assert.equal(publishRequest(specific).ok,true);
assert.equal(publishRequest(specific).ok,true);
assert.deepEqual(post(poll).release,release);
assert.deepEqual(fromB(poll).release,interactive);
assert.deepEqual(post(poll,pcKey('PC-C'),'PC-C').release,release);
assert.equal(publishRequest({...specific,devices:['PC-D','PC-A'],release:{...release,sha256:'c'.repeat(64)}}).ok,false);
assert.equal(props['PRINT_LOG_DEVICE_RELEASE_PC-D'],undefined);
assert.equal(publishRequest({...specific,scope:'fleet',devices:[]}).ok,true);
assert.deepEqual(fromB(poll).release,release);

const fileOffer={id:'1'.repeat(32),name:'Office guide.pdf',kind:'file',url:'https://example.org/resources/guide.pdf',
  size:0,sha256:'1'.repeat(64)};
const installOffer={...fileOffer,id:'2'.repeat(32),name:'Driver Setup.exe',kind:'installer',size:100};
const sendFile={action:'deliver',scope:'devices',devices:['PC-A','PC-C'],delivery:fileOffer};
const filePoll={action:'deliveryOffers'};
assert.equal(publishRequest(sendFile,pcKey('PC-A')).ok,false);
assert.equal(publishRequest({...sendFile,scope:'fleet'}).ok,false);
for (const name of ['../guide.pdf','tool.exe:zone','NUL.txt','trailing.exe.','CON .exe'])
  assert.equal(publishRequest({...sendFile,delivery:{...fileOffer,name}}).ok,false);
assert.equal(publishRequest({...sendFile,delivery:{...fileOffer,kind:'installer'}}).ok,false);
assert.equal(publishRequest(sendFile).ok,true);
assert.equal(publishRequest(sendFile).ok,true);
assert.equal(publishRequest({...sendFile,devices:['PC-B']}).ok,false);
assert.deepEqual(post(filePoll).deliveries,[{id:fileOffer.id,name:fileOffer.name,kind:'file'}]);
assert.deepEqual(post({...filePoll,id:fileOffer.id}).deliveries,[fileOffer]);
assert.deepEqual(fromB({...filePoll,id:fileOffer.id}).deliveries,[]);
assert.deepEqual(post(filePoll,pcKey('PC-C'),'PC-C').deliveries,post(filePoll).deliveries);
assert.equal(publishRequest({...sendFile,scope:'fleet',devices:[],delivery:installOffer}).ok,true);
assert.deepEqual(fromB({...filePoll,id:installOffer.id}).deliveries,[installOffer]);
assert.deepEqual(fromB(poll).release,release);
const expiredKey='PRINT_LOG_DELIVERY_'+fileOffer.id;
props[expiredKey]=JSON.stringify({...JSON.parse(props[expiredKey]),expires:1});
assert.deepEqual(post({...filePoll,id:fileOffer.id}).deliveries,[]);
assert.equal(publishRequest({...sendFile,delivery:{...fileOffer,id:'3'.repeat(32)}}).ok,true);
assert.equal(props[expiredKey],undefined);
const autoFile={...fileOffer,id:'4'.repeat(32),name:'New office guide.pdf'};
const autoSend={...sendFile,action:'deliverAutoSave',delivery:autoFile};
const autoPoll={...filePoll,supportsAutoSave:true};
assert.equal(publishRequest({...autoSend,delivery:installOffer}).ok,false);
assert.equal(publishRequest(autoSend).ok,true);
assert.equal(publishRequest(autoSend).ok,true);
assert.deepEqual(post({...autoPoll,id:autoFile.id}).deliveries,[{...autoFile,autoSave:true}]);
assert.ok(post(autoPoll).deliveries.some(item=>item.id===autoFile.id && item.autoSave));
assert.deepEqual(post({...filePoll,id:autoFile.id}).deliveries,[]);
assert.deepEqual(fromB({...autoPoll,id:autoFile.id}).deliveries,[]);

const latest = device => publishRequest({action:'listDevices'}).inventory.find(row=>row.device===device);
assert.equal(latest('PC-A').delivery.status,'Pending');
const heartbeat = {...autoPoll,build:'20261214-012345678',version:'1.2.8',receipts:{[autoFile.id]:'Failed'}};
assert.equal(post(heartbeat).ok,true);
assert.equal(latest('PC-A').version,'1.2.8');
assert.equal(latest('PC-A').build,heartbeat.build);
assert.ok(Date.parse(latest('PC-A').lastSeen));
assert.equal(latest('PC-A').delivery.status,'Failed');
assert.equal(post({...heartbeat,receipts:{[autoFile.id]:'Saved'}}).ok,true);
assert.equal(latest('PC-A').delivery.status,'Saved');
assert.equal(latest('PC-C').delivery.status,'Pending');
const direct={action:'directStatus',device:'PC-A',id:'7'.repeat(32),name:'Guide.pdf',status:'Copying'};
assert.equal(publishRequest({...direct,device:'UNKNOWN-PC'}).ok,false);
assert.equal(publishRequest({...direct,name:'../Guide.pdf'}).ok,false);
assert.equal(publishRequest(direct,pcKey('PC-A')).ok,false);
assert.equal(publishRequest(direct).ok,true);
const checked={...direct,status:'Verified'};
assert.equal(publishRequest({...checked,id:'8'.repeat(32)}).ok,false);
assert.equal(publishRequest(checked).ok,true);
assert.equal(post(heartbeat).ok,true);
assert.equal(latest('PC-A').delivery.status,'Verified');
assert.equal(latest('PC-A').delivery.name,'Guide.pdf');
assert.equal(latest('PC-C').delivery.status,'Pending');

const debug=makeSheet([]), triggers=[];
books.debug={getSheetByName:()=>debug,getId:()=>'debug',getUrl:()=>'debug-url'};
ctx.SpreadsheetApp.create=()=>books.debug;
ctx.ScriptApp={getProjectTriggers:()=>triggers,newTrigger:name=>({timeBased(){return this;},everyMinutes(){return this;},
  create(){triggers.push({getHandlerFunction:()=>name});}})};
ctx.setupDeviceLog();ctx.setupDeviceLog();
assert.equal(triggers.length,1);
const seconds=Math.floor(Date.now()/1000);
const event={id:'a'.repeat(32),job:key,at:seconds,state:'held',user:'=test',printer:'HP',pages:3,copies:2};
const batch={action:'deviceEvents',release:candidate.version,events:[event]};
assert.deepEqual(post(batch).accepted,[event.id]);
assert.equal(post(batch).ok,true);
assert.equal(debug.rows.length,2);
assert.equal(debug.rows[1][1],'PC-A');
assert.equal(debug.rows[1][2],"'=test");
assert.equal(fromB(batch).ok,true);
assert.equal(debug.rows[2][1],'PC-B');
assert.equal(post({...batch,events:[{...event,id:'b'.repeat(32),at:seconds-86401}]}).ok,true);
assert.equal(debug.rows.length,3);
const billing=JSON.stringify(log.rows);
debug.rows[1][0]=new Date((seconds-86400)*1000).toISOString();
ctx.expireDeviceLog();
assert.equal(debug.rows.length,2);
assert.equal(debug.rows[1][1],'PC-B');
assert.equal(JSON.stringify(log.rows),billing);
console.log('Verified publisher authentication, device and fleet approvals, separate device logs, retry deduplication and 24-hour expiry.');
