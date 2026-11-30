#!/usr/bin/env bash
# Focused real-nginx regression. Probe values are public markers, never staff keys.
set -euo pipefail
deploy=$(cd "$(dirname "$0")/.." && pwd)
runtime=$(mktemp -d)
prefix="proxy-headers-$(date +%s)-$$"
cleanup() {
    code=$?; trap - EXIT; set +e
    docker rm -f "$prefix-nginx" "$prefix-upstream" >/dev/null 2>&1
    docker network rm "$prefix" >/dev/null 2>&1
    # Only explicitly named files in this command's private temporary directory.
    rm -f -- "$runtime/upstream.py"
    rmdir -- "$runtime"
    exit "$code"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
cat > "$runtime/upstream.py" <<'PY'
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
class Probe(BaseHTTPRequestHandler):
    def do_GET(self):
        body=json.dumps({'authorization_present':'Authorization' in self.headers}).encode()
        self.send_response(200); self.send_header('Content-Length',str(len(body))); self.end_headers(); self.wfile.write(body)
    def log_message(self, *args):
        pass
threading.Thread(target=ThreadingHTTPServer(('0.0.0.0',8000),Probe).serve_forever,daemon=True).start()
ThreadingHTTPServer(('0.0.0.0',9100),Probe).serve_forever()
PY
docker network create "$prefix" >/dev/null
docker run --rm -d --name "$prefix-upstream" --network "$prefix" --network-alias api --network-alias mock_ocr \
    -v "$runtime/upstream.py:/probe.py:ro" python:3.13-slim python /probe.py >/dev/null
docker run --rm -d --name "$prefix-nginx" --network "$prefix" -p 127.0.0.1:0:80 \
    -v "$deploy/nginx.conf:/etc/nginx/conf.d/default.conf:ro" nginx:1.27-alpine >/dev/null
base="http://$(docker port "$prefix-nginx" 80/tcp)"
python3 - "$base" <<'PY'
import json,sys,time
from urllib.request import Request,urlopen
base=sys.argv[1]
def request(path):
    with urlopen(Request(base+path,headers={'Authorization':'Bearer public-header-probe'}),timeout=3) as response:
        return json.load(response)['authorization_present']
deadline=time.monotonic()+15
while True:
    try:
        api=request('/api/probe'); ocr=request('/ocr/probe'); break
    except OSError:
        if time.monotonic()>=deadline: raise
        time.sleep(.1)
result=dict(api_authorization_forwarded=api,ocr_authorization_removed=not ocr)
print(json.dumps(result))
assert api and not ocr, 'Staff credentials crossed the OCR proxy boundary'
PY
