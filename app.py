import os
import re
import shutil
import tempfile
from pathlib import Path
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.middleware.cors import CORSMiddleware
from starlette.background import BackgroundTask
from pydantic import BaseModel
import yt_dlp

app = FastAPI(title="HD / 2K Video Downloader")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

BASE_DIR = Path(__file__).resolve().parent
LOCAL_COOKIES = BASE_DIR / "cookies.txt"
TMP_COOKIES = Path("/tmp/cookies.txt")


class VideoRequest(BaseModel):
    url: str


def sanitize_filename(name: str) -> str:
    cleaned = re.sub(r'[\\/*?:"<>|]', "_", name).strip()
    return cleaned or "video"


def get_cookie_file() -> str | None:
    env_cookies = os.environ.get("COOKIES_TXT", "").strip()
    if env_cookies:
        TMP_COOKIES.write_text(env_cookies, encoding="utf-8")
        return str(TMP_COOKIES)
    if LOCAL_COOKIES.exists():
        return str(LOCAL_COOKIES)
    return None


def common_ydl_opts() -> dict:
    opts = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
    }
    cookie_path = get_cookie_file()
    if cookie_path:
        opts["cookiefile"] = cookie_path
    return opts


def run_ydl_with_fallback(ydl_opts: dict, url: str, download: bool):
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            return ydl.extract_info(url, download=download), ydl
    except Exception as first_err:
        err_msg = str(first_err).lower()
        if ("not a bot" in err_msg or "sign in" in err_msg) and "cookiefile" not in ydl_opts:
            fallback_opts = {
                **ydl_opts,
                "extractor_args": {"youtube": {"player_client": ["tv_embedded", "android_vr"]}},
            }
            with yt_dlp.YoutubeDL(fallback_opts) as ydl:
                return ydl.extract_info(url, download=download), ydl
        raise first_err


@app.get("/", response_class=HTMLResponse)
def serve_home():
    return (BASE_DIR / "index.html").read_text(encoding="utf-8")


@app.get("/api/health")
def health_check():
    return {
        "ffmpeg_installed": shutil.which("ffmpeg") is not None,
        "cookies_loaded": get_cookie_file() is not None,
    }


@app.post("/api/info")
def get_video_info(req: VideoRequest):
    url = req.url.strip()
    if not url:
        raise HTTPException(status_code=400, detail="Valid video URL daalein.")

    ydl_opts = {**common_ydl_opts(), "skip_download": True}

    try:
        info, _ = run_ydl_with_fallback(ydl_opts, url, download=False)
        formats = info.get("formats") or []
        heights = sorted(
            {f.get("height") for f in formats if isinstance(f.get("height"), int) and f.get("height") >= 360},
            reverse=True,
        )
        return {
            "title": info.get("title", "Video"),
            "thumbnail": info.get("thumbnail", ""),
            "duration": info.get("duration_string", ""),
            "extractor": info.get("extractor_key", ""),
            "available_heights": heights[:6],
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Video fetch nahi ho paya: {str(e)}")


@app.get("/api/download")
def download_video(
    url: str = Query(...),
    quality: int = Query(1080, description="1080, 1440 (2K), or 2160 (4K/Best)"),
):
    temp_dir = tempfile.mkdtemp()
    output_template = os.path.join(temp_dir, "%(title).80s.%(ext)s")

    if quality >= 2160:
        format_str = "bestvideo[ext=mp4]+bestaudio[ext=m4a]/bestvideo+bestaudio/best"
    else:
        format_str = (
            f"bestvideo[height<={quality}][ext=mp4]+bestaudio[ext=m4a]/"
            f"bestvideo[height<={quality}]+bestaudio/"
            f"best[height<={quality}]/best"
        )

    ydl_opts = {
        **common_ydl_opts(),
        "format": format_str,
        "outtmpl": output_template,
        "merge_output_format": "mp4",
    }

    try:
        info, ydl = run_ydl_with_fallback(ydl_opts, url, download=True)
        downloaded_file = ydl.prepare_filename(info)

        base, _ = os.path.splitext(downloaded_file)
        mp4_file = base + ".mp4"
        final_path = mp4_file if os.path.exists(mp4_file) else downloaded_file

        if not os.path.exists(final_path):
            raise HTTPException(status_code=500, detail="Download ke baad file nahi mili.")

        safe_title = sanitize_filename(info.get("title", "video"))[:80]
        label = "best" if quality >= 2160 else f"{quality}p"
        filename = f"{safe_title}_{label}.mp4"

        return FileResponse(
            path=final_path,
            filename=filename,
            media_type="video/mp4",
            background=BackgroundTask(shutil.rmtree, temp_dir, ignore_errors=True),
        )
    except Exception as e:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise HTTPException(status_code=400, detail=f"Download fail hua: {str(e)}")
            
