"""Thumbnail agent for Ideas Office.

Input:  inputs/thumbnail/<job-name>/  containing one voice note (mp3/m4a/wav/ogg/webm/mp4)
        and optionally one or more reference images (png/jpg/jpeg/webp).
Output: outputs/thumbnail/<job-name>/thumbnail.png  (+ transcript.txt, plan.json)
Size:   taken from what you say in the voice note; default 1280x720.
"""
import base64
import io
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

from openai import OpenAI
from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parents[2]
IN_DIR = ROOT / "inputs" / "thumbnail"
OUT_DIR = ROOT / "outputs" / "thumbnail"
STATUS_FILE = ROOT / "status" / "thumbnail.json"

AUDIO_EXT = {".mp3", ".m4a", ".wav", ".ogg", ".webm", ".mp4", ".mpeg", ".mpga", ".aac", ".opus"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp"}

TRANSCRIBE_MODEL = os.getenv("TRANSCRIBE_MODEL", "gpt-4o-transcribe")
CHAT_MODEL = os.getenv("CHAT_MODEL", "gpt-4o")
IMAGE_MODEL = os.getenv("IMAGE_MODEL", "gpt-image-1")
DEFAULT_W, DEFAULT_H = 1280, 720

client = OpenAI()

PLANNER_SYSTEM = """You turn a YouTube creator's spoken thumbnail brief (often Telugu, sometimes mixed with English)
into a precise image-generation plan. Return ONLY JSON with keys:
  "width": integer pixels or null if the speaker did not mention a size,
  "height": integer pixels or null,
  "prompt": a detailed English prompt for an image model describing composition, subject, colours,
            lighting, mood, style, and any text to render (keep the exact spelling/script the speaker wants,
            e.g. Telugu text stays in Telugu script),
  "title": a short slug-friendly English title for this thumbnail.
If reference images are provided, the prompt must say how to use them (e.g. keep this person's face,
match this style). Make it eye-catching, high-contrast and readable at small sizes, as YouTube thumbnails need."""


def transcribe(audio_path: Path) -> str:
    with open(audio_path, "rb") as f:
        try:
            r = client.audio.transcriptions.create(model=TRANSCRIBE_MODEL, file=f)
        except Exception:
            f.seek(0)
            r = client.audio.transcriptions.create(model="whisper-1", file=f)
    return r.text.strip()


def plan(transcript: str, n_refs: int) -> dict:
    msg = f"Spoken brief:\n{transcript}\n\nNumber of reference images attached: {n_refs}"
    r = client.chat.completions.create(
        model=CHAT_MODEL,
        response_format={"type": "json_object"},
        messages=[{"role": "system", "content": PLANNER_SYSTEM}, {"role": "user", "content": msg}],
    )
    data = json.loads(r.choices[0].message.content)
    w, h = data.get("width"), data.get("height")
    if not (isinstance(w, int) and isinstance(h, int) and w > 0 and h > 0):
        w, h = DEFAULT_W, DEFAULT_H
    data["width"], data["height"] = w, h
    return data


def model_size(w: int, h: int) -> str:
    ratio = w / h
    if ratio > 1.15:
        return "1536x1024"
    if ratio < 0.87:
        return "1024x1536"
    return "1024x1024"


def generate(prompt: str, refs: list, size: str) -> Image.Image:
    if refs:
        files = [open(p, "rb") for p in refs]
        try:
            r = client.images.edit(model=IMAGE_MODEL, image=files, prompt=prompt, size=size, quality="high")
        finally:
            for f in files:
                f.close()
    else:
        r = client.images.generate(model=IMAGE_MODEL, prompt=prompt, size=size, quality="high")
    raw = base64.b64decode(r.data[0].b64_json)
    return Image.open(io.BytesIO(raw)).convert("RGB")


def update_status(state: str, job: str = "", detail: str = ""):
    STATUS_FILE.parent.mkdir(parents=True, exist_ok=True)
    data = {}
    if STATUS_FILE.exists():
        try:
            data = json.loads(STATUS_FILE.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    data.update({
        "agent": "Thumbnail Agent",
        "state": state,
        "last_job": job or data.get("last_job", ""),
        "detail": detail,
        "updated": datetime.now(timezone.utc).isoformat(),
    })
    history = data.get("history", [])
    if job and state in ("done", "failed"):
        history.insert(0, {"job": job, "state": state, "time": data["updated"], "detail": detail})
    data["history"] = history[:50]
    STATUS_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def process(job_dir: Path) -> bool:
    job = job_dir.name
    out = OUT_DIR / job
    if (out / "thumbnail.png").exists():
        return False
    audio = sorted(p for p in job_dir.iterdir() if p.suffix.lower() in AUDIO_EXT)
    refs = sorted(p for p in job_dir.iterdir() if p.suffix.lower() in IMAGE_EXT)
    if not audio:
        print(f"[{job}] no voice note yet, skipping")
        return False

    print(f"[{job}] transcribing {audio[0].name}")
    update_status("running", job, "transcribing voice note")
    transcript = transcribe(audio[0])

    print(f"[{job}] planning thumbnail")
    update_status("running", job, "planning prompt")
    p = plan(transcript, len(refs))

    size = model_size(p["width"], p["height"])
    print(f"[{job}] generating at {size}, final {p['width']}x{p['height']}, refs={len(refs)}")
    update_status("running", job, "generating image")
    img = generate(p["prompt"], refs, size)
    final = ImageOps.fit(img, (p["width"], p["height"]), method=Image.LANCZOS)

    out.mkdir(parents=True, exist_ok=True)
    final.save(out / "thumbnail.png", optimize=True)
    (out / "transcript.txt").write_text(transcript, encoding="utf-8")
    (out / "plan.json").write_text(json.dumps(p, ensure_ascii=False, indent=2), encoding="utf-8")
    update_status("done", job, f"{p['width']}x{p['height']}")
    print(f"[{job}] saved {out / 'thumbnail.png'}")
    return True


def main():
    if not IN_DIR.exists():
        print("No inputs/thumbnail folder yet.")
        return
    jobs = [d for d in sorted(IN_DIR.iterdir()) if d.is_dir()]
    made, failed = 0, 0
    for d in jobs:
        try:
            if process(d):
                made += 1
        except Exception as e:
            failed += 1
            print(f"[{d.name}] FAILED: {e}")
            update_status("failed", d.name, str(e)[:300])
    if made == 0 and failed == 0:
        update_status("idle", detail="no new jobs")
    print(f"Done. created={made} failed={failed}")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
