import os, subprocess, uuid
from pathlib import Path
from fastapi import FastAPI, HTTPException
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

@app.post("/api/audio/extract")
def audio_extract(req: AudioReq):
    fn = f"{uuid.uuid4().hex[:10]}"
    out = AUDIO / f"{fn}.mp3"
    last_err = "yt-dlp failed"

    cookies_path = None
    tmp_cookies = Path(f"/tmp/cookies_{fn}.txt")

    try:
        # 1) Secret file (/etc/secrets/cookies.txt) ya env var se writable /tmp me copy karo
        secret_cookies = Path("/etc/secrets/cookies.txt")
        env_cookies = os.getenv("YT_DLP_COOKIES", "").strip().strip('"').strip("'")

        if secret_cookies.exists():
            tmp_cookies.write_text(secret_cookies.read_text(encoding="utf-8", errors="ignore"), encoding="utf-8")
            cookies_path = str(tmp_cookies)
        elif env_cookies:
            tmp_cookies.write_text(env_cookies, encoding="utf-8")
            cookies_path = str(tmp_cookies)

        clients = [
            "android",
            "ios",
            "android_vr,tv",
            "web_safari,web_embedded",
            "mweb",
        ]

        for client in clients:
            for f in AUDIO.glob(f"{fn}*"):
                f.unlink(missing_ok=True)

            cmd = [
                "yt-dlp",
                "-x", "--audio-format", "mp3", "--audio-quality", "5",
                "--no-playlist",
                "--force-ipv4",
                "--remote-components", "ejs:github",
                "--extractor-args", f"youtube:player_client={client}",
                "--user-agent", "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
                "-o", str(out),
                req.url
            ]

            if cookies_path and os.path.exists(cookies_path):
                cmd.extend(["--cookies", cookies_path])

            proxy = os.getenv("PROXY_URL", "").strip()
            if proxy:
                cmd.extend(["--proxy", proxy])

            r = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
            if r.returncode == 0 and (out.exists() or list(AUDIO.glob(f"{fn}*"))):
                break
            last_err = (r.stderr or r.stdout or last_err)[-700:]
        else:
            raise RuntimeError(last_err)

        if not out.exists():
            found = list(AUDIO.glob(f"{fn}*"))
            if not found:
                raise RuntimeError(last_err)
            out = found[0]

        jid = db.add_job("audio", req.url, req.title)
        db.update_job(jid, audio_path=str(out), status="audio_ready")
        return {"ok": True, "job_id": jid, "audio_path": str(out), "filename": out.name, "title": req.title}
    except Exception as e:
        raise HTTPException(500, str(e))
    finally:
        try:
            if tmp_cookies.exists():
                tmp_cookies.unlink(missing_ok=True)
        except Exception:
            pass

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

        safe_text = (text or "DARKSERVER").replace(":", "\\:").replace("'", "")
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
            "-c:a","aac","-b:a","128k","-shortest",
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
