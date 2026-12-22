// The office administrator runs setupEmployeeDirectory once from the print log workbook.
const columns = [
  ['jobId','Job ID'], ['processed','Date Processed / Print Date'], ['requester','Requested By'],
  ['owner','Processed By'], ['project','Project Type'], ['classification','Classification'],
  ['other','Other Project Type'], ['caseTitle','Case Title'], ['caseNo','Case No.'],
  ['projectName','Project Name'], ['color','Black & White or Colored'], ['printer','Processed In'],
  ['document','Document Name'], ['paper','Paper Size'], ['pages','No. of Pages'], ['copies','No. of Copies'],
  ['notes','Notes'], ['pagesSource','Pages Source'], ['copiesSource','Copies Source'],
  ['status','Status'], ['sent','Sent to Printer At'], ['clientName','Client Name'],
  ['ownerEmail','Processed By Work Gmail'], ['requesterEmail','Requested By Work Gmail'], ['windowsAccount','Windows Account'],
  ['device','Workstation']
];
const employeeHeaders = ['Employee Name','Work Gmail','Active','Windows SID','Windows Account'];
const bindingHeaders = ['Workstation','Work Gmail','Windows SID','Windows Account'];
const assignmentHeaders = ['Assigned By','Assigned At','Assignment ID'];

function setupEmployeeDirectory() {
  const lock = LockService.getScriptLock();
  lock.waitLock(20000);
  try {
    const p = PropertiesService.getScriptProperties();
    const logId = p.getProperty('SPREADSHEET_ID') || SpreadsheetApp.getActiveSpreadsheet().getId();
    p.setProperty('SPREADSHEET_ID',logId);
    if (!p.getProperty('PRINT_LOG_SECRET')) p.setProperty('PRINT_LOG_SECRET',Utilities.getUuid()+Utilities.getUuid());
    const id = p.getProperty('EMPLOYEE_SPREADSHEET_ID');
    if (id === logId) throw Error('Use a separate spreadsheet for the employee directory.');
    const book = id ? SpreadsheetApp.openById(id) : SpreadsheetApp.create('Print Logger — Current Employees');
    p.setProperty('EMPLOYEE_SPREADSHEET_ID',book.getId());
    const sheet = book.getSheetByName('Employees') || (id ? book.insertSheet('Employees') : book.getSheets()[0].setName('Employees'));
    if (sheet.getMaxColumns() < 5) sheet.insertColumnsAfter(sheet.getMaxColumns(),5-sheet.getMaxColumns());
    if (!sheet.getLastRow()) {
      sheet.getRange(1,1,1,employeeHeaders.length).setValues([employeeHeaders]);
      sheet.setFrozenRows(1);
    } else {
      const existing = sheet.getRange(1,1,1,5).getDisplayValues()[0];
      if (existing[0] !== employeeHeaders[0] || existing[1] !== employeeHeaders[1]
          || existing.some((h,i)=>h && h!==employeeHeaders[i])) throw Error('Check the headers in the Employees tab.');
      sheet.getRange(1,1,1,5).setValues([employeeHeaders]);
    }
    const bindings = book.getSheetByName('Device Accounts') || book.insertSheet('Device Accounts');
    if (!bindings.getLastRow()) {
      bindings.getRange(1,1,1,4).setValues([bindingHeaders]);
      bindings.setFrozenRows(1);
    }
    const directory = readDirectory(p,'');
    writeAssignmentHeaders(directory.bindings);
    console.log('Employee directory: ' + book.getUrl());
  } finally { lock.releaseLock(); }
}

function readDirectory(p,device) {
  const id = p.getProperty('EMPLOYEE_SPREADSHEET_ID');
  if (!id || id === p.getProperty('SPREADSHEET_ID')) throw Error('Configure the separate employee directory.');
  const book = SpreadsheetApp.openById(id);
  const sheet = book.getSheetByName('Employees');
  const bindings = book.getSheetByName('Device Accounts');
  if (!bindings || !bindings.getLastRow()) throw Error('Run setupEmployeeDirectory to initialize workstation accounts.');
  const headersWidth = bindingHeaders.length + assignmentHeaders.length;
  if (bindings.getMaxColumns() < headersWidth) throw Error('Add room for the Device Accounts assignment columns.');
  const [bindingHeader,...allLinks] = bindings.getRange(1,1,bindings.getLastRow(),headersWidth).getDisplayValues();
  if (JSON.stringify(bindingHeader.slice(0,4))!==JSON.stringify(bindingHeaders)
      || bindingHeader.slice(4).some((value,i)=>value && value!==assignmentHeaders[i])) {
    throw Error('Check the Device Accounts headers.');
  }
  const assigned = allLinks.map((cells,index)=>({cells,row:index+2}))
    .filter(({cells})=>cells[0]===device && cells[4] && cells[6]);
  if (assigned.length>1) throw Error('Duplicate administrator assignments for this workstation.');
  if (!sheet || !sheet.getLastRow()) throw Error('Run setupEmployeeDirectory first.');
  const [headers,...rows] = sheet.getRange(1,1,sheet.getLastRow(),5).getDisplayValues();
  if (JSON.stringify(headers) !== JSON.stringify(employeeHeaders)) throw Error('Check the Employees headers.');
  const members = [], emails = new Set();
  rows.forEach((row,i) => {
    const [employeeName,emailText,active] = row.map(value=>String(value).trim());
    if ((!employeeName && !emailText) || /^(false|no|inactive|0)$/i.test(active)) return;
    const email = emailText.toLowerCase();
    if (!employeeName || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email) || emails.has(email)) {
      throw Error('Check duplicate or incomplete employee details on row ' + (i+2));
    }
    emails.add(email);
    members.push({name:employeeName,email});
  });
  const current = assigned[0];
  const person = current && members.find(e=>e.email===current.cells[1]);
  const assignment = person ? {...person,state:'active',assignmentId:current.cells[6]}
    : current ? {state:'inactive',email:current.cells[1]} : {state:'unassigned'};
  return {bindings,members,assignment,row:current && current.row};
}

function writeAssignmentHeaders(bindings) {
  bindings.getRange(1,5,1,assignmentHeaders.length).setValues([assignmentHeaders]);
}

function assignEmployee(p,record,device) {
  const {bindings,members,assignment,row} = readDirectory(p,device);
  const person = members.find(e=>e.email===record.email);
  if (!person) return response({ok:false,message:'Employee does not exist or is inactive. Refresh the roster and select an active employee.'});
  if (typeof record.adminAccount!=='string' || !record.adminAccount.trim() || record.adminAccount.length>300) {
    return response({ok:false,message:'An administrator account is required.'});
  }
  if (assignment.state==='active' && assignment.email===person.email) return response({ok:true,assignment});
  writeAssignmentHeaders(bindings);
  const id = Utilities.getUuid();
  const account = /^[=+@\-\t\r]/.test(record.adminAccount) ? "'" + record.adminAccount : record.adminAccount;
  bindings.getRange(row || bindings.getLastRow()+1,1,1,7)
    .setValues([[device,person.email,'','',account,new Date().toISOString(),id]]);
  SpreadsheetApp.flush();
  return response({ok:true,assignment:{...person,state:'active',assignmentId:id}});
}

function response(body) {
  return ContentService.createTextOutput(JSON.stringify(body)).setMimeType(ContentService.MimeType.JSON);
}

const debugHeaders = ['Event time (UTC)','Workstation','Windows user','Assigned employee','Printer','Driver',
  'Pages','Copies','State','Diagnostic','Release','Job ID','Event ID'];

function setupDeviceLog() {
  const lock = LockService.getScriptLock();
  lock.waitLock(20000);
  try {
    const p = PropertiesService.getScriptProperties();
    let id = p.getProperty('DEVICE_LOG_SPREADSHEET_ID');
    if (id && [p.getProperty('SPREADSHEET_ID'),p.getProperty('EMPLOYEE_SPREADSHEET_ID')].includes(id))
      throw Error('Choose a separate workbook for device diagnostics.');
    const book = id ? SpreadsheetApp.openById(id) : SpreadsheetApp.create('Print Logger — Device Diagnostics');
    p.setProperty('DEVICE_LOG_SPREADSHEET_ID',book.getId());
    const sheet = book.getSheetByName('Device Activity') || (id ? book.insertSheet('Device Activity') : book.getSheets()[0].setName('Device Activity'));
    if (!sheet.getLastRow()) {
      sheet.getRange(1,1,1,debugHeaders.length).setValues([debugHeaders]);
      sheet.setFrozenRows(1);
    }
    deviceLogSheet(p);
    if (!ScriptApp.getProjectTriggers().some(t=>t.getHandlerFunction()==='expireDeviceLog'))
      ScriptApp.newTrigger('expireDeviceLog').timeBased().everyMinutes(1).create();
    console.log('Device log (File > Download > CSV): ' + book.getUrl());
  } finally { lock.releaseLock(); }
}

function deviceLogSheet(p) {
  const id = p.getProperty('DEVICE_LOG_SPREADSHEET_ID');
  if (!id || [p.getProperty('SPREADSHEET_ID'),p.getProperty('EMPLOYEE_SPREADSHEET_ID')].includes(id))
    throw Error('Run setupDeviceLog first.');
  const sheet = SpreadsheetApp.openById(id).getSheetByName('Device Activity');
  if (!sheet || JSON.stringify(sheet.getRange(1,1,1,debugHeaders.length).getValues()[0])!==JSON.stringify(debugHeaders))
    throw Error('Check the Device Activity headers.');
  return sheet;
}

function validateReleaseCandidate(candidate) {
  if (!candidate || typeof candidate.version !== 'string' || !/^[0-9]{8}-[0-9]{9}$/.test(candidate.version)
      || typeof candidate.url !== 'string' || !/^https:\/\/[^\s/@]+\/[^\s]*$/i.test(candidate.url)
      || typeof candidate.sha256 !== 'string' || !/^[a-f0-9]{64}$/.test(candidate.sha256)
      || !Number.isSafeInteger(candidate.size) || candidate.size<=0 || candidate.size>256*1024*1024)
    throw Error('Supply the release manifest for the tested installer.');
  if (candidate.requireConsent !== undefined &&
      (candidate.requireConsent !== true || typeof candidate.displayVersion !== 'string' ||
       !candidate.displayVersion.trim() || candidate.displayVersion.length>32 ||
       !Array.isArray(candidate.changelog) || candidate.changelog.length>12 ||
       candidate.changelog.some(line=>typeof line!=='string' || !line.trim() || line.length>240)))
    throw Error('Check the update prompt version and changelog in the release manifest.');
}

// Run in the private Apps Script editor after testing the exact installer bytes.
function approveProductionRelease() {
  const lock = LockService.getScriptLock();
  lock.waitLock(20000);
  try {
    const p = PropertiesService.getScriptProperties();
    const candidate = JSON.parse(p.getProperty('PRINT_LOG_CANDIDATE_RELEASE') || 'null');
    validateReleaseCandidate(candidate);
    const current = JSON.parse(p.getProperty('PRINT_LOG_PRODUCTION_RELEASE') || 'null');
    if (current && candidate.version<=current.version) throw Error('Choose a newer tested build.');
    p.setProperty('PRINT_LOG_PRODUCTION_RELEASE',JSON.stringify(candidate));
    console.log('Approved release ' + candidate.version);
  } finally { lock.releaseLock(); }
}

function releaseForDevice(p,device) {
  const production = JSON.parse(p.getProperty('PRINT_LOG_PRODUCTION_RELEASE') || 'null');
  const targeted = JSON.parse(p.getProperty('PRINT_LOG_DEVICE_RELEASE_'+device) || 'null');
  return targeted && (!production || targeted.version>production.version) ? targeted : production;
}

function approveDeviceRelease() {
  const lock = LockService.getScriptLock();
  lock.waitLock(20000);
  try {
    const p = PropertiesService.getScriptProperties();
    const draft = JSON.parse(p.getProperty('PRINT_LOG_DEVICE_CANDIDATE') || 'null');
    if (!draft || !validWorkstationId(draft.device))
      throw Error('Set PRINT_LOG_DEVICE_CANDIDATE with one uppercase workstation ID and its release manifest.');
    validateReleaseCandidate(draft.release);
    const current = releaseForDevice(p,draft.device);
    if (current && draft.release.version<=current.version) throw Error('Choose a newer tested build for '+draft.device+'.');
    p.setProperty('PRINT_LOG_DEVICE_RELEASE_'+draft.device,JSON.stringify(draft.release));
    console.log('Approved release '+draft.release.version+' for '+draft.device+'.');
  } finally { lock.releaseLock(); }
}

function sendOnlineTest() {
  const p = PropertiesService.getScriptProperties();
  const notice = {id:Utilities.getUuid(),message:'this is a online test',expires:Date.now()+86400000};
  p.setProperty('PRINT_LOG_TEST_NOTICE',JSON.stringify(notice));
  console.log('Online test sent. Run showOnlineTestResults to see which PCs clicked OK.');
}

function showOnlineTestResults() {
  const properties = PropertiesService.getScriptProperties().getProperties();
  const notice = JSON.parse(properties.PRINT_LOG_TEST_NOTICE || 'null');
  const prefix = 'PRINT_LOG_TEST_ACK_';
  const results = notice ? Object.keys(properties).filter(key=>key.startsWith(prefix))
    .map(key=>[key.slice(prefix.length),JSON.parse(properties[key])])
    .filter(([,ack])=>ack.id===notice.id) : [];
  if (!results.length) console.log('No workstations have clicked OK for the current test.');
  for (const [device,ack] of results) console.log(device+' clicked OK at '+ack.at);
}

function onlineTestNotice(p,device) {
  const notice = JSON.parse(p.getProperty('PRINT_LOG_TEST_NOTICE') || 'null');
  const ack = JSON.parse(p.getProperty('PRINT_LOG_TEST_ACK_'+device) || 'null');
  return notice && notice.expires>Date.now() && (!ack || ack.id!==notice.id)
    ? {id:notice.id,message:notice.message} : null;
}

function pruneDeviceRows(sheet, cutoff) {
  const count = sheet.getLastRow()-1;
  if (!count) return;
  const times = sheet.getRange(2,1,count,1).getValues();
  // Queued events can arrive out of time order when a PC reconnects.
  for (let i=count-1; i>=0;) {
    if (Date.parse(times[i][0])>cutoff) { i--; continue; }
    const end=i;
    while (i>=0 && !(Date.parse(times[i][0])>cutoff)) i--;
    sheet.deleteRows(i+3,end-i);
  }
}

function expireDeviceLog() {
  const lock = LockService.getScriptLock();
  lock.waitLock(20000);
  try { pruneDeviceRows(deviceLogSheet(PropertiesService.getScriptProperties()),Date.now()-86400000); }
  finally { lock.releaseLock(); }
}

function appendDeviceEvents(p,device,record) {
  if (!Array.isArray(record.events) || !record.events.length || record.events.length>24) throw Error('Invalid event batch.');
  const sheet = deviceLogSheet(p);
  const now = Date.now(), cutoff = now-86400000;
  pruneDeviceRows(sheet,cutoff);
  const last = sheet.getLastRow();
  const existing = new Set(last>1 ? sheet.getRange(2,13,last-1,1).getValues().flat() : []);
  const rows = [], accepted = [];
  const cell = value => {
    const text = String(value || '').slice(0,300);
    return /^[\s]*[=+@-]|^[\t\r\n]/.test(text) ? "'"+text : text;
  };
  for (const e of record.events) {
    if (!/^[0-9a-f]{32}$/.test(e.id) || !/^[0-9a-f-]{36}$/.test(e.job) || !Number.isSafeInteger(e.at)
        || !['held','waiting','sending','sent','cancelled','review'].includes(e.state)) throw Error('Invalid device event.');
    const key=device+'/'+e.id;
    accepted.push(e.id);
    if (e.at*1000<=cutoff || existing.has(key)) continue;
    const stamp = new Date(Math.min(now,e.at*1000)).toISOString();
    rows.push([stamp,device,cell(e.user),cell(e.employee),cell(e.printer),cell(e.driver),
      Number.isSafeInteger(e.pages)?e.pages:'',Number.isSafeInteger(e.copies)?e.copies:'',
      e.state,cell(e.message),cell(record.release),e.job,key]);
    existing.add(key);
  }
  if (rows.length) {
    const extra = last + rows.length - sheet.getMaxRows();
    if (extra>0) sheet.insertRowsAfter(sheet.getMaxRows(),extra);
    const range = sheet.getRange(last+1,1,rows.length,debugHeaders.length);
    range.setNumberFormat('@');
    range.setValues(rows);
    SpreadsheetApp.flush();
  }
  return response({ok:true,accepted});
}

function macHex(text,key) {
  return Utilities.computeHmacSha256Signature(text,key).map(b=>('0'+(b&255).toString(16)).slice(-2)).join('');
}

function sameHex(expected,actual) {
  if (typeof actual !== 'string' || actual.length !== expected.length) return false;
  let difference = 0;
  for (let i=0; i<expected.length; i++) difference |= expected.charCodeAt(i) ^ actual.charCodeAt(i);
  return difference === 0;
}

function enrolledDeviceKey(device, proofHash, secret) {
  return macHex('printlogger/enrolled/v1/'+device+'/'+proofHash,secret);
}

function provisionWorkstation(p,token,device,secret) {
  const expected = p.getProperty('PRINT_LOG_SETUP_CODE_HASH');
  if (!expected) return response({ok:false,code:'SETUP_DISABLED'});
  if (typeof token.setupCode !== 'string' || !/^[a-f0-9]{64}$/.test(token.setupCode)
      || typeof token.proof !== 'string' || !/^[a-f0-9]{64}$/.test(token.proof)) {
    return response({ok:false,code:'SETUP_REJECTED'});
  }
  const hash = Utilities.computeDigest(Utilities.DigestAlgorithm.SHA_256,token.setupCode)
    .map(b=>('0'+(b&255).toString(16)).slice(-2)).join('');
  if (!sameHex(expected,hash)) return response({ok:false,code:'SETUP_REJECTED'});
  const property = 'PRINT_LOG_ENROLLMENT_'+device;
  const proofHash = macHex('printlogger/installation/v1/'+device,token.proof);
  const existing = p.getProperty(property);
  if (existing && !sameHex(existing,proofHash)) return response({ok:false,code:'DEVICE_REGISTERED'});
  if (!existing) {
    let assignment;
    try {
      assignment = readDirectory(p,device).assignment;
    } catch (err) {
      console.warn(String(err));
      return response({ok:false,code:'DIRECTORY_SETUP'});
    }
    if (assignment.state !== 'unassigned') return response({ok:false,code:'DEVICE_REGISTERED'});
    p.setProperty(property,proofHash);
  }
  return response({ok:true,device,secret:enrolledDeviceKey(device,proofHash,secret)});
}

function validWorkstationId(device) {
  return typeof device==='string' && /^[A-Z0-9][A-Z0-9-]{0,62}$/.test(device);
}

// Run once in the private editor. Copy the resulting script property into the IT publisher.
function setupUpdatePublisher() {
  const lock = LockService.getScriptLock();
  lock.waitLock(20000);
  try {
    const p = PropertiesService.getScriptProperties();
    if (!p.getProperty('PRINT_LOG_PUBLISHER_KEY'))
      p.setProperty('PRINT_LOG_PUBLISHER_KEY',Utilities.getUuid()+Utilities.getUuid());
  } finally { lock.releaseLock(); }
}

const deliveryPrefix = 'PRINT_LOG_DELIVERY_';
const inventoryPrefix = 'PRINT_LOG_INVENTORY_';

function knownDevices(p) {
  const ids = new Set();
  for (const key of Object.keys(p.getProperties())) {
    for (const prefix of ['PRINT_LOG_ENROLLMENT_',inventoryPrefix])
      if (key.startsWith(prefix)) ids.add(key.slice(prefix.length));
  }
  const directory = p.getProperty('EMPLOYEE_SPREADSHEET_ID');
  const sheet = directory && SpreadsheetApp.openById(directory).getSheetByName('Device Accounts');
  if (sheet && sheet.getLastRow()>1)
    sheet.getRange(2,1,sheet.getLastRow()-1,1).getDisplayValues().forEach(row=>ids.add(row[0]));
  return [...ids].filter(validWorkstationId).sort();
}

// All writers hold the script lock. Keep the last delivery even after the offer expires.
function inventoryRow(p, device) {
  return JSON.parse(p.getProperty(inventoryPrefix+device) || '{}');
}

function checkIn(p, device, record, lock) {
  lock.waitLock(20000);
  const row = inventoryRow(p,device);
  row.lastSeen = new Date().toISOString();
  if (typeof record.build==='string' && /^[0-9]{8}-[0-9]{9}$/.test(record.build)) {
    row.build = record.build;
    row.version = typeof record.version==='string' && /^\d{1,5}(\.\d{1,5}){1,3}$/.test(record.version)
      ? record.version : '';
  }
  const d = row.delivery;
  if (d && d.method==='Download' && d.expires>Date.now() && !['Saved','Launched'].includes(d.status)) {
    const state = record.receipts && record.receipts[d.id];
    if (['Saved','Launched','Postponed','Failed'].includes(state)) d.status = state;
  }
  p.setProperty(inventoryPrefix+device,JSON.stringify(row));
}

function directStatus(p,request,lock) {
  const {device,id,name,status} = request;
  if (!validWorkstationId(device) || typeof id!=='string' || !deliveryId.test(id) ||
      !validDeliveryName(name) || !['Copying','Verified','Failed'].includes(status))
    throw Error('Invalid transfer details.');
  lock.waitLock(20000);
  const row = inventoryRow(p,device);
  if (status==='Copying') {
    if (!knownDevices(p).includes(device)) throw Error('Unknown workstation.');
    row.delivery = {id,name,method:'Direct',status,started:Date.now()};
  } else {
    const d = row.delivery;
    if (!d || d.method!=='Direct' || d.id!==id || d.name!==name || d.status!=='Copying')
      throw Error('The inventory has a newer transfer.');
    d.status = status;
  }
  p.setProperty(inventoryPrefix+device,JSON.stringify(row));
  return response({ok:true,id,device,status});
}
const deliveryId = /^[a-f0-9]{32}$/;

function validDeliveryName(name) {
  return typeof name==='string' && name.length>0 && name.length<=255 &&
    !/[<>:"/\\|?*\u0000-\u001f\u007f\u202a-\u202e\u2066-\u2069]/.test(name) &&
    !/^[ .]+$|[ .]$/.test(name) &&
    !/^(?:con|prn|aux|nul|com[1-9¹²³]|lpt[1-9¹²³]|conin\$|conout\$) *(?:\.|$)/i.test(name);
}

function saveDelivery(p, request, fleet, lock) {
  const item = request.delivery;
  const autoSave = request.action==='deliverAutoSave';
  if (!item || typeof item.id!=='string' || !deliveryId.test(item.id) || !validDeliveryName(item.name) ||
      !['file','installer'].includes(item.kind) ||
      (autoSave && item.kind!=='file') ||
      (item.kind==='installer' && (!/\.exe$/i.test(item.name) || item.size===0)) ||
      typeof item.url!=='string' || !/^https:\/\/[^\s/@]+\/[^\s#]*$/i.test(item.url) ||
      typeof item.sha256!=='string' || !/^[a-f0-9]{64}$/.test(item.sha256) ||
      !Number.isSafeInteger(item.size) || item.size<0) throw Error('Check the file name, type, and verified HTTPS download.');
  const key = deliveryPrefix+item.id;
  const delivery = {id:item.id,kind:item.kind,name:item.name,url:item.url,size:item.size,sha256:item.sha256};
  if (autoSave) delivery.autoSave = true;
  const audience = fleet ? null : [...new Set(request.devices)].sort();
  const now = Date.now();
  const record = {audience,delivery,expires:now+7*86400000};
  const serialized = JSON.stringify(record);
  if (Utilities.newBlob(serialized).getBytes().length>8000) throw Error('Send this file to a smaller device selection.');
  lock.waitLock(20000);
  const properties = p.getProperties();
  if (properties[key]) {
    const prior = JSON.parse(properties[key]);
    if (prior.expires<=now || JSON.stringify(prior.audience)!==JSON.stringify(audience) ||
        JSON.stringify(prior.delivery)!==JSON.stringify(delivery)) throw Error('This delivery ID is already in use.');
  } else {
    Object.keys(properties).filter(k=>k.startsWith(deliveryPrefix)).forEach(k=>{
      if (JSON.parse(properties[k]).expires<=now) p.deleteProperty(k);
    });
    const changes = {[key]:serialized};
    for (const device of audience || knownDevices(p)) {
      const row = inventoryRow(p,device);
      row.delivery = {id:item.id,name:item.name,method:'Download',status:'Pending',expires:record.expires};
      changes[inventoryPrefix+device] = JSON.stringify(row);
    }
    p.setProperties(changes);
  }
  return response({ok:true,id:delivery.id,scope:request.scope,devices:request.devices});
}

function deliveryOffers(p, device, id, supportsAutoSave) {
  if (id!==undefined && (typeof id!=='string' || !deliveryId.test(id))) throw Error('Invalid delivery ID.');
  const records = id===undefined
    ? Object.entries(p.getProperties()).filter(([key])=>key.startsWith(deliveryPrefix)).map(([,value])=>value)
    : [p.getProperty(deliveryPrefix+id)].filter(Boolean);
  const now = Date.now();
  const offers = records.map(value=>JSON.parse(value))
    .filter(record=>record.expires>now && (record.audience===null || record.audience.includes(device)) &&
      (!record.delivery.autoSave || supportsAutoSave===true));
  return response({ok:true,deliveries:offers.sort((a,b)=>a.expires-b.expires).map(record=>
    id===undefined
      ? {id:record.delivery.id,name:record.delivery.name,kind:record.delivery.kind,autoSave:record.delivery.autoSave}
      : record.delivery)});
}

function publisherRequest(p,token,lock) {
  const key = p.getProperty('PRINT_LOG_PUBLISHER_KEY');
  if (!key || key.length<32 || !/^\d{10}$/.test(token.time) || Math.abs(Date.now()/1000-Number(token.time))>300 ||
      typeof token.data!=='string' || !sameHex(macHex('publisher.v1.'+token.time+'.'+token.data,key),token.signature))
    return response({ok:false,message:'Publisher authentication failed. Check the publisher key and PC clock.'});
  const request = JSON.parse(Utilities.newBlob(Utilities.base64Decode(token.data)).getDataAsString('UTF-8'));
  if (request.action==='listDevices') {
    const devices = knownDevices(p);
    const inventory = devices.map(device=>{
      const row = inventoryRow(p,device);
      const d = row.delivery;
      if (d && d.status==='Copying' && Date.now()-d.started>3600000) d.status='Unconfirmed';
      if (d && d.expires<=Date.now() && ['Pending','Postponed'].includes(d.status)) d.status='Expired';
      return {device,...row};
    });
    return response({ok:true,devices,inventory});
  }
  try {
    if (request.action==='directStatus') return directStatus(p,request,lock);
    if (!['publish','deliver','deliverAutoSave'].includes(request.action) || !Array.isArray(request.devices))
      throw Error('Invalid publish request.');
    const fleet = request.scope==='fleet';
    if (fleet ? request.devices.length!==0 : request.scope!=='devices' || !request.devices.length ||
        !request.devices.every(validWorkstationId)) throw Error('Choose the fleet or specific workstation IDs.');
    if (request.action!=='publish') return saveDelivery(p,request,fleet,lock);
    const release = request.release;
    validateReleaseCandidate(release);
    lock.waitLock(20000);
    const changes = {};
    const devices = fleet ? [null] : [...new Set(request.devices)];
    for (const id of devices) {
      const property = id ? 'PRINT_LOG_DEVICE_RELEASE_'+id : 'PRINT_LOG_PRODUCTION_RELEASE';
      const current = id ? releaseForDevice(p,id) : JSON.parse(p.getProperty(property) || 'null');
      if (current && current.version===release.version && JSON.stringify(current)===JSON.stringify(release)) continue;
      if (current && current.version>=release.version) throw Error('Choose a newer build for '+(id || 'the fleet')+'.');
      changes[property] = JSON.stringify(release);
    }
    if (Object.keys(changes).length) p.setProperties(changes);
    return response({ok:true,version:release.version,scope:request.scope,devices:request.devices});
  } catch (err) {
    return response({ok:false,message:String(err.message || err)});
  }
}

function doPost(e) {
  const lock = LockService.getScriptLock();
  try {
    const p = PropertiesService.getScriptProperties();
    const secret = p.getProperty('PRINT_LOG_SECRET');
    if (!secret || secret.length < 32 || e.postData.contents.length > 65536) throw Error('Configuration or request invalid.');
    const token = JSON.parse(e.postData.contents);
    if (token.scope==='publisher') return publisherRequest(p,token,lock);
    const device = token.device;
    if (!validWorkstationId(device)) throw Error('Unknown workstation.');
    if (token.action === 'provisionWorkstation') {
      lock.waitLock(20000);
      return provisionWorkstation(p,token,device,secret);
    }
    if (!/^\d{10}$/.test(token.time) || Math.abs(Date.now()/1000 - Number(token.time)) > 300)
      return response({ok:false,code:'CLOCK_MISMATCH'});
    const proofHash = p.getProperty('PRINT_LOG_ENROLLMENT_'+device);
    const deviceKey = proofHash ? enrolledDeviceKey(device,proofHash,secret) : macHex('printlogger/workstation/v1/'+device,secret);
    if (token.scope === 'sharp-tally') {
      const tallyKey = macHex('printlogger/sharp-tally/v1',deviceKey);
      if (!sameHex(macHex(token.time + '.' + token.data,tallyKey),token.signature)) throw Error('Signature rejected.');
      const tally = JSON.parse(Utilities.newBlob(Utilities.base64Decode(token.data)).getDataAsString('UTF-8'));
      lock.waitLock(20000);
      if (tally.mode === 'copy-scan') return response(syncSharpCopyScan(p,tally));
      return response(syncSharpTally(p,device,tally));
    }
    const sig = macHex(token.time + '.' + token.data, deviceKey);
    if (!sameHex(sig,token.signature)) throw Error('Signature rejected.');
    const record = JSON.parse(Utilities.newBlob(Utilities.base64Decode(token.data)).getDataAsString('UTF-8'));
    if (record.action === 'deliveryOffers') {
      if (record.id===undefined) checkIn(p,device,record,lock);
      return deliveryOffers(p,device,record.id,record.supportsAutoSave);
    }
    if (record.action === 'productionUpdate') {
      const release = releaseForDevice(p,device);
      return response({ok:true,release:release && release.requireConsent && record.supportsPrompt!==true ? null : release,
        notice:record.supportsNotice===true ? onlineTestNotice(p,device) : null});
    }
    lock.waitLock(20000);
    if (record.action === 'acknowledgeOnlineTest') {
      const key = 'PRINT_LOG_TEST_ACK_'+device;
      const prior = JSON.parse(p.getProperty(key) || 'null');
      if (prior && prior.id===record.id) return response({ok:true});
      const notice = onlineTestNotice(p,device);
      if (!notice || notice.id!==record.id) return response({ok:false,message:'This test has ended.'});
      p.setProperty(key,JSON.stringify({id:notice.id,at:new Date().toISOString()}));
      return response({ok:true});
    }
    if (record.action === 'deviceEvents') return appendDeviceEvents(p,device,record);
    if (record.action === 'workstationDirectory') {
      try {
        const {members,assignment} = readDirectory(p,device);
        return response({ok:true,members,assignment,protocol:3});
      } catch (err) {
        console.warn(String(err));
        return response({ok:false,code:'DIRECTORY_SETUP'});
      }
    }
    if (record.action === 'assignEmployee') return assignEmployee(p,record,device);
    if (record.action === 'enroll' || record.action === 'directory') {
      return response({ok:false,message:'Install the current Print Logger client.'});
    }
    record.device = device;
    const statuses = ['Logged','Sent to printer','Canceled','Needs review'];
    if (!/^[a-f0-9-]{36}$/.test(record.jobId) || !statuses.includes(record.status)) throw Error('Invalid job.');
    if (record.project === 'Administrative/Office/Billing') {
      record.clientName = 'Office';
      record.classification = 'Office';
    }
    if (record.status === 'Logged') {
      const reject = message=>response({ok:false,code:'EDIT_FORM',message});
      if (!String(record.clientName||'').trim()) return reject('Enter the client name.');
      const {members,assignment} = readDirectory(p,device);
      if (assignment.state!=='active') return reject(assignment.state==='inactive'
        ? 'Employee does not exist or is inactive. Ask an administrator to assign an active employee.'
        : 'Ask an administrator to assign an employee to this workstation.');
      const owner = assignment.email===record.ownerEmail && assignment.assignmentId===record.assignmentId ? assignment : null;
      const requester = members.find(e=>e.email===record.requesterEmail);
      if (!owner || !requester || owner.name!==record.owner || requester.name!==record.requester) {
        return reject('The employee assignment or roster changed. Review the employee details before submitting again.');
      }
    }
    const book = SpreadsheetApp.openById(p.getProperty('SPREADSHEET_ID'));
    const sheet = book.getSheetByName('Print Log') || book.insertSheet('Print Log');
    const headers = columns.map(c => c[1]);
    if (sheet.getMaxColumns() < headers.length) sheet.insertColumnsAfter(sheet.getMaxColumns(),headers.length-sheet.getMaxColumns());
    if (!sheet.getLastRow()) {
      sheet.getRange(1,1,1,columns.length).setValues([headers]);
      sheet.setFrozenRows(1);
    } else {
      const actual = sheet.getRange(1,1,1,headers.length).getValues()[0];
      if (headers.slice(0,21).some((v,i)=>actual[i]!==v)) throw Error('Unexpected print log headers.');
      const missing = actual.findIndex(v=>!v);
      const prefix = missing===-1 ? headers.length : missing;
      if (actual.slice(0,prefix).some((v,i)=>v!==headers[i]) || actual.slice(prefix).some(Boolean)) throw Error('Unexpected additional print log headers.');
      if (prefix<headers.length) sheet.getRange(1,prefix+1,1,headers.length-prefix).setValues([headers.slice(prefix)]);
    }
    const last = sheet.getLastRow();
    const cell = last > 1 && sheet.getRange(2,1,last-1,1).createTextFinder(record.jobId).matchEntireCell(true).findNext();
    const row = cell ? cell.getRow() : last + 1;
    const statusColumn = columns.findIndex(c => c[0] === 'status') + 1;
    const old = cell ? sheet.getRange(row,statusColumn).getValue() : '';
    const existingDevice = cell ? sheet.getRange(row,headers.indexOf('Workstation')+1).getValue() : '';
    if (existingDevice && existingDevice!==device) return response({ok:false});
    // A delayed retry must never rewind a terminal status.
    if (old && old !== 'Logged' && old !== record.status) return response({ok:false});
    const values = columns.map(([key]) => {
      if (key === 'copies' || key === 'pages') return Number(record[key]);
      const value = String(record[key] || '');
      return /^[=+@\-\t\r]/.test(value) ? "'" + value : value;
    });
    const range = sheet.getRange(row,1,1,values.length);
    range.setNumberFormat('@');
    sheet.getRange(row,15,1,2).setNumberFormat('0');
    range.setValues([values]);
    SpreadsheetApp.flush();
    return response({ok:true,jobId:record.jobId,status:record.status});
  } catch (err) {
    console.warn(String(err));
    return response({ok:false});
  } finally {
    if (lock.hasLock()) lock.releaseLock();
  }
}
