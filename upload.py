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


def sanitize_album_segment(segment):
    """
    Разрешает кириллицу, латиницу, цифры, пробелы, дефисы и подчёркивания,
    блокируя попытки выхода из каталога ('..', слеши и управляющие символы).
    """
    if not segment or not isinstance(segment, str):
        return None

    if '\x00' in segment or '..' in segment:
        return None

    # Удаляем управляющие символы
    clean = re.sub(r'[\x00-\x1f\x7f-\x9f]', '', segment)
    clean = clean.strip().lstrip('/\\').rstrip('/\\').strip()

    # Оставляем кириллицу, латиницу, цифры, пробелы, дефисы и подчёркивания
    clean = re.sub(r'[^\w\s-]', '', clean, flags=re.UNICODE).strip()
    return clean if clean else None


def resolve_album_path(parent, name):
    base_dir = os.path.realpath(PHOTOS_DIR)

    parent_segments = []
    if parent:
        for part in re.split(r'[\\/]+', parent):
            part = part.strip()
            if not part or part == '.':
                continue
            if part == '..':
                return None, "Попытка выхода из каталога запрещена"
            clean_part = sanitize_album_segment(part)
            if not clean_part:
                return None, f"Некорректное имя родительской папки: {part}"
            parent_segments.append(clean_part)

    clean_name = sanitize_album_segment(name)
    if not clean_name:
        return None, "Некорректное название альбома. Разрешены кириллица, латиница, цифры, пробелы, дефисы и подчёркивания."

    all_segments = parent_segments + [clean_name]
    target_dir = os.path.realpath(os.path.join(base_dir, *all_segments))

    # Проверка, что итоговый путь находится строго внутри base_dir
    if not target_dir.startswith(base_dir + os.sep):
        return None, "Недопустимый путь за пределами каталога фотографий"

    rel_path = '/'.join(all_segments)
    return target_dir, rel_path


def resolve_album_dir(album_param):
    """
    Безопасно преобразует относительный путь альбома в абсолютный путь внутри PHOTOS_DIR,
    исключая уязвимость Path Traversal.
    """
    base_dir = os.path.realpath(PHOTOS_DIR)
    if not album_param:
        return base_dir

    raw_segments = [s for s in re.split(r'[\\/]+', album_param) if s and s not in ('.', '..')]
    clean_segments = []
    for seg in raw_segments:
        cleaned = sanitize_album_segment(seg) or sanitize_filename(seg)
        if cleaned:
            clean_segments.append(cleaned)

    target_dir = os.path.realpath(os.path.join(base_dir, *clean_segments))

    if target_dir == base_dir or target_dir.startswith(base_dir + os.sep):
        return target_dir
    return None


class UploadHandler(BaseHTTPRequestHandler):
    def send_json(self, data, status=200):
        body = json.dumps(data, ensure_ascii=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        parsed_url = urllib.parse.urlparse(self.path)

        if parsed_url.path == '/create-album':
            self.handle_create_album()
            return

        if parsed_url.path == '/upload':
            self.handle_upload(parsed_url)
            return

        if parsed_url.path == '/delete':
            self.handle_delete()
            return

        self.send_error(404, "Not Found")

    def handle_create_album(self):
        try:
            content_length = int(self.headers.get('Content-Length', 0))
            body = self.rfile.read(content_length)
            data = json.loads(body.decode('utf-8'))
        except Exception as e:
            self.send_json({"error": f"Неверный формат запроса: {e}"}, status=400)
            return

        parent = data.get('parent', '').strip()
        name = data.get('name', '').strip()

        if not name:
            self.send_json({"error": "Название альбома не может быть пустым"}, status=400)
            return

        target_dir, result_or_err = resolve_album_path(parent, name)
        if not target_dir:
            self.send_json({"error": result_or_err}, status=400)
            return

        try:
            os.makedirs(target_dir, exist_ok=True)
            self.send_json({"ok": True, "album": result_or_err}, status=200)
        except Exception as e:
            self.send_json({"error": f"Не удалось создать альбом: {e}"}, status=400)

    def handle_delete(self):
        try:
            content_length = int(self.headers.get('Content-Length', 0))
            body = self.rfile.read(content_length)
            data = json.loads(body.decode('utf-8'))
        except Exception as e:
            self.send_json({"error": f"Неверный формат запроса: {e}"}, status=400)
            return

        rel_path = data.get('path', '')
        if not rel_path or not isinstance(rel_path, str):
            self.send_json({"error": "Путь к файлу обязателен"}, status=400)
            return

        if '\x00' in rel_path or '..' in rel_path:
            self.send_json({"error": "Недопустимый путь к файлу"}, status=400)
            return

        clean_rel_path = rel_path.strip().lstrip('/\\')
        base_dir = os.path.realpath(PHOTOS_DIR)
        target_file = os.path.realpath(os.path.join(base_dir, clean_rel_path))

        # Проверка, что целевой файл строго внутри PHOTOS_DIR и является обычным файлом
        if not target_file.startswith(base_dir + os.sep):
            self.send_json({"error": "Доступ запрещен: файл вне каталога галереи"}, status=400)
            return

        if not os.path.isfile(target_file):
            self.send_json({"error": "Файл не найден"}, status=400)
            return

        try:
            os.remove(target_file)
            self.send_json({"ok": True}, status=200)
        except Exception as e:
            self.send_json({"error": f"Не удалось удалить файл: {e}"}, status=400)

    def handle_upload(self, parsed_url):
        content_type = self.headers.get('Content-Type', '')
        if not content_type.startswith('multipart/form-data'):
            self.send_json({"error": "Content-Type must be multipart/form-data"}, status=400)
            return

        try:
            content_length = int(self.headers.get('Content-Length', 0))
        except (TypeError, ValueError):
            self.send_json({"error": "Invalid Content-Length"}, status=400)
            return

        try:
            body = self.rfile.read(content_length)
            msg_bytes = f"Content-Type: {content_type}\r\n\r\n".encode("latin1") + body
            msg = BytesParser().parsebytes(msg_bytes)
        except Exception as e:
            self.send_json({"error": f"Failed to parse multipart data: {e}"}, status=400)
            return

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
            self.send_json({"error": "Invalid target directory"}, status=400)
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

            self.send_json({"ok": True, "uploaded": uploaded, "album": target_album}, status=200)
        except Exception as e:
            self.send_json({"error": f"Internal server error: {e}"}, status=400)

    def log_message(self, format, *args):
        print(f"[{self.log_date_time_string()}] {format % args}", flush=True)


def run():
    server_address = ('0.0.0.0', 8000)
    httpd = HTTPServer(server_address, UploadHandler)
    print(f"Uploader server running on http://0.0.0.0:8000 (saving to {PHOTOS_DIR})", flush=True)
    httpd.serve_forever()


if __name__ == '__main__':
    run()
