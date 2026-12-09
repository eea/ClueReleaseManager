#!/usr/bin/env bash
# Golden master for the eggrepo migration: record what an image serves and
# writes, so two images can be diffed.
#
#   capture.sh IMAGE DATA_DIR OUT_DIR [extra cluerelmgr-server args...]
#
# DATA_DIR holds a copy of production: cluerelmgr.db and files/. It is never
# modified; every run works on throwaway copies.
#   diff -r OUT_old OUT_new
#
# Compared: status line, every response header except Date/Server (Expires
# masked), body, DB dump, files, server log. Expected differences between
# 2.3 and 3.x:
# - log: version in the startup line, traceback frames (python 2 vs 3)
# - an upload named ../../../evil.tar.gz lands in the distro's directory,
#   not in the volume root (fixed path traversal)
# - the bug fixes listed in HISTORY.txt: /simple/<id>/ pages, the distro
#   pages that failed, directories no longer listed, the new-package
#   upload, the custom index page, updateuser's role row
set -euo pipefail

IMAGE=$1 DATA=$(realpath "$2") OUT=$3; shift 3
PORT=19090   # fixed: url_root (host:port) ends up in the HTML
BASE=http://localhost:$PORT
mkdir -p "$OUT"
OUT=$(realpath "$OUT")
WORK=$(mktemp -d)
CID=

cleanup() { [ -n "$CID" ] && docker rm -f "$CID" >/dev/null 2>&1; docker run --rm -v "$WORK:/w" --entrypoint rm "$IMAGE" -rf /w/r /w/w >/dev/null 2>&1; rm -rf "$WORK"; }
trap cleanup EXIT

start() {  # start IMAGE on a fresh copy of DATA in $WORK/$1
  cp -a "$DATA" "$WORK/$1"
  docker run --rm -v "$WORK/$1:/x" --entrypoint chown "$IMAGE" -R 500:500 /x
  CID=$(docker run -d -p $PORT:9090 -v "$WORK/$1:/var/local/eggrepo" "$IMAGE" \
        cluerelmgr-server -p 9090 -b /var/local/eggrepo/files "$@")
  for _ in $(seq 60); do curl -sf -o /dev/null $BASE/favicon.ico && return; sleep 1; done
  docker logs "$CID"; exit 1
}
stop() {  # save the server log (client IP masked), then remove the container
  docker logs "$CID" 2>&1 | sed -E 's/[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+ --/IP --/' > "$OUT/log-$1.txt"
  docker rm -f "$CID" >/dev/null; CID=
}

get() {  # get PATH [curl args...] -> status, headers, body
  local path=$1; shift
  echo "=== GET $path $*"
  : > "$WORK/hdr"; : > "$WORK/body"
  curl -s -o "$WORK/body" -D "$WORK/hdr" "$@" "$BASE$path" || echo "curl failed: $?"
  head -1 "$WORK/hdr" | tr -d '\r'
  # all headers; Date/Expires values change per run, Server names the python
  tail -n +2 "$WORK/hdr" | tr -d '\r' | grep -v '^$' | grep -v -i -E '^(date|server):' |
    sed -E 's/^(Expires): .*/\1: <T>/I' | sort || true
  if [[ " $* " == *" -I "* ]]; then :   # HEAD: curl -o gets the headers again
  elif [[ $path == */f/* ]]; then sha256sum < "$WORK/body"; else cat "$WORK/body"; echo; fi
}

dump() {  # DB schema+rows (timestamps masked) and files tree
  sqlite3 "$WORK/$1/cluerelmgr.db" .dump | sed -E 's/[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9:.]+/<TS>/g'
  (cd "$WORK/$1" && find . -type f ! -name cluerelmgr.db | sort | xargs -r -d '\n' sha256sum)
}

# ---- reads, on an untouched copy ----
start r "$@"
DB="$WORK/r/cluerelmgr.db"
mapfile -t IDS < <(sqlite3 "$DB" 'select distro_id from distros order by distro_id')
{
  for p in / '/?page_num=2' /simple /simple/ '/search?s=eea' '/search?s=<script>x</script>' \
           /nope/ /d/nope/ /favicon.ico /static/cluerelmgr.css /login /logout; do get "$p"; done
  for p in / /simple/ /d/bise.content/ /static/cluerelmgr.css /nope/; do get "$p" -I; done
  for m in PUT DELETE OPTIONS PATCH; do get / -X $m; done
  etag=$(curl -s $BASE/static/cluerelmgr.css | md5sum | cut -c1-32)
  get /static/cluerelmgr.css -H "If-None-Match: \"$etag\""
  get /static/cluerelmgr.css -H "If-None-Match: $etag"
  for id in "${IDS[@]}"; do
    get "/simple/$id/"; get "/d/$id/"; get "/$id/"; get "/$id/" -H 'Accept: text/html'
  done
  for id in "${IDS[@]}"; do   # first file of every distro that has files
    f=$(ls "$WORK/r/files/${id:0:1}/$id" 2>/dev/null | head -1 || true)
    [ -n "$f" ] && get "/d/$id/f/$f"
  done
  sqlite3 "$DB" 'select distinct distro_id, indexname from index_items' |
    while IFS='|' read -r id ix; do get "/d/$id/i/$ix"; done
} > "$OUT/reads.txt"
stop r

# ---- writes, on another copy ----
start w "$@"
printf 'golden' > "$WORK/golden_test-0.1.tar.gz"
adm() { echo "=== admin $*"; docker exec -u 500 -w /var/local/eggrepo "$CID" cluerelmgr-admin "$@" 2>&1; }
post() { echo "=== POST $*"; (cd "$WORK" && curl -s -w ' [%{http_code}]\n' "$@" $BASE/) || true; }
{
  post -F :action=submit -F name=golden_test -F version=0.1 -F summary=s -F keywords='a b' \
       -F description='Title
=====

*rst*'
  post -F :action=file_upload -F name=golden_test -F version=0.1 -F content=@golden_test-0.1.tar.gz
  post -F :action=file_upload -F name=golden-new -F version=0.1 -F content=@golden_test-0.1.tar.gz
  post -F :action=file_upload -F name=golden_test -F version=0.1 -F 'content=@golden_test-0.1.tar.gz;filename=../../../evil.tar.gz'
  post -F :action=nope
  adm updateuser gu pw gu@x manager golden_test:reader
  adm updategroup gg reader
  adm updateusersgroups gu gg common
  adm addindexentry golden_test gi golden_test 0.1
  adm delindexentry golden_test gi golden_test
  adm addindexentry golden_test gi golden_test 0.1
  adm nope
  get /d/golden_test/
  get /d/golden_test/i/gi
} | sed "s/$(date +%Y-%m-%d)/<TODAY>/g" |
  # these log a python set: order varies per process on py3 (rows are in the dump)
  grep -v -E '^INFO:clue.relmgr:(original|new): ' > "$OUT/writes.txt"
stop w
dump w > "$OUT/after-writes.txt"
