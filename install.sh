#!/usr/bin/env bash
set -euo pipefail

REPO_URL="${REPO_URL:-https://github.com/ВАШ_ЛОГИН_GITHUB/simple-gallery.git}"
INSTALL_DIR="${INSTALL_DIR:-$HOME/simple-site}"
RESET_PASS="${RESET_PASS:-0}"
GALLERY_USER="${GALLERY_USER:-admin}"

SUDO=""
if [ "$(id -u)" -ne 0 ]; then
    if command -v sudo >/dev/null 2>&1; then
        SUDO="sudo"
    else
        echo "Ошибка: требуются права суперпользователя для установки пакетов." >&2
        exit 1
    fi
fi

# Проверка и установка базовых утилит
MISSING_PKGS=()
for pkg in git curl openssl; do
    if ! command -v "$pkg" >/dev/null 2>&1; then
        MISSING_PKGS+=("$pkg")
    fi
done

if [ ${#MISSING_PKGS[@]} -gt 0 ]; then
    echo "Установка недостающих пакетов: ${MISSING_PKGS[*]}..."
    $SUDO apt-get update
    $SUDO apt-get install -y "${MISSING_PKGS[@]}"
fi

# Проверка Docker и Docker Compose
if ! command -v docker >/dev/null 2>&1 || ! docker compose version >/dev/null 2>&1; then
    echo "Docker или плагин Docker Compose не найдены. Установка Docker..."
    curl -fsSL https://get.docker.com | $SUDO sh
    $SUDO systemctl enable --now docker
fi

# Клонирование или обновление репозитория
if [ -d "$INSTALL_DIR/.git" ]; then
    echo "Репозиторий уже существует в $INSTALL_DIR. Обновление..."
    git -C "$INSTALL_DIR" pull --ff-only
else
    echo "Клонирование репозитория $REPO_URL в $INSTALL_DIR..."
    git clone "$REPO_URL" "$INSTALL_DIR"
fi

# Создание каталога photos с правами 755
mkdir -p "$INSTALL_DIR/html/photos"
chmod 755 "$INSTALL_DIR/html/photos"

# Генерация .htpasswd при отсутствии или при RESET_PASS=1
PASSWORD_GENERATED=0
if [ ! -f "$INSTALL_DIR/.htpasswd" ] || [ "$RESET_PASS" = "1" ]; then
    if [ -z "${GALLERY_PASS:-}" ]; then
        GALLERY_PASS="$(openssl rand -base64 16 | tr -dc 'a-zA-Z0-9' | head -c 12)"
        PASSWORD_GENERATED=1
    fi
    printf "%s:%s\n" "$GALLERY_USER" "$(openssl passwd -apr1 "$GALLERY_PASS")" > "$INSTALL_DIR/.htpasswd"
    chmod 644 "$INSTALL_DIR/.htpasswd"
fi

# Сборка и запуск контейнеров
cd "$INSTALL_DIR"
docker compose up -d --build --force-recreate

# Получение внешнего IP и вывод информации
SERVER_IP="$(curl -4 -s ifconfig.me || true)"
[ -z "$SERVER_IP" ] && SERVER_IP="<SERVER_IP>"

echo ""
echo "========================================="
echo " Фотогалерея успешно развёрнута!"
echo " Ссылка: http://${SERVER_IP}/"
if [ "$PASSWORD_GENERATED" -eq 1 ]; then
    echo ""
    echo " Учётные данные для «Режима редактирования»:"
    echo " Логин:  $GALLERY_USER"
    echo " Пароль: $GALLERY_PASS"
fi
echo "========================================="
