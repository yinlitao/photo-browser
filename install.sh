#!/bin/bash
# Installs Photo Browser for the current Mac user. No password needed.
set -euo pipefail
main() {
  local url="${PB_UPDATE_URL:-https://raw.githubusercontent.com/yinlitao/photo-browser/main/}"
  local app="$HOME/Library/Application Support/Photo Browser" tmp f p arch sum ok=""
  if [ "$(uname)" != Darwin ] && [ -z "${PB_TEST:-}" ]; then echo "Photo Browser runs on a Mac only for now."; exit 1; fi
  echo "Installing Photo Browser..."
  mkdir -p "$app" "$HOME/Desktop"
  tmp="$(mktemp -d)"; trap 'rm -rf "'"$tmp"'"' EXIT
  for f in photo_browser.py index.html "Photo Browser.command" README.txt; do
    curl -fsSL "$url${f// /%20}" -o "$tmp/$f"
  done
  cp "$tmp/photo_browser.py" "$tmp/index.html" "$tmp/Photo Browser.command" "$tmp/README.txt" "$app/"
  chmod +x "$app/Photo Browser.command"

  # Use a Python that already works, or add a private copy only this app uses.
  for p in "$app/python/bin/python3" /opt/homebrew/bin/python3 /usr/local/bin/python3 \
           /Library/Frameworks/Python.framework/Versions/Current/bin/python3 \
           /Library/Developer/CommandLineTools/usr/bin/python3; do
    if [ -x "$p" ] && "$p" -c 'import sys; sys.exit(sys.version_info < (3, 8))' </dev/null >/dev/null 2>&1; then ok=1; break; fi
  done
  if [ -z "$ok" ]; then
    case "$(uname -m)" in
      arm64) arch=aarch64; sum=52721745b0fa3196e4d0381fa5c06dda1d54343b90d49d90c3bba52d1171bd98 ;;
      *)     arch=x86_64;  sum=7c33b153a69c6255e6f2659cf39738f316b03969d6230d7bc47c73b7fde9a0d4 ;;
    esac
    echo "Getting Python, which Photo Browser needs. This can take a minute."
    curl -fL --progress-bar -o "$tmp/python.tar.gz" \
      "https://github.com/astral-sh/python-build-standalone/releases/download/20251014/cpython-3.13.9%2B20251014-$arch-apple-darwin-install_only_stripped.tar.gz"
    echo "$sum  $tmp/python.tar.gz" | shasum -a 256 -c - >/dev/null || { echo "The Python download was damaged. Please run this again."; exit 1; }
    tar -xzf "$tmp/python.tar.gz" -C "$app"
  fi

  printf '#!/bin/bash\nexec "%s/Photo Browser.command"\n' "$app" > "$HOME/Desktop/Photo Browser.command"
  chmod +x "$HOME/Desktop/Photo Browser.command"
  echo
  echo "Done. Double-click \"Photo Browser\" on your Desktop to start it."
  echo "It finds the shared photos in your iCloud Drive by itself."
}
main "$@"
