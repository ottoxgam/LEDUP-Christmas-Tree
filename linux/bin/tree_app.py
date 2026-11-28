#!/usr/bin/env python3
"""The Christmas Tree app: a small standalone web app for a LEDUP tree (standard library only).

    tree_app.py [--port 8772] [--host 127.0.0.1]     serve the app (loopback by default)
    tree_app.py --check                              print the state the page would show, and exit

The app has no login. By default it listens on 127.0.0.1 only, so only this machine can reach it. Whether to expose it beyond that
(an ssh tunnel, a reverse proxy with authentication, a private VPN) is your choice; see the README. Do not bind it to a public address.

One dark screen (plus /lab: every command number 00-FF to try, with notes in state/lab-notes.json, a phone/published style switch and "Listen 60 s" for the stock app's presses): Power (a toggle: the tree reports nothing back, so the state shown is a guess, with a control to fix it), one button per command in
settings/tree.json (new codes appear without code changes; they sit in the groups named there: modes, color modes, extras), the last command sent, and a daily ON/OFF
schedule that tree_schedule.py (run every minute by cron or a systemd timer) reads from state/schedule.json. Every send is tree.py, one at a time.
Python 3.9, standard library only.
"""
import argparse
import datetime
import json
import os
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import tree_core  # noqa: E402
import tree_icon  # noqa: E402
import tree_lab  # noqa: E402

MODULE = os.path.dirname(HERE)
DEFAULT_PORT = 8772
MAX_BODY = 4096
_SENDING = threading.Lock()      # tree.py also locks across processes (the scheduled runner); this one makes a second tap wait its turn politely
_NOTES = threading.Lock()

MANIFEST = {"name": "Christmas Tree", "short_name": "Tree", "start_url": "/", "scope": "/", "display": "standalone",
            "background_color": "#0b120f", "theme_color": "#0b120f",
            "icons": [{"src": "/icon-192.png", "sizes": "192x192", "type": "image/png"},
                      {"src": "/icon-512.png", "sizes": "512x512", "type": "image/png"},
                      {"src": "/icon.svg", "sizes": "any", "type": "image/svg+xml"}]}

SW = """const SHELL='tree-v1';
self.addEventListener('install',e=>{e.waitUntil(caches.open(SHELL).then(c=>c.addAll(['/','/icon.svg','/manifest.webmanifest'])).then(()=>self.skipWaiting()))});
self.addEventListener('activate',e=>{e.waitUntil(self.clients.claim())});
self.addEventListener('fetch',e=>{
  const r=e.request; if(r.method!=='GET'||new URL(r.url).pathname.startsWith('/api/')) return;
  e.respondWith(fetch(r).then(res=>{const copy=res.clone(); caches.open(SHELL).then(c=>c.put(r,copy)); return res}).catch(()=>caches.match(r)));
});"""

PAGE = """<!doctype html><html lang=en><head><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name=color-scheme content=dark>
<meta name=apple-mobile-web-app-capable content=yes><meta name=mobile-web-app-capable content=yes>
<meta name=apple-mobile-web-app-title content=Tree><meta name=apple-mobile-web-app-status-bar-style content=black-translucent>
<meta name=theme-color content="#0b120f">
<link rel=manifest href=/manifest.webmanifest><link rel=icon href=/icon.svg type=image/svg+xml><link rel=apple-touch-icon href=/apple-touch-icon.png>
<title>Christmas Tree</title>
<style>
:root{--bg:#0b120f;--card:#131d18;--ink:#e9efe9;--mute:#8fa398;--line:#223229;--gold:#f2c96b;--green:#3f9b6a;--wash:#18261f;--bad:#e07a6f}
*{box-sizing:border-box}html{-webkit-text-size-adjust:100%;background:var(--bg)}
body{margin:0;background:var(--bg);color:var(--ink);font:17px/1.4 -apple-system,BlinkMacSystemFont,"SF Pro Text",system-ui,sans-serif;
 padding:max(50px,calc(env(safe-area-inset-top) + 12px)) 0 max(24px,env(safe-area-inset-bottom))}
main{max-width:520px;margin:0 auto;padding:0 16px}
h1{font-size:22px;font-weight:600;margin:0 0 18px;letter-spacing:.2px}
.top{display:flex;justify-content:space-between;align-items:baseline}.lablink{color:var(--gold);text-decoration:none;padding:6px;font-size:16px}
h2{font-size:13px;font-weight:600;color:var(--mute);text-transform:uppercase;letter-spacing:1px;margin:26px 2px 10px}
button,select,input{font:inherit;color:var(--ink)}
button{-webkit-tap-highlight-color:transparent;cursor:pointer}
#power{display:block;width:100%;min-height:104px;border-radius:26px;border:1px solid var(--line);background:var(--card);font-size:24px;font-weight:600;padding:18px}
#power small{display:block;font-size:15px;font-weight:400;color:var(--mute);margin-top:4px}
#power.on{border-color:var(--gold);box-shadow:0 0 28px rgba(242,201,107,.18) inset}
#power:active,.mode:active{transform:scale(.99)}
.fix{margin:10px 2px 0;font-size:14px;color:var(--mute)}
.fix button{all:unset;cursor:pointer;color:var(--gold);text-decoration:underline;padding:6px 4px}
.modes{display:grid;gap:10px}
.mode{min-height:64px;border-radius:18px;border:1px solid var(--line);background:var(--card);font-size:18px;text-align:left;padding:14px 18px}
.mode small{display:block;font-size:13px;font-weight:400;color:var(--mute);margin-top:2px}
.mode .unc{font-size:12px;font-weight:400;color:var(--gold);border:1px solid var(--gold);border-radius:10px;padding:1px 7px;margin-left:8px;vertical-align:middle}
.mode.last{border-color:var(--green);background:var(--wash);box-shadow:0 0 0 1px var(--green) inset}
.mode.last::after{content:"last sent";float:right;font-size:13px;color:var(--green);line-height:28px}
#msg{min-height:44px;margin-top:18px;padding:12px 14px;border-radius:14px;background:var(--card);border:1px solid var(--line);font-size:15px;color:var(--mute)}
#msg.err{color:var(--bad);border-color:var(--bad)}
.card{background:var(--card);border:1px solid var(--line);border-radius:18px;padding:6px 16px}
.row{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:12px 0;border-top:1px solid var(--line);min-height:56px}
.row:first-child{border-top:0}
.row input[type=time],.row select{background:var(--wash);border:1px solid var(--line);border-radius:10px;padding:9px 10px;max-width:60%}
.row .clear{all:unset;cursor:pointer;color:var(--mute);padding:8px;font-size:14px}
.sw{position:relative;width:54px;height:32px;flex:none}.sw input{opacity:0;position:absolute;inset:0;width:100%;height:100%;margin:0}
.sw span{position:absolute;inset:0;border-radius:16px;background:#2a3a31;transition:.2s}.sw span::after{content:"";position:absolute;left:3px;top:3px;width:26px;height:26px;border-radius:50%;background:#cfd8d2;transition:.2s}
.sw input:checked+span{background:var(--green)}.sw input:checked+span::after{left:25px}
.save{display:block;width:100%;margin-top:10px;min-height:52px;border-radius:16px;border:1px solid var(--gold);background:transparent;color:var(--gold);font-weight:600}
.note{color:var(--mute);font-size:14px;margin:8px 2px 0}
#last{color:var(--mute);font-size:14px;margin:14px 2px 0}
.killed{background:#3a1c18;border:1px solid var(--bad);color:#f3c2bc;border-radius:14px;padding:12px 14px;margin-bottom:16px;font-size:15px}
</style></head><body><main>
<div class=top><h1>Christmas Tree</h1><a class=lablink href=/lab>Lab</a></div>
<div id=killed class=killed hidden>The kill switch is on: nothing will be sent until it is removed.</div>
<button id=power><span id=ptext>Power</span><small id=pguess></small></button>
<div class=fix id=fix></div>
<div id=groups></div>
<div id=msg>Ready.</div>
<div id=last></div>
<h2>Schedule</h2>
<div class=card>
 <div class=row><span>Run the schedule</span><label class=sw><input type=checkbox id=s_enabled><span></span></label></div>
 <div class=row><span>Turn on at</span><span><input type=time id=s_on><button class=clear data-clear=s_on>clear</button></span></div>
 <div class=row><span>Turn off at</span><span><input type=time id=s_off><button class=clear data-clear=s_off>clear</button></span></div>
 <div class=row><span>On with mode</span><select id=s_mode></select></div>
 <div class=row><span>When turning on</span><select id=s_beh></select></div>
</div>
<button class=save id=save>Save schedule</button>
<p class=note>Times are this machine's clock. Power is a toggle and the tree never answers, so a scheduled ON only sends power when the tree is probably off.</p>
</main>
<script>
const $=id=>document.getElementById(id);let V=null,busy=false,syncSched=true;
function say(t,err){const m=$('msg');m.textContent=t;m.className=err?'err':''}
function ago(iso){const s=Math.max(0,(Date.now()-new Date(iso).getTime())/1000);if(s<60)return 'just now';if(s<3600)return Math.round(s/60)+' min ago';
 const d=new Date(iso);return d.toLocaleString([], {weekday:'short',hour:'numeric',minute:'2-digit'})}
function name(code){if(code==='power')return 'Power toggle';const b=(V&&V.buttons||[]).find(x=>x.code===code);return b?b.label:code}
function modeBtn(b,last){const e=document.createElement('button');e.className='mode'+(b.code===last?' last':'');e.append(b.label);
 if(b.unconfirmed){const u=document.createElement('span');u.className='unc';u.textContent='unconfirmed';e.append(u)}
 if(b.hint){const h=document.createElement('small');h.textContent=b.hint;e.append(h)}
 e.onclick=()=>post({action:'mode',name:b.code});return e}
function draw(){
 const p=V.power,on=p==='on';$('power').className=on?'on':'';
 $('ptext').textContent=on?'Power: probably on':p==='off'?'Power: probably off':'Power: unknown';
 $('pguess').textContent='Tap to toggle. The tree never answers, so this is a guess.';
 const fx=$('fix');fx.textContent='';
 if(p!=='unknown'){const o=p==='on'?'off':'on';fx.append('Wrong? ');const b=document.createElement('button');b.textContent='fix: it is actually '+o;b.onclick=()=>post({action:'set-state',value:o});fx.append(b)}
 else{fx.append('Tell me what it is now: ');for(const o of ['on','off']){const b=document.createElement('button');b.textContent='it is '+o;b.onclick=()=>post({action:'set-state',value:o});fx.append(b,' ')}}
 const last=V.last&&V.last.code;const gw=$('groups');gw.textContent='';
 for(const g of V.groups){const bs=V.buttons.filter(b=>b.group===g.code);if(!bs.length)continue;
  const h=document.createElement('h2');h.textContent=g.label;const d=document.createElement('div');d.className='modes';for(const b of bs)d.append(modeBtn(b,last));gw.append(h,d)}
 $('killed').hidden=!V.killed;
 $('last').textContent=V.last?'Last command: '+name(V.last.code)+', '+ago(V.last.at):'No command sent yet.';
 const s=V.schedule;if(syncSched){syncSched=false;$('s_enabled').checked=s.enabled;$('s_on').value=s.on;$('s_off').value=s.off}
 if(!draw.done){const m=$('s_mode');m.textContent='';const n=document.createElement('option');n.value='';n.textContent='(no mode: power only)';m.append(n);
  for(const b of V.buttons){const o=document.createElement('option');o.value=b.code;o.textContent=b.label;m.append(o)}
  const bh=$('s_beh');for(const b of V.behaviours){const o=document.createElement('option');o.value=b.code;o.textContent=b.label;bh.append(o)}
  $('s_mode').value=s.on_mode;$('s_beh').value=s.on_behaviour;draw.done=true}
}
async function load(){try{const r=await fetch('/api/state',{cache:'no-store'});V=await r.json();draw()}catch(e){say('Cannot reach the app.',true)}}
async function post(body){
 if(busy)return;busy=true;document.body.style.opacity=.85;say(body.action==='schedule'?'Saving...':'Sending... (takes about 3 seconds)');
 try{const r=await fetch('/api/do',{method:'POST',headers:{'Content-Type':'application/json','X-Tree':'1'},body:JSON.stringify(body)});
  const j=await r.json();say(j.message||(j.ok?'Done.':'Failed.'),!j.ok)}catch(e){say('Cannot reach the app.',true)}
 if(body.action==="schedule")syncSched=true;busy=false;document.body.style.opacity=1;await load()}
$('power').onclick=()=>post({action:'power'});
$('save').onclick=()=>post({action:'schedule',enabled:$('s_enabled').checked,on:$('s_on').value,off:$('s_off').value,on_mode:$('s_mode').value,on_behaviour:$('s_beh').value});
document.querySelectorAll('[data-clear]').forEach(b=>b.onclick=()=>{$(b.dataset.clear).value=''});
document.addEventListener('visibilitychange',()=>{if(!document.hidden)load()});
load();
if('serviceWorker' in navigator)navigator.serviceWorker.register('/sw.js').catch(()=>{});
</script></body></html>"""

LAB_CSS = """
.bar{position:sticky;top:0;z-index:5;background:var(--bg);margin:0 -16px;padding:10px 16px;border-bottom:1px solid var(--line);display:flex;gap:10px}
.bar button{flex:1;min-height:64px;border-radius:18px;border:1px solid var(--gold);background:var(--card);font-weight:600;font-size:17px}
.bar button.pw{border-color:var(--line)}
.top a{color:var(--gold);text-decoration:none;padding:10px 6px;font-size:16px}
.filters{display:flex;gap:8px;flex-wrap:wrap;margin:14px 0 0}
.chip{min-height:44px;padding:8px 14px;border-radius:22px;border:1px solid var(--line);background:var(--card);font-size:15px}
.chip.on{border-color:var(--gold);color:var(--gold)}
.grid{display:grid;grid-template-columns:repeat(4,1fr);gap:8px}
@media(min-width:430px){.grid{grid-template-columns:repeat(5,1fr)}}
.cb{position:relative;min-height:62px;border-radius:14px;border:1px solid var(--line);background:var(--card);font-size:19px;font-weight:600;font-variant-numeric:tabular-nums;padding:8px 2px 4px;-webkit-user-select:none;user-select:none;-webkit-touch-callout:none}
.cb:active{transform:scale(.97)}
.cb small{display:block;font-size:11px;font-weight:400;color:var(--mute);height:14px;overflow:hidden}
.cb .ni{position:absolute;top:0;right:0;width:30px;height:30px;line-height:28px;font-size:14px;color:var(--mute);border-radius:0 14px 0 10px}
.cb.hasnote .ni{color:var(--gold)}
.cb[data-v=nothing]{background:#161a18;color:#6c7a72}
.cb[data-v=faint]{background:#1c2a3a;border-color:#4a7aa8}
.cb[data-v=bright]{background:#3a3217;border-color:var(--gold)}
.cb[data-v=newmode]{background:#16341f;border-color:var(--green)}
.cb[data-v=same]{background:#143331;border-color:#3f9b9b}
.cb[data-v=off]{background:#3a1c18;border-color:var(--bad)}
.cb[data-v=unsure]{background:#2c2338;border-color:#9a7ac0}
.cb.sent{outline:2px solid var(--gold)}
.cb[data-a]{background:#262626;border:1px dashed #8a8a8a;color:var(--mute)}
.cb[data-a=weak]{opacity:.7}
.cb[data-a]::after{content:'';position:absolute;left:5px;top:5px;width:7px;height:7px;border-radius:50%;background:#9aa0a6}
.cb[data-a=weak]::after{background:transparent;border:1px solid #9aa0a6;width:5px;height:5px}
.lead{margin:8px 0 0;font-size:14px;color:var(--gold)}
.hist{font-size:13px;color:var(--mute);margin-top:4px}
#toast{position:fixed;left:50%;bottom:max(24px,env(safe-area-inset-bottom));transform:translateX(-50%);background:#233a2e;border:1px solid var(--green);border-radius:14px;padding:12px 18px;font-size:16px;z-index:20;max-width:90vw}
#toast.err{background:#3a1c18;border-color:var(--bad);color:#f3c2bc}
#shade{position:fixed;inset:0;background:rgba(0,0,0,.55);z-index:10}
#sheet{position:fixed;left:0;right:0;bottom:0;z-index:11;background:var(--card);border-top:1px solid var(--line);border-radius:22px 22px 0 0;padding:18px 16px max(20px,env(safe-area-inset-bottom));max-height:88vh;overflow:auto}
#sheet .in{max-width:520px;margin:0 auto}
#sheet h3{margin:0 0 4px;font-size:22px}
#sheet textarea{width:100%;min-height:96px;background:var(--wash);border:1px solid var(--line);border-radius:12px;padding:10px;font-size:16px;margin-top:10px}
.chips{display:flex;flex-wrap:wrap;gap:8px;margin-top:10px}
.ap{display:flex;gap:12px;margin-top:10px}.ap label{flex:1;font-size:13px;color:var(--mute)}
.ap input{display:block;width:100%;margin-top:4px;background:var(--wash);border:1px solid var(--line);border-radius:10px;padding:10px;font-size:17px;text-transform:lowercase}
.sb{display:flex;gap:10px;margin-top:12px}.sb button{flex:1;min-height:56px;border-radius:16px;border:1px solid var(--gold);background:transparent;color:var(--gold);font-weight:600;font-size:16px}
.sb button.save2{background:var(--green);border-color:var(--green);color:#fff}
.tag{font-size:13px;color:var(--gold);margin-top:2px}
.styles{display:flex;gap:8px;margin:12px 0 0;align-items:center;flex-wrap:wrap}.styles span{font-size:13px;color:var(--mute)}
.listen{margin-top:12px}.listen button.lb{width:100%;min-height:52px;border-radius:16px;border:1px solid var(--green);background:var(--card);font-weight:600;font-size:16px}
#heard{margin-top:10px}#heard .hr{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:8px 12px;margin-top:6px;font-size:14px}
#heard .hr b{font-size:17px;color:var(--gold)}#heard .hr small{display:block;color:var(--mute)}
"""

LAB_BODY = """<body><main>
<div class=top><h1>Lab</h1><span><a href=/lab/notes.txt>export</a> <a href=/>Back</a></span></div>
<div id=killed class=killed hidden>The kill switch is on: nothing will be sent until it is removed.</div>
<p class=lead>A faint flash only means the tree heard the packet. Only something more than that is a find.</p>
<div class=bar><button id=ww>Steady warm white</button><button id=pw class=pw>Power</button></div>
<div class=styles id=styles><span>Send as</span></div>
<div class=listen><button class=lb id=listen>Listen 60 s</button><div id=heard></div></div>
<div class=filters id=filters></div>
<div id=groups></div>
<p class=note>Tap a number to send it. Tap the pencil (or press and hold) to note what it did. Arg, param and B can be changed in the note sheet. "Listen 60 s": press buttons in the stock app, then see their codes here.</p>
</main>
<div id=toast hidden></div>
<div id=shade hidden></div>
<div id=sheet hidden><div class=in>
 <h3 id=sh_title></h3><div class=tag id=sh_tag></div>
 <div class=hist id=sh_hist></div>
 <div class=chips id=sh_chips></div>
 <textarea id=sh_note placeholder="What did you see?" maxlength=1000></textarea>
 <div class=ap><label>arg (hex)<input id=sh_arg maxlength=2 autocapitalize=off autocomplete=off></label><label>param (hex)<input id=sh_param maxlength=2 autocapitalize=off autocomplete=off></label><label>B (hex)<input id=sh_b maxlength=2 autocapitalize=off autocomplete=off></label></div>
 <div class=sb><button id=sh_send>Send again</button><button id=sh_reset>Send, then steady warm white after 6 s</button></div>
 <div class=sb><button id=sh_close>Close</button><button id=sh_save class=save2>Save</button></div>
</div></div>
<script>
const $=id=>document.getElementById(id);
const VER=[['','untested'],['nothing','nothing'],['faint','heard, no effect'],['bright','bright flash'],['newmode','new mode'],['same','same as a known mode'],['off','turns off'],['unsure','unsure']];
const FILTERS=[['all','All'],['untested','Untested'],['did','Did more than flash'],['unsure','Unsure'],['nothing','Nothing']];
const DID=['bright','newmode','same','off'];
let N={},filter='all',cur=null,curV='',inflight=false,tt=null,style=localStorage.getItem('treeStyle')||'';
function toast(t,err){const e=$('toast');e.textContent=t;e.className=err?'err':'';e.hidden=false;clearTimeout(tt);tt=setTimeout(()=>{e.hidden=true},err?5000:2200)}
const hex=c=>'0x'+c.toString(16).toUpperCase().padStart(2,'0');
const key=c=>'0x'+c.toString(16).padStart(2,'0');
async function api(body){const r=await fetch('/api/do',{method:'POST',headers:{'Content-Type':'application/json','X-Tree':'1'},body:JSON.stringify(body)});return r.json()}
const STYLES=[['phone','phone style'],['published','published style']];
function styles(){const w=$('styles');w.textContent='';const sp=document.createElement('span');sp.textContent='Send as';w.append(sp);
 for(const [k,l] of STYLES){const b=document.createElement('button');b.className='chip'+(k===style?' on':'');b.textContent=l;b.onclick=()=>{style=k;localStorage.setItem('treeStyle',k);styles()};w.append(b)}}
async function load(){try{const r=await fetch('/api/lab',{cache:'no-store'});const j=await r.json();N=j.codes;$('killed').hidden=!j.killed;if(!style)style=j.style||'phone';styles();draw()}catch(e){toast('Cannot reach the app.',true)}}
function shown(e){const v=e.verdict;if(filter==='all')return true;if(filter==='untested')return !v&&!e.assumed;if(filter==='did')return !e.prefilled&&DID.includes(v);if(filter==='nothing')return v==='nothing'||!!e.assumed;return v===filter}
function draw(){
 const f=$('filters');f.textContent='';for(const [k,l] of FILTERS){const b=document.createElement('button');b.className='chip'+(k===filter?' on':'');b.textContent=l;b.onclick=()=>{filter=k;draw()};f.append(b)}
 const g=$('groups');g.textContent='';
 for(let base=0;base<256;base+=16){
  const cells=[];for(let c=base;c<base+16;c++){const e=N[key(c)];if(shown(e))cells.push(c)}
  if(!cells.length)continue;
  const h=document.createElement('h2');h.textContent=hex(base)+'-'+hex(base+15);g.append(h);
  const grid=document.createElement('div');grid.className='grid';
  for(const c of cells)grid.append(cell(c));g.append(grid)}
}
function cell(c){
 const e=N[key(c)],b=document.createElement('button');b.className='cb'+(e.note?' hasnote':'');b.dataset.v=e.verdict||(e.assumed?'nothing':'');if(e.assumed){b.dataset.a=e.assumed;b.title=e.assumed_text}b.id='c'+c;
 const l=VER.find(x=>x[0]===e.verdict);b.append(hex(c).slice(2));const s=document.createElement('small');s.textContent=e.assumed?(e.assumed==='firm'?'heard, no effect':'probably none'):(e.verdict?l[1]:'');b.append(s);
 const ni=document.createElement('span');ni.className='ni';ni.textContent='✎';b.append(ni);
 let timer=null,long=false;
 const start=()=>{long=false;timer=setTimeout(()=>{long=true;openSheet(c)},550)},stop=()=>clearTimeout(timer);
 b.addEventListener('touchstart',start,{passive:true});b.addEventListener('touchend',stop);b.addEventListener('touchmove',stop);b.addEventListener('touchcancel',stop);
 b.addEventListener('contextmenu',ev=>ev.preventDefault());
 b.onclick=ev=>{if(long){long=false;return}if(ev.target===ni){openSheet(c);return}send(c)};
 return b}
async function send(c){
 if(inflight){toast('Still sending, wait a moment...',true);return false}
 inflight=true;const e=N[key(c)];toast('Sending '+hex(c)+'... (about 3 seconds)');
 const b=$('c'+c);if(b)b.classList.add('sent');
 let ok=false;
 try{const j=await api({action:'raw',code:c,arg:e.arg,param:e.param,b:e.b,style});ok=j.ok;toast(j.ok?'sent '+hex(c):(j.message||'Failed.'),!j.ok)}catch(x){toast('Cannot reach the app.',true)}
 if(b)b.classList.remove('sent');inflight=false;if(ok)await load();return ok}
async function mode(name,label){
 if(inflight){toast('Still sending, wait a moment...',true);return}
 inflight=true;toast('Sending '+label+'...');
 try{const j=await api(name==='power'?{action:'power',style}:{action:'mode',name,style});toast(j.ok?label+' sent':(j.message||'Failed.'),!j.ok)}catch(x){toast('Cannot reach the app.',true)}
 inflight=false}
$('ww').onclick=()=>mode('steady-ww','Steady warm white');$('pw').onclick=()=>mode('power','Power');
function openSheet(c){
 cur=c;const e=N[key(c)];curV=e.verdict;$('sh_title').textContent='Code '+hex(c);
 $('sh_tag').textContent=e.assumed?e.assumed_text:(e.prefilled?'Pre-filled from one tree: confirm on yours.':'');$('sh_hist').textContent=e.history||'';
 $('sh_note').value=e.note;$('sh_arg').value=e.arg;$('sh_param').value=e.param;$('sh_b').value=e.b;chips();
 $('shade').hidden=false;$('sheet').hidden=false}
function chips(){const w=$('sh_chips');w.textContent='';for(const [k,l] of VER){const b=document.createElement('button');b.className='chip'+(k===curV?' on':'');b.textContent=l;b.onclick=()=>{curV=k;chips()};w.append(b)}}
function closeSheet(){$('shade').hidden=true;$('sheet').hidden=true;cur=null}
async function save(){
 if(cur===null)return false;
 const body={action:'lab-note',code:cur,verdict:curV,note:$('sh_note').value,arg:$('sh_arg').value.trim()||'ff',param:$('sh_param').value.trim()||'08',b:$('sh_b').value.trim()||'01'};
 try{const j=await api(body);if(!j.ok){toast(j.message||'Not saved.',true);return false}
  N[key(cur)]=Object.assign({},N[key(cur)],{verdict:body.verdict,note:body.note,arg:body.arg.toLowerCase().padStart(2,'0'),param:body.param.toLowerCase().padStart(2,'0'),b:body.b.toLowerCase().padStart(2,'0'),prefilled:false,assumed:(body.verdict||body.note)?'':N[key(cur)].assumed,history:''});return true}
 catch(x){toast('Cannot reach the app.',true);return false}}
$('sh_save').onclick=async()=>{const c=cur;if(await save()){toast('Saved '+hex(c));closeSheet();draw()}};
$('sh_close').onclick=closeSheet;$('shade').onclick=closeSheet;
$('sh_send').onclick=async()=>{const c=cur;if(await save()){draw();await send(c)}};
$('sh_reset').onclick=async()=>{const c=cur;if(!(await save()))return;draw();if(await send(c)){toast('Resetting to steady warm white in 6 s...');await new Promise(r=>setTimeout(r,6000));await mode('steady-ww','Steady warm white')}};
$('listen').onclick=async()=>{
 if(inflight){toast('Busy, wait a moment...',true);return}
 inflight=true;const bt=$('listen'),h=$('heard');bt.disabled=true;h.textContent='';let left=60;
 const tick=setInterval(()=>{left--;bt.textContent='Listening... '+Math.max(left,0)+' s (press buttons in the stock app)'},1000);bt.textContent='Listening... 60 s (press buttons in the stock app)';
 try{const j=await api({action:'listen',seconds:60});toast(j.message||'Done.',!j.ok);
  for(const r of (j.presses||[])){const d=document.createElement('div');d.className='hr';
   const b=document.createElement('b');b.textContent=r.command;d.append(b,' '+(r.label||'unknown button')+' at '+r.time+(r.count>1?' (x'+r.count+')':''));
   const sm=document.createElement('small');sm.textContent='A '+r.A+', B '+r.B+', arg '+r.arg+', param '+r.param+', ident '+r.ident+' ('+r.form+' form)';d.append(sm);h.append(d)}
  if(j.ok&&!(j.presses||[]).length)h.textContent='Nothing heard.'}catch(x){toast('Cannot reach the app.',true)}
 clearInterval(tick);bt.disabled=false;bt.textContent='Listen 60 s';inflight=false};
document.addEventListener('visibilitychange',()=>{if(!document.hidden&&cur===null)load()});
load();
</script></body></html>"""

LAB_PAGE = PAGE.split("</style>")[0].replace("<title>Christmas Tree</title>", "<title>Tree Lab</title>").replace("content=Tree>", "content=\"Tree Lab\">").replace("href=/manifest.webmanifest>", "href=/lab.webmanifest>") + LAB_CSS + "</style></head>" + LAB_BODY

ICONS = {}


def log(text):
    try:
        path = os.path.join(MODULE, "logs", "tree-app.log")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write("%s %s\n" % (datetime.datetime.now().replace(microsecond=0).isoformat(), text))
    except OSError:
        pass


def configured_port():
    try:
        return int(tree_core.tree.load_settings()["app"]["port"])
    except (OSError, KeyError, TypeError, ValueError):
        return DEFAULT_PORT


class Handler(BaseHTTPRequestHandler):
    server_version = "ChristmasTree/1"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def send(self, code, body, ctype="text/html; charset=utf-8", cache="no-store"):
        data = body if isinstance(body, bytes) else body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        try:
            if path == "/":
                return self.send(200, PAGE)
            if path == "/lab":
                return self.send(200, LAB_PAGE)
            if path == "/api/lab":
                return self.send(200, json.dumps({"codes": tree_lab.notes(), "style": tree_core.tree.style_of(None, tree_core.tree.load_settings()), "killed": os.path.exists(tree_core.tree.DISABLED)}), "application/json")
            if path == "/lab/notes.json":
                return self.send(200, json.dumps(tree_lab.interesting(), indent=1, sort_keys=True), "application/json")
            if path == "/lab/notes.txt":
                return self.send(200, tree_lab.export_text(), "text/plain; charset=utf-8")
            if path == "/api/state":
                return self.send(200, json.dumps(tree_core.view()), "application/json")
            if path == "/api/health":
                return self.send(200, json.dumps({"ok": True}), "application/json")
            if path == "/lab.webmanifest":
                lab = dict(MANIFEST, name="Tree Lab", short_name="Tree Lab", start_url="/lab", id="/lab")
                return self.send(200, json.dumps(lab), "application/manifest+json", "public, max-age=300")
            if path == "/manifest.webmanifest":
                return self.send(200, json.dumps(MANIFEST), "application/manifest+json", "public, max-age=3600")
            if path == "/icon.svg":
                return self.send(200, tree_icon.SVG, "image/svg+xml", "public, max-age=86400")
            if path in ("/icon-192.png", "/icon-512.png", "/apple-touch-icon.png"):
                size = {"/icon-192.png": 192, "/icon-512.png": 512, "/apple-touch-icon.png": 180}[path]
                return self.send(200, ICONS.get(size) or ICONS.setdefault(size, tree_icon.png(size)), "image/png", "public, max-age=86400")
            if path == "/sw.js":
                return self.send(200, SW, "application/javascript", "no-cache")
            return self.send(404, "Not found", "text/plain; charset=utf-8")
        except Exception as ex:
            log("error on %s: %r" % (path, ex))
            return self.send(500, "Something went wrong", "text/plain; charset=utf-8")

    do_HEAD = do_GET

    def _drain(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if n and not getattr(self, "_body_read", False):
                self.rfile.read(min(n, 65536))
        except (ValueError, OSError):
            pass
        self.close_connection = True

    def _body(self):
        """The request's JSON body, or (None, a refusal). Only application/json, small, same origin, with the app's own header."""
        if self.headers.get("X-Tree") != "1":
            return None, (403, "Not from the app.")
        if not (self.headers.get("Content-Type") or "").startswith("application/json"):
            return None, (415, "JSON only.")
        origin, host = self.headers.get("Origin"), self.headers.get("Host")
        if origin and urllib.parse.urlsplit(origin).netloc != host:
            return None, (403, "Wrong origin.")
        if self.headers.get("Sec-Fetch-Site") not in (None, "same-origin", "none"):
            return None, (403, "Wrong origin.")
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return None, (400, "Bad length.")
        if n > MAX_BODY:
            return None, (413, "Too large.")
        raw = self.rfile.read(n)
        self._body_read = True
        try:
            body = json.loads(raw.decode("utf-8") or "{}")
        except (ValueError, UnicodeDecodeError):
            return None, (400, "Bad JSON.")
        return (body, None) if isinstance(body, dict) else (None, (400, "Bad JSON."))

    def do_POST(self):
        self._body_read = False
        path = self.path.split("?", 1)[0]
        if path != "/api/do":
            self._drain()
            return self.send(405, "GET only", "text/plain; charset=utf-8")
        payload, refused = self._body()
        if refused:
            self._drain()
            return self.send(refused[0], json.dumps({"ok": False, "message": refused[1]}), "application/json")
        try:
            if payload.get("action") == "lab-note":      # notes never wait behind a send or a listen
                with _NOTES:
                    code, out = tree_core.act(payload)
            else:
                with _SENDING:
                    code, out = tree_core.act(payload)
        except Exception as ex:
            log("action error: %r" % (ex,))
            code, out = 500, {"ok": False, "message": "Something went wrong; see the app log."}
        log("%s -> %s %s" % (json.dumps(payload, sort_keys=True), code, out.get("message")))
        self.send(code, json.dumps(out), "application/json")

    def _no(self):
        self._drain()
        self.send(405, "GET only", "text/plain; charset=utf-8")

    do_PUT = do_DELETE = do_PATCH = _no


def make_server(host="127.0.0.1", port=0):
    return ThreadingHTTPServer((host, port), Handler)


def main(argv=None):
    p = argparse.ArgumentParser(prog="tree_app.py", description=__doc__.splitlines()[0])
    p.add_argument("--port", type=int, default=None)
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--check", action="store_true")
    args = p.parse_args(argv)
    if args.check:
        print(json.dumps(tree_core.view(), indent=1))
        return 0
    port = args.port if args.port is not None else configured_port()
    srv = make_server(args.host, port)
    log("serving on %s:%s" % (args.host, port))
    print("Christmas Tree app on http://%s:%s" % (args.host, port), flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
