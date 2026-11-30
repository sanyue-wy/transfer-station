"use strict";
// Native Node vm only. DOM/fetch/clipboard are owned in-memory doubles.
const fs = require("node:fs"), vm = require("node:vm"), assert = require("node:assert/strict");
const html = fs.readFileSync(process.argv[2], "utf8");
const source = html.match(/<script>\n([\s\S]*?)<\/script>/)[1].replaceAll("__TOKEN__", "synthetic-ui-token");
const SECRET = "synthetic-offline-once-not-real";
const tick = () => new Promise(resolve => setImmediate(resolve));
function deferred(){ let resolve, reject; const promise = new Promise((a,b) => { resolve=a; reject=b; }); return {promise,resolve,reject}; }
function response(data, status=200){ return {ok:status===200,status,json:async () => data}; }
const state = {sites:[],groups:[],security:{redact:null,limit:{state:"unknown"}},kpi:{},gateway:"http://127.0.0.1:3425",backend:{name:"synthetic"}};
const metadata = [
  {id:"owned",name:"Owned",managed:true,readOnly:false,models:[],accounts:[],limit:null},
  {id:"owned-ro",name:"Owned readonly",managed:true,readOnly:true,models:[],accounts:[],limit:null},
  {id:"main",name:"External",managed:false,readOnly:false,models:[],accounts:[],limit:null},
  {id:"main-ro",name:"External readonly",managed:false,readOnly:true,models:[],accounts:[],limit:null}
];
function harness(){
  const nodes = new Map(), writes = [], requests = [], storage = [], timers = [];
  let fetcher = (path) => Promise.resolve(response(path === "/api/state" ? state : {keys:metadata}));
  class Element {
    constructor(id="",tag="DIV"){ this.id=id; this.tagName=tag; this.dataset={}; this.listeners={}; this.value=""; this.textContent=""; this._html=""; this.open=false; this.hidden=false; this.disabled=false; this.checked=false; this.isConnected=true; this.attrs={}; this.children=[]; const values=new Set(); this.classList={add:v=>values.add(v),remove:v=>values.delete(v),contains:v=>values.has(v),toggle:v=>values.has(v)?values.delete(v):values.add(v)}; }
    set innerHTML(value){ this._html=String(value); parse(this._html); }
    get innerHTML(){ return this._html; }
    addEventListener(type,fn){ (this.listeners[type] ||= []).push(fn); }
    emit(type,extra={}){ return Promise.all((this.listeners[type]||[]).map(fn=>fn({target:this,currentTarget:this,preventDefault(){},...extra}))); }
    setAttribute(key,value){ this.attrs[key]=value; }
    removeAttribute(key){ delete this.attrs[key]; }
    append(node){ this.children.push(node); }
    remove(){ this.isConnected=false; }
    replaceChildren(){ this.children=[]; this._html=""; this.textContent=""; }
    showModal(){ this.open=true; }
    close(){ this.open=false; this.emit("close"); }
    focus(){}
    contains(){ return false; }
    getBoundingClientRect(){ return {left:10,right:100,top:10,bottom:100}; }
    querySelector(selector){ return query(selector); }
    querySelectorAll(selector){ return select(selector); }
    matches(selector){ return !!this.attrs[selector.replace(/[\[\]]/g,"")]; }
  }
  function node(id){ if (!nodes.has(id)) nodes.set(id,new Element(id)); return nodes.get(id); }
  function parse(markup){
    for (const match of markup.matchAll(/<([a-z0-9-]+)\b([^>]*\bid="([^"]+)"[^>]*)>/gi)){
      const el=node(match[3]); el.tagName=match[1].toUpperCase();
      const attrs=match[2]; for (const a of attrs.matchAll(/([\w-]+)="([^"]*)"/g)) el.attrs[a[1]]=a[2];
      el.value=el.attrs.value || ""; el.sensitive=attrs.includes("data-sensitive");
      if (attrs.includes("data-view=")) el.dataset.view=el.attrs["data-view"];
      if (el.tagName === "TEXTAREA"){ const text=markup.slice(match.index+match[0].length).split("</textarea>")[0]; el.value=text; }
    }
  }
  parse(html);
  node("site-filter").value="all";
  const viewNodes=["overview","sites","routes","probe","keys","security"].map(id=>node("view-"+id));
  const navs=viewNodes.map((_,i)=>{ const n=new Element(); n.dataset.view=["overview","sites","routes","probe","keys","security"][i]; return n; });
  function select(selector){
    if (selector === ".view") return viewNodes;
    if (selector === ".nav-link") return navs;
    if (selector === "[data-sensitive]") return [...nodes.values()].filter(n=>n.sensitive);
    if (selector === "button,input") return [];
    return [];
  }
  function query(selector){ return selector.startsWith("#") ? node(selector.slice(1)) : new Element(); }
  const document = new Element("document");
  document.querySelector=query; document.querySelectorAll=select;
  document.createElement=tag=>new Element("",tag);
  document.documentElement=node("html"); document.documentElement.dataset={}; document.body=node("body"); document.activeElement=new Element();
  const window = new Element("window"); window.matchMedia=()=>({matches:false});
  const context=vm.createContext({document,window,URL,Intl,Map,Set,Date,JSON,Number,String,Array,Object,Promise,encodeURIComponent,
    location:{hash:"#overview"},confirm:()=>true,navigator:{clipboard:{writeText:text=>{writes.push(text);return Promise.resolve();}}},
    localStorage:{getItem:()=>null,setItem:(key,value)=>storage.push([key,value])},
    setTimeout:fn=>{timers.push(fn);return timers.length;},console:{log(){throw Error("Unexpected console logging");}},
    fetch:(path,options)=>{ requests.push([path,options]); return fetcher(path,options); }});
  vm.runInContext(source,context,{timeout:1000});
  const run = code => vm.runInContext(code,context,{timeout:1000});
  return {nodes,node,writes,requests,storage,context,document,window,run,setFetch:fn=>{fetcher=fn;}};
}
async function test(name,fn){ await fn(); process.stdout.write("PASS "+name+"\n"); }
(async () => {
  await test("six views, themes, metadata readonly, no obsolete endpoints",async()=>{
    const h=harness(); await tick();
    assert.equal(h.run("Object.keys(VIEWS).length"),6);
    assert(h.node("keys-body").innerHTML.includes("只读，无写入操作"));
    for (const key of metadata){
      const row=h.node("keys-body").innerHTML.match(new RegExp('<tr data-id="'+key.id+'">([\\s\\S]*?)</tr>'))[1];
      assert.equal(row.includes('data-key-action="rotate"'),key.managed);
      assert.equal(row.includes('data-key-action="remove"'),key.managed);
      assert.equal(row.includes("业务只读"),key.readOnly);
      if (!key.managed) assert(!row.includes("data-key-action"));
    }
    assert(h.node("overview-kpis").innerHTML.includes("本控制台管理 2 把"));
    assert(!h.node("overview-keys").innerHTML.includes("主线路"));
    h.setFetch((path,options)=>Promise.resolve(response(options.method==="POST"?{secret:SECRET}:options.method==="DELETE"?{removed:path.split("/").pop()}:{keys:metadata})));
    for (const key of metadata){
      for (const action of ["rotate","remove"]){
        const before=h.requests.length, button=h.node("owned-button");
        button.dataset.keyAction=action; button.closest=()=>({dataset:{id:key.id}});
        await h.node("keys-body").emit("click",{target:{closest:()=>button}}); await tick(); await tick();
        const writes=h.requests.slice(before).filter(([,options])=>["POST","DELETE"].includes(options.method));
        assert.equal(writes.length,key.managed?1:0);
        if (key.managed) assert.equal(writes[0][0],"/api/gateway-keys/"+key.id+(action==="rotate"?"/rotate":""));
        h.run('closeLayer("secret-dialog")');
      }
    }
    assert(!h.requests.some(([path])=>/checkin/.test(path)));
    h.run('document.documentElement.dataset.theme="dark"; renderTheme()'); assert.equal(h.node("theme").textContent,"浅色主题");
    assert(!JSON.stringify(h.storage).includes(SECRET));
  });
  await test("one-time secret displays before metadata refresh, never STATE/log/storage",async()=>{
    const h=harness(); await tick(); const pending=deferred();
    h.setFetch((path,options)=> options.method==="POST" ? Promise.resolve(response({secret:SECRET,key:{id:"owned"}})) : pending.promise);
    await h.run('issueKey("add",null,{name:"Synthetic"})');
    assert.equal(h.node("one-time-secret").value,SECRET);
    assert.equal(h.writes.length,0);
    assert(!h.run("JSON.stringify(STATE)+JSON.stringify(KEYS)").includes(SECRET));
    assert(!h.node("console").textContent.includes(SECRET)); assert(!JSON.stringify(h.storage).includes(SECRET));
    pending.reject(Error("metadata unavailable")); await tick();
    assert.equal(h.node("one-time-secret").value,SECRET); assert.equal(h.node("keys-error").hidden,false);
    await h.node("copy-secret").emit("click"); assert.deepEqual(h.writes,[SECRET]);
    h.run('closeLayer("secret-dialog")'); assert.equal(h.node("one-time-secret").value,"");
    assert.equal(h.node("secret-client").textContent,"");
  });
  await test("close ESC shade navigation and other dialog invalidate late secrets",async()=>{
    for (const exit of [h=>h.run('closeLayer("secret-dialog")'),h=>h.node("secret-dialog").emit("cancel"),
                       h=>h.node("secret-dialog").emit("click",{clientX:0,clientY:0}),
                       h=>h.run('navigate()'),h=>h.run('beginDialog("other",null,"Other","<p>New dialog</p>")')]){
      const h=harness(); await tick(); const pending=deferred(); h.setFetch(()=>pending.promise);
      const task=h.run('issueKey("rotate","owned")'); await tick(); await exit(h);
      pending.resolve(response({secret:SECRET})); await task; await tick();
      assert.equal(h.node("one-time-secret").value,""); assert.equal(h.writes.length,0);
    }
  });
  await test("plaintext clears on every exit including pagehide",async()=>{
    for (const exit of [h=>h.run('closeLayer("secret-dialog")'),h=>h.node("secret-dialog").emit("cancel"),
                       h=>h.node("secret-dialog").emit("click",{clientX:0,clientY:0}),
                       h=>h.run('navigate()'),h=>h.run('beginDialog("other",null,"Other","")'),
                       h=>h.window.emit("pagehide")]){
      const h=harness(); await tick(); h.setFetch((path,options)=>Promise.resolve(response(options.method==="POST"?{secret:SECRET}:{keys:metadata})));
      await h.run('issueKey("add",null,{name:"Synthetic"})'); await tick();
      h.node("client-gateway").value="https://client.invalid"; await h.node("secret-config").emit("click");
      assert(h.node("secret-client").textContent.includes(SECRET)); await exit(h);
      assert.equal(h.node("one-time-secret").value,""); assert.equal(h.node("secret-client").textContent,"");
    }
  });
  await test("client placeholder config, manual clipboard, invalid gateway safe",async()=>{
    const h=harness(); await tick(); h.node("client-gateway").value="https://client.invalid";
    const text=h.run('clientConfig()'); assert(text.includes("YOUR_GATEWAY_KEY")); assert(!text.includes("<masked>"));
    assert.equal(h.writes.length,0); h.run('copyText(clientConfig())'); assert.equal(h.writes.length,1);
    h.node("client-gateway").value="https://synthetic-user@client.invalid"; assert.throws(()=>h.run('clientConfig()'));
  });
  await test("XSS-safe metadata, pending channel and pool authorization warning",async()=>{
    const h=harness(); await tick();
    h.run('setKeys({keys:[{id:"owned",name:"<img src=x onerror=attack()>",managed:true,models:["<script>attack()</script>"],accounts:[]}]}); renderKeys()');
    assert(!h.node("keys-body").innerHTML.includes("<img")); assert(!h.node("keys-body").innerHTML.includes("<script>"));
    const before=h.run("JSON.stringify(STATE)");
    h.run('showAuthorization({authorizationWarning:"<img src=x>",authorizationHints:[{keyId:"owned",models:["group/pool"],command:"POST /api/gateway-keys/owned/models"}]})');
    assert(h.node("pool-hints").textContent.includes("group/pool")); assert.equal(h.node("pool-hints").hidden,false);
    assert.equal(h.run("JSON.stringify(STATE)"),before);
    assert(h.run('siteBadge({connected:true,pending:true})').includes("草稿未应用"));
    assert(h.run('siteBadge({connectedUnknown:true})').includes("状态未知"));
  });
  await test("401 differs from upstream 503 without secret error echo",async()=>{
    const h=harness(); await tick(); const errors=[];
    for (const status of [401,503]){
      h.setFetch(()=>Promise.resolve(response({error:SECRET},status)));
      try { await h.run('api("/api/gateway-keys/owned/rotate","POST",{})'); } catch(error){ errors.push(error.message); }
    }
    assert(errors[0].includes("401")); assert(errors[1].includes("503")); assert.notEqual(errors[0],errors[1]); assert(!errors.join("").includes(SECRET));
    assert(h.requests.every(([path,options])=>!path.includes("synthetic-ui-token") && options.headers["X-Welfare-Token"] === "synthetic-ui-token"));
  });
  process.stdout.write("VM_CASES=7 PASS no-network no-packages\n");
})().catch(error=>{ process.stderr.write(error.stack+"\n"); process.exitCode=1; });
