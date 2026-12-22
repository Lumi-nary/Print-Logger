const copyScanStart = '2026-12-07';
const copyScanLogHeaders = ['Date processed','Form submitted','Transaction','Processed by','Client','Processed in',
                            'Pages','Copies','Total pages','Form response row'];
const copyScanMeterHeaders = ['Sharp account','Form employee','Copy meter','Scan meter','Sharp copy change',
                              'Sharp scan change','Form copy submitted','Form scan submitted','Status'];

function copyScanDay(value,zone) {
  if (value instanceof Date && !isNaN(value)) return Utilities.formatDate(value,zone,'yyyy-MM-dd');
  if (typeof value === 'number' && Number.isFinite(value)) {
    const date = new Date(Date.UTC(1899,11,30)+Math.floor(value)*86400000);
    return Number.isFinite(date.getTime()) ? date.toISOString().slice(0,10) : '';
  }
  const text = String(value || '').trim();
  const iso = /^(\d{4})-(\d{2})-(\d{2})$/.exec(text);
  const us = /^(\d{1,2})\/(\d{1,2})\/(\d{4})$/.exec(text);
  const date = iso ? text : us ? us[3]+'-'+us[1].padStart(2,'0')+'-'+us[2].padStart(2,'0') : '';
  const parsed = new Date(date+'T00:00:00Z');
  return Number.isFinite(parsed.getTime()) && parsed.toISOString().slice(0,10)===date ? date : '';
}

function copyScanCount(value) {
  if (value==='' || value===null || value===undefined || typeof value==='boolean') return '';
  const number = Number(value);
  return Number.isSafeInteger(number) && number>=0 ? number : '';
}

function copyScanFormRows(rows,zone) {
  const headers = ['Timestamp','DATE PROCESSED:','PROCESSED BY','CLIENT','TRANSACTION',
                   'NO OF PAGES:','NO. OF COPIES','TOTAL NO. OF PAGES','PROCESSED IN:'];
  const indexes = headers.map(name=>rows[0]?.indexOf(name) ?? -1);
  if (indexes.some(index=>index<0)) throw Error('The copy and scan form headers changed.');
  const result = [];
  for (let i=1;i<rows.length;i++) {
    const [time,processed,name,client,transaction,originals,quantity,total,device] = indexes.map(index=>rows[i][index]);
    const kind = sharpText(transaction);
    if (kind!=='photocopying' && kind!=='scanning') continue;
    const day = copyScanDay(processed,zone);
    if (day<copyScanStart) continue;
    const pages = copyScanCount(originals), copies = copyScanCount(quantity);
    let pageTotal = copyScanCount(total);
    if (pageTotal==='' && pages!=='') {
      if (kind==='scanning') pageTotal=pages;
      else if (copies!=='') pageTotal=pages*copies;
    }
    const submitted = time instanceof Date ? time.getTime() :
      typeof time==='number' ? Date.UTC(1899,11,30)+time*86400000-8*3600000 : Date.parse(time);
    result.push({day,kind,name:String(name || '').trim(),client:String(client || '').trim(),
                 device:String(device || '').trim(),pages,copies,total:pageTotal,submitted,row:i+1});
  }
  return result.sort((a,b)=>a.day.localeCompare(b.day) || a.row-b.row);
}

function copyScanMeterRows(accounts) {
  if (!Array.isArray(accounts) || !accounts.length || accounts.length>1000) throw Error('Invalid Sharp account list.');
  const meters = new Map();
  for (const row of accounts) {
    if (!Array.isArray(row) || row.length!==3 || typeof row[0]!=='string' || row[0].length>255 ||
        row.slice(1).some(n=>!Number.isSafeInteger(n) || n<0)) throw Error('Invalid copy or scan counter.');
    const key = sharpText(row[0]);
    if (!key || meters.has(key)) throw Error('Duplicate or blank Sharp account.');
    meters.set(key,{name:row[0].trim(),copy:row[1],scan:row[2]});
  }
  return meters;
}

function copyScanCompare(current,previous,form,aliases) {
  const keys = new Set([...current.keys(),...previous.keys()]);
  const names = new Map();
  for (const key of keys) {
    const name = aliases.get(key) || (current.get(key) || previous.get(key)).name;
    const normalized = sharpText(name);
    if (!names.has(normalized)) names.set(normalized,[]);
    names.get(normalized).push(key);
  }
  const rollup = new Map();
  for (const row of form) {
    const person = sharpText(row.name);
    if (!rollup.has(person)) rollup.set(person,{name:row.name,photocopying:0,scanning:0,missing:false});
    const group = rollup.get(person);
    if (row.total==='') group.missing=true;
    else group[row.kind]+=row.total;
  }
  const result = [];
  for (const [person,accounts] of names) {
    const currentTotal = [0,0], change = [0,0], stable = [true,true];
    const labels = [], issues = new Set();
    for (const key of accounts) {
      const now = current.get(key), before = previous.get(key);
      labels.push((now || before).name);
      if (now) {currentTotal[0]+=now.copy; currentTotal[1]+=now.scan;}
      if (!now || !before) {
        stable[0]=stable[1]=false;
        issues.add(now ? 'Baseline' : 'Account missing');
        continue;
      }
      [now.copy-before.copy,now.scan-before.scan].forEach((delta,i)=>{
        if (delta<0) {
          stable[i]=false;
          issues.add(i===0 ? 'Copy counter decreased' : 'Scan counter decreased');
        } else change[i]+=delta;
      });
    }
    const submitted = rollup.get(person);
    if (submitted?.missing) issues.add('Check incomplete form count');
    if (!submitted && stable.some((ready,i)=>ready && change[i]>0)) issues.add('No form entry or account alias');
    if (submitted && !submitted.missing && stable.every(Boolean) &&
        (change[0]!==submitted.photocopying || change[1]!==submitted.scanning)) issues.add('Review counts');
    result.push([labels.join(', '),submitted?.name || aliases.get(accounts[0]) || '',...currentTotal,
                stable[0] ? change[0] : '',stable[1] ? change[1] : '',
                submitted && !submitted.missing ? submitted.photocopying : '',
                submitted && !submitted.missing ? submitted.scanning : '',[...issues].join(', ') || (submitted ? 'Counts agree' : '')]);
  }
  for (const [key,group] of rollup) {
    if (!names.has(key)) result.push(['',group.name,'','','','',group.missing ? '' : group.photocopying,
      group.missing ? '' : group.scanning,group.missing ? 'No Sharp account linked, check incomplete form count' : 'No Sharp account linked']);
  }
  return result.sort((a,b)=>String(a[1] || a[0]).localeCompare(String(b[1] || b[0])));
}

function copyScanWrite(sheet,firstRow,columns,rows) {
  const end = firstRow-1+rows.length;
  if (end>sheet.getMaxRows()) sheet.insertRowsAfter(sheet.getMaxRows(),end-sheet.getMaxRows());
  const height = Math.max(rows.length,sheet.getLastRow()-firstRow+1);
  if (!height) return;
  const data = rows.map(row=>row.map(value=>typeof value==='string' ? sharpSafeText(value) : value));
  while (data.length<height) data.push(Array(columns).fill(''));
  sheet.getRange(firstRow,1,height,columns).setValues(data);
}

// Keep each metered entry at its original row, including cell notes and chips.
// The legacy refresh replaces only the other A:J rows with form responses.
function copyScanRefreshLog(sheet, rows) {
  const width = copyScanLogHeaders.length;
  const existing = sheet.getLastRow()>1 ? sheet.getRange(2,1,sheet.getLastRow()-1,width).getValues() : [];
  const reserved = existing.map(row=>/^Access:[a-f0-9-]{36}$/.test(String(row[9])));
  const height = Math.max(existing.length, rows.length+reserved.filter(Boolean).length);
  if (height+1>sheet.getMaxRows()) sheet.insertRowsAfter(sheet.getMaxRows(),height+1-sheet.getMaxRows());
  let index=0, start=0;
  for (let i=0;i<=height;i++) {
    if (i!==height && !reserved[i]) continue;
    if (i>start) {
      const block = Array.from({length:i-start},()=>{
        if (index>=rows.length) return Array(width).fill('');
        return rows[index++].map(v=>typeof v==='string' ? sharpSafeText(v) : v);
      });
      sheet.getRange(start+2,1,block.length,width).setValues(block);
    }
    start=i+1;
  }
}

function syncSharpCopyScan(properties,record) {
  // doPost has checked the existing tally signature and holds the script lock.
  const {id,serial,capturedAt,accounts} = record;
  if (!/^[0-9a-f-]{36}$/.test(id) || !/^[A-Z0-9]{5,32}$/.test(serial))
    return {ok:false,message:'Invalid copy and scan snapshot identifier.'};
  const time = Date.parse(capturedAt);
  if (!Number.isFinite(time) || Math.abs(Date.now()-time)>300000)
    return {ok:false,message:'The snapshot time differs from Google by more than five minutes.'};
  copyScanMeterRows(accounts);
  const payload = JSON.stringify(accounts);
  if (payload.length>49000) return {ok:false,message:'The copy and scan account export is too large.'};
  let form, zone;
  try {
    const source = SpreadsheetApp.openById(properties.getProperty('COPY_SCAN_SOURCE_ID'));
    zone=source.getSpreadsheetTimeZone();
    const responses=source.getSheetByName('Form Responses 1');
    form=copyScanFormRows(responses.getRange(1,1,responses.getLastRow(),18).getValues(),zone);
  } catch (error) {
    console.warn(String(error));
    return {ok:false,message:'Could not read the linked Form Responses 1 sheet. Check the source permissions and headers.'};
  }
  const book = SpreadsheetApp.openById(properties.getProperty('SPREADSHEET_ID'));
  const aliases = new Map();
  const log = book.getSheetByName('Print Log'), setup = book.getSheetByName('Sharp Setup');
  if (log.getLastRow()>1 && setup && setup.getLastRow()>1) {
    const users = log.getRange(2,1,log.getLastRow()-1,23).getValues();
    const names = new Map(users.filter(r=>r[22] && r[3]).map(r=>[sharpText(r[22]),String(r[3]).trim()]));
    for (const [account,email] of setup.getRange(2,1,setup.getLastRow()-1,2).getValues()) {
      if (account && names.has(sharpText(email))) aliases.set(sharpText(account),names.get(sharpText(email)));
    }
  }
  const raw = sharpPage(book,'Sharp Copy Scan Snapshots',sharpSnapshotHeaders);
  if (!raw.isSheetHidden()) raw.hideSheet();
  const stored = raw.getLastRow()>1 ? raw.getRange(2,1,raw.getLastRow()-1,4).getValues() : [];
  const history = stored.filter(row=>row[2]===serial).map(row=>({id:row[0],time:Date.parse(row[1]),payload:row[3]}));
  const replay = history.find(row=>row.id===id);
  if (replay && (replay.time!==time || replay.payload!==payload))
    return {ok:false,message:'This copy and scan snapshot identifier was already used.'};
  if (!replay) history.push({id,time,payload});
  history.sort((a,b)=>b.time-a.time);
  const newest = history[0], previous = history.find(row=>row.time<newest.time);
  const startDay = previous ? copyScanDay(new Date(previous.time),zone) : '';
  const endDay = copyScanDay(new Date(newest.time),zone);
  const interval = previous ? form.filter(row=>row.submitted>previous.time && row.submitted<=newest.time &&
                    row.day>=startDay && row.day<=endDay && sharpText(row.device)==='sharp mxn-356nv') : [];
  const reportRows = copyScanCompare(copyScanMeterRows(JSON.parse(newest.payload)),
    previous ? copyScanMeterRows(JSON.parse(previous.payload)) : new Map(),interval,aliases);
  if (!replay) raw.appendRow([id,new Date(time).toISOString(),serial,payload]);

  const linked = sharpPage(book,'Copy & Scan Log',copyScanLogHeaders);
  copyScanRefreshLog(linked,form.map(row=>[new Date(row.day+'T00:00:00+08:00'),
    Number.isFinite(row.submitted) ? new Date(row.submitted) : '',
    row.kind==='scanning' ? 'Scanning' : 'Photocopying',row.name,row.client,row.device,
    row.pages,row.copies,row.total,row.row]));
  linked.getRange('A2:A').setNumberFormat('mmm d, yyyy');
  linked.getRange('B2:B').setNumberFormat('mmm d, yyyy hh:mm');
  if (!linked.getFilter()) linked.getRange(1,1,linked.getMaxRows(),copyScanLogHeaders.length).createFilter();
  [133,163,125,205,230,184,75,75,100,145].forEach((width,i)=>linked.setColumnWidth(i+1,width));

  const report = sharpPage(book,'Sharp Copy & Scan',['Sharp photocopy and scan counts']);
  report.getRange(2,1,3,2).setValues([['Printer serial',serial],
    ['From',previous ? new Date(previous.time) : 'First snapshot'],['Through',new Date(newest.time)]]);
  report.getRange(3,2,2,1).setNumberFormat('mmm d, yyyy hh:mm:ss');
  report.getRange(5,1,1,1).setValue('Form columns count Sharp entries submitted during this interval. Review late or missing entries in Copy & Scan Log.');
  report.getRange(7,1,1,copyScanMeterHeaders.length).setValues([copyScanMeterHeaders]).setFontWeight('bold').setBackground('#e8edf0');
  copyScanWrite(report,8,copyScanMeterHeaders.length,reportRows);
  [212,185,95,95,135,135,150,150,225].forEach((width,i)=>report.setColumnWidth(i+1,width));
  report.setFrozenRows(7);
  SpreadsheetApp.flush();
  return {ok:true,id,baseline:!previous,accounts:accounts.length,formRows:form.length,
          url:book.getUrl()+'#gid='+report.getSheetId()};
}
