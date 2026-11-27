"""Install local runtime/model. Downloads are pinned and hash checked."""
import hashlib
import argparse
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor

ROOT = Path(__file__).resolve().parent
LLAMA_SHA = "e8d18c6e4210cca87e7307c2ea78363ac8d158e4e1397358ec96ab70b53a0d5e"
QWEN_SHA = "3e4cb14174460404e7a233e531675303b2fbf7749c02f91864fe311ab6344e4f"


def download_parallel(url, target, size, sha, workers=8):
    target.parent.mkdir(parents=True,exist_ok=True)
    if target.exists() and digest(target)==sha:return
    print('Downloading model:',target.name,flush=True)
    def part(i):
        a,b=size*i//workers,size*(i+1)//workers-1
        dest=target.with_name(target.name+f'.{i}.part')
        if dest.exists() and dest.stat().st_size==b-a+1:return dest
        for attempt in range(3):
            try:
                req=urllib.request.Request(url+f'?part={i}',headers={'Range':f'bytes={a}-{b}'})
                with urllib.request.urlopen(req,timeout=60) as response,dest.open('wb') as out:
                    if response.status!=206 or not response.headers.get('Content-Range','').startswith(f'bytes {a}-{b}/'):
                        raise RuntimeError('The server did not return the requested byte range')
                    while data:=response.read(2*1024*1024):out.write(data)
                if dest.stat().st_size!=b-a+1:raise RuntimeError('Incomplete model download')
                return dest
            except Exception:
                if attempt==2:raise
    with ThreadPoolExecutor(max_workers=workers) as pool:parts=list(pool.map(part,range(workers)))
    tmp=target.with_suffix(target.suffix+'.assembling')
    with tmp.open('wb') as out:
        for p in parts:
            with p.open('rb') as source:
                while data:=source.read(2*1024*1024):out.write(data)
    if digest(tmp)!=sha:raise RuntimeError('SHA-256 mismatch: '+target.name)
    tmp.replace(target)
    for p in parts:p.unlink()
    print('Model verified:',target.name,flush=True)


def install_quality_models():
    jobs=[('https://registry.ollama.ai/v2/library/qwen3/blobs/sha256:a3de86cd1c132c822487ededd47a324c50491393e6565cd14bafa40d0b8e686f',
           ROOT/'models/Qwen3-8B.gguf',5225374496,'a3de86cd1c132c822487ededd47a324c50491393e6565cd14bafa40d0b8e686f'),
          ('https://modelscope.cn/models/Systran/faster-whisper-medium/resolve/master/model.bin',
           ROOT/'models/whisper-medium/model.bin',1527906378,'9b45e1009dcc4ab601eff815b61d80e60ce3fd8c74c1a14f4a282258286b51ae')]
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda args:download_parallel(*args),jobs))
    for name in ('config.json','tokenizer.json','vocabulary.txt'):
        download('https://huggingface.co/Systran/faster-whisper-medium/resolve/main/'+name,
                 ROOT/'models/whisper-medium'/name)


def download(url, path, sha=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and (not sha or digest(path) == sha): return
    temp = path.with_suffix(path.suffix + ".part")
    print("Downloading:", path.name, flush=True)
    with urllib.request.urlopen(url, timeout=90) as response, temp.open("wb") as dest:
        while data := response.read(2*1024*1024): dest.write(data)
    if sha and digest(temp) != sha: raise RuntimeError("SHA-256 mismatch: " + path.name)
    temp.replace(path)


def digest(path):
    with path.open("rb") as f: return hashlib.file_digest(f, "sha256").hexdigest()


def download_small():
    folder = ROOT/"models/whisper-small"
    folder.mkdir(parents=True, exist_ok=True)
    expected = "3e305921506d8872816023e4c273e75d2419fb89b24da97b4fe7bce14170d671"
    target = folder/"model.bin"
    if not target.exists() or digest(target) != expected:
        # This mirror is accepted only when the bytes match Systran's published HF LFS hash.
        url = "https://modelscope.cn/models/Systran/faster-whisper-small/resolve/master/model.bin"
        size, workers = 483546902, 8
        def part(i):
            a, b = size*i//workers, size*(i+1)//workers-1
            dest = folder/f"parallel_{i}.part"
            if dest.exists() and dest.stat().st_size == b-a+1: return dest
            request = urllib.request.Request(url+f"?part={i}", headers={"Range": f"bytes={a}-{b}"})
            with urllib.request.urlopen(request, timeout=90) as response, dest.open("wb") as out:
                if response.status != 206 or not response.headers.get("Content-Range", "").startswith(f"bytes {a}-{b}/"):
                    raise RuntimeError("The mirror did not return the requested byte range")
                while data := response.read(1024*1024): out.write(data)
            if dest.stat().st_size != b-a+1: raise RuntimeError("Incomplete model download")
            return dest
        with ThreadPoolExecutor(max_workers=workers) as pool: parts = list(pool.map(part, range(workers)))
        tmp = folder/"model.parallel.tmp"
        with tmp.open("wb") as out:
            for p in parts:
                with p.open("rb") as source:
                    while data := source.read(2*1024*1024): out.write(data)
        if digest(tmp) != expected: raise RuntimeError("Whisper small checksum mismatch")
        tmp.replace(target)
    for name in ("config.json", "tokenizer.json", "vocabulary.txt"):
        dest = folder/name
        if not dest.exists():
            download("https://huggingface.co/Systran/faster-whisper-small/resolve/main/"+name, dest)


def main():
    missing = [name for name in ["yt_dlp", "faster_whisper", "numpy", "playwright", "cv2"] if not importlib.util.find_spec(name)]
    if missing:
        subprocess.run([sys.executable, "-m", "pip", "install", "-r", str(ROOT/"requirements_factory.txt")], check=True)
    model = ROOT/"models/Qwen3-4B-Q4_K_M.gguf"
    download("https://registry.ollama.ai/v2/library/qwen3/blobs/sha256:"+QWEN_SHA, model, QWEN_SHA)
    folder = ROOT/"tools/llama"
    archive = folder/"llama-b12359-bin-win-vulkan-x64.zip"
    download("https://github.com/ggml-org/llama.cpp/releases/download/b12359/"+archive.name, archive, LLAMA_SHA)
    if not (folder/"llama-server.exe").exists():
        with zipfile.ZipFile(archive) as z:
            if any(not (folder/name).resolve().is_relative_to(folder.resolve()) for name in z.namelist()):
                raise RuntimeError("Unsafe paths in the ZIP archive")
            z.extractall(folder)
    template = ROOT/"models/qwen3_chat_template.jinja"
    if not template.exists():
        data = json.load(urllib.request.urlopen("https://huggingface.co/Qwen/Qwen3-4B/resolve/main/tokenizer_config.json", timeout=25))
        template.write_text(data["chat_template"], encoding="utf-8")
    download("https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx",
             ROOT/"models/face_detection_yunet.onnx", "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4")
    from faster_whisper import WhisperModel
    WhisperModel("base", device="cpu", compute_type="int8", cpu_threads=6)
    download_small()
    print("The local model and speech recognition are ready.")


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"): sys.stdout.reconfigure(encoding="utf-8")
    parser=argparse.ArgumentParser()
    parser.add_argument('--quality',action='store_true')
    if parser.parse_args().quality:install_quality_models()
    else:main()
