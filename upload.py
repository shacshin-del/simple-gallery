from http.server import HTTPServer, BaseHTTPRequestHandler
import json
import os
import re
import time
import urllib.parse
from email.parser import BytesParser

PHOTOS_DIR = os.environ.get('PHOTOS_DIR', '/photos')
ALLOWED_EXTENSIONS = {'.jpg', '.jpeg', '.png', '.webp', '.gif', '.avif'}


def sanitize_filename(filename):
    clean = os.path.basename(filename)
    clean = re.sub(r'[^\w\s\.-]', '_', clean, flags=re.UNICODE).strip(' .')
    return clean


def resolve_album_dir(album_param):
    """
    Безопасно преобразует относительный путь альбома в абсолютный путь внутри PHOTOS_DIR,
    исключая уязвимость Path Traversal.
    """
    base_dir = os.path.realpath(PHOTOS_DIR)
    if not album_param:
        return base_dir

    # Декодируем и очищаем сегменты пути
    raw_segments = [s for s in re.split(r'[\\/]+', album_param) if s and s not in ('.', '..')]
    clean_segments = []
    for seg in raw_segments:
        cleaned = sanitize_filename(seg)
        if cleaned:
            clean_segments.append(cleaned)

    target_dir = os.path.realpath(os.path.join(base_dir, *clean_segments))

    # Проверка, что итоговый путь не выходит за рамки base_dir
    if target_dir == base_dir or target_dir.startswith(base_dir + os.sep):
        return target_dir
    return None


class UploadHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        parsed_url = urllib.parse.urlparse(self.path)

        if parsed_url.path == '/create-album':
            self.handle_create_album()
            return

        if parsed_url.path == '/upload':
            self.handle_upload(parsed_url)
            return

        self.send_error(404, "Not Found")

    def handle_create_album(self):
        try:
            content_length = int(self.headers.get('Content-Length', 0))
            body = self.rfile.read(content_length)
            data = json.loads(body.decode('utf-8'))
        except Exception as e:
            self.send_error(400, f"Bad Request: {e}")
            return

        parent = data.get('parent', '').strip()
        name = data.get('name', '').strip()

        clean_name = sanitize_filename(name)
        if not clean_name:
            self.send_error(400, "Invalid album name")
            return

        album_rel_path = f"{parent}/{clean_name}" if parent else clean_name
        target_dir = resolve_album_dir(album_rel_path)

        if not target_dir:
            self.send_error(403, "Access Denied: Invalid path")
            return

        try:
            os.makedirs(target_dir, exist_ok=True)
            self.send_response(200)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.end_headers()
            response = json.dumps({"status": "ok", "album": album_rel_path}, ensure_ascii=False)
            self.wfile.write(response.encode('utf-8'))
        except Exception as e:
            self.send_error(500, f"Failed to create album: {e}")

    def handle_upload(self, parsed_url):
        content_type = self.headers.get('Content-Type', '')
        if not content_type.startswith('multipart/form-data'):
            self.send_error(400, "Bad Request: Content-Type must be multipart/form-data")
            return

        try:
            content_length = int(self.headers.get('Content-Length', 0))
        except (TypeError, ValueError):
            self.send_error(400, "Bad Request: Invalid Content-Length")
            return

        try:
            body = self.rfile.read(content_length)
            msg_bytes = f"Content-Type: {content_type}\r\n\r\n".encode("latin1") + body
            msg = BytesParser().parsebytes(msg_bytes)
        except Exception as e:
            self.send_error(400, f"Failed to parse multipart data: {e}")
            return

        # Извлекаем альбом из query-параметра или поля формы
        query_params = urllib.parse.parse_qs(parsed_url.query)
        album_param = query_params.get('album', [''])[0]

        album_from_form = ''
        file_parts = []

        for part in msg.walk():
            if part.get_content_maintype() == 'multipart':
                continue

            field_name = part.get_param('name', header='content-disposition')
            filename = part.get_filename()

            if filename:
                file_parts.append(part)
            elif field_name == 'album':
                payload = part.get_payload(decode=True)
                if payload:
                    album_from_form = payload.decode('utf-8', errors='replace').strip()

        target_album = album_from_form or album_param
        target_dir = resolve_album_dir(target_album)

        if not target_dir:
            self.send_error(403, "Access Denied: Invalid target directory")
            return

        os.makedirs(target_dir, exist_ok=True)
        uploaded = []

        try:
            for part in file_parts:
                raw_filename = part.get_filename()
                if not raw_filename:
                    continue

                safe_name = sanitize_filename(raw_filename)
                if not safe_name:
                    continue

                root_name, ext = os.path.splitext(safe_name)
                if ext.lower() not in ALLOWED_EXTENSIONS:
                    continue

                target_name = f"{root_name}{ext}"
                target_path = os.path.join(target_dir, target_name)

                if os.path.exists(target_path):
                    timestamp = int(time.time() * 1000)
                    target_name = f"{root_name}_{timestamp}{ext}"
                    target_path = os.path.join(target_dir, target_name)

                payload = part.get_payload(decode=True)
                if payload is not None:
                    with open(target_path, 'wb') as f:
                        f.write(payload)
                    uploaded.append(target_name)

            self.send_response(200)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.end_headers()
            response = json.dumps({"uploaded": uploaded, "album": target_album}, ensure_ascii=False)
            self.wfile.write(response.encode('utf-8'))
        except Exception as e:
            self.send_error(500, f"Internal server error: {e}")

    def log_message(self, format, *args):
        print(f"[{self.log_date_time_string()}] {format % args}", flush=True)


def run():
    server_address = ('0.0.0.0', 8000)
    httpd = HTTPServer(server_address, UploadHandler)
    print(f"Uploader server running on http://0.0.0.0:8000 (saving to {PHOTOS_DIR})", flush=True)
    httpd.serve_forever()


if __name__ == '__main__':
    run()
