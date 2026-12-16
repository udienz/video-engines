"""F5-TTS Indonesia synthesis worker for /video audio.

Runs inside the F5 virtualenv (torch and f5-tts, see ../setup.sh), not the main virtualenv, so the heavy
packages stay out of the environment that Piper, faster-whisper, and the tests use. `audio.py voice`
starts it as a subprocess, so the model loads once for all scenes of a video.

Input is a JSON file: {"scenes": [{"id": "S1", "text": "..."}]}. Output is `<id>.wav` per scene in --out.
"""
import argparse
import json
import sys
import time
from pathlib import Path


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("jobs", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--tts-dir", type=Path, required=True, help="folder with f5_tts_indo_v2.pt, vocab.txt, and the reference")
    parser.add_argument("--vocoder-dir", type=Path, required=True, help="local charactr/vocos-mel-24khz (config.yaml, pytorch_model.bin)")
    parser.add_argument("--ref-audio", required=True, help="file name inside --tts-dir")
    parser.add_argument("--ref-text", required=True)
    parser.add_argument("--nfe", type=int, default=32)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--threads", type=int, default=4, help="CPU threads; the machine is shared")
    args = parser.parse_args(argv)

    import torch
    from f5_tts.api import F5TTS

    torch.set_num_threads(args.threads)
    jobs = json.loads(args.jobs.read_text(encoding="utf-8"))["scenes"]
    args.out.mkdir(parents=True, exist_ok=True)
    started = time.time()
    # F5TTS_v1_Base is the architecture of the checkpoint; F5TTS_Base loads it but speaks noise.
    tts = F5TTS(model="F5TTS_v1_Base", ckpt_file=str(args.tts_dir / "f5_tts_indo_v2.pt"),
                vocab_file=str(args.tts_dir / "vocab.txt"), vocoder_local_path=str(args.vocoder_dir), device="cpu")
    print(f"model loaded in {time.time() - started:.0f} s", file=sys.stderr, flush=True)
    for job in jobs:
        begin = time.time()
        tts.infer(ref_file=str(args.tts_dir / args.ref_audio), ref_text=args.ref_text, gen_text=job["text"],
                  file_wave=str(args.out / f"{job['id']}.wav"), nfe_step=args.nfe, seed=args.seed,
                  show_info=lambda *_: None, progress=None)
        print(f"{job['id']} done in {time.time() - begin:.0f} s", file=sys.stderr, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
