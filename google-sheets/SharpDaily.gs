// Pure comparison for the daily review. Inputs are getValues() rows without headers.
// The two snapshot tables can also contain independent, manual meter reads.
function sharpDailyReview(serial,printHistory,copyHistory,logRows,formRows,setupRows) {
  const day = time=>new Date(time+8*3600000).toISOString().slice(0,10);
  function history(rows) {
    const readings = new Map();
    for (const [,stamp,printer,payload] of rows) {
      if (printer!==serial) continue;
      const time = new Date(stamp).getTime();
      if (!Number.isFinite(time)) throw Error('Invalid Sharp timestamp.');
      if (readings.has(time) && readings.get(time)!==payload) throw Error('Conflicting Sharp readings.');
      readings.set(time,payload);
    }
    return readings;
  }
  const prints = history(printHistory), copies = history(copyHistory);
  const paired = new Map();
  for (const time of [...prints.keys()].sort((a,b)=>a-b)) {
    if (copies.has(time)) paired.set(day(time),time);
  }
  const times = [...paired.values()].slice(-8);
  const people = new Map(), aliases = new Map();
  for (const row of logRows) {
    if (row[22] && row[3]) people.set(sharpText(row[22]),String(row[3]).trim());
  }
  for (const [account,email] of setupRows) {
    const name = people.get(sharpText(email));
    if (name && account) aliases.set(sharpText(account),name);
  }
  const intervals = [];
  for (let i=1;i<times.length;i++) {
    const from = times[i-1], through = times[i];
    const prior = {time:from,accounts:JSON.parse(prints.get(from))};
    const latest = {time:through,accounts:JSON.parse(prints.get(through))};
    const print = sharpReconcile(latest,prior,logRows,setupRows);
    // Form dates lack a time of day. Allocate each processed date once, even
    // when a submission arrives several days later or a reading was missed.
    const forms = [], lateRows = [];
    for (const [processed,submitted,transaction,name,,device,,,total,sourceRow] of formRows) {
      if (!['sharp mxn-356nv','sharp mx-m356nv'].includes(sharpText(device))) continue;
      const kind = sharpText(transaction);
      if (!['photocopying','scanning'].includes(kind)) continue;
      const date = copyScanDay(processed,'Asia/Manila');
      if (date<=day(from) || date>day(through)) continue;
      const stamp = typeof submitted==='number' ?
        Date.UTC(1899,11,30)+submitted*86400000-8*3600000 : new Date(submitted).getTime();
      if (stamp>through) lateRows.push(sourceRow);
      forms.push({kind,name,total:copyScanCount(total)});
    }
    const current = copyScanMeterRows(JSON.parse(copies.get(through)));
    const previous = copyScanMeterRows(JSON.parse(copies.get(from)));
    const copyScan = copyScanCompare(current,previous,forms,aliases);
    intervals.push({from:new Date(from).toISOString(),through:new Date(through).toISOString(),
      print:print.rows,copyScan,lateRows});
  }
  return {lastPaired:times.length ? new Date(times[times.length-1]).toISOString() : null,intervals};
}
