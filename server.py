#!/usr/bin/env python3
"""ClaimCheck local server with atomic JSON/CSV persistence."""
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from pathlib import Path
import csv, io, json, os, tempfile

ROOT = Path(__file__).resolve().parent
DATA = ROOT / 'data' / 'claims.json'
CSV = ROOT / 'data' / 'claims.csv'
FIELDS = ['id','claim','domain','language','claim_parts','first_party_source','evidence_chain',
          'contradictions','verdict','reason','checked_at','source_name','scope_note','archive_snapshot']
VALID_VERDICTS = {'属实','部分属实','误导','错误','无法证实'}

def write_atomic(path, text):
    # Use NamedTemporaryFile (high-level API) instead of mkstemp+os.fdopen: it
    # gives the same write-then-atomic-replace guarantee while avoiding direct
    # raw-fd calls (os.fdopen/os.write/os.close) that some hardened Python
    # sandboxes (seen during our v3 baseline re-verification) refuse to allow.
    tmp_f = tempfile.NamedTemporaryFile(mode='w', delete=False, dir=path.parent,
                                         prefix=path.name+'.', encoding='utf-8', newline='')
    tmp = tmp_f.name
    try:
        with tmp_f:
            tmp_f.write(text); tmp_f.flush()
            try:
                os.fsync(tmp_f.fileno())
            except (OSError, PermissionError):
                pass  # best-effort durability; some hardened sandboxes block fsync
        os.replace(tmp, path)
    except Exception:
        try: os.unlink(tmp)
        except OSError: pass
        raise

def csv_text(rows):
    out = io.StringIO(newline='')
    w = csv.DictWriter(out, fieldnames=FIELDS, extrasaction='ignore', lineterminator='\r\n')
    w.writeheader()
    for r in rows:
        w.writerow({k: json.dumps(r.get(k), ensure_ascii=False) if isinstance(r.get(k), (list,dict)) else r.get(k,'') for k in FIELDS})
    return out.getvalue()

class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs): super().__init__(*args, directory=str(ROOT), **kwargs)
    def do_POST(self):
        if self.path != '/api/claims':
            self.send_error(404); return
        try:
            n = int(self.headers.get('Content-Length','0'))
            if n < 2 or n > 2_000_000: raise ValueError('请求体大小无效')
            incoming = json.loads(self.rfile.read(n))
            if not isinstance(incoming, dict): raise ValueError('记录格式无效')
            required = ('id','claim','domain','language','verdict','reason','checked_at','evidence_chain','contradictions')
            if any(k not in incoming or incoming[k] is None or incoming[k] == '' for k in required if k not in ('evidence_chain','contradictions')): raise ValueError('缺少必填字段')
            if incoming['verdict'] not in VALID_VERDICTS: raise ValueError('结论值无效')
            if not isinstance(incoming['evidence_chain'],list) or not isinstance(incoming['contradictions'],list): raise ValueError('证据字段格式无效')
            for ev in incoming['evidence_chain']:
                if ev.get('url') and not ev['url'].startswith(('https://','http://')): raise ValueError('证据链接必须是HTTP(S)')
            rows=json.loads(DATA.read_text(encoding='utf-8'))
            if any(r.get('id') == incoming['id'] for r in rows): raise ValueError('记录ID已存在')
            rows.insert(0, incoming)
            write_atomic(DATA, json.dumps(rows, ensure_ascii=False, indent=2)+'\n')
            write_atomic(CSV, csv_text(rows))
            body=json.dumps({'ok':True,'count':len(rows)},ensure_ascii=False).encode()
            self.send_response(200); self.send_header('Content-Type','application/json; charset=utf-8'); self.send_header('Content-Length',str(len(body))); self.end_headers(); self.wfile.write(body)
        except (ValueError, json.JSONDecodeError) as e:
            body=json.dumps({'ok':False,'error':str(e)},ensure_ascii=False).encode(); self.send_response(400); self.send_header('Content-Type','application/json; charset=utf-8'); self.send_header('Content-Length',str(len(body))); self.end_headers(); self.wfile.write(body)
        except Exception as e:
            body=json.dumps({'ok':False,'error':'写入失败：'+str(e)},ensure_ascii=False).encode(); self.send_response(500); self.send_header('Content-Type','application/json; charset=utf-8'); self.send_header('Content-Length',str(len(body))); self.end_headers(); self.wfile.write(body)

if __name__ == '__main__':
    os.chdir(ROOT)
    print('事实核查台: http://127.0.0.1:8000')
    ThreadingHTTPServer(('0.0.0.0',8000),Handler).serve_forever()
