// Records the home-page walkthrough (frontend/public/media/workflow.mp4) from the running app. See README "Home page walkthrough video".
import {spawn} from "node:child_process";
import {writeFileSync} from "node:fs";
const [out, url] = process.argv.slice(2);
const chrome = spawn("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
  ["--headless=new", "--disable-gpu", "--hide-scrollbars", "--remote-debugging-port=9336", `--user-data-dir=${out}/profile2`, "about:blank"], {stdio: "ignore"});
const sleep = ms => new Promise(r => setTimeout(r, ms));
try {
  let target;
  for (let i = 0; i < 50 && !target; i++) { await sleep(200); try { target = (await (await fetch("http://127.0.0.1:9336/json/list")).json()).find(t => t.type === "page"); } catch {} }
  const ws = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise(r => ws.addEventListener("open", r, {once: true}));
  let id = 0; const pending = new Map(); const logs = [];
  ws.addEventListener("message", e => { const m = JSON.parse(e.data); if (m.id && pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id); } else if (m.method === "Runtime.exceptionThrown") logs.push(m.params.exceptionDetails?.exception?.description || "exception"); else if (m.method === "Runtime.consoleAPICalled" && m.params.type === "error") logs.push(m.params.args.map(a => a.value ?? a.description).join(" ")); });
  const send = (method, params = {}) => new Promise(r => { const i = ++id; pending.set(i, r); ws.send(JSON.stringify({id: i, method, params})); });
  const evaluate = async expr => (await send("Runtime.evaluate", {expression: expr, returnByValue: true})).result?.result?.value;
  const shot = async name => { const h = await evaluate(`Math.ceil(document.documentElement.scrollHeight)`); await send("Emulation.setDeviceMetricsOverride", {width: 1400, height: Math.min(h, 6000), deviceScaleFactor: 1, mobile: false}); await sleep(400); const r = await send("Page.captureScreenshot", {format: "png"}); writeFileSync(`${out}/${name}.png`, Buffer.from(r.result.data, "base64")); console.log("saved", name, h); await send("Emulation.setDeviceMetricsOverride", {width: 1200, height: 750, deviceScaleFactor: 1.5, mobile: false}); };
  const waitFor = async (expr, ms) => { for (let t = 0; t < ms; t += 250) { if (await evaluate(expr)) return true; await sleep(250); } console.log("TIMEOUT", expr.slice(0, 80)); return false; };
  const click = text => evaluate(`(() => { const el = [...document.querySelectorAll('button,a,[role=button],.nav-item')].find(e => e.textContent.trim() === ${JSON.stringify(text)}); if (el) el.click(); return !!el; })()`);
  await send("Runtime.enable");
  await send("Emulation.setDeviceMetricsOverride", {width: 1200, height: 750, deviceScaleFactor: 1.5, mobile: false});
  await send("Page.navigate", {url});
  const clip = async (name, sel) => { const b = await evaluate(`(() => { const r = document.querySelector(${JSON.stringify(sel)})?.getBoundingClientRect(); return r && {x: r.x, y: r.y, width: r.width, height: r.height}; })()`); if (!b) { console.log("no", sel); return; } const r = await send("Page.captureScreenshot", {format: "png", clip: {...b, scale: 1}}); writeFileSync(`${out}/${name}.png`, Buffer.from(r.result.data, "base64")); console.log("saved", name); };
  const view = async name => { const r = await send("Page.captureScreenshot", {format: "png"}); writeFileSync(`${out}/${name}.png`, Buffer.from(r.result.data, "base64")); console.log("saved", name); };
  const nav = label => evaluate(`(() => { const el = [...document.querySelectorAll('.nav-item')].find(e => e.textContent.trim() === ${JSON.stringify(label)}); el?.click(); return !!el; })()`);
  const {mkdirSync, rmSync} = await import("node:fs");
  const P = `document.querySelector('.page-pane:not([hidden])')`;
  const frames = `${out}/frames`; rmSync(frames, {recursive: true, force: true}); mkdirSync(frames);
  const cursorJs = `(() => { if (document.getElementById('rec-cursor')) return;
    const c = document.createElement('div'); c.id = 'rec-cursor';
    c.innerHTML = '<svg width="22" height="22" viewBox="0 0 24 24"><path d="M4 2l15 11-6.5 1.2L16 21l-3 1.4-3.4-6.8L4 20z" fill="#fff" stroke="#111" stroke-width="1.4" stroke-linejoin="round"/></svg><i></i>';
    Object.assign(c.style, {position: 'fixed', left: '600px', top: '420px', zIndex: 2147483647, pointerEvents: 'none', transition: 'left .7s cubic-bezier(.4,0,.2,1), top .7s cubic-bezier(.4,0,.2,1)'});
    const st = document.createElement('style'); st.textContent = '#rec-cursor i{position:absolute;left:-9px;top:-9px;width:22px;height:22px;border-radius:50%;border:2px solid #fb7185;opacity:0;transform:scale(.4)} #rec-cursor.tap i{animation:rectap .45s ease-out} @keyframes rectap{0%{opacity:1;transform:scale(.4)}100%{opacity:0;transform:scale(1.6)}}';
    document.head.append(st); document.body.append(c); })()`;
  const wrap = sel => `(${sel})`;
  const moveTo = async (selExpr, dx = 0.5, dy = 0.5) => {
    const ok = await evaluate(`(() => { const el = ${wrap(selExpr)}; if (!el) return false; el.scrollIntoView({block: 'nearest'}); const r = el.getBoundingClientRect(); const c = document.getElementById('rec-cursor'); c.style.left = (r.left + r.width * ${dx}) + 'px'; c.style.top = (r.top + r.height * ${dy}) + 'px'; return true; })()`);
    if (!ok) console.log("missing", selExpr.slice(0, 90));
    await sleep(800); return ok;
  };
  const tap = async selExpr => { await moveTo(selExpr); await evaluate(`(() => { const c = document.getElementById('rec-cursor'); c.classList.remove('tap'); void c.offsetWidth; c.classList.add("tap"); const el = ${wrap(selExpr)}; el?.focus?.(); el?.click(); })()`); await sleep(350); };
  const byText = (sel, text, root = "document") => `[...${root}.querySelectorAll(${JSON.stringify(sel)})].find(e => e.textContent.trim() === ${JSON.stringify(text)})`;
  const scrollTo = async (y, ms = 1100) => { await evaluate(`window.scrollTo({top: ${y}, behavior: 'smooth'})`); await sleep(ms); };
  const scrollToSel = async (selExpr, offset = 90, ms = 1300) => { await evaluate(`(() => { const el = ${selExpr}; if (el) window.scrollTo({top: el.getBoundingClientRect().top + scrollY - ${offset}, behavior: 'smooth'}); })()`); await sleep(ms); };

  async function flow(record) {
    await send("Page.navigate", {url: "http://localhost:5173/#/app/Dashboard"}); await sleep(3000);
    await evaluate(cursorJs);
    if (record) {
      await send("Page.startScreencast", {format: "jpeg", quality: 82, everyNthFrame: 1});
      await sleep(1400);
    }
    await tap(byText(".nav-item", "AI Equity Research")); await sleep(700);
    await tap(`${P}.querySelector('input[aria-label="Company or ticker"]')`);
    for (const ch of "NVDA") { await send("Input.insertText", {text: ch}); await sleep(150); }
    await sleep(700);
    await tap(byText("button", "GO", P));
    await waitFor(`!${P}.querySelector('.eq-start') && !!${P}.querySelector('.metric')`, 40000); await sleep(1800);
    await scrollTo(430, 1300); await sleep(1200); await scrollTo(0, 900);
    await tap(byText(".research-tab", "Financials & health", P));
    await waitFor(`!!${P}.querySelector('.co-checks')`, 30000); await sleep(1500);
    await scrollToSel(`${P}.querySelector('.flow')`, 120, 1400); await sleep(2600);
    await scrollTo(0, 900);
    await tap(byText(".research-tab", "Dividends", P));
    await waitFor(`!!${P}.querySelector('.co-tile')`, 30000); await sleep(2200);
    await tap(byText(".nav-item", "Valuation Workstation")); await sleep(900);
    await tap(byText("button", "Run valuation", P));
    await waitFor(`!!${P}.querySelector('.metric') && !/Calculating/.test(${P}.innerText)`, 40000); await sleep(1800);
    await scrollTo(380, 1300); await sleep(1500); await scrollTo(0, 800);
    await tap(byText(".nav-item", "Quant Factor Lab")); await sleep(900);
    await tap(byText("button", "Run analysis", P));
    await waitFor(`!![...${P}.querySelectorAll('button')].find(b => b.textContent.trim() === "Run analysis") && /possible price paths/.test(${P}.textContent)`, 60000); await sleep(1200);
    await scrollToSel(`[...${P}.querySelectorAll('.card, section')].find(e => /possible price paths/.test(e.textContent))`, 80, 1300);
    await sleep(record ? 6500 : 1500);
  }

  await flow(false);           // warm-up: fills the backend caches
  await send("Page.navigate", {url: "about:blank"}); await sleep(500);
  const shots = [];
  ws.addEventListener("message", e => { const m = JSON.parse(e.data); if (m.method === "Page.screencastFrame") {
    const f = `${frames}/${String(shots.length).padStart(5, "0")}.jpg`; writeFileSync(f, Buffer.from(m.params.data, "base64"));
    shots.push({f, t: m.params.metadata.timestamp}); send("Page.screencastFrameAck", {sessionId: m.params.sessionId}); } });
  await flow(true);
  await send("Page.stopScreencast"); await sleep(300);
  writeFileSync(`${frames}/index.json`, JSON.stringify(shots));
  console.log("frames", shots.length, "seconds", (shots.at(-1).t - shots[0].t).toFixed(1), "errors:", logs.join(" | ") || "none");
  ws.close();
} finally { chrome.kill(); }
