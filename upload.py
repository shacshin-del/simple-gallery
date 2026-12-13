from http.server import HTTPServer, BaseHTTPRequestHandler
import json
import os
import re
import shutil
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from email.parser import BytesParser
from PIL import Image, ImageOps

PHOTOS_DIR = os.environ.get('PHOTOS_DIR', '/photos')
THUMBS_DIR_NAME = '.thumbs'
ALLOWED_EXTENSIONS = {'.jpg', '.jpeg', '.png', '.webp', '.gif', '.avif'}
LOCATION_CACHE_PATH = os.path.join(PHOTOS_DIR, '.location-cache.json')
IMAGE_SORT_PREFERENCE_FILENAME = '.sort-preference.json'
IMAGE_SORT_MODES = {'newest', 'oldest', 'nameAsc', 'nameDesc'}
NOMINATIM_URL = os.environ.get('NOMINATIM_URL', 'https://nominatim.openstreetmap.org/reverse')
_location_cache = None
_location_cache_lock = threading.Lock()
_geocoding_lock = threading.Lock()
_last_geocoding_request = 0.0


def read_image_sort_mode():
    preference_path = os.path.join(PHOTOS_DIR, IMAGE_SORT_PREFERENCE_FILENAME)
    try:
        with open(preference_path, 'r', encoding='utf-8') as preference_file:
            preference = json.load(preference_file)
    except FileNotFoundError:
        return 'newest'

    if (
        not isinstance(preference, dict)
        or not isinstance(preference.get('sort'), str)
        or preference['sort'] not in IMAGE_SORT_MODES
    ):
        raise ValueError("Некорректная настройка сортировки")
    return preference['sort']


def write_image_sort_mode(sort_mode):
    if not isinstance(sort_mode, str) or sort_mode not in IMAGE_SORT_MODES:
        raise ValueError("Недопустимый режим сортировки")

    fd, temporary_path = tempfile.mkstemp(
        prefix='.sort-preference-',
        suffix='.tmp',
        dir=PHOTOS_DIR
    )
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as preference_file:
            json.dump({'sort': sort_mode}, preference_file)
            preference_file.flush()
            os.fsync(preference_file.fileno())
        os.replace(temporary_path, os.path.join(PHOTOS_DIR, IMAGE_SORT_PREFERENCE_FILENAME))
    finally:
        if os.path.exists(temporary_path):
            os.unlink(temporary_path)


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

    if '\x00' in segment or '..' in segment or '/' in segment or '\\' in segment:
        return None

    # Удаляем управляющие символы
    clean = re.sub(r'[\x00-\x1f\x7f-\x9f]', '', segment)
    clean = clean.strip()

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


def resolve_safe_subpath(raw_path):
    """
    Проверяет и возвращает абсолютный путь для вложенной папки или файла внутри PHOTOS_DIR.
    Запрещает обращение к корню PHOTOS_DIR и Path Traversal.
    """
    if not raw_path or not isinstance(raw_path, str):
        return None, "Путь не указан"

    if '\x00' in raw_path or '..' in raw_path:
        return None, "Недопустимый путь"

    base_dir = os.path.realpath(PHOTOS_DIR)
    segments = [s for s in re.split(r'[\\/]+', raw_path.strip()) if s and s != '.']
    if not segments:
        return None, "Действие с корневой папкой запрещено"

    clean_segments = []
    for s in segments:
        clean = sanitize_album_segment(s) or sanitize_filename(s)
        if not clean:
            return None, f"Некорректный сегмент пути: {s}"
        clean_segments.append(clean)

    target_path = os.path.realpath(os.path.join(base_dir, *clean_segments))
    if target_path == base_dir or not target_path.startswith(base_dir + os.sep):
        return None, "Путь выходит за пределы каталога фотографий"

    return target_path, '/'.join(clean_segments)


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


def create_thumbnail(rel_path):
    """
    Создаёт миниатюру 600x600 в формате JPEG в каталоге /photos/.thumbs/<rel_path>.
    Корректирует EXIF ориентацию.
    """
    base_dir = os.path.realpath(PHOTOS_DIR)
    orig_path = os.path.realpath(os.path.join(base_dir, rel_path))

    if not orig_path.startswith(base_dir + os.sep) or not os.path.isfile(orig_path):
        return False

    thumbs_base = os.path.realpath(os.path.join(base_dir, THUMBS_DIR_NAME))
    thumb_path = os.path.realpath(os.path.join(thumbs_base, rel_path))

    if not thumb_path.startswith(thumbs_base + os.sep):
        return False

    try:
        os.makedirs(os.path.dirname(thumb_path), exist_ok=True)
        with Image.open(orig_path) as img:
            img = ImageOps.exif_transpose(img)
            img.thumbnail((600, 600), Image.Resampling.LANCZOS)
            if img.mode != 'RGB':
                img = img.convert('RGB')
            img.save(thumb_path, 'JPEG', quality=82, optimize=True)
        return True
    except Exception as e:
        print(f"Ошибка создания миниатюры для {rel_path}: {e}", flush=True)
        return False


def resolve_photo_path(raw_path):
    if not raw_path or not isinstance(raw_path, str) or '\x00' in raw_path or '..' in raw_path:
        return None, "Недопустимый путь к фотографии"

    segments = [segment for segment in re.split(r'[\\/]+', raw_path.strip()) if segment and segment != '.']
    if not segments or any(segment.startswith('.') for segment in segments):
        return None, "Недопустимый путь к фотографии"

    base_dir = os.path.realpath(PHOTOS_DIR)
    photo_path = os.path.realpath(os.path.join(base_dir, *segments))
    if not photo_path.startswith(base_dir + os.sep):
        return None, "Путь выходит за пределы каталога фотографий"
    if os.path.splitext(photo_path)[1].lower() not in ALLOWED_EXTENSIONS:
        return None, "Неподдерживаемый формат фотографии"
    if not os.path.isfile(photo_path):
        return None, "Фотография не найдена"

    return photo_path, '/'.join(segments)


def _rational_to_float(value):
    try:
        return float(value)
    except (TypeError, ValueError, ZeroDivisionError) as err:
        raise ValueError("Некорректные координаты в EXIF") from err


def _dms_to_degrees(values, reference, positive_ref, negative_ref):
    if not isinstance(values, (tuple, list)) or len(values) != 3:
        raise ValueError("Некорректные координаты в EXIF")

    degrees, minutes, seconds = (_rational_to_float(value) for value in values)
    if minutes >= 60 or seconds >= 60:
        raise ValueError("Некорректные координаты в EXIF")

    if isinstance(reference, bytes):
        reference = reference.decode('ascii', errors='ignore')
    reference = str(reference).upper()
    if reference not in (positive_ref, negative_ref):
        raise ValueError("Некорректное направление координат в EXIF")

    coordinate = degrees + minutes / 60 + seconds / 3600
    return -coordinate if reference == negative_ref else coordinate


def extract_gps_coordinates(photo_path):
    try:
        with Image.open(photo_path) as image:
            gps_info = image.getexif().get_ifd(34853)
    except (OSError, ValueError) as err:
        raise ValueError("Не удалось прочитать метаданные фотографии") from err

    if not gps_info or not all(tag in gps_info for tag in (1, 2, 3, 4)):
        return None

    latitude = _dms_to_degrees(gps_info[2], gps_info[1], 'N', 'S')
    longitude = _dms_to_degrees(gps_info[4], gps_info[3], 'E', 'W')
    if not -90 <= latitude <= 90 or not -180 <= longitude <= 180:
        raise ValueError("Координаты в EXIF находятся за допустимыми пределами")

    return latitude, longitude


def _location_cache_key(coordinates):
    return f"{coordinates[0]:.5f},{coordinates[1]:.5f}"


def _load_location_cache():
    global _location_cache
    if _location_cache is None:
        if os.path.exists(LOCATION_CACHE_PATH):
            with open(LOCATION_CACHE_PATH, 'r', encoding='utf-8') as cache_file:
                cached_data = json.load(cache_file)
            if not isinstance(cached_data, dict):
                raise ValueError("Файл кэша геокодирования имеет неверный формат")
            _location_cache = cached_data
        else:
            _location_cache = {}
    return _location_cache


def _save_location_cache(cache):
    cache_dir = os.path.dirname(LOCATION_CACHE_PATH)
    os.makedirs(cache_dir, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode='w',
        encoding='utf-8',
        dir=cache_dir,
        prefix='.location-cache-',
        suffix='.tmp',
        delete=False
    ) as cache_file:
        json.dump(cache, cache_file, ensure_ascii=False)
        cache_file.flush()
        os.fsync(cache_file.fileno())
        temporary_path = cache_file.name

    os.replace(temporary_path, LOCATION_CACHE_PATH)


def get_cached_location(coordinates):
    with _location_cache_lock:
        cache = _load_location_cache()
        key = _location_cache_key(coordinates)
        return key in cache, cache.get(key)


def _store_cached_location(key, location):
    with _location_cache_lock:
        cache = _load_location_cache()
        cache[key] = location
        _save_location_cache(cache)


def _normalize_reverse_geocode_result(data):
    if not isinstance(data, dict):
        raise ValueError("Геосервис вернул некорректный ответ")

    address = data.get('address') or {}
    if not isinstance(address, dict):
        raise ValueError("Геосервис вернул некорректный адрес")

    city = next(
        (
            address[key]
            for key in ('city', 'town', 'village', 'municipality', 'hamlet')
            if isinstance(address.get(key), str) and address[key]
        ),
        None
    )
    location = {
        'place': data.get('name') if isinstance(data.get('name'), str) else None,
        'city': city,
        'country': address.get('country') if isinstance(address.get('country'), str) else None
    }
    return location if any(location.values()) else None


def reverse_geocode(coordinates):
    global _last_geocoding_request
    cache_key = _location_cache_key(coordinates)

    with _geocoding_lock:
        cached, location = get_cached_location(coordinates)
        if cached:
            return location

        elapsed = time.monotonic() - _last_geocoding_request
        if elapsed < 1:
            time.sleep(1 - elapsed)

        params = urllib.parse.urlencode({
            'lat': coordinates[0],
            'lon': coordinates[1],
            'format': 'jsonv2',
            'addressdetails': 1,
            'zoom': 18,
            'accept-language': 'ru'
        })
        request = urllib.request.Request(
            f"{NOMINATIM_URL}?{params}",
            headers={
                'User-Agent': 'SimpleGallery/1.0 (self-hosted photo gallery)',
                'Accept-Language': 'ru'
            }
        )
        _last_geocoding_request = time.monotonic()
        with urllib.request.urlopen(request, timeout=15) as response:
            result = json.loads(response.read().decode('utf-8'))

        location = _normalize_reverse_geocode_result(result)
        _store_cached_location(cache_key, location)
        return location


class UploadHandler(BaseHTTPRequestHandler):
    def send_json(self, data, status=200):
        body = json.dumps(data, ensure_ascii=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_error(self, code, message=None, explain=None):
        msg = message
        if not msg:
            if hasattr(self, 'responses') and code in self.responses:
                msg = self.responses[code][0]
            else:
                msg = "Error"
        if explain:
            msg = f"{msg}: {explain}"
        self.send_json({"error": msg, "status": code}, status=code)

    def do_GET(self):
        try:
            parsed_url = urllib.parse.urlparse(self.path)
            clean_path = parsed_url.path.rstrip('/') or '/'

            if clean_path == '/auth-check':
                self.send_json({"ok": True}, status=200)
                return

            if clean_path == '/sort-preference':
                self.handle_get_sort_preference()
                return

            if clean_path == '/photo-location':
                self.handle_get_photo_location(parsed_url)
                return

            self.send_json({"error": "Method Not Allowed"}, status=405)
        except Exception as e:
            self.send_json({"error": f"Internal server error: {e}"}, status=500)

    def do_POST(self):
        try:
            parsed_url = urllib.parse.urlparse(self.path)
            clean_path = parsed_url.path.rstrip('/') or '/'

            if clean_path == '/create-album':
                self.handle_create_album()
                return

            if clean_path == '/rename-album':
                self.handle_rename_album()
                return

            if clean_path == '/delete-album':
                self.handle_delete_album()
                return

            if clean_path == '/upload':
                self.handle_upload(parsed_url)
                return

            if clean_path == '/delete':
                self.handle_delete()
                return

            if clean_path == '/photo-location':
                self.handle_photo_location()
                return

            if clean_path == '/sort-preference':
                self.handle_set_sort_preference()
                return

            if clean_path == '/rebuild-thumbs':
                self.handle_rebuild_thumbs()
                return

            self.send_json({"error": "Not Found"}, status=404)
        except Exception as e:
            self.send_json({"error": f"Internal server error: {e}"}, status=500)

    def handle_get_sort_preference(self):
        try:
            sort_mode = read_image_sort_mode()
        except (OSError, ValueError, json.JSONDecodeError) as err:
            print(f"Ошибка чтения настройки сортировки: {err}", flush=True)
            self.send_json({"error": "Не удалось загрузить настройку сортировки"}, status=500)
            return

        self.send_json({"ok": True, "sort": sort_mode}, status=200)

    def handle_set_sort_preference(self):
        try:
            content_length = int(self.headers.get('Content-Length', 0))
            if content_length <= 0 or content_length > 1024:
                raise ValueError("Недопустимый размер запроса")
            data = json.loads(self.rfile.read(content_length).decode('utf-8'))
        except (TypeError, ValueError, UnicodeDecodeError, json.JSONDecodeError) as err:
            self.send_json({"error": f"Неверный формат запроса: {err}"}, status=400)
            return

        sort_mode = data.get('sort') if isinstance(data, dict) else None
        if not isinstance(sort_mode, str) or sort_mode not in IMAGE_SORT_MODES:
            self.send_json({"error": "Недопустимый режим сортировки"}, status=400)
            return

        try:
            write_image_sort_mode(sort_mode)
        except OSError as err:
            print(f"Ошибка сохранения настройки сортировки: {err}", flush=True)
            self.send_json({"error": "Не удалось сохранить настройку сортировки"}, status=500)
            return

        self.send_json({"ok": True, "sort": sort_mode}, status=200)

    def handle_get_photo_location(self, parsed_url):
        query = urllib.parse.parse_qs(parsed_url.query)
        raw_path = query.get('path', [''])[0]
        photo_path, _ = resolve_photo_path(raw_path)
        if not photo_path:
            self.send_json({"error": "Фотография не найдена или путь недопустим"}, status=404)
            return

        try:
            coordinates = extract_gps_coordinates(photo_path)
            if coordinates is None:
                self.send_json({"ok": True, "has_gps": False, "location_cached": False, "location": None}, status=200)
                return

            cached, location = get_cached_location(coordinates)
            self.send_json({
                "ok": True,
                "has_gps": True,
                "location_cached": cached,
                "location": location if cached else None
            }, status=200)
        except (OSError, ValueError, json.JSONDecodeError) as err:
            print(f"Ошибка чтения места фотографии: {err}", flush=True)
            self.send_json({"error": "Не удалось прочитать данные о месте фотографии"}, status=500)

    def handle_photo_location(self):
        try:
            content_length = int(self.headers.get('Content-Length', 0))
            data = json.loads(self.rfile.read(content_length).decode('utf-8'))
        except (TypeError, ValueError, UnicodeDecodeError, json.JSONDecodeError) as err:
            self.send_json({"error": f"Неверный формат запроса: {err}"}, status=400)
            return

        photo_path, _ = resolve_photo_path(data.get('path') if isinstance(data, dict) else None)
        if not photo_path:
            self.send_json({"error": "Фотография не найдена или путь недопустим"}, status=404)
            return

        try:
            coordinates = extract_gps_coordinates(photo_path)
            if coordinates is None:
                self.send_json({"error": "В фотографии нет GPS-координат EXIF"}, status=422)
                return

            location = reverse_geocode(coordinates)
            if location is None:
                self.send_json({"error": "Для этих координат не найдено описание места"}, status=404)
                return

            self.send_json({"ok": True, "location": location}, status=200)
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as err:
            print(f"Ошибка запроса к Nominatim: {err}", flush=True)
            self.send_json({"error": "Не удалось связаться с геосервисом. Попробуйте позже."}, status=502)
        except (OSError, ValueError) as err:
            print(f"Ошибка определения места фотографии: {err}", flush=True)
            self.send_json({"error": "Не удалось определить место фотографии"}, status=500)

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

    def handle_rename_album(self):
        try:
            content_length = int(self.headers.get('Content-Length', 0))
            body = self.rfile.read(content_length)
            data = json.loads(body.decode('utf-8'))
        except Exception as e:
            self.send_json({"error": f"Неверный формат запроса: {e}"}, status=400)
            return

        old_path = data.get('old_path', '').strip()
        new_name_raw = data.get('new_name', '').strip()

        if not old_path:
            self.send_json({"error": "Путь к переименовываемому альбому обязателен"}, status=400)
            return

        if not new_name_raw:
            self.send_json({"error": "Новое название альбома не может быть пустым"}, status=400)
            return

        if '/' in new_name_raw or '\\' in new_name_raw or '..' in new_name_raw:
            self.send_json({"error": "Название альбома не должно содержать слеши или '..'"}, status=400)
            return

        clean_new_name = sanitize_album_segment(new_name_raw)
        if not clean_new_name:
            self.send_json({"error": "Некорректное название альбома. Разрешены кириллица, латиница, цифры, пробелы, дефисы и подчёркивания."}, status=400)
            return

        old_target_dir, _ = resolve_safe_subpath(old_path)
        if not old_target_dir:
            self.send_json({"error": "Недопустимый путь к альбому"}, status=400)
            return

        if not os.path.isdir(old_target_dir):
            self.send_json({"error": "Альбом не существует или не является папкой"}, status=400)
            return

        parent_dir = os.path.dirname(old_target_dir)
        base_dir = os.path.realpath(PHOTOS_DIR)
        new_target_dir = os.path.realpath(os.path.join(parent_dir, clean_new_name))

        if new_target_dir != base_dir and not new_target_dir.startswith(base_dir + os.sep):
            self.send_json({"error": "Новый путь выходит за пределы каталога фотографий"}, status=400)
            return

        if os.path.exists(new_target_dir):
            self.send_json({"error": "Альбом или файл с таким названием уже существует"}, status=400)
            return

        try:
            os.rename(old_target_dir, new_target_dir)
            new_rel_path = os.path.relpath(new_target_dir, base_dir).replace('\\', '/')

            # Синхронизация с папкой .thumbs
            clean_old_rel = os.path.relpath(old_target_dir, base_dir).replace('\\', '/')
            thumbs_base = os.path.realpath(os.path.join(base_dir, THUMBS_DIR_NAME))
            old_thumb_dir = os.path.realpath(os.path.join(thumbs_base, clean_old_rel))
            new_thumb_dir = os.path.realpath(os.path.join(thumbs_base, new_rel_path))

            if old_thumb_dir.startswith(thumbs_base + os.sep) and os.path.isdir(old_thumb_dir):
                os.makedirs(os.path.dirname(new_thumb_dir), exist_ok=True)
                os.rename(old_thumb_dir, new_thumb_dir)

            self.send_json({"ok": True, "new_path": new_rel_path}, status=200)
        except Exception as e:
            self.send_json({"error": f"Не удалось переименовать альбом: {e}"}, status=400)

    def handle_delete_album(self):
        try:
            content_length = int(self.headers.get('Content-Length', 0))
            body = self.rfile.read(content_length)
            data = json.loads(body.decode('utf-8'))
        except Exception as e:
            self.send_json({"error": f"Неверный формат запроса: {e}"}, status=400)
            return

        album_path = data.get('path', '').strip()
        target_dir, _ = resolve_safe_subpath(album_path)

        if not target_dir:
            self.send_json({"error": "Недопустимый путь к папке"}, status=400)
            return

        base_dir = os.path.realpath(PHOTOS_DIR)
        if target_dir == base_dir:
            self.send_json({"error": "Удаление корневой папки запрещено"}, status=400)
            return

        if not os.path.isdir(target_dir):
            self.send_json({"error": "Папка не найдена"}, status=400)
            return

        try:
            shutil.rmtree(target_dir)

            # Синхронизация с папкой .thumbs
            clean_album_rel = os.path.relpath(target_dir, base_dir).replace('\\', '/')
            thumbs_base = os.path.realpath(os.path.join(base_dir, THUMBS_DIR_NAME))
            thumb_album_dir = os.path.realpath(os.path.join(thumbs_base, clean_album_rel))

            if thumb_album_dir.startswith(thumbs_base + os.sep) and os.path.isdir(thumb_album_dir):
                shutil.rmtree(thumb_album_dir)

            self.send_json({"ok": True}, status=200)
        except Exception as e:
            self.send_json({"error": f"Не удалось удалить альбом: {e}"}, status=400)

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

            # Удаление миниатюры при наличии
            thumbs_base = os.path.realpath(os.path.join(base_dir, THUMBS_DIR_NAME))
            thumb_file = os.path.realpath(os.path.join(thumbs_base, clean_rel_path))
            if thumb_file.startswith(thumbs_base + os.sep) and os.path.isfile(thumb_file):
                try:
                    os.remove(thumb_file)
                except Exception as e:
                    print(f"Ошибка удаления миниатюры {thumb_file}: {e}", flush=True)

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

                    # Создание миниатюры
                    base_dir = os.path.realpath(PHOTOS_DIR)
                    rel_file_path = os.path.relpath(target_path, base_dir).replace('\\', '/')
                    create_thumbnail(rel_file_path)

                    uploaded.append(target_name)

            self.send_json({"ok": True, "uploaded": uploaded, "album": target_album}, status=200)
        except Exception as e:
            self.send_json({"error": f"Internal server error: {e}"}, status=400)

    def handle_rebuild_thumbs(self):
        base_dir = os.path.realpath(PHOTOS_DIR)
        thumbs_base = os.path.realpath(os.path.join(base_dir, THUMBS_DIR_NAME))
        created_count = 0

        try:
            for root, dirs, files in os.walk(base_dir):
                # Игнорируем .thumbs и любые скрытые папки
                dirs[:] = [d for d in dirs if d != THUMBS_DIR_NAME and not d.startswith('.')]
                for file in files:
                    if file.startswith('.'):
                        continue
                    _, ext = os.path.splitext(file)
                    if ext.lower() not in ALLOWED_EXTENSIONS:
                        continue
                    file_full_path = os.path.join(root, file)
                    rel_path = os.path.relpath(file_full_path, base_dir).replace('\\', '/')
                    thumb_path = os.path.join(thumbs_base, rel_path)

                    if not os.path.exists(thumb_path):
                        if create_thumbnail(rel_path):
                            created_count += 1

            self.send_json({"ok": True, "created": created_count}, status=200)
        except Exception as e:
            self.send_json({"error": f"Ошибка создания превью: {e}"}, status=500)

    def log_message(self, format, *args):
        print(f"[{self.log_date_time_string()}] {format % args}", flush=True)


def run():
    server_address = ('0.0.0.0', 8000)
    httpd = HTTPServer(server_address, UploadHandler)
    print(f"Uploader server running on http://0.0.0.0:8000 (saving to {PHOTOS_DIR})", flush=True)
    httpd.serve_forever()


if __name__ == '__main__':
    run()
