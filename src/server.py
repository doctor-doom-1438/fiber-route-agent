"""Serve the local-only Fiber application."""
import json,os,sys,threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
from urllib.error import URLError
import agent
import understand
WEB=Path(__file__).resolve().parent/"web"
class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args): pass
    def reply(self,body,status=200,ctype="application/json"):
        data=body if isinstance(body,bytes) else json.dumps(body,ensure_ascii=False,allow_nan=False).encode()
        self.send_response(status);self.send_header("Content-Type",ctype+"; charset=utf-8")
        self.send_header("Content-Length",str(len(data)));self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff");self.send_header("X-Frame-Options","DENY")
        self.end_headers();self.wfile.write(data)
    def allowed(self):
        host=self.headers.get("Host","")
        return host in (f"127.0.0.1:{self.server.server_port}",f"localhost:{self.server.server_port}") and self.headers.get("Origin","http://"+host)=="http://"+host
    def do_GET(self):
        if not self.allowed(): return self.reply({},403)
        name=urlsplit(self.path).path
        if name=="/api/topology": return self.reply(agent.TOPO)
        if name=="/api/health": return self.reply(dict(version="1.0",model=understand.MODEL,model_ready=understand.ready()))
        types={".html":"text/html",".css":"text/css",".js":"text/javascript",".svg":"image/svg+xml",".ico":"image/x-icon",".woff2":"font/woff2"}
        if name=="/":name="/index.html"
        p=(WEB/name.lstrip("/")).resolve()
        if WEB not in p.parents or not p.is_file() or p.suffix not in types: return self.reply({},404)
        return self.reply(p.read_bytes(),ctype=types[p.suffix])
    def do_POST(self):
        if not self.allowed(): return self.reply({},403)
        if self.path not in ("/api/ask","/api/solve"):return self.reply({},404)
        try:
            n=int(self.headers.get("Content-Length","0"))
            if not 0<n<=10000 or self.headers.get_content_type()!="application/json": raise ValueError("请使用 JSON 提交一条请求。")
            body=json.loads(self.rfile.read(n))
            if not isinstance(body,dict):raise ValueError("请输入参数对象。")
            if self.path=="/api/ask":
                if not understand.ready():return self.reply(dict(ok=False,error="模型尚未就绪。请稍候，或切换到参数模式。"),503)
                result=agent.run(query=body.get("query",""))
            else:result=agent.run(manual=body)
            self.reply(result)
        except (URLError,TimeoutError):self.reply(dict(ok=False,error="模型推理暂不可用，请检查模型服务或改用参数模式。"),503)
        except (ValueError,TypeError,OverflowError) as e:self.reply(dict(ok=False,error="请检查输入。"+str(e)[:150]),400)
        except Exception as e:
            print("服务异常",type(e).__name__,str(e),file=sys.stderr)
            self.reply(dict(ok=False,error="本轮未通过系统校验，请重试。"),500)

def serve(port=18790,open_browser=False):
    server=ThreadingHTTPServer(("127.0.0.1",port),Handler)
    address=f"http://127.0.0.1:{port}/"
    print("纤路服务已就绪",address,flush=True)
    if open_browser:
        def open_local():
            import subprocess
            work=Path(os.environ.get('FIBER_WORK',str(WEB.parent/'runtime'))).resolve()
            profile=work/'edge-profile'
            for base in (os.environ.get('ProgramFiles(x86)'),os.environ.get('ProgramFiles')):
                if not base:continue
                exe=Path(base)/'Microsoft/Edge/Application/msedge.exe'
                if exe.is_file():
                    profile.mkdir(exist_ok=True,parents=True)
                    preferences=profile/'Default'/'Preferences'
                    if not preferences.exists():
                        preferences.parent.mkdir(exist_ok=True)
                        download=work/'downloads'
                        download.mkdir(exist_ok=True)
                        preferences.write_text(json.dumps({'download':{'default_directory':str(download),'prompt_for_download':True}}),'utf8')
                    subprocess.Popen([str(exe),'--user-data-dir='+str(profile),'--disk-cache-dir='+str(work/'edge-cache'),
                                      '--disable-background-networking','--no-first-run','--disable-sync','--disable-extensions',
                                      '--new-window',address],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                    return
            print("请用浏览器打开 "+address,flush=True)
        threading.Timer(.45,open_local).start()
    try:server.serve_forever()
    except KeyboardInterrupt:pass
    finally:server.server_close()

if __name__=="__main__": serve(int(os.getenv("FIBER_PORT",18790)))

