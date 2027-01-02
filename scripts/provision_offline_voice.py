"""Provision the pinned offline TTS files; separate from production inference.
Run only for an approved opt-in offline voice, with no credentials or paid APIs.
"""
from pathlib import Path
import argparse
import hashlib
import sys
import urllib.request
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from local_voice import ARTIFACTS, verified_artifacts

BASE = 'https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.1/'

def provision(folder):
    folder.mkdir(parents=True,exist_ok=True)
    try:
        verified_artifacts(folder)
        return
    except ValueError:
        pass
    for name,size,digest in ARTIFACTS:
        target=folder/name
        if target.is_file() and target.stat().st_size==size:
            with target.open('rb') as fh:
                if hashlib.file_digest(fh,'sha256').hexdigest()==digest:
                    continue
        part=target.with_suffix(target.suffix+'.partial')
        h=hashlib.sha256(); length=0
        try:
            with urllib.request.urlopen(urllib.request.Request(BASE+name,headers={'User-Agent':'ZENTR-Pulse-offline-voice'}),timeout=60) as response, part.open('wb') as fh:
                while chunk:=response.read(1024*1024):
                    length+=len(chunk)
                    if length>size: raise ValueError('Offline asset exceeds pinned size')
                    h.update(chunk); fh.write(chunk)
            if length!=size or h.hexdigest()!=digest: raise ValueError('Offline asset integrity mismatch')
            part.replace(target)
        finally:
            part.unlink(missing_ok=True)
    verified_artifacts(folder)

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('folder',type=Path)
    args=parser.parse_args()
    provision(args.folder)
    print('Offline TTS artifacts verified; no inference requests.')
