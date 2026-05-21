#!/usr/bin/env python3
import html
import json
import mimetypes
import os
import posixpath
import re
import shutil
import sqlite3
import subprocess
import time
import urllib.parse
from datetime import datetime, timezone
from hashlib import sha256
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
DEFAULT_MEDIA_DIR = Path(os.environ.get("MEDIA_DIR", BASE_DIR / "media")).resolve()
DATA_DIR = Path(os.environ.get("DATA_DIR", BASE_DIR / "data")).resolve()
THUMB_DIR = DATA_DIR / "thumbs"
DB_PATH = DATA_DIR / "media.db"
HOST = os.environ.get("HOST", "0.0.0.0")
PORT = int(os.environ.get("PORT", "8080"))

BROWSER_EXTENSIONS = {".mp4", ".m4v", ".mov", ".webm", ".ogv", ".ogg"}
VIDEO_EXTENSIONS = BROWSER_EXTENSIONS | {
    ".mkv",
    ".avi",
    ".wmv",
    ".flv",
    ".mpeg",
    ".mpg",
    ".ts",
    ".m2ts",
    ".3gp",
}


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def ensure_dirs():
    DEFAULT_MEDIA_DIR.mkdir(parents=True, exist_ok=True)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    THUMB_DIR.mkdir(parents=True, exist_ok=True)


def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    ensure_dirs()
    with db() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS videos (
                id TEXT PRIMARY KEY,
                path TEXT NOT NULL UNIQUE,
                title TEXT NOT NULL,
                ext TEXT NOT NULL,
                size INTEGER NOT NULL,
                mtime REAL NOT NULL,
                duration REAL,
                width INTEGER,
                height INTEGER,
                codec TEXT,
                thumbnail TEXT,
                added_at TEXT NOT NULL,
                last_seen REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS ratings (
                id TEXT PRIMARY KEY,
                rating INTEGER NOT NULL DEFAULT 0 CHECK (rating BETWEEN 0 AND 5),
                favorite INTEGER NOT NULL DEFAULT 0 CHECK (favorite IN (0, 1)),
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            """
        )
        conn.execute(
            """
            INSERT OR IGNORE INTO settings (key, value, updated_at)
            VALUES ('library_location', ?, ?)
            """,
            (str(DEFAULT_MEDIA_DIR), utc_now()),
        )


def is_smb_location(location):
    normalized = location.strip().lower()
    return normalized.startswith("smb://") or normalized.startswith("\\\\")


def resolve_library_path(location):
    candidate = Path(location).expanduser()
    if not candidate.is_absolute():
        candidate = BASE_DIR / candidate
    return candidate.resolve()


def get_library_location():
    init_db()
    with db() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key = 'library_location'").fetchone()
    return (row["value"] if row else str(DEFAULT_MEDIA_DIR)).strip() or str(DEFAULT_MEDIA_DIR)


def describe_library(location=None):
    location = (location if location is not None else get_library_location()).strip()
    if not location:
        location = str(DEFAULT_MEDIA_DIR)

    if is_smb_location(location):
        return {
            "libraryLocation": location,
            "sourceType": "smb",
            "scanPath": str(DEFAULT_MEDIA_DIR),
            "canScan": False,
            "status": "SMB location saved. Mount it into Docker, then scan the mounted path.",
        }

    root = resolve_library_path(location)
    exists = root.exists() and root.is_dir()
    return {
        "libraryLocation": location,
        "sourceType": "local",
        "scanPath": str(root),
        "canScan": exists,
        "status": "Ready" if exists else "Path not found",
    }


def save_library_location(location):
    location = location.strip()
    if not location:
        raise ValueError("Library location is required")

    init_db()
    with db() as conn:
        conn.execute(
            """
            INSERT INTO settings (key, value, updated_at)
            VALUES ('library_location', ?, ?)
            ON CONFLICT(key) DO UPDATE SET
                value = excluded.value,
                updated_at = excluded.updated_at
            """,
            (location, utc_now()),
        )
        conn.commit()
    return describe_library(location)


def active_media_root():
    location = get_library_location()
    if is_smb_location(location):
        return None
    return resolve_library_path(location)


def video_id(path, media_root):
    relative = path.relative_to(media_root).as_posix()
    return sha256(relative.encode("utf-8")).hexdigest()[:20]


def display_title(path):
    title = path.stem.replace("_", " ").replace(".", " ")
    title = re.sub(r"\s+", " ", title).strip()
    return title or path.name


def is_video(path):
    return path.is_file() and path.suffix.lower() in VIDEO_EXTENSIONS


def ffprobe(path):
    if not shutil.which("ffprobe"):
        return {}

    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-select_streams",
        "v:0",
        "-show_entries",
        "format=duration:stream=width,height,codec_name",
        "-of",
        "json",
        str(path),
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=20, check=False)
        if result.returncode != 0:
            return {}
        data = json.loads(result.stdout or "{}")
    except (subprocess.SubprocessError, json.JSONDecodeError):
        return {}

    stream = (data.get("streams") or [{}])[0]
    fmt = data.get("format") or {}
    duration = None
    try:
        duration = float(fmt.get("duration")) if fmt.get("duration") else None
    except (TypeError, ValueError):
        duration = None

    return {
        "duration": duration,
        "width": stream.get("width"),
        "height": stream.get("height"),
        "codec": stream.get("codec_name"),
    }


def generate_thumbnail(path, vid, duration=None):
    thumb = THUMB_DIR / f"{vid}.jpg"
    if not shutil.which("ffmpeg"):
        return None

    seek = "00:00:03"
    if duration and duration > 30:
        seek = str(max(3, min(60, int(duration * 0.10))))

    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-ss",
        seek,
        "-i",
        str(path),
        "-frames:v",
        "1",
        "-vf",
        "scale=360:-1",
        "-q:v",
        "4",
        str(thumb),
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=40, check=False)
        return thumb.name if result.returncode == 0 and thumb.exists() else None
    except subprocess.SubprocessError:
        return None


def scan_library():
    init_db()
    settings = describe_library()
    if settings["sourceType"] == "smb":
        return {
            "count": len(all_videos()),
            "scannedAt": utc_now(),
            "settings": settings,
            "warning": settings["status"],
        }
    if not settings["canScan"]:
        return {
            "count": len(all_videos()),
            "scannedAt": utc_now(),
            "settings": settings,
            "warning": f"Library path is not available: {settings['scanPath']}",
        }

    media_root = Path(settings["scanPath"])
    found_ids = set()
    started = time.time()

    with db() as conn:
        for path in sorted(media_root.rglob("*")):
            if not is_video(path):
                continue
            resolved = path.resolve()
            if media_root not in resolved.parents:
                continue

            stat = path.stat()
            vid = video_id(path, media_root)
            found_ids.add(vid)
            rel_path = path.relative_to(media_root).as_posix()
            existing = conn.execute("SELECT * FROM videos WHERE id = ?", (vid,)).fetchone()
            thumb_name = existing["thumbnail"] if existing else None

            changed = (
                not existing
                or existing["path"] != rel_path
                or existing["size"] != stat.st_size
                or abs(existing["mtime"] - stat.st_mtime) > 0.001
            )

            if changed:
                meta = ffprobe(path)
                thumb_name = generate_thumbnail(path, vid, meta.get("duration")) or thumb_name
                conn.execute(
                    """
                    INSERT INTO videos (
                        id, path, title, ext, size, mtime, duration, width, height,
                        codec, thumbnail, added_at, last_seen
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        path = excluded.path,
                        title = excluded.title,
                        ext = excluded.ext,
                        size = excluded.size,
                        mtime = excluded.mtime,
                        duration = excluded.duration,
                        width = excluded.width,
                        height = excluded.height,
                        codec = excluded.codec,
                        thumbnail = excluded.thumbnail,
                        last_seen = excluded.last_seen
                    """,
                    (
                        vid,
                        rel_path,
                        display_title(path),
                        path.suffix.lower().lstrip("."),
                        stat.st_size,
                        stat.st_mtime,
                        meta.get("duration"),
                        meta.get("width"),
                        meta.get("height"),
                        meta.get("codec"),
                        thumb_name,
                        utc_now(),
                        started,
                    ),
                )
            else:
                conn.execute("UPDATE videos SET last_seen = ? WHERE id = ?", (started, vid))

        stale = conn.execute("SELECT id, thumbnail FROM videos WHERE last_seen < ?", (started,)).fetchall()
        for row in stale:
            if row["thumbnail"]:
                thumb = THUMB_DIR / row["thumbnail"]
                if thumb.exists():
                    thumb.unlink(missing_ok=True)
            conn.execute("DELETE FROM videos WHERE id = ?", (row["id"],))

        conn.commit()

    return {"count": len(found_ids), "scannedAt": utc_now(), "settings": settings}


def all_videos():
    init_db()
    with db() as conn:
        rows = conn.execute(
            """
            SELECT
                videos.*,
                COALESCE(ratings.rating, 0) AS rating,
                COALESCE(ratings.favorite, 0) AS favorite
            FROM videos
            LEFT JOIN ratings ON ratings.id = videos.id
            ORDER BY title COLLATE NOCASE
            """
        ).fetchall()

    videos = []
    for row in rows:
        item = dict(row)
        item["url"] = f"/api/videos/{item['id']}/stream"
        item["transcodeUrl"] = f"/api/videos/{item['id']}/transcode"
        item["thumbnailUrl"] = f"/api/videos/{item['id']}/thumbnail" if item.get("thumbnail") else None
        item["playback"] = "native" if f".{item['ext']}" in BROWSER_EXTENSIONS else "transcode"
        item["sizeLabel"] = format_size(item["size"])
        item["durationLabel"] = format_duration(item.get("duration"))
        item["modifiedLabel"] = datetime.fromtimestamp(item["mtime"]).strftime("%Y-%m-%d")
        videos.append(item)
    return videos


def format_size(size):
    value = float(size)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024


def format_duration(seconds):
    if not seconds:
        return "Unknown"
    seconds = int(seconds)
    hours, rem = divmod(seconds, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def safe_media_path(vid):
    init_db()
    media_root = active_media_root()
    if not media_root or not media_root.exists():
        return None, None
    with db() as conn:
        row = conn.execute("SELECT * FROM videos WHERE id = ?", (vid,)).fetchone()
    if not row:
        return None, None
    path = (media_root / row["path"]).resolve()
    if media_root not in path.parents and path != media_root:
        return None, None
    if not path.exists():
        return None, None
    return path, row


class MediaHandler(BaseHTTPRequestHandler):
    server_version = "LocalMediaPlayer/1.0"

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path == "/":
            self.serve_file(STATIC_DIR / "index.html", "text/html; charset=utf-8")
        elif path.startswith("/static/"):
            self.serve_static(path)
        elif path == "/api/settings":
            self.json_response({"settings": describe_library()})
        elif path == "/api/videos":
            self.json_response({"videos": all_videos()})
        elif path.startswith("/api/videos/"):
            self.handle_video_route(path)
        else:
            self.error_response(HTTPStatus.NOT_FOUND, "Not found")

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        if path == "/api/settings":
            self.handle_settings()
        elif path == "/api/scan":
            self.json_response(scan_library())
        elif path.startswith("/api/videos/") and path.endswith("/rating"):
            self.handle_rating(path)
        else:
            self.error_response(HTTPStatus.NOT_FOUND, "Not found")

    def log_message(self, fmt, *args):
        print(f"{self.address_string()} - {fmt % args}")

    def read_json_body(self):
        length = int(self.headers.get("Content-Length", "0") or 0)
        try:
            return json.loads(self.rfile.read(length) or b"{}")
        except json.JSONDecodeError:
            return None

    def handle_settings(self):
        payload = self.read_json_body()
        if payload is None:
            self.error_response(HTTPStatus.BAD_REQUEST, "Invalid settings payload")
            return

        try:
            location = str(payload.get("libraryLocation", "")).strip()
            settings = save_library_location(location)
        except ValueError as exc:
            self.error_response(HTTPStatus.BAD_REQUEST, str(exc))
            return

        self.json_response({"settings": settings})

    def serve_static(self, url_path):
        relative = posixpath.normpath(urllib.parse.unquote(url_path.removeprefix("/static/")))
        if relative.startswith("../"):
            self.error_response(HTTPStatus.FORBIDDEN, "Forbidden")
            return
        file_path = (STATIC_DIR / relative).resolve()
        if STATIC_DIR not in file_path.parents:
            self.error_response(HTTPStatus.FORBIDDEN, "Forbidden")
            return
        content_type = mimetypes.guess_type(str(file_path))[0] or "application/octet-stream"
        self.serve_file(file_path, content_type)

    def handle_video_route(self, path):
        parts = path.strip("/").split("/")
        if len(parts) != 4:
            self.error_response(HTTPStatus.NOT_FOUND, "Not found")
            return
        _, _, vid, action = parts

        if action == "stream":
            self.stream_original(vid)
        elif action == "transcode":
            self.stream_transcoded(vid)
        elif action == "thumbnail":
            self.stream_thumbnail(vid)
        else:
            self.error_response(HTTPStatus.NOT_FOUND, "Not found")

    def handle_rating(self, path):
        parts = path.strip("/").split("/")
        if len(parts) != 4:
            self.error_response(HTTPStatus.NOT_FOUND, "Not found")
            return

        vid = parts[2]
        payload = self.read_json_body()
        if payload is None:
            self.error_response(HTTPStatus.BAD_REQUEST, "Invalid rating payload")
            return
        try:
            rating = max(0, min(5, int(payload.get("rating", 0))))
            favorite = 1 if payload.get("favorite") else 0
        except (ValueError, TypeError):
            self.error_response(HTTPStatus.BAD_REQUEST, "Invalid rating payload")
            return

        path_obj, _ = safe_media_path(vid)
        if not path_obj:
            self.error_response(HTTPStatus.NOT_FOUND, "Video not found")
            return

        with db() as conn:
            conn.execute(
                """
                INSERT INTO ratings (id, rating, favorite, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    rating = excluded.rating,
                    favorite = excluded.favorite,
                    updated_at = excluded.updated_at
                """,
                (vid, rating, favorite, utc_now()),
            )
            conn.commit()

        self.json_response({"id": vid, "rating": rating, "favorite": favorite})

    def stream_thumbnail(self, vid):
        _, row = safe_media_path(vid)
        if not row or not row["thumbnail"]:
            self.error_response(HTTPStatus.NOT_FOUND, "Thumbnail not found")
            return
        thumb = (THUMB_DIR / row["thumbnail"]).resolve()
        if THUMB_DIR not in thumb.parents or not thumb.exists():
            self.error_response(HTTPStatus.NOT_FOUND, "Thumbnail not found")
            return
        self.serve_file(thumb, "image/jpeg", cache=True)

    def stream_original(self, vid):
        path, row = safe_media_path(vid)
        if not path:
            self.error_response(HTTPStatus.NOT_FOUND, "Video not found")
            return

        content_type = mimetypes.guess_type(str(path))[0]
        if not content_type:
            content_type = "video/mp4" if row["ext"] in {"mp4", "m4v", "mov"} else "application/octet-stream"
        self.serve_file(path, content_type, ranged=True)

    def stream_transcoded(self, vid):
        path, _ = safe_media_path(vid)
        if not path:
            self.error_response(HTTPStatus.NOT_FOUND, "Video not found")
            return
        if not shutil.which("ffmpeg"):
            self.error_response(HTTPStatus.SERVICE_UNAVAILABLE, "FFmpeg is not installed")
            return

        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "video/mp4")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

        cmd = [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(path),
            "-map",
            "0:v:0",
            "-map",
            "0:a:0?",
            "-c:v",
            "libx264",
            "-vf",
            "scale=trunc(iw/2)*2:trunc(ih/2)*2,format=yuv420p",
            "-preset",
            "veryfast",
            "-crf",
            "23",
            "-c:a",
            "aac",
            "-movflags",
            "frag_keyframe+empty_moov+default_base_moof",
            "-f",
            "mp4",
            "pipe:1",
        ]

        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        try:
            while True:
                chunk = proc.stdout.read(1024 * 128)
                if not chunk:
                    break
                self.wfile.write(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            proc.kill()
            proc.wait(timeout=5)

    def serve_file(self, file_path, content_type, ranged=False, cache=False):
        if not file_path.exists() or not file_path.is_file():
            self.error_response(HTTPStatus.NOT_FOUND, "File not found")
            return

        file_size = file_path.stat().st_size
        start, end = 0, file_size - 1
        status = HTTPStatus.OK
        range_header = self.headers.get("Range") if ranged else None

        if range_header:
            match = re.match(r"bytes=(\d*)-(\d*)", range_header)
            if match:
                raw_start, raw_end = match.groups()
                if raw_start:
                    start = int(raw_start)
                if raw_end:
                    end = int(raw_end)
                if raw_start == "" and raw_end:
                    suffix = int(raw_end)
                    start = max(file_size - suffix, 0)
                    end = file_size - 1
                if start >= file_size or end < start:
                    self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                    self.send_header("Content-Range", f"bytes */{file_size}")
                    self.end_headers()
                    return
                end = min(end, file_size - 1)
                status = HTTPStatus.PARTIAL_CONTENT

        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Accept-Ranges", "bytes" if ranged else "none")
        if cache:
            self.send_header("Cache-Control", "public, max-age=86400")
        if status == HTTPStatus.PARTIAL_CONTENT:
            self.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
        self.end_headers()

        with file_path.open("rb") as fh:
            fh.seek(start)
            remaining = end - start + 1
            while remaining > 0:
                chunk = fh.read(min(remaining, 1024 * 128))
                if not chunk:
                    break
                try:
                    self.wfile.write(chunk)
                except (BrokenPipeError, ConnectionResetError):
                    break
                remaining -= len(chunk)

    def json_response(self, payload, status=HTTPStatus.OK):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def error_response(self, status, message):
        escaped = html.escape(message)
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write(escaped.encode("utf-8"))


def main():
    init_db()
    result = scan_library()
    settings = result.get("settings") or describe_library()
    print(f"Indexed {result['count']} video file(s) from {settings['scanPath']}")
    if result.get("warning"):
        print(result["warning"])
    print(f"Serving on http://{HOST}:{PORT}")
    ThreadingHTTPServer((HOST, PORT), MediaHandler).serve_forever()


if __name__ == "__main__":
    main()
