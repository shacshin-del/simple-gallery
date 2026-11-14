from http.server import HTTPServer, BaseHTTPRequestHandler
import json
import os
import re
import time
from email.parser import BytesParser

PHOTOS_DIR = os.environ.get('PHOTOS_DIR', '/photos')
ALLOWED_EXTENSIONS = {'.jpg', '.jpeg', '.png', '.webp', '.gif', '.avif'}


def sanitize_filename(filename):
    clean = os.path.basename(filename)
    clean = re.sub(r'[^\w\s\.-]', '_', clean, flags=re.UNICODE).strip()
    return clean


class UploadHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        if self.path != '/upload':
            self.send_error(404, "Not Found")
            return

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

        os.makedirs(PHOTOS_DIR, exist_ok=True)
        uploaded = []

        try:
            for part in msg.walk():
                if part.get_content_maintype() == 'multipart':
                    continue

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
                target_path = os.path.join(PHOTOS_DIR, target_name)

                if os.path.exists(target_path):
                    timestamp = int(time.time() * 1000)
                    target_name = f"{root_name}_{timestamp}{ext}"
                    target_path = os.path.join(PHOTOS_DIR, target_name)

                payload = part.get_payload(decode=True)
                if payload is not None:
                    with open(target_path, 'wb') as f:
                        f.write(payload)
                    uploaded.append(target_name)

            self.send_response(200)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.end_headers()
            response = json.dumps({"uploaded": uploaded}, ensure_ascii=False)
            self.wfile.write(response.encode('utf-8'))
        except Exception as e:
            self.send_error(500, f"Internal server error: {e}")

    def log_message(self, format, *args):
        # Обычный вывод логов запросов в stdout
        print(f"[{self.log_date_time_string()}] {format % args}", flush=True)


def run():
    server_address = ('0.0.0.0', 8000)
    httpd = HTTPServer(server_address, UploadHandler)
    print(f"Uploader server running on http://0.0.0.0:8000/upload (saving to {PHOTOS_DIR})", flush=True)
    httpd.serve_forever()


if __name__ == '__main__':
    run()
