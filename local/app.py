"""Ideas Office - local dashboard.

Run:  python local/app.py   then open http://127.0.0.1:5050
"""
import json
import re
import threading
import uuid
from datetime import datetime
from pathlib import Path

from flask import Flask, jsonify, request, send_from_directory, render_template
from PIL import Image, ImageOps

from chatgpt_bot import create_image

BASE = Path(__file__).resolve().parent
JOBS_DIR = BASE / "jobs"
JOBS_DIR.mkdir(exist_ok=True)
DEFAULT_W, DEFAULT_H = 1280, 720
WHISPER_MODEL = "small"  # change to "medium" for better Telugu if your PC is fast enough

app = Flask(__name__, template_folder=str(BASE / "templates"))

AGENTS = {
    "thumbnail": {"name": "Thumbnail Agent", "state": "idle", "detail": "", "updated": ""},
    "seo": {"name": "SEO Agent", "state": "planned", "detail": "coming soon", "updated": ""},
    "upload": {"name": "Upload Agent", "state": "planned", "detail": "coming soon", "updated": ""},
    "ranking": {"name": "Ranking Agent", "state": "planned", "detail": "coming soon", "updated": ""},
}
JOBS = []
LOCK = threading.Lock()
QUEUE_SEM = threading.Semaphore(1)  # one ChatGPT window at a time
_whisper = None


def set_agent(key, state, detail=""):
    with LOCK:
        AGENTS[key].update(state=state, detail=detail, updated=datetime.now().strftime("%H:%M:%S"))


def set_job(job, **kw):
    with LOCK:
        job.update(kw)
        (Path(job["dir"]) / "job.json").write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding="utf-8")


def transcribe(path: Path) -> str:
    global _whisper
    from faster_whisper import WhisperModel
    if _whisper is None:
        _whisper = WhisperModel(WHISPER_MODEL, device="cpu", compute_type="int8")
    segments, _ = _whisper.transcribe(str(path), beam_size=5)
    return " ".join(s.text.strip() for s in segments).strip()


SIZE_RE = re.compile(r"(\d{3,4})\s*(?:x|X|\*|by|బై|into|ఇంటు|ఇన్టు|క్రాస్)\s*(\d{3,4})")


def parse_size(text: str):
    m = SIZE_RE.search(text)
    if m:
        w, h = int(m.group(1)), int(m.group(2))
        if 100 <= w <= 4096 and 100 <= h <= 4096:
            return w, h
    return DEFAULT_W, DEFAULT_H


def shape(w, h):
    r = w / h
    return "wide landscape (16:9 style)" if r > 1.15 else "tall portrait (vertical)" if r < 0.87 else "square"


def run_job(job):
    with QUEUE_SEM:
        jd = Path(job["dir"])
        try:
            set_agent("thumbnail", "running", "transcribing voice")
            set_job(job, status="transcribing")
            text = transcribe(jd / job["audio"]) if job.get("audio") else ""
            text = (text + " " + job.get("typed", "")).strip()
            if not text:
                raise RuntimeError("No voice or text brief received")
            w, h = parse_size(text)
            set_job(job, transcript=text, width=w, height=h, status="generating")

            prompt = (
                f"Make a YouTube-style thumbnail, {shape(w, h)} format, final size {w}x{h}. "
                "Eye-catching, high contrast, readable when small. "
                "The creator described it in Telugu/English voice; follow it exactly, keep any text "
                f"in the language/script they asked for. Brief: {text}"
            )
            if job["refs"]:
                prompt += " Use the attached reference image(s) as described in the brief."

            set_agent("thumbnail", "running", "ChatGPT is drawing")
            refs = [jd / r for r in job["refs"]]
            raw = create_image(prompt, refs, jd / "raw.png", log=lambda m: set_agent("thumbnail", "running", m))

            img = Image.open(raw).convert("RGB")
            ImageOps.fit(img, (w, h), method=Image.LANCZOS).save(jd / "thumbnail.png", optimize=True)
            set_job(job, status="done", result="thumbnail.png")
            set_agent("thumbnail", "idle", f"last: {job['id']} done ({w}x{h})")
        except Exception as e:
            set_job(job, status="failed", error=str(e)[:400])
            set_agent("thumbnail", "error", str(e)[:200])


@app.route("/")
def index():
    return render_template("index.html")


@app.post("/api/thumbnail")
def new_thumbnail():
    jid = datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]
    jd = JOBS_DIR / jid
    jd.mkdir(parents=True)
    audio = request.files.get("audio")
    audio_name = None
    if audio and audio.filename:
        audio_name = "voice" + (Path(audio.filename).suffix or ".webm")
        audio.save(jd / audio_name)
    refs = []
    for i, f in enumerate(request.files.getlist("refs")):
        if f and f.filename:
            name = f"ref{i}{Path(f.filename).suffix.lower() or '.png'}"
            f.save(jd / name)
            refs.append(name)
    job = {"id": jid, "dir": str(jd), "audio": audio_name, "refs": refs,
           "typed": request.form.get("text", ""), "status": "queued",
           "created": datetime.now().strftime("%d %b %H:%M")}
    with LOCK:
        JOBS.insert(0, job)
    set_job(job)
    threading.Thread(target=run_job, args=(job,), daemon=True).start()
    return jsonify({"id": jid})


@app.get("/api/status")
def status():
    with LOCK:
        jobs = [{k: v for k, v in j.items() if k != "dir"} for j in JOBS[:30]]
        return jsonify({"agents": AGENTS, "jobs": jobs})


@app.get("/jobs/<jid>/<name>")
def job_file(jid, name):
    return send_from_directory(JOBS_DIR / jid, name)


def load_old_jobs():
    for d in sorted(JOBS_DIR.iterdir(), reverse=True):
        f = d / "job.json"
        if f.exists():
            try:
                j = json.loads(f.read_text(encoding="utf-8"))
                if j.get("status") not in ("done", "failed"):
                    j["status"] = "failed"
                    j["error"] = "stopped (app restarted)"
                JOBS.append(j)
            except Exception:
                pass


if __name__ == "__main__":
    load_old_jobs()
    import webbrowser
    threading.Timer(1.5, lambda: webbrowser.open("http://127.0.0.1:5050")).start()
    app.run(host="127.0.0.1", port=5050, debug=False, threaded=True)
