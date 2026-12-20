import json
import os
import sqlite3
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DB = os.environ.get("DB_PATH", "/tmp/bots.db")
TOKEN = os.environ.get("CTL_TOKEN", "")
PORT = int(os.environ.get("PORT", "8000"))

db = sqlite3.connect(DB, check_same_thread=False)
db.execute("PRAGMA journal_mode=WAL")
db.execute("create table if not exists bots(id text primary key, last int, out text)")
db.execute("create table if not exists tasks(id integer primary key, bot text, cmd text, done int default 0)")
db.commit()
lock = threading.Lock()

PAGE = """<!doctype html><meta charset="utf-8"><title>ctl</title>
<style>body{font-family:monospace;background:#111;color:#ddd;padding:16px}input{width:420px}table{border-collapse:collapse;margin-top:12px}td,th{border:1px solid #333;padding:4px 8px;font-size:13px}</style>
<h3>ctl bots</h3>
<div><input id=t placeholder="X-Token"><button onclick="save()">load</button></div>
<table id=tb><thead><tr><th>id</th><th>last</th><th>out</th></tr></thead><tbody></tbody></table>
<script>
let T=localStorage.getItem('ctlt')||'';
document.getElementById('t').value=T;
function save(){T=document.getElementById('t').value.trim();localStorage.setItem('ctlt',T);load();}
function esc(s){return String(s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));}
async function load(){
  try{
    const r=await fetch('/bots',{headers:{'X-Token':T}});
    const j=await r.json();
    const tb=document.getElementById('tb').tBodies[0];
    if(!Array.isArray(j)){tb.innerHTML='<tr><td colspan=3>'+esc(JSON.stringify(j))+'</td></tr>';return;}
    tb.innerHTML=j.map(b=>'<tr><td>'+esc(b.id)+'</td><td>'+new Date(b.last*1000).toLocaleString()+'</td><td>'+esc(b.out||'')+'</td></tr>').join('');
  }catch(e){}
}
load();setInterval(load,10000);
</script>"""


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, obj):
        b = json.dumps(obj).encode() if obj is not None else b""
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        if b:
            self.wfile.write(b)

    def _authed(self):
        return (not TOKEN) or self.headers.get("X-Token", "") == TOKEN

    def do_GET(self):
        if self.path == "/healthz":
            return self._send(200, {"ok": True})
        if self.path in ("/", "/index.html"):
            b = PAGE.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)
            return
        if self.path == "/bots":
            if not self._authed():
                return self._send(403, {"err": "forbidden"})
            with lock:
                rows = db.execute("select id, last, substr(out,1,200) from bots order by last desc limit 200").fetchall()
            return self._send(200, [{"id": r[0], "last": r[1], "out": r[2]} for r in rows])
        return self._send(404, {"err": "nf"})

    def do_POST(self):
        if not self._authed():
            return self._send(403, {"err": "forbidden"})
        n = int(self.headers.get("Content-Length", 0))
        try:
            d = json.loads(self.rfile.read(n) or b"{}")
        except Exception:
            d = {}
        with lock:
            if self.path == "/poll":
                bid = str(d.get("id", ""))
                if not bid:
                    return self._send(400, {"err": "id"})
                db.execute("insert into bots(id,last,out) values(?,strftime('%s','now'),'') "
                           "on conflict(id) do update set last=excluded.last", (bid,))
                r = db.execute("select id,cmd from tasks where (bot=? or bot='*') and done=0 "
                               "order by id limit 1", (bid,)).fetchone()
                if r:
                    db.execute("update tasks set done=1 where id=?", (r[0],))
                    db.commit()
                    return self._send(200, {"cmd": r[1]})
                db.commit()
                return self._send(200, {})
            if self.path == "/result":
                bid = str(d.get("id", ""))
                db.execute("insert into bots(id,last,out) values(?,strftime('%s','now'),?) "
                           "on conflict(id) do update set last=excluded.last, out=excluded.out",
                           (bid, str(d.get("out", ""))[:65536]))
                db.commit()
                return self._send(200, {})
            if self.path == "/task":
                bid = str(d.get("bot", "*"))
                cmd = str(d.get("cmd", ""))
                if not cmd:
                    return self._send(400, {"err": "cmd"})
                cur = db.execute("insert into tasks(bot,cmd) values(?,?)", (bid, cmd))
                db.commit()
                return self._send(200, {"ok": True, "task": cur.lastrowid})
        return self._send(404, {"err": "nf"})


if __name__ == "__main__":
    print(f"ctl listening on 0.0.0.0:{PORT}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), H).serve_forever()
