#!/bin/bash
cd "$(dirname "$0")" || exit 1
shopt -s nullglob
# An update that fails to start twice is undone. Once can just be a window closed early.
if [ -f update-pending ] && [ -f previous/photo_browser.py ]; then
  if [ -f update-tried ]; then
    echo "The last update did not start. Going back to the previous version."
    rm -f update-tried
    mv -f update-pending update-skipped
    cp -p previous/photo_browser.py previous/index.html .
  else
    touch update-tried
  fi
fi
# Use the first Python 3.8+ that really runs. Apple's /usr/bin/python3 comes last,
# because it stops at the Xcode license when that has not been accepted.
works() { [ -x "$1" ] && "$1" -c 'import sys; sys.exit(sys.version_info < (3, 8))' </dev/null >/dev/null 2>&1; }
PY=""
for p in ./python/bin/python3 \
  /opt/homebrew/bin/python3 /usr/local/bin/python3 \
  /Library/Frameworks/Python.framework/Versions/*/bin/python3 \
  "$HOME"/{opt/,}{anaconda3,miniconda3,miniforge3}/bin/python3 /opt/{anaconda3,miniconda3}/bin/python3 \
  /opt/homebrew/Caskroom/{miniconda,miniforge,anaconda}/base/bin/python3 "$HOME"/.pyenv/versions/*/bin/python3 \
  /Library/Developer/CommandLineTools/usr/bin/python3 \
  /Applications/Xcode*.app/Contents/Developer/usr/bin/python3 \
  /usr/bin/python3; do
  if works "$p"; then PY="$p"; break; fi
done
if [ -z "$PY" ]; then
  echo "Photo Browser needs Python 3, and no working copy was found on this Mac."
  echo "Run the install line again, or get Python from https://www.python.org/downloads/"
  exit 1
fi
echo "Using $PY"
exec "$PY" photo_browser.py "$@"
