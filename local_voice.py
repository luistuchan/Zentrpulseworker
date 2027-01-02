"""Opt-in offline Kokoro narrator. No provider requests or model downloads at inference.

Model artifacts: official kokoro-onnx model-files-v1.1 release (Apache 2.0).
Pin bytes verified in the local audition; provision them separately.
"""
from __future__ import annotations
import argparse
import hashlib
from pathlib import Path
import sys

MODEL_SHA256 = "ae315a79b623f244700e4afb9246c46a26066782e049ba174bf3ba433970ee9c"
VOICES_SHA256 = "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d"
VOICES = frozenset(("am_michael", "am_puck", "am_fenrir"))
ARTIFACTS = (("kokoro-v1.0.int8.onnx",114119327,MODEL_SHA256),
             ("voices-v1.0.bin",28214398,VOICES_SHA256))

def verified_artifacts(folder: Path):
    paths = []
    for name, size, expected in ARTIFACTS:
        p = folder / name
        if not p.is_file() or p.stat().st_size != size:
            raise ValueError("Offline narrator model missing or incorrect size")
        h = hashlib.sha256()
        with p.open("rb") as fh:
            for block in iter(lambda: fh.read(1024*1024), b""):
                h.update(block)
        if h.hexdigest() != expected:
            raise ValueError("Offline narrator model integrity check failed")
        paths.append(p)
    return paths

def synthesize(text: str, voice: str, model_dir: Path, output: Path):
    if voice not in VOICES or not text.strip() or len(text.encode("utf-8")) > 512:
        raise ValueError("Unsupported voice or narration length")
    model, styles = verified_artifacts(model_dir)
    import numpy as np
    import onnxruntime as ort
    import soundfile as sf
    from kokoro_onnx import Kokoro
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 2
    opts.inter_op_num_threads = 1
    opts.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    session = ort.InferenceSession(str(model), sess_options=opts, providers=["CPUExecutionProvider"])
    narrator = Kokoro.from_session(session, str(styles))
    audio, sr = narrator.create(text, voice=voice, speed=1.0, lang="en-us")
    seconds = len(audio)/sr
    if sr != 24000 or audio.ndim != 1 or not np.isfinite(audio).all() or not .5 <= seconds <= 30 or np.sqrt(np.mean(audio**2)) <= .004 or np.max(np.abs(audio)) > 1:
        raise ValueError("Offline narration audio failed basic validation")
    sf.write(str(output), audio, sr, subtype="PCM_16")

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--model-dir",type=Path,required=True)
    parser.add_argument("--voice",choices=sorted(VOICES),required=True)
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    text=sys.stdin.read(513)
    synthesize(text,args.voice,args.model_dir,args.output)

if __name__=="__main__":
    main()
