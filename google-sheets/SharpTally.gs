const sharpSnapshotHeaders = ['Snapshot ID','Captured at (UTC)','Printer serial','Printer accounts (JSON)'];
const sharpSetupHeaders = ['Sharp account','Processed By Work Gmail','','Print Log queue','Workstation (optional)'];
const sharpReportHeaders = ['Sharp account','Processed By','Meter total','Printer pages','Sent pages','Printer − sent','Status'];

function sharpText(value) {
  return String(value || '').trim().replace(/\s+/g,' ').toLowerCase();
}

function sharpSafeText(value) {
  return /^[=+@\-\t\r]/.test(value) ? "'" + value : value;
}

function sharpPage(book,name,headers) {
  const existing = book.getSheetByName(name);
  if (existing) return existing;
  const sheet = book.insertSheet(name);
  sheet.getRange(1,1,1,headers.length).setValues([headers]).setFontWeight('bold').setBackground('#e8edf0');
  sheet.setFrozenRows(1);
  return sheet;
}

function sharpAccounts(rows) {
  if (!Array.isArray(rows) || !rows.length || rows.length>1000) throw Error('Invalid Sharp account list.');
  const accounts = new Map();
  for (const row of rows) {
    if (!Array.isArray(row) || row.length!==2 || typeof row[0]!=='string' || row[0].length>255 ||
        !Number.isSafeInteger(row[1]) || row[1]<0) throw Error('Invalid Sharp counter.');
    const key = sharpText(row[0]);
    if (!key || accounts.has(key)) throw Error('Duplicate or blank Sharp account.');
    accounts.set(key,{name:row[0].trim(),count:row[1]});
  }
  return accounts;
}

function sharpReconcile(latest, prior, logRows, setupRows) {
  const current = sharpAccounts(latest.accounts);
  const previous = prior ? sharpAccounts(prior.accounts) : new Map();
  const aliases = new Map();
  const queues = new Map();
  for (const [account,email,,queue,workstation] of setupRows) {
    const accountKey = sharpText(account), emailKey = sharpText(email);
    if (accountKey && emailKey) {
      if (aliases.has(accountKey) && aliases.get(accountKey)!==emailKey) throw Error('Conflicting Sharp account mappings.');
      aliases.set(accountKey,emailKey);
    }
    const queueKey = sharpText(queue);
    if (queueKey) {
      if (!queues.has(queueKey)) queues.set(queueKey,new Set());
      queues.get(queueKey).add(sharpText(workstation));
    }
  }
  const people = new Map(), names = new Map(), sent = new Map();
  for (const row of logRows) {
    const name = String(row[3] || '').trim(), email = sharpText(row[22]);
    if (!email || !name) continue;
    people.set(email,name);
    if (!names.has(sharpText(name))) names.set(sharpText(name),new Set());
    names.get(sharpText(name)).add(email);
    const queue = queues.get(sharpText(row[11])), workstation = sharpText(row[25]);
    if (!prior || row[19]!=='Sent to printer' || !queue || !(queue.has('') || queue.has(workstation))) continue;
    const timestamp = new Date(row[20]).getTime();
    if (!(timestamp>prior.time && timestamp<=latest.time)) continue;
    const pages = Number(row[14]), copies = Number(row[15]);
    const total = sent.get(email) || {pages:0,unknown:false};
    if (Number.isSafeInteger(pages) && Number.isSafeInteger(copies) && pages>0 && copies>0) total.pages += pages*copies;
    else total.unknown = true;
    sent.set(email,total);
  }
  const groups = new Map();
  for (const key of new Set([...current.keys(),...previous.keys()])) {
    const after = current.get(key), before = previous.get(key);
    const exact = names.get(key);
    const email = aliases.get(key) || (exact && exact.size===1 ? [...exact][0] : '');
    const groupKey = email ? 'employee:' + email : 'account:' + key;
    if (!groups.has(groupKey)) groups.set(groupKey,{email,accounts:[],total:0,pages:0,issues:new Set()});
    const group = groups.get(groupKey);
    group.accounts.push((after || before).name);
    if (after) group.total += after.count;
    if (!after) group.issues.add('Account missing');
    else if (!before) group.issues.add('Baseline');
    else if (after.count<before.count) group.issues.add('Counter decreased');
    else group.pages += after.count-before.count;
    if (!email) group.issues.add('Map account');
  }
  for (const email of sent.keys()) {
    const groupKey = 'employee:' + email;
    if (!groups.has(groupKey)) groups.set(groupKey,{email,accounts:[],total:'',pages:0,issues:new Set(['No Sharp account linked'])});
  }
  const rows = [];
  let mismatches = 0;
  for (const group of groups.values()) {
    const logged = sent.get(group.email);
    const printerPages = prior && !['Account missing','Baseline','Counter decreased','No Sharp account linked'].some(x=>group.issues.has(x)) ? group.pages : '';
    const sentPages = prior && group.email && !logged?.unknown ? (logged?.pages || 0) : '';
    if (logged?.unknown) group.issues.add('Check logged page or copy count');
    const difference = printerPages!=='' && sentPages!=='' ? printerPages-sentPages : '';
    if (difference!=='' && difference!==0) mismatches++;
    const status = [...group.issues].join(', ') || (difference===0 ? 'Matched' : 'Review difference');
    rows.push([group.accounts.join(', '),people.get(group.email) || group.email,group.total,printerPages,sentPages,difference,status]);
  }
  rows.sort((a,b)=>String(a[1] || a[0]).localeCompare(String(b[1] || b[0])));
  return {rows,mismatches};
}

function syncSharpTally(properties,device,record) {
  const {id,serial,capturedAt,accounts} = record;
  if (!/^[0-9a-f-]{36}$/.test(id) || !/^[A-Z0-9]{5,32}$/.test(serial))
    return {ok:false,message:'Invalid snapshot identifier.'};
  const time = Date.parse(capturedAt);
  if (!Number.isFinite(time) || Math.abs(Date.now()-time)>300000)
    return {ok:false,message:'The snapshot time differs from Google by more than five minutes.'};
  sharpAccounts(accounts);
  const book = SpreadsheetApp.openById(properties.getProperty('SPREADSHEET_ID'));
  const log = book.getSheetByName('Print Log');
  const expected = {3:'Processed By',11:'Processed In',14:'No. of Pages',15:'No. of Copies',
                    19:'Status',20:'Sent to Printer At',22:'Processed By Work Gmail',25:'Workstation'};
  const logRows = log.getRange(1,1,log.getLastRow(),26).getValues();
  if (Object.keys(expected).some(i=>logRows[0][i]!==expected[i])) throw Error('Unexpected Print Log headers.');

  const setup = sharpPage(book,'Sharp Setup',sharpSetupHeaders);
  if (setup.getLastRow()===1) {
    setup.getRange(2,4,1,2).setValues([['SHARP MX-M356NV PCL6',device]]);
    setup.setColumnWidth(2,245);
    setup.setColumnWidth(4,250);
    setup.setColumnWidth(5,175);
  }
  const setupRows = setup.getLastRow()>1 ? setup.getRange(2,1,setup.getLastRow()-1,5).getValues() : [];
  const snapshots = sharpPage(book,'Sharp Snapshots',sharpSnapshotHeaders);
  if (!snapshots.isSheetHidden()) snapshots.hideSheet();
  const json = JSON.stringify(accounts);
  if (json.length>49000) return {ok:false,message:'The account export is too large for one snapshot.'};
  const stored = snapshots.getLastRow()>1 ? snapshots.getRange(2,1,snapshots.getLastRow()-1,4).getValues() : [];
  const history = stored.filter(row=>row[2]===serial).map(row=>({id:row[0],time:Date.parse(row[1]),payload:row[3]}));
  const priorCopy = history.find(snapshot=>snapshot.id===id);
  if (priorCopy && (priorCopy.time!==time || priorCopy.payload!==json))
    return {ok:false,message:'This snapshot identifier was already used.'};
  if (!priorCopy) history.push({id,time,payload:json});
  history.sort((a,b)=>b.time-a.time);
  const recent = history[0], earlier = history.find(row=>row.time<recent.time);
  const latest = {time:recent.time,accounts:JSON.parse(recent.payload)};
  const prior = earlier ? {time:earlier.time,accounts:JSON.parse(earlier.payload)} : null;
  const result = sharpReconcile(latest,prior,logRows.slice(1),setupRows);
  if (!priorCopy) snapshots.appendRow([id,new Date(time).toISOString(),serial,json]);

  const report = sharpPage(book,'Sharp Reconciliation',['Sharp printer reconciliation']);
  report.getRange(2,1,3,2).setValues([
    ['Printer serial',serial],['From',prior ? new Date(prior.time) : 'First snapshot'],
    ['Through',new Date(latest.time)]
  ]);
  report.getRange(3,2,2,1).setNumberFormat('mmm d, yyyy hh:mm:ss');
  report.getRange(6,1,1,sharpReportHeaders.length).setValues([sharpReportHeaders]).setFontWeight('bold').setBackground('#e8edf0');
  const height = Math.max(result.rows.length,report.getLastRow()-6);
  if (height) {
    const grid = result.rows.map(row=>row.map(value=>typeof value==='string' ? sharpSafeText(value) : value));
    while (grid.length<height) grid.push(Array(sharpReportHeaders.length).fill(''));
    report.getRange(7,1,height,sharpReportHeaders.length).setValues(grid);
  }
  report.setColumnWidth(1,240);
  report.setColumnWidth(2,235);
  report.setColumnWidth(7,235);
  report.setFrozenRows(6);
  SpreadsheetApp.flush();
  return {ok:true,id,baseline:!prior,accounts:latest.accounts.length,mismatches:result.mismatches,
          url:book.getUrl()+'#gid='+report.getSheetId()};
}
