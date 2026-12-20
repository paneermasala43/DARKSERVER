import os, subprocess, uuid, re, json, requests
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

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "*/*",
}

def extract_video_id(url: str):
    patterns = [
        r"(?:v=|\/shorts\/|\/embed\/|\/live\/|youtu\.be\/)([A-Za-z0-9_-]{11})"
    ]
    for p in patterns:
        m = re.search(p, url)
        if m:
            return m.group(1)
    return None

def prepare_cookies(fn: str):
    secret = Path("/etc/secrets/cookies.txt")
    env_c = os.getenv("YT_DLP_COOKIES", "").strip().strip('"').strip("'")
    tmp = Path(f"/tmp/cookies_{fn}.txt")
    try:
        if secret.exists():
            tmp.write_text(secret.read_text(encoding="utf-8", errors="ignore"), encoding="utf-8")
            return str(tmp)
        if env_c:
            tmp.write_text(env_c, encoding="utf-8")
            return str(tmp)
    except Exception:
        pass
    return None

def download_to_file(url: str, dest: Path, headers=None):
    h = dict(HEADERS)
    if headers:
        h.update(headers)
    with requests.get(url, headers=h, stream=True, timeout=120) as r:
        r.raise_for_status()
        with open(dest, "wb") as f:
            for chunk in r.iter_content(chunk_size=65536):
                if chunk:
                    f.write(chunk)

def to_mp3(src: Path, dest: Path):
    r = subprocess.run([
        "ffmpeg", "-y", "-i", str(src),
        "-vn", "-acodec", "libmp3lame", "-q:a", "2", str(dest)
    ], capture_output=True, text=True, timeout=180)
    if r.returncode != 0 or not dest.exists():
        raise RuntimeError((r.stderr or r.stdout or "ffmpeg convert failed")[-500:])

def try_ytdlp(url: str, out: Path, fn: str, cookies_path: str):
    last_err = "yt-dlp failed"
    clients = ["android", "ios", "android_vr,tv", "web_safari,web_embedded", "mweb"]
    for client in clients:
        for f in AUDIO.glob(f"{fn}*"):
            f.unlink(missing_ok=True)
        cmd = [
            "yt-dlp", "-x", "--audio-format", "mp3", "--audio-quality", "5",
            "--no-playlist", "--force-ipv4",
            "--remote-components", "ejs:github",
            "--extractor-args", f"youtube:player_client={client}",
            "--user-agent", HEADERS["User-Agent"],
            "-o", str(out), url
        ]
        if cookies_path and os.path.exists(cookies_path):
            cmd.extend(["--cookies", cookies_path])
        proxy = os.getenv("PROXY_URL", "").strip()
        if proxy:
            cmd.extend(["--proxy", proxy])
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
        if r.returncode == 0 and (out.exists() or list(AUDIO.glob(f"{fn}*"))):
            if not out.exists():
                found = list(AUDIO.glob(f"{fn}*"))
                if found:
                    found[0].replace(out)
            return True, ""
        last_err = (r.stderr or r.stdout or last_err)[-500:]
    return False, last_err

def try_invidious(vid: str, src: Path):
    instances = [
        "https://inv.nadeko.net",
        "https://invidious.nerdvpn.de",
        "https://yewtu.be",
        "https://invidious.privacyredirect.com",
        "https://iv.melmac.space",
        "https://invidious.f5.si",
    ]
    for base in instances:
        try:
            r = requests.get(f"{base}/api/v1/videos/{vid}", headers=HEADERS, timeout=15)
            if r.status_code != 200:
                continue
            data = r.json()
            formats = data.get("adaptiveFormats", []) + data.get("formatStreams", [])
            audios = [f for f in formats if str(f.get("type", "")).startswith("audio/")]
            if not audios:
                continue
            audios.sort(key=lambda x: int(x.get("bitrate", 0) or 0), reverse=True)
            stream_url = audios[0].get("url")
            if not stream_url:
                continue
            download_to_file(stream_url, src)
            if src.exists() and src.stat().st_size > 10000:
                return True, ""
        except Exception:
            continue
    return False, "Invidious fallback failed"

def try_piped(vid: str, src: Path):
    instances = [
        "https://pipedapi.kavin.rocks",
        "https://pipedapi.adminforge.de",
        "https://pipedapi.reallyaweso.me",
        "https://pipedapi.leptons.xyz",
        "https://piped-api.privacy.com.de",
    ]
    for base in instances:
        try:
            r = requests.get(f"{base}/streams/{vid}", headers=HEADERS, timeout=15)
            if r.status_code != 200:
                continue
            data = r.json()
            streams = data.get("audioStreams", [])
            if not streams:
                continue
            streams.sort(key=lambda x: int(x.get("bitrate", 0) or 0), reverse=True)
            stream_url = streams[0].get("url")
            if not stream_url:
                continue
            download_to_file(stream_url, src)
            if src.exists() and src.stat().st_size > 10000:
                return True, ""
        except Exception:
            continue
    return False, "Piped fallback failed"

def try_instagram_direct(url: str, src: Path):
    m = re.search(r"instagram\.com\/(?:reel|p|tv)\/([A-Za-z0-9_-]+)", url)
    if not m:
        return False, "Not an IG reel URL"
    code = m.group(1)
    try:
        r = requests.get(
            f"https://www.instagram.com/reel/{code}/embed/captioned/",
            headers=HEADERS, timeout=20
        )
        if r.status_code != 200:
            return False, f"IG embed status {r.status_code}"
        html = r.text
        vm = re.search(r'"video_url":"([^"]+)"', html)
        if not vm:
            vm = re.search(r'video_url\\":\\"([^\\"]+)', html)
        if not vm:
            return False, "IG video_url not found"
        vurl = vm.group(1).replace("\\u0026", "&").replace("\\/", "/")
        download_to_file(vurl, src)
        if src.exists() and src.stat().st_size > 10000:
            return True, ""
    except Exception as e:
        return False, str(e)
    return False, "IG direct failed"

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
    src = AUDIO / f"{fn}.m4a"
    cookies_path = prepare_cookies(fn)
    errors = []

    try:
        # 1) Try yt-dlp (with cookies + multiple clients)
        ok, err = try_ytdlp(req.url, out, fn, cookies_path)
        if not ok:
            errors.append(f"yt-dlp: {err[-200:]}")

        # 2) If YouTube failed, try Invidious / Piped / IG direct
        if not out.exists():
            vid = extract_video_id(req.url)
            if vid:
                ok, err = try_invidious(vid, src)
                if ok:
                    to_mp3(src, out)
                else:
                    errors.append(f"invidious: {err}")
                    ok, err = try_piped(vid, src)
                    if ok:
                        to_mp3(src, out)
                    else:
                        errors.append(f"piped: {err}")
            elif "instagram.com" in req.url:
                ok, err = try_instagram_direct(req.url, src)
                if ok:
                    to_mp3(src, out)
                else:
                    errors.append(f"ig: {err}")

        if not out.exists():
            raise RuntimeError(" | ".join(errors)[-700:])

        jid = db.add_job("audio", req.url, req.title)
        db.update_job(jid, audio_path=str(out), status="audio_ready")
        return {"ok": True, "job_id": jid, "audio_path": str(out), "filename": out.name, "title": req.title}
    except Exception as e:
        raise HTTPException(500, str(e))
    finally:
        for p in (src, Path(cookies_path) if cookies_path else None):
            try:
                if p and p.exists():
                    p.unlink(missing_ok=True)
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
        dur = min(dur, 120)

        safe_text = (text or "DARKSERVER").replace("\\", "").replace(":", "\\:").replace("'", "").replace("%", "\\%")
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
            "-shortest",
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
