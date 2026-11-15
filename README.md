# Simple Gallery

Лёгкая автономная фотогалерея на Docker (Nginx + Python/Pillow) с разделением на публичный просмотр и защищённый паролем режим редактирования.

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

## Полное удаление фотогалереи с сервера

> **Внимание:** команда полностью удалит контейнеры, собранный образ и папку `~/simple-site` вместе со всеми фотографиями.

```bash
[ -f "$HOME/simple-site/docker-compose.yml" ] && docker compose -f "$HOME/simple-site/docker-compose.yml" down --rmi local -v || true; rm -rf "$HOME/simple-site"
```
