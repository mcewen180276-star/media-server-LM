import time, os, json, hashlib, secrets, threading, sqlite3, mimetypes, re, socket, hmac
from pathlib import Path
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlsplit, parse_qs
import tkinter as tk
from tkinter import filedialog, messagebox
BASE=Path(os.getenv('LOCALAPPDATA',str(Path.home())))/'ChoreoMediaServer'; BASE.mkdir(exist_ok=True)
CFG=BASE/'settings.json'; config=json.loads(CFG.read_text()) if CFG.exists() else {'folders':[],'token':secrets.token_urlsafe(24)}
def save(): CFG.write_text(json.dumps(config,indent=2))
save(); pairing_lock=threading.Lock(); pairing={'code':None,'until':0,'attempts':0}; lock=threading.Lock(); library={}; status='Ready'; scanning=threading.Lock()
EXT={'.mp3':'music','.m4a':'music','.wav':'music','.flac':'music','.aac':'music','.ogg':'music','.mp4':'video','.mkv':'video','.avi':'video','.mov':'video','.wmv':'video','.webm':'video','.pdf':'pdf'}
def release(p):
 for part in [p.stem,*reversed(p.parent.parts)]:
  m=re.search(r'(body\s*(?:combat|pump|balance|attack|step|jam)|rpm|sh\s*bam|grit)\s*[-_ ]*(\d+)',part,re.I)
  if m:return re.sub(r'\s+','',m[1]).upper()+' '+m[2]
 return 'Unmatched'
def scan():
 global library,status
 if not scanning.acquire(False):return
 try:
  status='Scanning…'; found={}; count=0; errors=0
  db=sqlite3.connect(BASE/'hashes.db'); db.execute('create table if not exists hashes(path text primary key,size integer,mtime integer,digest text)')
  for folder in list(config['folders']):
   if not Path(folder).is_dir():errors+=1;continue
   for root,dirs,files in os.walk(folder):
    for name in files:
     p=Path(root)/name; kind=EXT.get(p.suffix.lower())
     if not kind:continue
     try:
      s=p.stat(); key=str(p.resolve()); old=db.execute('select digest from hashes where path=? and size=? and mtime=?',(key,s.st_size,s.st_mtime_ns)).fetchone()
      if old:digest=old[0]
      else:
       with p.open('rb') as f:digest=hashlib.file_digest(f,'sha256').hexdigest()
       db.execute('insert or replace into hashes values(?,?,?,?)',(key,s.st_size,s.st_mtime_ns,digest))
      group=release(p); ident=hashlib.sha256((group+'|'+digest).encode()).hexdigest(); count+=1
      if ident in found:
       if key not in found[ident]['paths']:found[ident]['paths'].append(key)
      else:found[ident]={'id':ident,'name':name,'kind':kind,'release':group,'size':s.st_size,'paths':[key]}
     except OSError:errors+=1
  db.commit();db.close()
  with lock:library=found
  status=f'{len(found)} unique items / {count} scanned / {errors} unavailable or errors'
 except Exception as e:status=str(e)
 finally:scanning.release()
class Handler(BaseHTTPRequestHandler):
 def log_message(self,*a):pass
 def do_POST(self):
  if self.path!='/api/pair':self.send_error(404);return
  try:
   n=int(self.headers.get('Content-Length','0'))
   if not 0<n<=256:raise ValueError()
   code=json.loads(self.rfile.read(n))['code']
   if not isinstance(code,str):raise ValueError()
  except Exception:self.send_error(400);return
  with pairing_lock:
   if time.monotonic()>pairing['until'] or pairing['attempts']>=5 or not pairing['code']:
    self.send_error(403);return
   pairing['attempts']+=1
   if not hmac.compare_digest(code.encode(),pairing['code'].encode()):self.send_error(401);return
   pairing['code']=None
  b=json.dumps({'token':config['token']}).encode();self.send_response(200);self.send_header('Content-Type','application/json');self.send_header('Cache-Control','no-store');self.send_header('Content-Length',str(len(b)));self.end_headers();self.wfile.write(b)
 def do_HEAD(self):self.serve(False)
 def do_GET(self):self.serve(True)
 def serve(self,body):
  u=urlsplit(self.path); token=self.headers.get('Authorization','').removeprefix('Bearer ')
  if not hmac.compare_digest(token.encode(),config['token'].encode()):self.send_error(401);return
  if u.path in ('/api/status','/api/library'):
   with lock: data={'status':status,'items':len(library)} if u.path.endswith('status') else [{k:v for k,v in x.items() if k!='paths'} for x in sorted(library.values(),key=lambda x:(x['release'],x['kind'],x['name']))]
   b=json.dumps(data).encode();self.send_response(200);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(b)));self.end_headers()
   if body:self.wfile.write(b)
   return
  if not u.path.startswith('/media/'):self.send_error(404);return
  with lock:item=library.get(u.path.split('/')[-1])
  if not item:self.send_error(404);return
  f=None
  for path in item['paths']:
   try:f=open(path,'rb');break
   except OSError:pass
  if not f:self.send_error(404);return
  with f:
   size=os.fstat(f.fileno()).st_size; start=0;end=size-1; r=self.headers.get('Range')
   if r:
    m=re.fullmatch(r'bytes=(\d*)-(\d*)',r)
    if not m or not size or not any(m.groups()):self.send_error(416);return
    a,b=m.groups();start=int(a) if a else max(0,size-int(b));end=min(int(b),size-1) if a and b else size-1
    if start>end or start>=size:self.send_response(416);self.send_header('Content-Range',f'bytes */{size}');self.end_headers();return
   self.send_response(206 if r else 200);self.send_header('Content-Type',mimetypes.guess_type(path)[0] or 'application/octet-stream');self.send_header('Accept-Ranges','bytes');self.send_header('Content-Length',str(end-start+1))
   if r:self.send_header('Content-Range',f'bytes {start}-{end}/{size}')
   self.end_headers()
   if body:
    f.seek(start);left=end-start+1
    try:
     while left:
      b=f.read(min(left,262144))
      if not b:break
      self.wfile.write(b);left-=len(b)
    except (BrokenPipeError,ConnectionResetError):pass

def main():
 root=tk.Tk();root.title('Choreo Media Server 1.1');root.geometry('720x550')
 tk.Label(root,text='Choreo Media Server',font=('Segoe UI',22,'bold')).pack(pady=12)
 try:
  with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as s:s.connect(('192.0.2.1',80));ip=s.getsockname()[0]
 except OSError:ip='127.0.0.1'
 for label,value in [('Server address',f'http://{ip}:8765'),('Pairing token',config['token'])]:
  tk.Label(root,text=label).pack();e=tk.Entry(root,width=65);e.insert(0,value);e.config(state='readonly');e.pack()
 pair_label=tk.Label(root,text='Generate a six-digit code to pair your phone',font=('Segoe UI',14));pair_label.pack(pady=5)
 def new_code():
  with pairing_lock:pairing.update(code=f'{secrets.randbelow(1000000):06d}',until=time.monotonic()+120,attempts=0)
 tk.Button(root,text='Pair Android device (2 minute code)',command=new_code).pack()
 box=tk.Listbox(root,width=90,height=8);box.pack(pady=10)
 def refresh():
  box.delete(0,'end')
  for p in config['folders']:box.insert('end',p)
 def run():threading.Thread(target=scan,daemon=True).start()
 def add():
  p=filedialog.askdirectory()
  if p and p not in config['folders']:config['folders'].append(p);save();refresh();run()
 def remove():
  for i in reversed(box.curselection()):config['folders'].pop(i)
  save();refresh();run()
 row=tk.Frame(root);row.pack()
 for title,cmd in [('Add folder',add),('Remove folder',remove),('Scan now',run)]:tk.Button(row,text=title,command=cmd).pack(side='left',padx=5)
 label=tk.Label(root,text='');label.pack(pady=10)
 def tick():
  label.config(text=status)
  with pairing_lock:
   remaining=max(0,int(pairing['until']-time.monotonic()))
   code=pairing['code']; attempts=pairing['attempts']
  pair_label.config(text=f'Pairing code: {code}  ({remaining}s left)' if code and remaining and attempts<5 else 'Generate a new code to pair a device')
  root.after(500,tick)
 def periodic():run();root.after(60000,periodic)
 try:server=ThreadingHTTPServer(('0.0.0.0',8765),Handler)
 except OSError as e:messagebox.showerror('Server failed',str(e));return
 threading.Thread(target=server.serve_forever,daemon=True).start();refresh();tick();periodic();root.mainloop()
if __name__=='__main__':main()
