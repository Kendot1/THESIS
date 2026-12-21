"use strict";
// QA only: a pinned historical Next application plus a synthetic same-origin cutover.
// No copy is made of an actual person's browser, session, production or provider data.
const assert = require("node:assert/strict");
const fs = require("node:fs"), path = require("node:path"), http = require("node:http");
const {fork} = require("node:child_process"), {createRequire} = require("node:module");
const {createHash} = require("node:crypto");
const loop = "127.0.0.1", marker = "fixture-historical-bundle";
const mainPins = {
  "package.json":"be4c91ad4826be6b1f360479acd74034a32e9768", "pnpm-lock.yaml":"96016afde5a7fc12f187cba363d3d52a0796e129",
  "app/client/Home.tsx":"3c723c2768b619a5bc3eaea540d8df890e3f4360", "app/lib/hooks.ts":"c4b2d044ca4f038af8d1248241faa5851b94e164",
  "app/page.tsx":"bc417ae8b6cf64e4c095b8dd44614b6a6e137e16",
};
const recoveryPins = { ...mainPins, "app/client/Home.tsx":"4ea1a7d493753bdd80a8823d781d8dd1d9d6819b",
  "app/lib/hooks.ts":"34c69f2ff3e952e8f4ca1bfd541894cd1da27a45","app/page.tsx":"a4e1c3014ce16b471a4eebf083642864835bcb35" };
const historyRoot=version=>{
  assert.ok(version==="main"||version==="recovery");
  return path.resolve(__dirname,version==="main"?"../../qa-pinned-old-source/foodcast":"../../qa-pinned-recovery-source/foodcast");
};
const blob = bytes => createHash("sha1").update("blob "+bytes.length+"\0").update(bytes).digest("hex");
const bound = (p,ms,label) => { let timer; return Promise.race([p,new Promise((_,reject)=>{
  timer=setTimeout(()=>reject(Error("Timeout: "+label)),ms); })]).finally(()=>clearTimeout(timer)); };
const safeLoop = origin => {
  const u=new URL(origin); assert.equal(u.protocol,"http:"); assert.equal(u.hostname,loop); assert.ok(Number(u.port)>0);
  assert.ok(!u.username && !u.password && u.pathname==="/" && !u.search && !u.hash); return u;
};
const envFiles=[".env",".env.local",".env.development",".env.development.local",".env.production",".env.production.local",".env.test",".env.test.local"];
function verifyFiles(version) {
  const historical=historyRoot(version);
  for (const [file,h] of Object.entries(version==="main"?mainPins:recoveryPins)) assert.equal(blob(fs.readFileSync(path.join(historical,file))),h,file);
  for(const dir of [historical,path.dirname(historical)]) for(const f of envFiles) {
    try { fs.lstatSync(path.join(dir,f)); assert.fail("Historical checkout contains a local environment file"); }
    catch(e) { if(e.code!=="ENOENT") throw e; }
  }
}
let child, exited, address, phase="old", oldApiCalls=0, postApiCalls=0;
async function start(ownOrigin,version) {
  safeLoop(ownOrigin); verifyFiles(version); const historical=historyRoot(version); phase="old";oldApiCalls=0;postApiCalls=0;address=undefined;
  const args = [ "--require", path.join(__dirname,"loopback-only.cjs") ];
  child=fork(__filename,["--historical-child",version],{
    cwd:historical, execArgv:args, stdio:["ignore","inherit","inherit","ipc"],
    env:{PATH:process.env.PATH,HOME:process.env.HOME,LANG:"C.UTF-8",TZ:"Asia/Manila",CI:"1",NODE_ENV:"development",
      NEXT_TELEMETRY_DISABLED:"1",NEXT_FONT_GOOGLE_MOCKED_RESPONSES:path.join(__dirname,"font-mock.cjs"),
      NEXT_PUBLIC_SUPABASE_URL:ownOrigin,NEXT_PUBLIC_SUPABASE_ANON_KEY:"synthetic-route-fixture-only"} });
  exited=new Promise(resolve=>child.once("exit",(code,signal)=>resolve({code,signal})));
  const ready=new Promise((resolve,reject)=>{
    child.once("message",m => m && m.type==="ready" && m.address ? resolve(m.address) : reject(Error("Historical server failed to start")));
    child.once("error",reject); child.once("exit",()=>reject(Error("Historical server exited before ready"))); });
  address=await bound(ready,65000,"historical Next startup"); assert.equal(address.address,loop); assert.ok(Number.isInteger(address.port)&&address.port>0);
}
function proxy(req,res,url,historicalBrowser) {
  if(!historicalBrowser || !address) return false;
  const pathName=url.pathname;
  if(pathName.startsWith("/api/") && (pathName!=="/api/dashboard/products" || phase!=="old")) {
    if(pathName==="/api/dashboard/products") {postApiCalls++;res.setHeader("X-Foodcast-QA-Adapter","bridge");}
    return false;
  }
  // All owned Supabase fixture endpoints are handled *before* this function.
  if(pathName==="/api/dashboard/products") oldApiCalls++;
  const headers={...req.headers,host:loop+":"+address.port};
  delete headers.cookie;delete headers.authorization;delete headers["x-foodcast-qa-client"];
  const next=http.request({host:loop,port:address.port,path:url.pathname+url.search,method:req.method,headers,
    timeout:55000},r=>{
    const forwarded={...r.headers};delete forwarded["content-security-policy"];delete forwarded["set-cookie"];
    res.writeHead(r.statusCode,{...forwarded,"X-Foodcast-QA":"owned-synthetic-loopback","X-Foodcast-QA-Adapter":"historical",
      "Content-Security-Policy":"default-src 'self'; connect-src 'self' ws://127.0.0.1:*; img-src 'self' data: blob:; font-src 'self' data:; object-src 'none'; frame-src 'none'; form-action 'self'; script-src 'self' 'unsafe-inline' 'unsafe-eval'; style-src 'self' 'unsafe-inline'"});
    r.pipe(res);
  });
  next.on("timeout",()=>next.destroy(Error("Historical fixture response timed out")));
  next.on("error",()=>{if(!res.headersSent)res.writeHead(502);res.end();});req.pipe(next);return true;
}
async function close(probe,refused) {
  if(!child) return;
  if(child.connected)child.send({type:"stop"});
  let ended;
  try { ended=await bound(exited,9000,"historical server shutdown"); }
  catch(e){child.kill("SIGKILL");await bound(exited,5000,"historical forced cleanup");throw e;}
  assert.equal(ended.code,0);assert.equal(ended.signal,null);
  if(address){const result=await probe(address); assert.ok(refused(result,address),"Historical listener was not closed");}
  child=undefined;address=undefined;exited=undefined;
}
async function historicalDesktop(page) {
  await page.setViewportSize({width:1280,height:900});
  assert.equal(await page.evaluate(()=>innerWidth),1280);
  assert.equal(await page.evaluate(()=>matchMedia("(min-width: 1024px)").matches),true);
  return page;
}
const visibleHistory=(page,text)=>page.getByText(text,{exact:true}).filter({visible:true}).first();
async function renderedMatrix(deps) {
  const {chromium,openProfile,newPage,goto,bounded,ownOrigin,setPrice,observed} = deps;
  const contexts=[];const trace=[];let current;
  async function fresh(id) {
    const c=await openProfile(chromium,id);contexts.push(c);
    await c.setExtraHTTPHeaders({"X-Foodcast-QA-Client":marker});
    const p=await historicalDesktop(await newPage(c));await p.clock.install({time:new Date()});return p;
  }
  const wire=(p,owner)=>p.waitForResponse(async r=>{
    const u=new URL(r.url());return u.origin===ownOrigin&&u.pathname==="/api/dashboard/products"&&r.status()===200&&
      (await r.headerValue("x-foodcast-qa-adapter"))===owner;
  },{timeout:55000});
  async function prove(p,res,expected,owner){
    const rows=await res.json();assert.equal(rows.length,1);assert.equal(rows[0].currentPrice,100);
    assert.equal(rows[0].predictedPrice,expected);assert.equal(Object.hasOwn(rows[0],"forecastAvailability"),false);
    await visibleHistory(p,"Synthetic legacy fixture").waitFor({state:"visible"});
    await visibleHistory(p,"▲ "+(expected-100).toFixed(1)+"%").waitFor({state:"visible"});
    assert.equal(await p.getByText("▼ 100.0%",{exact:true}).count(),0);
    trace.push({owner,price:expected,visibleChange:expected-100,falseDrop:false});
  }
  try {
    phase="old";setPrice(115);const warm=await fresh("historical-warm");current=warm;
    const [before]=await Promise.all([wire(warm,"historical"),goto(warm,"/")]);
    await prove(warm,before,115,"historical");
    await warm.evaluate(()=>{window.__foodcastQaOpenTab="mounted-before-cutover";});
    phase="bridge";setPrice(119);
    const [after]=await Promise.all([wire(warm,"bridge"),warm.clock.fastForward(75000)]);
    await prove(warm,after,119,"bridge");assert.equal(await warm.evaluate(()=>window.__foodcastQaOpenTab),"mounted-before-cutover");
    assert.equal(await warm.evaluate(()=>performance.getEntriesByType("navigation").length),1);
    const cold=await fresh("historical-cold-after-switch");current=cold;
    const [freshRes]=await Promise.all([wire(cold,"bridge"),goto(cold,"/")]);
    await prove(cold,freshRes,119,"bridge");assert.equal(await cold.evaluate(()=>window.__foodcastQaOpenTab),undefined);
    assert.ok(oldApiCalls>=1 && postApiCalls>=2);assert.deepEqual(trace.map(x=>x.price),[115,119,119]);
    observed.passed.push({route:"historical-day-one-Home",coldOld:true,mountedWarmAfterSwitch:true,coldHistoricalAfterSwitch:true,trace});
  } finally {
    phase="bridge";setPrice(115);
    const closeResults=await Promise.allSettled(contexts.reverse().map(c=>bounded(c.close(),8000,"historical profile close")));
    if(closeResults.some(r=>r.status==="rejected"))throw Error("Historical browser profile closure failed");
  }
}

// The recovery Home seeds SWR from real SSR; unlike main, it deliberately does not revalidate a nonempty seed on mount.
async function recoveryMatrix({chromium,openProfile,newPage,goto,bounded,ownOrigin,setValues,setMissing,observed}) {
  const contexts=[];const oldCalls=[],newCalls=[];
  const catalogRoutes=(p,seen)=>p.on("request",req=>{const u=new URL(req.url());if(u.origin===ownOrigin
    && /(?:api\/(?:v2\/)?dashboard\/products|functions\/v1\/foodcast(?:-v2)?\/(?:dashboard-products|products))$/.test(u.pathname))seen.push(u.pathname);});
  try {
    phase="old";setValues(105,120);const old=await openProfile(chromium,"recovery-nonempty-ssr");contexts.push(old);
    await old.setExtraHTTPHeaders({"X-Foodcast-QA-Client":marker});const warm=await historicalDesktop(await newPage(old));catalogRoutes(warm,oldCalls);
    await warm.clock.install({time:new Date()});const oldStart=observed.providers.legacySummary??0;
    const doc=await goto(warm,"/");assert.equal(await doc.headerValue("x-foodcast-qa-adapter"),"historical");
    const html=await doc.text();assert.ok(html.includes("Synthetic legacy fixture") && html.includes("14.3"),"Exact recovery SSR must carry its warm witness");
    await visibleHistory(warm,"▲ 14.3%").waitFor({state:"visible"});
    assert.equal(oldApiCalls,0,"The nonempty historic seed must render before a browser quote request");
    assert.equal(oldCalls.length,0);assert.ok((observed.providers.legacySummary??0)>oldStart,"seed must come from the real historical server adapter");
    await warm.evaluate(()=>{window.__foodcastQaOpenTab="warm-recovery-ssr";});phase="bridge";setValues(105,126);
    const [refresh]=await Promise.all([warm.waitForResponse(async r=>new URL(r.url()).pathname==="/api/dashboard/products"
      &&r.status()===200&&(await r.headerValue("x-foodcast-qa-adapter"))==="bridge",{timeout:55000}),warm.clock.fastForward(75000)]);
    const [updated]=await refresh.json();assert.equal(updated.currentPrice,105);assert.equal(updated.predictedPrice,126);
    await visibleHistory(warm,"▲ 20.0%").waitFor({state:"visible"});
    assert.equal(await warm.evaluate(()=>window.__foodcastQaOpenTab),"warm-recovery-ssr");assert.equal(await warm.getByText("▼ 100.0%",{exact:true}).count(),0);
    assert.equal(await warm.evaluate(()=>performance.getEntriesByType("navigation").length),1);
    assert.deepEqual([...new Set(oldCalls)],["/api/dashboard/products"]);
    // The old tab remains mounted, but must not poll again while the new tab's provider counts are being measured.
    await warm.clock.pauseAt(new Date(await warm.evaluate(()=>Date.now())+1000));
    setMissing(true);
    const v1Before=observed.providers.legacySummary??0,refusalsBefore=observed.providers.datedUnavailable??0;
    const cold=await openProfile(chromium,"new-cold-missing-v2");contexts.push(cold);const p=await newPage(cold);catalogRoutes(p,newCalls);
    const [refusal]=await Promise.all([p.waitForResponse(r=>new URL(r.url()).pathname==="/api/v2/dashboard/products"&&r.status()===503,{timeout:55000}),goto(p,"/")]);
    assert.equal(refusal.status(),503);await p.getByRole("region",{name:"Product carousel"}).getByText("No current forecast for this period.",{exact:true}).waitFor({state:"visible",timeout:35000});
    assert.equal(await p.getByText("Synthetic legacy fixture",{exact:true}).count(),0);
    assert.equal(await p.getByText("▼ 100.0%",{exact:true}).count(),0);
    assert.equal(await visibleHistory(warm,"▲ 20.0%").isVisible(),true);
    assert.ok((observed.providers.datedUnavailable??0)>refusalsBefore);assert.equal(observed.providers.legacySummary??0,v1Before);
    assert.ok(newCalls.includes("/api/v2/dashboard/products"));assert.ok(!newCalls.some(x=>x==="/api/dashboard/products"||x.startsWith("/functions/v1/foodcast/")));
    observed.passed.push({route:"recovery-and-new-overlap",ssrSeed:[105,120],warmUpdated:[105,126],visible:[14.3,20],oldStayedMounted:true,
      missingV2Rejected:true,concurrentOldStillVisible:true,noLegacyWireFallback:true,oldCalls,newCalls});
  } finally {
    setMissing(false);phase="bridge";setValues(100,115);
    const closeResults=await Promise.allSettled(contexts.reverse().map(c=>bounded(c.close(),8000,"old-new coexistence profile close")));
    if(closeResults.some(r=>r.status==="rejected"))throw Error("Coexistence browser profile closure failed");
  }
}

async function runChild(){
  const version=process.argv[3];verifyFiles(version);const historical=historyRoot(version);const own=safeLoop(process.env.NEXT_PUBLIC_SUPABASE_URL);assert.equal(process.versions.node,"22.19.0");
  const at=createRequire(path.join(historical,"package.json"));assert.equal(at("next/package.json").version,"16.1.6");
  let h,app,stopping=false;
  const server=http.createServer((req,res)=>{if(!h){res.writeHead(503);res.end();return;}
    Promise.resolve(h(req,res)).catch(()=>{if(!res.headersSent)res.writeHead(500);res.end();});});
  const shutdown=async()=>{if(stopping)return;stopping=true;try{
    if(app)await bound(app.close(),3500,"historical Next close");
    if(server.listening)await bound(new Promise((ok,no)=>{server.close(e=>e?no(e):ok());server.closeAllConnections();}),3500,"historical HTTP close");
    process.exit(0);
  }catch(e){console.error(e.message);process.exit(1);}};
  process.on("message",m=>{if(m?.type==="stop")void shutdown();});process.once("disconnect",()=>void shutdown());
  await new Promise((ok,no)=>{server.once("error",no);server.listen(0,loop,ok);});
  const a=server.address();assert.equal(a.address,loop);assert.notEqual(a.port,Number(own.port));
  app=at("next")({dev:true,dir:historical,hostname:loop,port:a.port,webpack:true,httpServer:server});
  await bound(app.prepare(),56000,"historical Next prepare");h=app.getRequestHandler();
  process.send({type:"ready",address:{address:a.address,port:a.port,family:a.family}});
}
module.exports={start,proxy,close,renderedMatrix,recoveryMatrix,marker};
if(require.main===module&&process.argv[2]==="--historical-child")runChild().catch(e=>{console.error("Historical fixture:",e.message);process.exit(1);});
