import os, subprocess, uuid, re, requests
from pathlib import Path
from fastapi import FastAPI, HTTPException, UploadFile, File, Form
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel
import db, ig_scraper

app = FastAPI(title="DARKSERVER")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

DATA = Path("/app/data")
AUDIO = DATA / "audio"; AUDIO.mkdir(parents=True, exist_ok=True)
VIDEO = DATA / "videos"; VIDEO.mkdir(parents=True, exist_ok=True)
db.init()

class IGReq(BaseModel): username: str
class AudioReq(BaseModel): url: str; title: str = "video"
class LimitReq(BaseModel): daily_limit: int

@app.get("/api/health")
def health():
    return {"ok": True, "today": db.today_count(), "limit": db.get_limit()}

@app.post("/api/ig/reels")
def ig_reels(req: IGReq):
    try:
        return {"ok": True, "reels": ig_scraper.fetch_reels(req.username.strip().lstrip("@"))}
    except Exception as e:
        raise HTTPException(500, str(e))

# ---- FILE UPLOAD (100% works on Render) ----
@app.post("/api/audio/upload")
async def audio_upload(file: UploadFile = File(...), title: str = Form("video")):
    fn = f"{uuid.uuid4().hex[:10]}"
    ext = Path(file.filename or "audio.mp3").suffix.lower()
    if ext not in (".mp3", ".m4a", ".wav", ".mp4", ".aac", ".ogg", ".webm", ".mkv"):
        ext = ".mp3"
    raw = AUDIO / f"{fn}{ext}"
    out = AUDIO / f"{fn}.mp3"
    try:
        content = await file.read()
        if len(content) < 1000:
            raise RuntimeError("File too small / empty")
        raw.write_bytes(content)

        r = subprocess.run([
            "ffmpeg", "-y", "-i", str(raw),
            "-vn", "-acodec", "libmp3lame", "-q:a", "2", str(out)
        ], capture_output=True, text=True, timeout=300)

        if r.returncode != 0 or not out.exists():
            raise RuntimeError((r.stderr or r.stdout or "ffmpeg convert failed")[-500:])

        raw.unlink(missing_ok=True)
        jid = db.add_job("upload", f"file:{file.filename}", title)
        db.update_job(jid, audio_path=str(out), status="audio_ready")
        return {"ok": True, "job_id": jid, "audio_path": str(out), "filename": out.name, "title": title}
    except Exception as e:
        raise HTTPException(500, str(e))

# ---- URL EXTRACT (keep as is; IG direct fallback works) ----
@app.post("/api/audio/extract")
def audio_extract(req: AudioReq):
    fn = f"{uuid.uuid4().hex[:10]}"
    out = AUDIO / f"{fn}.mp3"
    src = AUDIO / f"{fn}.m4a"
    try:
        # Instagram direct fallback
        m = re.search(r"instagram\.com\/(?:reel|p|tv)\/([A-Za-z0-9_-]+)", req.url)
        if m:
            code = m.group(1)
            r = requests.get(
                f"https://www.instagram.com/reel/{code}/embed/captioned/",
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0.0.0 Safari/537.36"},
                timeout=20
            )
            vm = re.search(r'"video_url":"([^"]+)"', r.text) or re.search(r'video_url\\":\\"([^\\"]+)', r.text)
            if vm:
                vurl = vm.group(1).replace("\\u0026", "&").replace("\\/", "/")
                with requests.get(vurl, stream=True, timeout=120) as vr:
                    vr.raise_for_status()
                    with open(src, "wb") as f:
                        for ch in vr.iter_content(65536):
                            if ch: f.write(ch)
                subprocess.run(["ffmpeg","-y","-i",str(src),"-vn","-acodec","libmp3lame","-q:a","2",str(out)],
                               check=True, capture_output=True, timeout=180)
                src.unlink(missing_ok=True)

        # yt-dlp fallback (may 403 on Render)
        if not out.exists():
            r = subprocess.run([
                "yt-dlp", "-x", "--audio-format", "mp3", "--audio-quality", "5",
                "--no-playlist", "-o", str(out), req.url
            ], capture_output=True, text=True, timeout=120)
            if r.returncode != 0 or not out.exists():
                raise RuntimeError((r.stderr or r.stdout or "yt-dlp failed")[-500:])

        jid = db.add_job("audio", req.url, req.title)
        db.update_job(jid, audio_path=str(out), status="audio_ready")
        return {"ok": True, "job_id": jid, "audio_path": str(out), "filename": out.name, "title": req.title}
    except Exception as e:
        raise HTTPException(500, str(e))

@app.post("/api/video/make")
def make_video(job_id: str, text: str = "DARKSERVER"):
    job = db.get_job(job_id)
    if not job: raise HTTPException(404, "job not found")
    if db.today_count() >= db.get_limit(): raise HTTPException(429, f"Daily limit reached ({db.get_limit()})")
    audio = job["audio_path"]
    if not audio or not Path(audio).exists(): raise HTTPException(400, "audio missing")

    vid_path = VIDEO / f"{job_id}.mp4"
    try:
        dur = float(subprocess.check_output([
            "ffprobe","-v","error","-show_entries","format=duration",
            "-of","default=nw=1:nk=1", audio
        ]).strip() or 30)
        dur = min(dur, 120)

        safe_text = (text or "DARKSERVER").replace(":", "\\:").replace("'", "").replace("%", "\\%")
        bold = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
        reg  = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
        vf = (
            f"drawtext=text='{safe_text}':fontcolor=cyan:fontsize=64:"
            f"x=(w-text_w)/2:y=(h-text_h)/2:fontfile={bold},"
            f"drawtext=text='DARKSERVER':fontcolor=white@0.3:fontsize=28:"
            f"x=w-text_w-30:y=30:fontfile={reg}"
        )

        r = subprocess.run([
            "ffmpeg","-y",
            "-f","lavfi","-i",f"color=c=0x0a0a1f:s=1280x720:d={dur}",
            "-i", audio,
            "-vf", vf,
            "-c:v","libx264","-preset","ultrafast","-crf","30",
            "-threads","2",
            "-c:a","aac","-b:a","128k","-t",str(dur),
            str(vid_path)
        ], capture_output=True, text=True, timeout=600)

        if r.returncode != 0:
            raise RuntimeError((r.stderr or r.stdout)[-600:])

        db.update_job(job_id, video_path=str(vid_path), status="video_ready")
        db.bump_today()
        return {"ok": True, "video_path": str(vid_path), "filename": vid_path.name, "today_count": db.today_count()}
    except Exception as e:
        raise HTTPException(500, str(e))

@app.get("/api/video/{job_id}")
def download_video(job_id: str):
    job = db.get_job(job_id)
    if not job or not job.get("video_path") or not Path(job["video_path"]).exists(): raise HTTPException(404)
    return FileResponse(job["video_path"], media_type="video/mp4")

@app.get("/api/queue")
def queue():
    return {"ok": True, "jobs": db.list_jobs(), "today": db.today_count(), "limit": db.get_limit()}

@app.post("/api/settings/limit")
def set_limit(req: LimitReq):
    db.set_limit(req.daily_limit)
    return {"ok": True, "limit": db.get_limit()}
