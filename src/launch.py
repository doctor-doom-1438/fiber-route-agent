"""Offline launcher. CTRL+C stops only this instance's child process."""
import argparse,os,sys,subprocess,secrets,time,socket,atexit
from pathlib import Path
SRC=Path(__file__).resolve().parent
sys.path.insert(0,str(SRC))
RUNTIME=Path(os.environ.get("FIBER_RUNTIME",SRC.parent/"runtime"))
WORK=Path(os.environ.get("FIBER_WORK",SRC/"runtime"))
WORK.mkdir(exist_ok=True,parents=True)
for k in ["TMP","TEMP","TMPDIR","XDG_CACHE_HOME","CUDA_CACHE_PATH"]:os.environ[k]=str(WORK)
os.environ["PYTHONDONTWRITEBYTECODE"]="1"

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--cpu",action="store_true");p.add_argument("--external",action="store_true")
    p.add_argument("--no-browser",action="store_true");p.add_argument("--port",type=int,default=18790)
    p.add_argument("--model-port",type=int,default=18791)
    a=p.parse_args()
    with socket.socket() as s:
        try:s.bind(("127.0.0.1",a.port))
        except OSError:raise SystemExit(f"端口 {a.port} 已占用。如已启动，请打开 http://127.0.0.1:{a.port}/")
    model=RUNTIME/"qwen2.5-coder-3b-instruct-q4_k_m.gguf"
    exe=RUNTIME/"llama"/"llama-server.exe"
    if not a.external:
        os.environ["FIBER_API_KEY"]=secrets.token_hex(24)
        os.environ["FIBER_MODEL_URL"]=f"http://127.0.0.1:{a.model_port}"
    from server import serve
    from understand import ready
    child=None
    def stop():
        if child and child.poll() is None:
            child.terminate()
            try:child.wait(6)
            except subprocess.TimeoutExpired:child.kill()
    atexit.register(stop)
    try:
        if not a.external and model.is_file() and exe.is_file():
            for layers in ([0] if a.cpu else [99,0]):
                print("加载本地模型，请稍候…",flush=True)
                args=[str(exe),"-m",str(model),"--host","127.0.0.1","--port",str(a.model_port),
                      "--alias","fiber-qwen","-c","4096","-ngl",str(layers),"-np","1","-t","8",
                      "--no-webui","--api-key",os.environ["FIBER_API_KEY"]]
                with (WORK/"model.log").open("ab") as log:
                    child=subprocess.Popen(args,stdout=log,stderr=log,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
                for _ in range(120):
                    if child.poll() is not None or ready():break
                    time.sleep(.5)
                if child.poll() is None and ready():break
                stop()
        if not ready():print("模型未连接，参数计算仍可使用。请核对运行环境目录及端口。")
        print("保持本窗口开启。按 Ctrl+C 安全停止。")
        serve(a.port,not a.no_browser)
    finally:stop()

if __name__=="__main__":main()

