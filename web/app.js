"use strict";
const $ = id => document.getElementById(id);
const presets = Array.from(document.querySelectorAll("[data-key]"));
const results = document.querySelectorAll(".result");
let cases, key, sequence = 0;
const urls = [];

function node(type, text, parent, css) {
  const el = document.createElement(type);
  el.textContent = text;
  if (css) el.className = css;
  parent.append(el);
  return el;
}

async function request(path, payload) {
  const response = await fetch(path, payload === undefined ? {} : {
    method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(payload)
  });
  const obj = await response.json();
  if (!response.ok) throw new Error(obj.error);
  return obj;
}

function clear(message) {
  sequence++;
  for (const el of results) el.hidden = true;
  $("notice").hidden = false;
  $("notice").textContent = message;
  $("run").disabled = false;
  urls.splice(0).forEach(url => URL.revokeObjectURL(url));
}

function loadCase(name) {
  key = name;
  presets.forEach(b => b.setAttribute("aria-pressed", b.dataset.key === key));
  const data = cases[key];
  $("opening").value = data.opening ?? "";
  $("closing").value = data.closing;
  $("coverage").value = data.coverage;
  $("movement").value = data.flows[0]?.amount ?? "";
  $("trades").replaceChildren();
  for (const trade of data.fills) {
    const row = node("div", "", $("trades"), "trade");
    node("b", trade.id, row);
    for (const k of ["units", "entry", "exit"]) {
      const field = node("input", "", row);
      field.id = trade.id + k;
      field.setAttribute("aria-label", trade.id + " " + k);
      field.inputMode = k === "units" ? "numeric" : "decimal";
      field.maxLength = k === "units" ? 5 : 11;
      field.value = trade[k];
      field.required = true;
    }
  }
  recalculate();
}

function draft() {
  const posting = $("movement").value;
  const fills = cases[key].fills.map(({id}) => {
    const units = $(id+"units").value;
    if (!/^[1-9][0-9]{0,4}$/.test(units)) throw new Error(id+" requires positive whole units");
    return {id, units: Number(units), entry: $(id+"entry").value, exit: $(id+"exit").value};
  });
  return {currency:"USD", fills, opening:$("opening").value || null, closing:$("closing").value,
    flows:posting ? [{id:"W1",amount:posting}] : [], coverage:$("coverage").value};
}

function money(cents) {
  if (cents === null) return "UNKNOWN";
  const n = Math.abs(cents);
  return (cents < 0 ? "−" : cents > 0 ? "+" : "") + "$" +
    Math.floor(n/100).toLocaleString("en-US") + "." + String(n%100).padStart(2,"0");
}

function interpretation(r) {
  if (r.reasons.length === 2) return "Both the opening and complete cash evidence are missing.";
  if (r.reasons.includes("BALANCE_ENDPOINTS")) return "Without an opening balance, the change, residual and return cannot be calculated.";
  if (r.reasons.includes("FLOW_COVERAGE")) return r.observation_cents === null ?
    "The cash record is incomplete. An absent posting cannot establish zero flow." :
    "W1 was observed but remains unclassified. External cash and the residual must stay unknown.";
  if (r.status === "UNEXPLAINED") return "Closing balance differs from the explained balance by "+money(r.residual_cents)+". No cash entry was inferred.";
  return r.observation_cents === null ? "Trading alone explains the change. The cash record is complete." :
    "The withdrawal changes the balance. Only the three closed trades contribute to trading P&L.";
}

function summary({result:r, baseline:b, changed, evidence}) {
  $("basis").textContent = !evidence ? "Ledger calculation only" :
    (evidence.origin === "saved" ? "Saved ZIP" : "Regenerated ZIP") + " · 5 packets replayed";
  $("jump").textContent = evidence ? "View evidence ↓" : "View limitation ↓";
  $("equation").replaceChildren();
  for (const [label, n, sign] of [["Trading P&L",r.full.net_cents], ["External cash",r.flow_cents,"+"],
       ["Residual",r.residual_cents,"+"], ["Balance change",r.change_cents,"="]]) {
    if (sign) node("span",sign,$("equation"),"op");
    const cell = node("div","",$("equation"),"term");
    node("span",label,cell);
    node("b",money(n),cell,money(n).length>10 ? "long" : "");
  }
  $("status").textContent = $("status").dataset.state = r.status;
  $("why").textContent = interpretation(r);
  const same = r.trades.filter((x,i) => x.sha256 === b.trades[i].sha256).length;
  $("delta").textContent = (changed.length ? "Changed fields · "+changed.join(", ") : "Saved inputs") +
    " · "+same+"/3 trade rows unchanged";
  $("numbers").replaceChildren();
  const rate = x => x.return_pct === null ? "UNKNOWN" : x.return_pct+"%";
  const rows = [
    ["Opening", x => money(x.opening_cents),8],
    ["Trading P&L", x => money(x.full.net_cents),1],
    ["Trading return",rate],
    ["Profit factor", x => x.full.pf ?? "UNKNOWN"],
    ["Observed W1", x => x.observation_cents === null ? "None" : money(x.observation_cents),7],
    ["External cash",x => money(x.flow_cents),7],
    ["Explained close",x => money(x.explained_cents)],
    ["Actual close",x => money(x.closing_cents),9],
    ["Residual",x => money(x.residual_cents)],
    ["Conclusion",x => x.status]
  ];
  for (const [label, format, line] of rows) {
    const row = node("tr","",$("numbers"));
    const name = node("td",evidence && line ? "" : label,row);
    if (evidence && line) node("a",label,name).href="#L"+line;
    node("td",format(b),row);
    node("td",format(r),row,format(b)!==format(r) ? "diff" : "");
  }
  $("see").textContent = evidence ? "Trace the evidence ↓" : "Inspect input and scope ↓";
}

function download(label, name, data, mime="application/json") {
  const url = URL.createObjectURL(new Blob([data], {type:mime}));
  urls.push(url);
  const a = node("a",label,$("links"),"download");
  a.href = url;
  a.download = name;
}

function details(label, value) {
  const section = node("details","",$("details"));
  node("summary",label,section);
  node("pre",JSON.stringify(value,null,2),section).tabIndex = 0;
}

function showProof(data, obj) {
  const e = obj.evidence;
  const bytes = s => Uint8Array.from(atob(s), c => c.charCodeAt(0));
  for (const id of ["links","lines","hashes","details","revisions"]) $(id).replaceChildren();
  $("origin").dataset.mode = e ? e.origin : "math";
  $("origin").textContent = !e ? "Ledger only" : e.origin === "saved" ? "Saved ZIP replayed" : "New ZIP replayed";
  $("proof").hidden = !e;
  download("Input JSON","ledger.json",bytes(obj.input_bytes));
  details("Input and calculated trade rows",{input:data, input_sha256:obj.input_sha256, ...obj.result,
    replay_origin:e?.origin ?? null});
  details("Compare trade fingerprints",obj.result.trades.map((t,i)=>({
    id:t.id,saved:obj.baseline.trades[i].sha256,current:t.sha256,unchanged:t.sha256===obj.baseline.trades[i].sha256})));
  if (!e) {
    $("scope").textContent = obj.result.build_limit+" New arithmetic only. No verified receipt for this draft.";
    return;
  }
  $("scope").textContent = "The original verifier checked five packets in a fresh process. The new adapter matched the rebuilt ZIP byte for byte. Return and price arithmetic come from the adapter.";
  download("Review ZIP","review.zip",bytes(e.zip),"application/zip");
  download("SHA-256","pin.txt",e.digest+"\n","text/plain");
  download("Source PDF",e.role+".pdf",bytes(e.pdf),"application/pdf");
  download("Replay JSON","replay.json",JSON.stringify(e.replay)+"\n");
  e.lines.forEach((text,i) => {
    const line = node("div","",$("lines"));
    line.id = "L"+(i+1);
    node("b","p1:L"+(i+1),line);
    node("span",text,line);
  });
  node("p","Rows reproduce the fictional PDF form. The verifier checks bytes and links without reading PDF text.",$("lines"),"hint");
  e.replay.cases[e.role].revisions.forEach((rev,i)=>{
    const row = node("div","",$("revisions"));
    node("b","R"+(i+1)+" · "+rev.count+" closed",row);
    node("span",money(rev.net_cents)+" · PF "+(rev.pf ?? "UNKNOWN"),row);
  });
  const first = e.replay.packets[e.role+"-R1"];
  for (const [name, hash] of [["Archive",e.digest],["Source PDF",first.input_sha256],["Report",first.report_sha256]]) {
    node("b",name+" · SHA-256",$("hashes"));
    node("code",hash,$("hashes"));
  }
  node("p","A local digest checks consistency. It cannot authenticate an author.",$("hashes"),"hint");
  details("Original verifier output · all five packets",e.replay);
  details("Report · events, cash and source locators",e.report);
  for (const [name,doc] of Object.entries(e.packets)) details(name+" · receipt and parent link",doc);
}

async function recalculate() {
  clear("Checking the ledger…");
  const id = sequence;
  $("run").disabled = true;
  try {
    const data = draft();
    const obj = await request("/review",data);
    if (sequence !== id) return;
    summary(obj);
    showProof(data,obj);
    $("notice").hidden = true;
    for (const el of results) el.hidden = false;
    if ($("summary").getBoundingClientRect().bottom < 80) $("summary").scrollIntoView();
  } catch (err) {
    if (sequence === id) clear("Review stopped. "+err.message);
  } finally {
    if (sequence === id) $("run").disabled = false;
  }
}

$("test").onclick = async () => {
  $("test").disabled = true;
  $("checklist").replaceChildren();
  $("controlState").textContent = "Running isolated checks…";
  try {
    const checks = await request("/controls",{});
    for (const c of checks) {
      const row = node("div","",$("checklist"),"control");
      node("span",c.control,row);
      node("b",c.outcome+" · exit "+c.exit,row);
    }
    $("controlState").textContent = checks.length+" checks passed. Every refusal had empty standard output.";
  } catch (err) {
    $("controlState").textContent = "Controls stopped. "+err.message;
  } finally {
    $("test").disabled = false;
  }
};

$("editor").oninput = () => {
  presets.forEach(b => b.setAttribute("aria-pressed","false"));
  clear("Edited draft. Recalculate to see the new result.");
};
$("editor").onsubmit = event => {event.preventDefault(); recalculate();};
request("/cases").then(data => {
  cases = data;
  presets.forEach(b => b.onclick = () => loadCase(b.dataset.key));
  $("reset").onclick = () => loadCase(key);
  loadCase("withdrawal");
}).catch(err => clear("Could not load cases. "+err.message));
