# Simple Gallery

Лёгкая автономная фотогалерея на Docker (Nginx + Python/Pillow) с разделением на публичный просмотр и защищённый паролем режим редактирования.

## Быстрое развёртывание на новом сервере (случайный пароль)

```bash
curl -fsSL https://raw.githubusercontent.com/shacshin-del/simple-gallery.git/main/install.sh | bash
```

## Развёртывание со своим логином и паролем

```bash
GALLERY_USER="admin" GALLERY_PASS="МойСложныйПароль" bash -c "$(curl -fsSL https://raw.githubusercontent.com/shacshin-del/simple-gallery.git/main/install.sh)"
```

## Сброс или смена пароля на работающем сервере

```bash
cd ~/simple-site && openssl passwd -apr1 | sed 's/^/admin:/' > .htpasswd && docker compose restart web
```
