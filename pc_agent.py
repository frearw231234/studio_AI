import base64,ctypes,hashlib,io,json,math,os,re,secrets,shutil,socket,subprocess,sys,tempfile,threading,time,traceback,webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs,urlparse

PORT=8765;DIR=Path(__file__).parent.resolve();EXT=DIR/"pc_agent_ext";BAT=DIR/"start.bat"
TOK_F=DIR/".pc_agent_token";SHOT_F=DIR/".pca_shot.jpg";LOG_F=DIR/"pc_agent.log"
NOWIN=0x08000000 if sys.platform=="win32" else 0
if sys.stdout is None or sys.stderr is None:
 _lf=open(LOG_F,"a",encoding="utf-8",buffering=1)
 sys.stdout=sys.stdout or _lf;sys.stderr=sys.stderr or _lf

try:
 import pyautogui as pag;pag.FAILSAFE=True;pag.PAUSE=0;pag.MINIMUM_DURATION=0;pag.MINIMUM_SLEEP=0;HAS_GUI=True
except ImportError: pag=None;HAS_GUI=False
try: from PIL import Image,ImageDraw;HAS_PIL=True
except ImportError: Image=ImageDraw=None;HAS_PIL=False

TOKEN=TOK_F.read_text("utf-8").strip() if TOK_F.exists() else secrets.token_hex(16)
if not TOK_F.exists(): TOK_F.write_text(TOKEN,"utf-8")

PROT_W=[r"c:\windows",r"c:\program files",r"c:\program files (x86)",r"c:\programdata",r"c:\system volume information",r"c:\recovery",r"c:\boot",r"c:\$recycle.bin"]
PROT_P={"system","system idle process","idle","registry","smss","csrss","wininit","services","lsass","svchost","winlogon","dwm","explorer"}
BAD=[(r"(?:^|[;&|\n]\s*)format(?:\.com|\.exe)?\s+[a-z]:","format"),(r"\bdiskpart\b|\bbcdedit\b|\bbootrec\b|\bvssadmin\s+delete\b","диски/загрузчик"),
     (r"\breg(?:\.exe)?\s+(?:delete|import)\b|\breg(?:\.exe)?\s+add\s+[\"']?(?:hklm|hkey_local_machine)","реестр HKLM"),
     (r"\bset-mppreference\b|\bwindefend\b|\bnetsh\s+advfirewall.*\boff\b|\bsc\s+delete\b|\bshutdown\b|\bnet\s+user\b","защита/питание"),
     (r"\b(?:rd|rmdir|del|erase|remove-item|shutil\.rmtree)\b.*(?:\\windows|system32|syswow64|program files|c:\\\s*$)","системные папки"),
     (r"\brm\s+-[a-z]*r[a-z]*f?\s+(?:/\s*$|/\*|~/?\s*$)|(?:irm|curl|wget).*\|.*(?:iex|bash|sh|powershell)","опасная команда"),
     (r"\btaskkill\b.*\b(?:csrss|winlogon|lsass|services|svchost|explorer)\b","критический процесс")]

def prot(p):
 lo=str(p.expanduser().resolve(False)).lower().rstrip("\\")
 return bool(re.match(r"^[a-z]:$",lo)) or any(lo==d or lo.startswith(d+"\\") for d in PROT_W) if sys.platform=="win32" else lo in("/","/bin","/usr","/etc","/boot")
def danger(t):
 for pat,w in BAD:
  if re.search(pat,t.lower(),re.I|re.M): return w
 return None
ps_q=lambda s:"'"+s.replace("'","''")+"'"
def run_ps(sc,to=45):
 enc=base64.b64encode(("[Console]::OutputEncoding=[Text.Encoding]::UTF8;"+sc).encode("utf-16le")).decode()
 return subprocess.run(["powershell","-NoProfile","-NonInteractive","-EncodedCommand",enc],capture_output=True,timeout=to,creationflags=NOWIN)
def dec(b):
 for e in("utf-8","cp866","cp1251"):
  try: return b.decode(e)
  except Exception: pass
 return b.decode("utf-8","replace")
def win_media(vk,n=1):
 if sys.platform!="win32": return False
 u=ctypes.windll.user32
 for _ in range(n): u.keybd_event(vk,0,0,0);u.keybd_event(vk,0,2,0)
 return True
def win_act():
 if sys.platform!="win32": return "Win only"
 u=ctypes.windll.user32;h=u.GetForegroundWindow();b=ctypes.create_unicode_buffer(256);u.GetWindowTextW(h,b,256);return b.value or "(no title)"
def win_list():
 if sys.platform!="win32": return "Win only"
 u=ctypes.windll.user32;out=[];EP=ctypes.WINFUNCTYPE(ctypes.c_bool,ctypes.c_void_p,ctypes.c_void_p)
 def cb(h,_):
  if u.IsWindowVisible(h):
   n=u.GetWindowTextLengthW(h)
   if n>0:
    b=ctypes.create_unicode_buffer(n+1);u.GetWindowTextW(h,b,n+1)
    if b.value.strip(): out.append(b.value.strip())
  return True
 u.EnumWindows(EP(cb),0);return "\n".join(out[:40]) or "(нет)"
def win_msg(ti,tx):
 if sys.platform=="win32": run_ps(f"Add-Type -AssemblyName System.Windows.Forms;$n=New-Object Windows.Forms.NotifyIcon;$n.Icon=[Drawing.SystemIcons]::Information;$n.Visible=$true;$n.ShowBalloonTip(4000,{ps_q(ti)},{ps_q(tx)},'Info');sleep 1;$n.Dispose()",12)
def get_desk():
 if sys.platform=="win32":
  try:
   p=run_ps("[Environment]::GetFolderPath('Desktop')",5).stdout.decode("utf-8","replace").strip()
   if p: return p
  except Exception: pass
 return str(Path.home()/"Desktop")

DESKTOP=get_desk();OS_N="Windows" if sys.platform=="win32" else sys.platform
lock=threading.RLock();stop_ev=threading.Event();srv=None
auto_mode=False;pip_busy=False;pip_msg="";seq=0;shot_ts=0
msgs=[];outbox=[];pend={};clients={};seen_s=set()
stats={"cmd":0,"ok":0,"err":0,"blk":0,"tok":0}
cur={"x":0,"y":0,"w":1920,"h":1080,"tr":[]}
eT=lambda s:max(1,int(len(s or "")/3.5))
def push(role,text,title="",tone="",sec="",pv=""):
 global seq
 with lock:
  seq+=1;msgs.append({"id":seq,"r":role,"ti":title,"tx":text,"tn":tone,"sc":sec,"pv":pv,"ts":datetime.now().strftime("%H:%M:%S")})
  if len(msgs)>200: del msgs[:50]

def make_shot(path=None,grid=False,attach=False):
 global shot_ts
 im=pag.screenshot().convert("RGB");ow,oh=im.size;cx,cy=pag.position()
 if grid and HAS_PIL:
  dr=ImageDraw.Draw(im,"RGBA")
  for x in range(0,ow,200): dr.line([(x,0),(x,oh)],fill=(34,211,238,120),width=2);dr.text((x+4,4),str(x),fill=(103,232,249,255))
  for y in range(0,oh,200): dr.line([(0,y),(ow,y)],fill=(34,211,238,120),width=2);dr.text((4,y+4),str(y),fill=(103,232,249,255))
  dr.ellipse([cx-12,cy-12,cx+12,cy+12],outline=(255,70,120,255),width=3)
 if im.width>1280: im=im.resize((1280,int(im.height*1280/im.width)))
 buf=io.BytesIO();im.save(buf,"JPEG",quality=72);raw=buf.getvalue();SHOT_F.write_bytes(raw)
 if path: Path(path).expanduser().write_bytes(raw)
 shot_ts=time.time();return ow,oh,len(raw),(base64.b64encode(raw).decode() if attach else None)

def sys_prompt():
 g="ДА (cursor_batch + screenshot grid)" if HAS_GUI else "НЕТ (установи pyautogui)"
 return (f"[PC_AGENT_INIT]\nТы — быстрый AI-агент для {OS_N} (Desktop: {DESKTOP} | GUI: {g}). Windows Guard активен.\n"
  "Выводи 1 блок и жди [PC_RESULT]:\n[PC_SHELL]\n<CMD>\n[/PC_SHELL]\n[PC_PS]\n<PS>\n[/PC_PS]\n[PC_PY]\n<PY>\n[/PC_PY]\n"
  "PC_CMD (JSON 1 строка): cursor_batch(steps:[{op:move/click/dblclick/rclick/drag/scroll/type/press/hotkey/wait,x,y,text,key,keys,amount,sec}]) | "
  "screenshot(grid:true,attach:true) | mouse_move(x,y) | click(x,y) | type(text) | hotkey(keys[]) | scroll(amount) | cursor_demo | "
  "list_dir(path) | read_file(path) | write_file(path,content) | delete_file(path) | mkdir(path) | open_app(target) | open_url(url) | "
  "sys_info | active_window | window(action_sub:list/focus/close,title?) | media(cmd:play_pause/mute/vol_up/vol_down) | clipboard_get | clipboard_set(text) | speak(text) | notify(title,message) | lock_screen | done(summary)\n"
  'Сейчас ответь коротко: "Готов к задаче!"')

def cur_loop():
 while True:
  time.sleep(0.06)
  if not HAS_GUI or not pag: continue
  try:
   x,y=pag.position();w,h=pag.size()
   with lock:
    cur["x"],cur["y"],cur["w"],cur["h"]=int(x),int(y),int(w),int(h)
    tr=cur["tr"]
    if not tr or abs(tr[-1][0]-x)>5 or abs(tr[-1][1]-y)>5:
     tr.append([int(x),int(y)]);del tr[:-18]
  except Exception: pass

def cstep(st):
 if stop_ev.is_set(): raise RuntimeError("STOP")
 op=str(st.get("op","")).lower()
 if op=="move": pag.moveTo(int(st["x"]),int(st["y"]),duration=float(st.get("duration",0.12)),tween=pag.easeInOutQuad)
 elif op in("click","dblclick","rclick"):
  x,y=int(st.get("x",pag.position()[0])),int(st.get("y",pag.position()[1]))
  pag.moveTo(x,y,duration=0.07,tween=pag.easeInOutQuad)
  pag.click(x,y,clicks=(2 if op=="dblclick" else int(st.get("clicks",1))),button=("right" if op=="rclick" else "left"))
 elif op=="drag": pag.moveTo(int(st["x1"]),int(st["y1"]),duration=0.08);pag.dragTo(int(st["x2"]),int(st["y2"]),duration=0.3)
 elif op=="scroll": pag.scroll(int(st.get("amount",-400)))
 elif op=="type":
  tx=str(st.get("text",""))
  if tx.isascii(): pag.write(tx,interval=0.006)
  else: run_ps(f"Set-Clipboard -Value {ps_q(tx)}",8);pag.hotkey("ctrl","v")
 elif op=="press": pag.press(str(st["key"]))
 elif op=="hotkey": pag.hotkey(*[str(k) for k in st["keys"]])
 elif op=="wait": stop_ev.wait(min(10,float(st.get("sec",0.2))))

def approve(p):
 global auto_mode
 if auto_mode: return True
 aid=secrets.token_hex(5);ev=threading.Event()
 with lock: pend[aid]={"id":aid,"p":p,"ev":ev,"d":None}
 ev.wait(180)
 with lock: it=pend.pop(aid,None)
 if not it or it["d"] not in("allow","auto"): return False
 if it["d"]=="auto": auto_mode=True;push("system","Авто-режим ВКЛ","Режим","ok")
 return True

def exec_act(p,app=False):
 a=str(p.get("action","")).lower();t0=time.perf_counter();stop_ev.clear();b64=None
 if a in("shell","powershell","python"):
  w=danger(str(p.get("cmd",p.get("code",""))))
  if w: stats["blk"]+=1;push("tool",w,a,"block");return False,f"[ЗАБЛОКИРОВАНО] {w}",None
 if a in("write_file","delete_file","mkdir") and "path" in p and prot(Path(str(p["path"]))):
  stats["blk"]+=1;push("tool",str(p["path"]),a,"block");return False,"[ЗАБЛОКИРОВАНО] Системный путь",None
 if a=="kill_process" and str(p.get("name","")).lower().replace(".exe","") in PROT_P:
  stats["blk"]+=1;return False,"[ЗАБЛОКИРОВАНО] Системный процесс",None
 if not app and not approve(p): stats["err"]+=1;push("tool","Отклонено",a,"err");return False,"Отклонено",None
 stats["cmd"]+=1
 try:
  if a in("shell","powershell","python"):
   if a=="shell": pr=subprocess.run(str(p["cmd"]),shell=True,capture_output=True,timeout=45,creationflags=NOWIN)
   elif a=="powershell": pr=run_ps(str(p["cmd"]))
   else:
    env=os.environ.copy();env["PYTHONIOENCODING"]="utf-8"
    with tempfile.NamedTemporaryFile("w",suffix=".py",delete=False,encoding="utf-8") as tf: tf.write(str(p["code"]));fp=tf.name
    try: pr=subprocess.run([sys.executable,fp],capture_output=True,timeout=45,env=env,creationflags=NOWIN)
    finally: Path(fp).unlink(missing_ok=True)
   ok=pr.returncode==0;out=(f"code:{pr.returncode}\n"+dec(pr.stdout)+dec(pr.stderr))[:5000].strip()
  elif a=="list_dir": d=Path(p.get("path",".")).expanduser();ok=True;out="\n".join(sorted(f"{'[D]' if x.is_dir() else '[F]'} {x.name}" for x in d.iterdir())[:200]) or "(пусто)"
  elif a=="read_file": ok=True;out=Path(p["path"]).expanduser().read_text("utf-8","replace")[:5000]
  elif a=="write_file": f=Path(p["path"]).expanduser();f.parent.mkdir(parents=True,exist_ok=True);f.write_text(str(p.get("content","")),"utf-8");ok=True;out=f"OK: {f}"
  elif a=="mkdir": f=Path(p["path"]).expanduser();f.mkdir(parents=True,exist_ok=True);ok=True;out=f"OK: {f}"
  elif a=="delete_file":
   f=Path(p["path"]).expanduser();k="DeleteDirectory" if f.is_dir() else "DeleteFile"
   pr=run_ps(f"Add-Type -AssemblyName Microsoft.VisualBasic;[Microsoft.VisualBasic.FileIO.FileSystem]::{k}({ps_q(str(f.resolve()))},'OnlyErrorDialogs','SendToRecycleBin')",15)
   ok=pr.returncode==0;out=f"В Корзине: {f}" if ok else dec(pr.stderr)
  elif a=="open_app": t=str(p["target"]);os.startfile(t) if sys.platform=="win32" else subprocess.Popen([t]);ok=True;out=f"Открыто: {t}"
  elif a=="open_url": u=str(p["url"]);assert u.startswith(("http://","https://"));webbrowser.open(u);ok=True;out=f"Открыто: {u}"
  elif a=="sys_info": ok=True;out=dec(run_ps("$o=Get-CimInstance Win32_OperatingSystem;\"$($o.Caption) | RAM:$([math]::Round($o.FreePhysicalMemory/1MB,1))/$([math]::Round($o.TotalVisibleMemorySize/1MB,1))GB\"",10).stdout).strip()
  elif a=="active_window": ok=True;out=win_act()
  elif a=="window":
   wa,ti=str(p.get("action_sub","list")),str(p.get("title",""))
   if wa=="list": ok=True;out=win_list()
   elif wa=="focus": ok=True;out=dec(run_ps(f"(New-Object -Com WScript.Shell).AppActivate({ps_q(ti)})",8).stdout).strip()
   else: run_ps(f"gps|?{{$_.MainWindowTitle -like {ps_q('*'+ti+'*')}}}|%{{$_.CloseMainWindow()}}",8);ok=True;out="OK"
  elif a=="media": km={"mute":0xAD,"vol_down":0xAE,"vol_up":0xAF,"next":0xB0,"prev":0xB1,"play_pause":0xB3};ok=win_media(km[p["cmd"]],int(p.get("steps",5 if "vol" in p["cmd"] else 1)));out=p["cmd"]
  elif a=="lock_screen": ok=bool(ctypes.windll.user32.LockWorkStation()) if sys.platform=="win32" else False;out="Locked"
  elif a=="clipboard_get": ok=True;out=dec(run_ps("Get-Clipboard -Raw",8).stdout)[:4000]
  elif a=="clipboard_set": run_ps(f"Set-Clipboard -Value {ps_q(str(p.get('text','')))}",8);ok=True;out="OK"
  elif a=="speak": run_ps(f"Add-Type -AssemblyName System.Speech;(New-Object Speech.Synthesis.SpeechSynthesizer).Speak({ps_q(str(p.get('text',''))[:400])})",20);ok=True;out="OK"
  elif a=="notify": win_msg(str(p.get("title","PC Agent")),str(p.get("message","")));ok=True;out="OK"
  elif a in("cursor_batch","mouse_move","click","drag","scroll","type","press","hotkey","cursor_demo","screenshot"):
   if not HAS_GUI: ok=False;out="Установи pyautogui + pillow во вкладке Курсор"
   elif a=="cursor_batch":
    for st in p.get("steps",[])[:25]: cstep(st)
    ok=True;out="batch OK"
   elif a=="cursor_demo":
    w,h=pag.size();cx,cy,r=w//2,h//2,min(w,h)//6
    for i in range(0,361,12):
     if stop_ev.is_set(): break
     pag.moveTo(int(cx+math.cos(math.radians(i))*r),int(cy+math.sin(math.radians(i))*r));time.sleep(0.012)
    ok=True;out="demo OK"
   elif a=="screenshot": ow,oh,sz,b64=make_shot(p.get("path"),bool(p.get("grid")),bool(p.get("attach")));ok=True;out=f"shot {ow}x{oh} ({sz//1024}KB)"
   else: cstep({"op":("move" if a=="mouse_move" else a),**p});ok=True;out="OK"
  else: ok=False;out=f"Unknown: {a}"
 except Exception as e: ok=False;out=f"{type(e).__name__}: {e}"
 ms=int((time.perf_counter()-t0)*1000);stats["ok" if ok else "err"]+=1;stats["tok"]+=eT(str(p))+eT(out)
 push("tool",out,a,"ok" if ok else "err",f"{ms}ms");return ok,out,b64

def inst_gui():
 global pip_busy,pip_msg,HAS_GUI,HAS_PIL,pag,Image,ImageDraw
 if pip_busy: return
 pip_busy=True;pip_msg="Установка..."
 try:
  pr=subprocess.run([sys.executable,"-m","pip","install","pyautogui","pillow"],capture_output=True,timeout=180,creationflags=NOWIN)
  if pr.returncode==0:
   import importlib
   pag=importlib.import_module("pyautogui");pag.FAILSAFE=True;pag.PAUSE=0;pag.MINIMUM_DURATION=0
   Image=importlib.import_module("PIL.Image");ImageDraw=importlib.import_module("PIL.ImageDraw");HAS_GUI=HAS_PIL=True;pip_msg="Готово!"
  else: pip_msg="Ошибка pip"
 except Exception as e: pip_msg=str(e)
 pip_busy=False

START_BAT="@echo off\nchcp 65001 >nul\ncd /d \"%~dp0\"\nwhere pythonw >nul 2>nul && (start \"\" pythonw pc_agent.py & exit /b 0)\npython pc_agent.py\n"
GITIGNORE=".pc_agent_token\npc_agent_ext/\nstart.bat\npc_agent.log\n.pca_shot.*\n__pycache__/\n*.py[cod]\n.venv/\n.env\n"
REQ="pyautogui>=0.9.54\npillow>=10.0.0\n"
LIC="MIT License\n\nCopyright (c) 2027\n\nPermission is hereby granted, free of charge, to any person obtaining a copy of this software and associated documentation files to deal in the Software without restriction. THE SOFTWARE IS PROVIDED \"AS IS\".\n"
README="# PC Agent Studio v6.2\n\nZeroScript-style AI bridge for browser neural networks (DeepSeek, ChatGPT, Gemini, Claude, Arena, Qwen, Kimi, Grok) with live cursor control.\n\n```bash\npip install -r requirements.txt  # optional (cursor + grid screenshots)\npython pc_agent.py\n```\n"
MANIFEST=json.dumps({"manifest_version":3,"name":"PC Agent Turbo","version":"6.2","host_permissions":[f"http://127.0.0.1:{PORT}/*"],
 "background":{"service_worker":"background.js"},"content_scripts":[{"matches":["https://chat.deepseek.com/*","https://chatgpt.com/*","https://chat.openai.com/*","https://gemini.google.com/*","https://aistudio.google.com/*","https://claude.ai/*","https://chat.qwen.ai/*","https://kimi.com/*","https://chat.z.ai/*","https://grok.com/*","https://perplexity.ai/*","https://www.perplexity.ai/*","https://chat.mistral.ai/*","https://copilot.microsoft.com/*","https://arena.ai/*","https://lmarena.ai/*","https://openrouter.ai/chat*","https://poe.com/*"],"js":["content.js"],"run_at":"document_idle"}]},ensure_ascii=False)
BG_JS=r"""const U="http://127.0.0.1:__P__",T="__T__";
const rq=(p,o={})=>fetch(U+p,{...o,headers:{"X-Agent-Token":T,...(o.headers||{})}}).then(async r=>({ok:r.ok,status:r.status,data:await r.json().catch(()=>({}))})).catch(e=>({ok:false,status:0,error:String(e)}));
chrome.runtime.onMessage.addListener((m,_s,res)=>{
 const path=m.type==="PING"?"/ping?"+new URLSearchParams({pv:m.pv,fc:m.fc?1:0,cl:m.cl?1:0}):(m.type==="EXEC"?"/exec":"/api/sync");
 rq(path,m.type==="PING"?{}:{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(m.p)}).then(res);return true;
});"""
C_JS=r"""(()=>{if(window.__p62)return;window.__p62=1;
const RE=/\[(PC_SHELL|PC_PS|PC_PY|PC_CMD)\]([\s\S]*?)\[\/\1\]/g;
const PV=location.hostname.replace(/^www\.|^chat\./,"").split(".")[0];
let auto=1,busy=0,ign=0,cand=null,ct=0,la="",lt=0,ok=0;const seen=new Set();
const h=document.createElement("div");h.id="pca-p";h.style.cssText="position:fixed;top:12px;right:12px;z-index:2147483647";document.documentElement.append(h);
const s=h.attachShadow({mode:"open"});s.innerHTML=`<style>.p{display:flex;gap:7px;align-items:center;padding:6px 11px;border-radius:99px;background:rgba(9,13,24,.9);border:1px solid rgba(255,255,255,.15);color:#fff;font:600 11px system-ui;cursor:pointer}.d{width:7px;height:7px;border-radius:50%;background:#ef4444}.d.g{background:#10b981;box-shadow:0 0 8px #10b981}.d.b{background:#6366f1}.d.w{background:#f59e0b}</style><div class="p" id="pl"><span class="d" id="d"></span><span>PCA</span><span style="color:#94a3b8">${PV}</span><span id="m">ON</span></div>`;
const dot=s.querySelector("#d"),md=s.querySelector("#m");s.querySelector("#pl").onclick=()=>{auto=!auto;md.textContent=auto?"ON":"OFF";};
const rq=m=>new Promise(r=>{try{chrome.runtime.sendMessage(m,x=>r(x||{ok:0}));}catch{r({ok:0});}});
const txt=n=>{if(!n)return"";if(n.nodeType===3)return n.nodeValue||"";if(n.nodeType!==1||["SCRIPT","STYLE","TEXTAREA","INPUT","NAV","ASIDE"].includes(n.tagName)||n.id==="pca-p"||/think|sidebar/i.test(String(n.className)))return"";if(n.tagName==="BR")return"\n";let o="";for(const c of n.childNodes)o+=txt(c);return o+(["DIV","P","PRE","LI"].includes(n.tagName)?"\n":"");};
const stEl=()=>Array.from(document.querySelectorAll('[data-message-author-role="assistant"],.ds-markdown,message-content,.font-claude-message')).filter(e=>!e.closest('#pca-p,nav,aside,[data-message-author-role="user"],[class*="think"]'));
const ex=()=>{const o=[],es=stEl();const col=(t,pr)=>{t=t.replace(/\[PC_RESULT\][\s\S]*?\[\/PC_RESULT\]/g,"");let m,i=0;RE.lastIndex=0;while((m=RE.exec(t))!==null){const r=m[2].trim();if(r&&!["<CMD>","<PS>","<PY>"].some(x=>r.includes(x)))o.push({k:`${pr}:${i++}:${m[1]}:${r}`,t:m[1],r});}};es.filter(e=>!es.some(x=>x!==e&&x.contains(e))).forEach((e,i)=>col(txt(e),"s"+i));if(!o.length)col(txt(document.querySelector("main")||document.body),"m");return o;};
const prs=it=>{if(it.t==="PC_SHELL")return{action:"shell",cmd:it.r};if(it.t==="PC_PS")return{action:"powershell",cmd:it.r};if(it.t==="PC_PY")return{action:"python",code:it.r};const c=it.r.replace(/^```(?:json)?|```$/g,"").trim();try{return JSON.parse(c);}catch{return JSON.parse(c.replace(/\\(?!["\\/bfnrtu])/g,"\\\\"));}};
const fIn=()=>Array.from(document.querySelectorAll('textarea,div[contenteditable="true"]')).filter(e=>!e.closest("#pca-p")&&e.getBoundingClientRect().width>80&&e.getBoundingClientRect().height>16).sort((a,b)=>b.getBoundingClientRect().bottom-a.getBoundingClientRect().bottom)[0];
const snd=async(t,b64)=>{const i=fIn();if(!i)return 0;i.focus();await new Promise(r=>setTimeout(r,25));if(b64)try{const bn=atob(b64),a=new Uint8Array(bn.length);for(let k=0;k<bn.length;k++)a[k]=bn.charCodeAt(k);const dt=new DataTransfer();dt.items.add(new File([a],"s.jpg",{type:"image/jpeg"}));i.dispatchEvent(new ClipboardEvent("paste",{clipboardData:dt,bubbles:1,cancelable:1}));await new Promise(r=>setTimeout(r,300));}catch{}if(i.tagName==="TEXTAREA"){Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,"value").set.call(i,t);i.dispatchEvent(new Event("input",{bubbles:1}));}else{document.execCommand("selectAll",0,null);document.execCommand("insertText",0,t);i.dispatchEvent(new InputEvent("input",{bubbles:1,data:t}));}await new Promise(r=>setTimeout(r,90));const b=Array.from(document.querySelectorAll('button[data-testid*="send" i],button[aria-label*="send" i],button[aria-label*="отправ" i],button[type="submit"]')).filter(x=>!x.closest("#pca-p")&&x.getBoundingClientRect().width>0&&!x.disabled).pop();if(b)b.click();else for(const e of["keydown","keypress","keyup"])i.dispatchEvent(new KeyboardEvent(e,{key:"Enter",code:"Enter",keyCode:13,which:13,shiftKey:false,bubbles:1}));return 1;};
const gen=()=>Array.from(document.querySelectorAll('button[data-testid*="stop" i],button[aria-label*="stop" i],button[aria-label*="останов" i]')).some(b=>b.getBoundingClientRect().width>0&&!b.disabled);
const run=async it=>{busy=1;seen.add(it.k);dot.className="d b";try{let p;try{p=prs(it);}catch(e){ign=Date.now()+700;await snd("[PC_RESULT]\nstatus: error\nBad JSON\n[/PC_RESULT]");return;}if(p.action==="done"){rq({type:"SYNC",p:{role:"system",pv:PV,title:"Готово",text:p.summary||"OK"}});return;}const r=await rq({type:"EXEC",p});ign=Date.now()+800;await snd(`[PC_RESULT]\nstatus: ${r.ok&&r.data.ok?"ok":"error"}\n${(r.data&&r.data.output)||r.error||"err"}\n[/PC_RESULT]`,r.data&&r.data.shot);}finally{busy=0;dot.className=ok?"d g":"d";}};
setInterval(async()=>{const r=await rq({type:"PING",pv:PV,fc:document.hasFocus(),cl:!!fIn()});if(r.ok&&r.data.ok){ok=1;const p=r.data.pend||0;if(!busy)dot.className=p?"d w":"d g";md.textContent=p?"ЖДУ:"+p:(auto?"ON":"OFF");for(const m of r.data.out||[]){ign=Date.now()+800;if(await snd(m.tx,m.sh)&&m.tx.includes("[PC_AGENT_INIT]"))setTimeout(()=>ex().forEach(x=>seen.add(x.k)),350);}}else{ok=0;dot.className="d";md.textContent=r.status===403?"403":"OFF";}},350);
setInterval(()=>{if(!gen()&&!busy){const es=ex();const st=stEl();if(st.length){const t=txt(st[st.length-1]).replace(/\[PC_RESULT\][\s\S]*?\[\/PC_RESULT\]/g,"").trim();if(t&&t.length>1&&!t.includes("[PC_AGENT_INIT]")){if(t!==la){la=t;lt=Date.now();}else if(lt&&Date.now()-lt>550){lt=0;rq({type:"SYNC",p:{role:"ai",pv:PV,text:t.slice(0,3000)}});}}}}if(!auto||busy||Date.now()<ign||gen())return;const bs=ex().filter(b=>!seen.has(b.k));if(!bs.length){cand=null;return;}const x=bs[bs.length-1];if(cand!==x.k){cand=x.k;ct=Date.now();}else if(Date.now()-ct>=550){cand=null;run(x);}},180);
})();"""

APP=r"""<!doctype html><html lang="ru"><head><meta charset="utf-8"><title>PC Agent v6.2</title><style>
:root{--a:#6366f1;--a2:#22d3ee}*{box-sizing:border-box;margin:0;padding:0}
body{height:100vh;display:grid;grid-template-columns:230px 1fr;overflow:hidden;background:radial-gradient(60% 60% at 10% 0%,#1e1b4b,#050814 60%),#050814;color:#eef2ff;font:13px "Segoe UI",system-ui,sans-serif}
aside{padding:14px;display:flex;flex-direction:column;gap:10px;background:rgba(7,11,22,.72);backdrop-filter:blur(22px);border-right:1px solid rgba(255,255,255,.08)}
.bt{padding:8px 11px;border-radius:10px;border:1px solid rgba(255,255,255,.09);background:rgba(255,255,255,.05);color:#e2e8f0;font-weight:600;cursor:pointer;text-align:left}.bt:hover{background:rgba(99,102,241,.25)}.p{border:0;background:linear-gradient(135deg,var(--a),var(--a2));color:#fff}.er{background:rgba(244,63,94,.22);border-color:rgba(244,63,94,.45)}
.dot{width:8px;height:8px;border-radius:50%;background:#ef4444;display:inline-block}.dot.g{background:#10b981;box-shadow:0 0 8px #10b981}
main{display:flex;flex-direction:column;height:100vh;overflow:hidden}.top{display:flex;justify-content:space-between;align-items:center;padding:12px 18px;border-bottom:1px solid rgba(255,255,255,.08);background:rgba(7,11,22,.45)}
.pg{display:none;flex:1;overflow:hidden;flex-direction:column}.pg.on{display:flex}
#ms{flex:1;overflow-y:auto;padding:16px 20px;display:flex;flex-direction:column;gap:8px}
.b{max-width:80%;padding:10px 13px;border-radius:13px;white-space:pre-wrap;word-break:break-word;background:rgba(15,23,42,.7);border:1px solid rgba(255,255,255,.08)}.b.user{align-self:flex-end;background:linear-gradient(135deg,#4f46e5,#2563eb)}.b.system{align-self:center;font-size:11.5px;padding:5px 12px;border-radius:99px}.b.ok{border-color:rgba(16,185,129,.4);color:#a7f3d0}.b.err,.b.block{border-color:rgba(245,158,11,.45);color:#fde68a}
.tc{align-self:flex-start;max-width:85%;border-radius:10px;background:rgba(10,16,30,.8);border-left:3px solid #10b981;padding:7px 10px;cursor:pointer}.tc.err{border-left-color:#f43f5e}.tc pre{display:none;margin-top:6px;font:10.5px Consolas,monospace;max-height:140px;overflow:auto}.tc.o pre{display:block}
#cp{display:flex;gap:8px;padding:12px 18px;border-top:1px solid rgba(255,255,255,.08)}textarea,input{flex:1;padding:10px;border-radius:10px;border:1px solid rgba(255,255,255,.12);background:rgba(255,255,255,.06);color:#fff;outline:0;font:13px inherit;resize:none}
#rd{position:relative;aspect-ratio:16/9;background:#060a16;border:1px solid rgba(99,102,241,.4);border-radius:12px;overflow:hidden;cursor:crosshair}#rd img,#rd svg{position:absolute;inset:0;width:100%;height:100%;pointer-events:none}#rd img{object-fit:contain}#cd{position:absolute;width:12px;height:12px;border-radius:50%;background:var(--a2);border:2px solid #fff;transform:translate(-50%,-50%);box-shadow:0 0 14px var(--a2);pointer-events:none}
.gr{display:grid;grid-template-columns:repeat(auto-fill,minmax(140px,1fr));gap:8px;padding:16px}
</style></head><body>
<aside>
 <b style="font-size:15px">⚡ PC Agent v6.2</b>
 <div style="font-size:11.5px;color:#94a3b8"><span class="dot" id="dt"></span> <span id="cn">Ожидание...</span></div>
 <button class="bt" onclick="tab('chat')">💬 Чат</button><button class="bt" onclick="tab('cur')">🖱 Курсор</button><button class="bt" onclick="tab('cmd')">⚡ Команды</button>
 <label style="margin-top:auto;display:flex;gap:7px;align-items:center;font-size:12px"><input type="checkbox" id="au" style="flex:0"> Авто-режим</label>
 <div id="st" style="font-size:11px;color:#94a3b8">0 cmd · ~0 tok</div>
 <button class="bt er" onclick="api('/api/stop',{})">⏹ СТОП курсора</button>
 <button class="bt" onclick="api('/api/quit',{}).then(()=>close())">⏻ Выход</button>
</aside>
<main>
 <div class="top"><b>PC Agent Studio Turbo</b><div style="display:flex;gap:6px"><button class="bt p" onclick="api('/api/chat',{init:1})">🚀 Старт</button><button class="bt" onclick="api('/api/shot',{})">📸 Экран→ИИ</button><button class="bt" onclick="api('/api/clear',{}).then(()=>lid=-1)">🗑</button></div></div>
 <div class="pg on" id="pg-chat"><div id="ms"></div><div id="ap" style="padding:0 18px"></div><div id="cp"><textarea id="in" rows="1" placeholder="Напиши задачу (Enter — отправить)..."></textarea><button class="bt p" onclick="snd()">➤</button></div></div>
 <div class="pg" id="pg-cur"><div style="padding:16px;display:flex;flex-direction:column;gap:10px"><div id="gw" style="display:none"><button class="bt p" onclick="api('/api/gui',{})">⬇ Установить pyautogui + pillow</button> <span id="pm"></span></div><div id="rd"><img id="si" style="display:none"><svg viewBox="0 0 100 100" preserveAspectRatio="none"><polyline id="tl" fill="none" stroke="#22d3ee" stroke-width="0.9"/></svg><div id="cd"></div></div><div style="display:flex;gap:6px"><span id="xy" style="color:#94a3b8;align-self:center">0, 0</span><button class="bt p" onclick="q({action:'cursor_demo'})">✨ Круг</button><button class="bt" onclick="q({action:'screenshot',grid:1})">📸 Сетка</button><input id="tx" placeholder="Ввести текст..."><button class="bt" onclick="q({action:'type',text:tx.value})">OK</button></div></div></div>
 <div class="pg" id="pg-cmd"><div class="gr">
  <button class="bt" onclick="q({action:'sys_info'})">💻 Система</button><button class="bt" onclick="q({action:'active_window'})">👁 Окно</button><button class="bt" onclick="q({action:'window',action_sub:'list'})">🪟 Окна</button>
  <button class="bt" onclick="q({action:'open_app',target:'notepad'})">📝 Блокнот</button><button class="bt" onclick="q({action:'open_app',target:'calc'})">🧮 Кальк</button><button class="bt" onclick="q({action:'open_app',target:'explorer'})">📁 Папки</button>
  <button class="bt" onclick="q({action:'media',cmd:'play_pause'})">⏯ Плей</button><button class="bt" onclick="q({action:'media',cmd:'mute'})">🔇 Mute</button><button class="bt" onclick="q({action:'media',cmd:'vol_up'})">🔊 +</button><button class="bt" onclick="q({action:'media',cmd:'vol_down'})">🔉 -</button>
  <button class="bt" onclick="q({action:'hotkey',keys:['win','d']})">🗕 Win+D</button><button class="bt" onclick="q({action:'lock_screen'})">🔒 Блок</button>
 </div></div>
</main><script>
const T="__T__",H={"X-Agent-Token":T,"Content-Type":"application/json"};
const api=(p,b)=>fetch(p,{method:b?"POST":"GET",headers:H,body:b?JSON.stringify(b):undefined}).then(r=>r.json());
const q=p=>api("/api/quick",p),tab=n=>{document.querySelectorAll(".pg").forEach(e=>e.classList.remove("on"));document.getElementById("pg-"+n).classList.add("on");t=n;};
let t="chat",lid=-1,lp="",ls=0,W=1920,HH=1080;
const snd=()=>{const v=in_.value.trim();if(!v)return;in_.value="";api("/api/chat",{text:v});};
const in_=document.getElementById("in");in_.onkeydown=e=>{if(e.key==="Enter"&&!e.shiftKey){e.preventDefault();snd();}};
document.getElementById("au").onchange=e=>api("/api/mode",{auto:e.target.checked});
const rd=document.getElementById("rd"),rc=e=>{const r=rd.getBoundingClientRect();return{x:Math.round((e.clientX-r.left)/r.width*W),y:Math.round((e.clientY-r.top)/r.height*HH)};};
rd.onclick=e=>q({action:"mouse_move",...rc(e)});rd.ondblclick=e=>q({action:"click",...rc(e)});rd.oncontextmenu=e=>{e.preventDefault();q({action:"click",...rc(e),button:"right"});};
setInterval(async()=>{try{const s=await api("/api/state"),ks=Object.keys(s.cl||{});dt.className=ks.length?"dot g":"dot";cn.textContent=ks.join(", ")||"Не подключено";au.checked=!!s.au;st.textContent=`${s.st.cmd} cmd · ~${s.st.tok} tok`;gw.style.display=s.gui?"none":"block";pm.textContent=s.pm||"";
if(s.ts&&s.ts>ls){ls=s.ts;si.src="/api/img?t="+T+"&v="+ls;si.style.display="block";}
const tp=s.ms.length?s.ms[s.ms.length-1].id:0;if(tp!==lid){ms.innerHTML="";s.ms.forEach(m=>{const d=document.createElement("div");if(m.r==="tool"){d.className="tc "+m.tn;d.innerHTML=`<b>${m.ti} (${m.sc})</b><pre></pre>`;d.querySelector("pre").textContent=m.tx;d.onclick=()=>d.classList.toggle("o");}else{d.className="b "+m.r+" "+m.tn;d.textContent=(m.ti?m.ti+": ":"")+m.tx;}ms.append(d);});lid=tp;ms.scrollTop=ms.scrollHeight;}
const pj=JSON.stringify(s.pd);if(pj!==lp){lp=pj;ap.innerHTML="";s.pd.forEach(a=>{const d=document.createElement("div");d.className="b block";d.style.maxWidth="100%";d.innerHTML=`<b>${a.p.action}</b> <button class="bt p" onclick="api('/api/ok',{id:'${a.id}',d:'allow'})">Да</button> <button class="bt er" onclick="api('/api/ok',{id:'${a.id}',d:'deny'})">Нет</button> <button class="bt" onclick="api('/api/ok',{id:'${a.id}',d:'auto'})">Авто</button>`;ap.append(d);});}}catch{}},400);
setInterval(async()=>{if(t!=="cur")return;try{const c=await api("/api/cur");W=c.w;HH=c.h;xy.textContent=c.x+", "+c.y;cd.style.left=c.x/W*100+"%";cd.style.top=c.y/HH*100+"%";tl.setAttribute("points",c.tr.map(p=>(p[0]/W*100).toFixed(1)+","+(p[1]/HH*100).toFixed(1)).join(" "));}catch{}},85);
</script></body></html>"""

def write_files():
 BAT.write_text(START_BAT,"utf-8");EXT.mkdir(exist_ok=True)
 (EXT/"manifest.json").write_text(MANIFEST,"utf-8")
 (EXT/"background.js").write_text(BG_JS.replace("__P__",str(PORT)).replace("__T__",TOKEN),"utf-8")
 (EXT/"content.js").write_text(C_JS,"utf-8")
 old=DIR/"Gitignore.txt"
 if old.exists():
  try: old.unlink()
  except Exception: pass
 for nm,ct in((".gitignore",GITIGNORE),("requirements.txt",REQ),("LICENSE",LIC),("README.md",README)):
  if not (DIR/nm).exists(): (DIR/nm).write_text(ct,"utf-8")

def open_ui():
 url=f"http://127.0.0.1:{PORT}/?t={TOKEN}"
 for p in([shutil.which(n) for n in("msedge","chrome","google-chrome")]+[r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",r"C:\Program Files\Google\Chrome\Application\chrome.exe"]):
  if p and os.path.isfile(p):
   try: subprocess.Popen([p,f"--app={url}","--window-size=1100,720"]);return
   except Exception: pass
 webbrowser.open(url)

class Srv(ThreadingHTTPServer): allow_reuse_address=False;daemon_threads=True
class H(BaseHTTPRequestHandler):
 def setup(self):
  super().setup()
  try: self.request.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1)
  except Exception: pass
 def log_message(self,*a): pass
 def _j(self,c,d):
  b=json.dumps(d,ensure_ascii=False).encode("utf-8")
  self.send_response(c);self.send_header("Content-Type","application/json; charset=utf-8");self.send_header("Content-Length",str(len(b)));self.end_headers();self.wfile.write(b)
 def _ok(self): return self.headers.get("X-Agent-Token")==TOKEN
 def _b(self): return json.loads(self.rfile.read(int(self.headers.get("Content-Length","0"))).decode("utf-8"))
 def do_GET(self):
  u=urlparse(self.path);q=parse_qs(u.query)
  if u.path in("/","/app"):
   if q.get("t",[""])[0]!=TOKEN: return self._j(403,{"ok":0})
   h=APP.replace("__T__",TOKEN).encode("utf-8");self.send_response(200);self.send_header("Content-Type","text/html; charset=utf-8");self.send_header("Content-Length",str(len(h)));self.end_headers();self.wfile.write(h);return
  if u.path=="/api/img":
   if q.get("t",[""])[0]!=TOKEN or not SHOT_F.exists(): return self._j(404,{"ok":0})
   d=SHOT_F.read_bytes();self.send_response(200);self.send_header("Content-Type","image/jpeg");self.send_header("Content-Length",str(len(d)));self.end_headers();self.wfile.write(d);return
  if not self._ok(): return self._j(403,{"ok":0})
  if u.path=="/api/cur":
   with lock: return self._j(200,cur)
  if u.path=="/ping":
   pv,fc,cl=q.get("pv",["Web"])[0],q.get("fc",["0"])[0]=="1",q.get("cl",["0"])[0]=="1";out=[]
   with lock:
    if pv not in clients: push("system",f"Подключено: {pv}","Браузер","ok")
    clients[pv]=(time.time(),fc);pn=len(pend)
    if cl and outbox and (fc or not any(v[1] for v in clients.values())): out=outbox[:];outbox.clear()
   return self._j(200,{"ok":1,"pend":pn,"out":out})
  if u.path=="/api/state":
   with lock: return self._j(200,{"cl":clients,"ms":msgs[-100:],"pd":[{"id":k,"p":v["p"]} for k,v in pend.items()],"st":stats,"au":auto_mode,"gui":HAS_GUI,"pm":pip_msg,"ts":shot_ts})
  self._j(404,{"ok":0})
 def do_POST(self):
  global auto_mode
  if not self._ok(): return self._j(403,{"ok":0})
  p=self._b()
  if self.path=="/exec": ok,o,sh=exec_act(p,False);return self._j(200,{"ok":ok,"output":o,"shot":sh})
  if self.path=="/api/chat":
   tx=sys_prompt() if p.get("init") else str(p.get("text","")).strip()
   if tx:
    with lock: outbox.append({"tx":tx})
    stats["tok"]+=eT(tx);push("system" if p.get("init") else "user","Промпт отправлен!" if p.get("init") else tx,"","ok" if p.get("init") else "")
  elif self.path=="/api/shot":
   if HAS_GUI:
    ow,oh,_,b64=make_shot(grid=True,attach=True)
    with lock: outbox.append({"tx":f"Скриншот экрана {ow}x{oh} с сеткой:","sh":b64})
    push("system","Скриншот отправлен в чат ИИ!","Экран","ok")
   else: push("system","Установи pyautogui во вкладке Курсор","","err")
  elif self.path=="/api/sync":
   tx,pv,rl=str(p.get("text","")).strip(),str(p.get("pv","ИИ")),str(p.get("role","ai"))
   h=hashlib.md5(f"{rl}:{pv}:{tx}".encode()).hexdigest()
   if tx and h not in seen_s: seen_s.add(h);stats["tok"]+=eT(tx) if rl=="ai" else 0;push(rl,tx,str(p.get("title","")),"ok" if rl=="system" else "","",pv)
  elif self.path=="/api/ok":
   with lock:
    if p["id"] in pend: pend[p["id"]]["d"]=p["d"];pend[p["id"]]["ev"].set()
  elif self.path=="/api/mode": auto_mode=bool(p.get("auto"))
  elif self.path=="/api/quick": threading.Thread(target=exec_act,args=(p,True),daemon=True).start()
  elif self.path=="/api/stop": stop_ev.set();push("system","STOP курсора","","err")
  elif self.path=="/api/clear":
   with lock: msgs.clear();seen_s.clear()
  elif self.path=="/api/gui": threading.Thread(target=inst_gui,daemon=True).start()
  elif self.path=="/api/quit" and srv: threading.Thread(target=srv.shutdown,daemon=True).start()
  self._j(200,{"ok":1})

def mon():
 while True:
  time.sleep(4);now=time.time()
  with lock:
   for k in [k for k,(t,_) in list(clients.items()) if now-t>10]: clients.pop(k,None);push("system",f"Отключено: {k}","","err")

def main():
 global srv
 write_files()
 try: srv=Srv(("127.0.0.1",PORT),H)
 except OSError: open_ui();return
 threading.Thread(target=mon,daemon=True).start()
 threading.Thread(target=cur_loop,daemon=True).start()
 threading.Timer(0.3,open_ui).start()
 try: srv.serve_forever()
 except KeyboardInterrupt: pass

if __name__=="__main__":
 try: main()
 except Exception: traceback.print_exc()