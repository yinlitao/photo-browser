#!/bin/bash
# Makes version.json for a release. Usage: ./make-release.sh "What changed"
cd "$(dirname "$0")" || exit 1
python3 - "$1" <<'PY'
import hashlib,json,re,sys
v=re.search(r'^VERSION = "(\d+\.\d+\.\d+)"',open("photo_browser.py").read(),re.M).group(1)
names=["photo_browser.py","index.html","Photo Browser.command","README.txt"]
json.dump({"version":v,"notes":sys.argv[1],"files":{n:hashlib.sha256(open(n,"rb").read()).hexdigest() for n in names}},open("version.json","w"),indent=2)
print("version.json is ready for",v)
PY
