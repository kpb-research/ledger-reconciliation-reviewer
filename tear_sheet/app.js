'use strict';
const byId = id => document.getElementById(id);
const input = byId('input');
const sample = byId('sample');
let source = sample.value;
let saved = null;
let revision = 0;

function node(tag, text) {
  const el = document.createElement(tag);
  if (text !== undefined) el.textContent = text;
  return el;
}
function invalidate(message) {
  revision += 1;
  saved = null;
  byId('result').hidden = true;
  byId('message').textContent = message;
  return revision;
}
function edited() {
  sample.value = '';
  invalidate('Evidence changed. Recalculate to update the sheet and enable downloads.');
}
input.addEventListener('input', () => {
  byId('quick').replaceChildren();
  edited();
});
function quickControls(facts) {
  const box = byId('quick');
  box.replaceChildren();
  function sync() {
    input.value = JSON.stringify(facts, null, 2);
    edited();
  }
  function field(label, id, value, set, type = 'text', parent = box) {
    const wrap = node('label', label);
    const el = node('input');
    el.id = id;
    el.type = type;
    if (type === 'checkbox') {
      el.checked = value;
      wrap.className = 'check';
    } else {
      el.value = value;
      el.inputMode = 'decimal';
    }
    el.addEventListener('input', () => {
      set(type === 'checkbox' ? el.checked : el.value);
      sync();
    });
    wrap.append(el);
    parent.append(wrap);
    return el;
  }
  if (facts.rows) {
    box.append(node('p', 'Annual rates are decimal assumptions. For example, 0.04 means 4%. Clear a rate to withhold dependent ratios.'));
    for (const [key, label] of [['annual_effective_rf','Risk-free rate'],['annual_effective_target','Target']]) {
      const el = field(label, key, facts[key] ?? '', value => {
        if (value === '') delete facts[key];
        else facts[key] = /^-?(0|[1-9]\d*)(\.\d+)?$/.test(value) && Number.isFinite(Number(value))
          ? Number(value) : value;
      });
      el.autocomplete = 'off';
    }
    field('Use this same path and window for hypothetical Calmar', 'approve',
          facts.approve_same_window === true, v => facts.approve_same_window = v, 'checkbox');
  } else {
    field('Closing cash', 'close', facts.statement_close, v => facts.statement_close = v);
    for (const [rows, key, label, action] of [
      [facts.fills, 'fee', 'Fill', 'Signed fee'],
      [facts.external_movements,'amount','Movement','Signed cash']
    ]) {
      if (!rows.length) continue;
      const wrap = node('label', label);
      const select = node('select');
      select.id = key + '-select';
      for (const row of rows) select.append(new Option(row.id, row.id));
      select.value = key === 'fee' ? rows.at(-1).id : rows[0].id;
      wrap.append(select);
      box.append(wrap);
      const chosen = () => rows.find(row => row.id === select.value);
      const el = field(action, key, chosen()[key], v => {
        for (const row of rows) if (row.id === select.value) row[key] = v;
      });
      select.onchange = () => { el.value = chosen()[key]; };
    }
    const options = node('details');
    options.id = 'assumptions';
    options.open = Boolean(facts.cost_multiple || facts.exposure_cap || facts.accept_latest_fill_proxy);
    options.append(node('summary', 'Optional scenarios'));
    const controls = node('div');
    controls.className = 'bar';
    options.append(controls);
    box.append(options);
    field('Debit multiple', 'multiple', facts.cost_multiple ?? '', v => {
      if (v) facts.cost_multiple = v;
      else delete facts.cost_multiple;
    }, 'text', controls);
    field('Cap × cash', 'cap', facts.exposure_cap ?? '', v => {
      consent.checked = false;
      consent.disabled = !v;
      delete facts.accept_linear_scaling;
      if (v) facts.exposure_cap = v;
      else delete facts.exposure_cap;
    }, 'text', controls);
    const consent = field('Scale sizes and charges linearly with no lot rounding',
      'consent', facts.accept_linear_scaling === true, v => {
        if (v) facts.accept_linear_scaling = true;
        else delete facts.accept_linear_scaling;
      }, 'checkbox', controls);
    consent.disabled = !facts.exposure_cap;
    field('Use latest fill prices as a proxy. Flag any earlier price as stale.',
      'proxy', facts.accept_latest_fill_proxy === true, v => {
        if (v) facts.accept_latest_fill_proxy = true;
        else delete facts.accept_latest_fill_proxy;
      }, 'checkbox', controls);
    options.append(node('p','Scenarios are separate. Leave amounts blank to omit them. A cap requires explicit scaling consent.'));
  }
}
function metricsTable(result) {
  const groups = new Map();
  const parent = byId('tables');
  parent.replaceChildren();
  for (const [key, item] of Object.entries(result.metrics)) {
    if (!groups.has(item.group)) {
      const block = node('section');
      block.className = 'paper';
      block.append(node('h2', item.group));
      const table = makeTable(block, ['Measure', 'Value', 'Status', 'How to read it']);
      table.className = 'metrics';
      groups.set(item.group, table.createTBody());
      parent.append(block);
    }
    const row = groups.get(item.group).insertRow();
    row.dataset.metric = key;
    row.insertCell().textContent = item.label;
    const val = row.insertCell();
    val.textContent = item.value === null ? 'Unavailable' : item.value + ' ' + item.unit;
    if (item.exact) val.append(node('small', item.exact + ' exact'));
    const status = row.insertCell();
    status.textContent = item.status;
    status.dataset.state = item.status;
    row.insertCell().textContent = [item.basis,item.reason].filter(Boolean).join(' ');
  }
}
function makeTable(parent, labels) {
  const scroll = node('div');
  scroll.className = 'scroller';
  scroll.tabIndex = 0;
  const table = node('table');
  const head = table.createTHead().insertRow();
  for (const label of labels) head.append(node('th', label));
  scroll.append(table);
  parent.append(scroll);
  return table;
}
function details(result) {
  const parent = byId('records');
  parent.replaceChildren();
  const names = {positions:'Matched positions',segments:'FIFO allocations',flows:'External movements',
    states:'Exposure and cash states',daily:'Daily equity and returns',
    rolling:'Trailing 252-day Sharpe',campaign_records:'Completed campaigns by exit time',
    tickets:'Opening fills',symbols:'Top entry symbols by turnover',replay:'Hypothetical capped cash path',
    proxy_marks:'Hypothetical latest-fill prices and exposure'};
  for (const [key, title] of Object.entries(names)) {
    const rows = result[key];
    if (!rows) continue;
    const block = node('details');
    block.className = 'detail';
    block.id = key;
    block.append(node('summary', title+' ('+rows.length+')'));
    parent.append(block);
    if (!rows.length) {
      block.append(node('p', 'No records in this input.'));
      continue;
    }
    const keys = Object.keys(rows[0]);
    const table = makeTable(block, keys.map(k => k.replaceAll('_',' ')));
    const body = table.createTBody();
    for (const record of rows) {
      const tr = body.insertRow();
      for (const k of keys) tr.insertCell().textContent = record[k] ?? 'Unavailable';
    }
  }
}
function plot(result) {
  const container = byId('chart');
  container.replaceChildren();
  const daily = result.kind === 'equity';
  const values = daily ? [1, ...result.daily.map(r => Number(r.index))] :
    result.positions.map(p => Number(p.net_usd));
  const base = daily ? 1 : 0;
  const lo = Math.min(...values, base);
  const hi = Math.max(...values, base);
  const caption = byId('caption');
  if (!values.length) {
    caption.textContent = 'No completed positions in this statement.';
    return;
  }
  caption.textContent = (daily ? 'Linked index · opening 1' : 'Net USD by position · exit order') +
    '   /   Range including baseline  ' + lo.toFixed(daily ? 4 : 2) + ' to ' + hi.toFixed(daily ? 4 : 2);
  function svgNode(tag, attrs) {
    const el = document.createElementNS('http://www.w3.org/2000/svg', tag);
    for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
    return el;
  }
  const svg = svgNode('svg', {viewBox:'0 0 1000 110',preserveAspectRatio:'none','aria-hidden':'true'});
  const y = value => hi === lo ? 55 : 103 - 96*(value-lo)/(hi-lo);
  svg.append(svgNode('line', {x1:0,x2:1000,y1:y(base),y2:y(base),stroke:'#718885'}));
  if (daily) {
    const points = values.map((v,i) => (1000*i/(values.length-1))+','+y(v)).join(' ');
    svg.append(svgNode('polyline',{points,stroke:'#0b6461','stroke-width':2,fill:'none'}));
  } else {
    const w = 1000/values.length;
    values.forEach((v,i) => {
      const rect = svgNode('rect',{x:w*(i+0.1),width:w*0.8,y:Math.min(y(v),y(base)),
        height:Math.abs(y(v)-y(base)),fill:v>=0?'#13716a':'#b75934'});
      const tip = svgNode('title',{});
      tip.textContent = result.positions[i].id+' · USD '+result.positions[i].net_usd;
      rect.append(tip);
      svg.append(rect);
    });
  }
  container.append(svg);
}
function render(result) {
  const daily = result.kind === 'equity';
  const heading = byId('verdict');
  heading.textContent = ({reconciled:'Cash reconciles', unresolved:'Check the closing balance',
    blocked:'Check the cash movements',calculated:'Daily equity analysis'})[result.status];
  heading.dataset.state = result.status;
  byId('summary').textContent = result.summary;
  byId('basis').textContent = daily ? 'Each day runs from opening before early flows to closing after late flows. Return = (close − late) / (start + early) − 1. Decimal returns below use 0.01 for 1%. Fees are embedded.' :
    'One USD account. Each position ID is one trade. Partial exits match oldest lots first. Costs enter once. Cash balances do not establish daily returns.';
  byId('hash').textContent = result.input_sha256;
  const top = byId('highlights');
  top.replaceChildren();
  const keys = daily ? ['cumulative','max_drawdown','annual_sharpe','annual_sortino'] :
    ['net','residual','trade_count','profit_factor'];
  for (const k of keys) {
    const m = result.metrics[k];
    const stat = node('div');
    stat.className = 'stat';
    let value = m.value ?? 'Unavailable';
    if (m.value !== null && daily) {
      const pct = ['cumulative','max_drawdown'].includes(k);
      value = (Number(m.value)*(pct?100:1)).toFixed(4)+(pct?'%':'');
    }
    stat.append(node('span',m.label),node('strong',value));
    stat.append(node('small',m.exact ? m.exact+' exact' : daily ? m.status+' · rounded' : m.unit));
    top.append(stat);
  }
  plot(result);
  metricsTable(result);
  details(result);
  const jump = byId('jump');
  const sections = [...document.querySelectorAll('#tables section, #records details')];
  jump.replaceChildren(new Option('Choose a section', ''));
  sections.forEach((section,i) => {
    const title = section.querySelector('h2,summary');
    jump.append(new Option(title.textContent, String(i)));
  });
  jump.onchange = () => {
    if (!jump.value) return;
    const section = sections[Number(jump.value)];
    if (section.tagName === 'DETAILS') section.open = true;
    section.scrollIntoView();
    section.tabIndex = -1;
    section.focus({preventScroll:true});
    jump.value = '';
  };
  byId('result').hidden = false;
}
async function calculate(raw, reopened=false) {
  const token = invalidate('Calculating…');
  try {
    const response = await fetch('/analyze',{method:'POST',headers:{'Content-Type':'application/json'},body:raw});
    if (!response.ok) throw Error(await response.text());
    const packet = await response.json();
    if (revision !== token) return;
    const result = JSON.parse(packet.download);
    input.value = packet.evidence;
    quickControls(result.input);
    render(result);
    saved = packet;
    byId('message').textContent = reopened ? 'File recalculated. Saved results, when present, were checked against their input.' : '';
  } catch (e) {
    if (token === revision) {
      byId('message').textContent = e.message;
      byId('editor').open = true;
    }
  }
}
async function loadSample() {
  source = sample.value || source;
  sample.value = source;
  const token = invalidate('Loading example…');
  byId('quick').replaceChildren();
  try {
    const response = await fetch('/examples/'+source+'.json');
    if (!response.ok) throw Error('Example unavailable. Restart the local server.');
    const raw = await response.text();
    if (token !== revision) return;
    input.value = raw;
    await calculate(raw);
  } catch (e) {
    if (token === revision) byId('message').textContent = e.message;
  }
}
function download(json) {
  if (!saved) return;
  const r = JSON.parse(saved.download);
  const text = json ? saved.download : saved.report;
  const url = URL.createObjectURL(new Blob([text], {type:json?'application/json':'text/plain;charset=utf-8'}));
  const link = node('a');
  link.href = url;
  link.download = 'KPB-'+r.kind+'-'+r.input_sha256.slice(0,12)+(json?'.json':'.txt');
  link.click();
  setTimeout(() => URL.revokeObjectURL(url),10000);
}
sample.onchange = loadSample;
byId('reload').onclick = loadSample;
byId('run').onclick = () => calculate(input.value);
byId('open').onclick = () => byId('file').click();
byId('file').onchange = async event => {
  const file = event.target.files[0];
  if (!file) return;
  event.target.value = '';
  const token = invalidate('Reading file…');
  byId('quick').replaceChildren();
  sample.value = '';
  input.value = '';
  try {
    if (file.size > 6*1024*1024) throw Error('File limit is 6 MiB.');
    const raw = new TextDecoder('utf-8',{fatal:true}).decode(await file.arrayBuffer());
    if (token !== revision) return;
    input.value = raw;
    await calculate(raw,true);
  } catch (e) {
    if (token === revision) byId('message').textContent = e.message;
  }
};
byId('json').onclick = () => download(true);
byId('report').onclick = () => download(false);
loadSample();
