# Simple Gallery

Лёгкая автономная фотогалерея на Docker (Nginx + Python/Pillow) с разделением на публичный просмотр и защищённый паролем режим редактирования.

## Полное удаление фотогалереи с сервера

> **Внимание:** команда полностью удалит контейнеры, собранный образ и папку `~/simple-site` вместе со всеми фотографиями.

```bash
[ -f "$HOME/simple-site/docker-compose.yml" ] && docker compose -f "$HOME/simple-site/docker-compose.yml" down --rmi local -v || true; rm -rf "$HOME/simple-site"
```
