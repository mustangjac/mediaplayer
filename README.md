# Local Media Player

A small Dockerized web app for browsing and playing local movie files. It scans a mounted folder, generates thumbnails with FFmpeg, stores ratings/favorites in SQLite, and serves a browser UI with search, format filtering, sorting, and a built-in video player.

## Run with Docker Compose

1. Put movie files in `./media`, or edit `docker-compose.yml` to mount another folder:

   ```yaml
   volumes:
     - /path/to/your/movies:/media:ro
     - ./data:/data
   ```

2. Start the app:

   ```bash
   docker compose up --build
   ```

3. Open [http://localhost:8080](http://localhost:8080).

Ratings, favorites, generated thumbnails, and indexed metadata are stored in `./data`.

## Library Settings

Use the Settings button in the app to save the library source. A mounted Docker path such as `/media` can be scanned directly.

SMB locations such as `smb://server/share/movies` can be saved in the settings UI, but the container still needs filesystem access before it can scan or play content. Mount the SMB share on the host or through Docker, then enter the mounted path in Settings.

## Supported Files

The scanner looks for common video extensions including `mp4`, `m4v`, `mov`, `webm`, `ogg`, `mkv`, `avi`, `wmv`, `flv`, `mpeg`, `mpg`, `ts`, `m2ts`, and `3gp`.

Browser-friendly formats are streamed directly with range support. Other formats use FFmpeg fallback transcoding to MP4 while they play.

## Configuration

Environment variables:

- `MEDIA_DIR`: folder containing movie files, defaults to `/media` in Docker
- `DATA_DIR`: folder for SQLite metadata and thumbnails, defaults to `/data` in Docker
- `PORT`: HTTP port inside the container, defaults to `8080`
