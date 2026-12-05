# Simple Gallery

Лёгкая автономная фотогалерея на Docker (Nginx + Python/Pillow) с разделением на публичный просмотр и защищённый паролем режим редактирования.

## Сборка стилей интерфейса

Tailwind CSS собирается локально, а готовый файл `html/styles.css` раздаётся Nginx:

```bash
npm install
npm run build:css
```

Пересобирайте стили после изменения классов Tailwind в `html/index.html`.

## Быстрое развёртывание на новом сервере (случайный пароль)

```bash
curl -fsSL https://raw.githubusercontent.com/shacshin-del/simple-gallery/main/install.sh | bash
```

## Развёртывание со своим логином и паролем

```bash
GALLERY_USER="admin" GALLERY_PASS="МойСложныйПароль" bash -c "$(curl -fsSL https://raw.githubusercontent.com/shacshin-del/simple-gallery/main/install.sh)"
```

## Сброс или смена пароля на работающем сервере

```bash
cd ~/simple-site && openssl passwd -apr1 | sed 's/^/admin:/' > .htpasswd && docker compose restart web
```

## Определение места съёмки

При открытии фото в полном размере галерея автоматически ищет место по GPS из EXIF и показывает результат под кнопкой-меткой. Кнопкой можно запросить место вручную; в режиме редактирования также доступна кнопка на карточке фотографии. В Nominatim отправляются только координаты открытого фото; результат (если он есть в OpenStreetMap) сохраняется в закрытом кэше. Остальные фотографии не геокодируются, сами изображения и другие EXIF-данные геосервису не отправляются.

Публичный Nominatim ограничивает приложение одним запросом в секунду. Галерея соблюдает этот лимит, кэширует ответы и указывает OpenStreetMap как источник. Нужна сеть с VPS до геосервиса. Для совместимого сервиса можно задать `NOMINATIM_URL` в окружении Docker Compose.

Наличие города, страны или названия объекта зависит от GPS-данных фотографии и картографических данных OpenStreetMap. Если в EXIF нет координат или объект не нанесён на карту, место не будет показано.

Геоданные: [© OpenStreetMap contributors](https://www.openstreetmap.org/copyright).

## Полное удаление фотогалереи с сервера

> **Внимание:** команда полностью удалит контейнеры, собранный образ и папку `~/simple-site` вместе со всеми фотографиями.

```bash
[ -f "$HOME/simple-site/docker-compose.yml" ] && docker compose -f "$HOME/simple-site/docker-compose.yml" down --rmi local -v || true; rm -rf "$HOME/simple-site"
```
