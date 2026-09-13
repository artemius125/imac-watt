#!/bin/bash
# Установка Watt.app на iMac (Mac OS X 10.6.8, bash 3.2). Запускать НА МАКЕ: mac/install.sh
# Обычно запускается с Linux скриптом scripts/deploy-mac.sh, который сначала копирует репозиторий.
#
#   1. проверяет MacPorts Python 3.12 (тот же, что у Mint.app — проект imac-superclient)
#   2. собирает обёртку Watt (C со встроенным Python, чтобы в Dock не было иконки Python)
#   3. копирует Watt.app в /Applications, включает автозапуск, запускает
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
export PATH=/opt/local/bin:/opt/local/sbin:$PATH
info() { printf '\033[36m==>\033[0m %s\n' "$*"; }
ok()   { printf '\033[32m  ✓\033[0m %s\n' "$*"; }
warn() { printf '\033[33m  !\033[0m %s\n' "$*"; }
die()  { printf '\033[31mОшибка:\033[0m %s\n' "$*" >&2; exit 1; }

info "1/3 инструменты"
[ -x /opt/local/bin/python3.12 ] || die "нет /opt/local/bin/python3.12 (MacPorts: port install python312)"
CC=""; for c in /opt/local/bin/clang-mp-11 /usr/bin/clang /usr/bin/gcc; do [ -x "$c" ] && { CC="$c"; break; }; done
[ -n "$CC" ] || die "нет компилятора (clang-mp-11 из MacPorts или Xcode)"
ok "python3.12, $CC"

info "2/3 обёртка Watt"
BIN="$HERE/Watt.app/Contents/MacOS/Watt"; mkdir -p "$(dirname "$BIN")"
PYCFG=/opt/local/bin/python3.12-config
if [ ! -x "$BIN" ] || [ "$HERE/launcher/main.c" -nt "$BIN" ] || ! file "$BIN" | grep -q Mach-O; then
  rm -f "$BIN"
  # shellcheck disable=SC2046
  "$CC" -O2 -o "$BIN" "$HERE/launcher/main.c" \
      $($PYCFG --cflags --embed | sed 's/-arch [a-z0-9_]*//g') $($PYCFG --ldflags --embed) || die "не собралась обёртка (mac/launcher/main.c)"
  ok "собрана: $(file "$BIN" | cut -d: -f2)"
else ok "уже собрана"; fi

info "3/3 Watt.app в /Applications"
APP=/Applications/Watt.app
for pid in $(ps ax -o pid,command | awk '/[W]att.app\/Contents\/MacOS\/Watt/{print $1}'); do kill "$pid" 2>/dev/null || true; done
sleep 1
rm -rf "$APP" 2>/dev/null || sudo rm -rf "$APP"
cp -R "$HERE/Watt.app" "$APP" 2>/dev/null || { sudo cp -R "$HERE/Watt.app" "$APP"; sudo chown -R "$(id -u):$(id -g)" "$APP"; }
rm -rf "$APP/Contents/Resources/__pycache__"; chmod +x "$APP/Contents/MacOS/Watt"; touch "$APP"
ok "скопирована в $APP"
LA=~/Library/LaunchAgents/ru.artem.watt.plist; mkdir -p ~/Library/LaunchAgents
cat > "$LA" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>ru.artem.watt</string>
  <key>ProgramArguments</key><array><string>$APP/Contents/MacOS/Watt</string></array>
  <key>RunAtLoad</key><true/>
</dict></plist>
PL
ok "автозапуск: $LA"
# Finder кеширует иконки — после замены значка попросить LaunchServices перечитать бандл
/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister -f "$APP" 2>/dev/null || true
open "$APP" && ok "запущена — ватты в строке меню"
echo; info "готово. Цена кВт·ч — в меню значка → Настройки…; журнал: ~/Library/Logs/Watt.log"
