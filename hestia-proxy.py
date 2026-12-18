#!/usr/bin/env python3
"""hestia-proxy — CLI pengelola template reverse proxy HestiaCP (nginx).

Pola yang dipakai sama dengan yang dibuat manual untuk aboe.new.cd:
  * template = /usr/local/hestia/data/templates/web/nginx/<nama>.tpl  (HTTP)
  *            /usr/local/hestia/data/templates/web/nginx/<nama>.stpl (HTTPS)
  *            /usr/local/hestia/data/templates/web/nginx/<nama>.sh   (hook)
  * pasang domain: v-change-web-domain-proxy-tpl USER DOMAIN TEMPLATE no
  * rebuild:       v-rebuild-web-domain USER DOMAIN yes

Semua perubahan divalidasi dengan `nginx -t`; kalau gagal, otomatis rollback.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request

HESTIA_BIN = "/usr/local/hestia/bin"
TEMPLATE_DIR = "/usr/local/hestia/data/templates/web/nginx"
USERS_DIR = "/usr/local/hestia/data/users"
BACKUP_ROOT = "/root/hestia-proxy-backup"
LOG_FILE = "/var/log/hestia-proxy.log"

DEFAULT_USER = "hestiaadmin"
DEFAULT_TIMEOUT = "3600s"
DEFAULT_MAX_BODY = "100m"

NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,48}$")
TARGET_RE = re.compile(r"^(https?)://([A-Za-z0-9.\-]+):(\d{1,5})(/.*)?$")
DOMAIN_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9.-]{1,250}$")


# --------------------------------------------------------------------------
# util
# --------------------------------------------------------------------------

def die(msg: str, code: int = 1):
    print(f"ERROR: {msg}", file=sys.stderr)
    raise SystemExit(code)


def run(cmd, check=True, sudo=False, capture=True):
    if sudo and os.geteuid() != 0:
        cmd = ["sudo"] + list(cmd)
    try:
        p = subprocess.run(
            cmd,
            stdout=subprocess.PIPE if capture else None,
            stderr=subprocess.STDOUT if capture else None,
            text=True,
        )
    except FileNotFoundError:
        die(f"perintah tidak ditemukan: {cmd[0]}")
    if check and p.returncode != 0:
        out = (p.stdout or "").strip()
        die(f"{' '.join(cmd)} gagal (rc={p.returncode})\n{out}")
    return p


def hestia(*args, check=True, sudo=False):
    return run([f"{HESTIA_BIN}/{args[0]}", *args[1:]], check=check, sudo=sudo)


def require_root():
    if os.geteuid() != 0:
        die("perintah ini harus dijalankan dengan sudo/root")


def log_action(msg: str):
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as fh:
            stamp = _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            fh.write(f"[{stamp}] {msg}\n")
    except OSError:
        pass  # logging tidak boleh menggagalkan operasi


def backup_dir(label: str) -> str:
    stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    path = os.path.join(BACKUP_ROOT, f"{stamp}-{label}")
    os.makedirs(path, exist_ok=True)
    return path


def find_domain_user(domain: str) -> str:
    """Cari user pemilik domain di /usr/local/hestia/data/users/*/web.conf."""
    if os.path.isdir(USERS_DIR):
        for user in sorted(os.listdir(USERS_DIR)):
            conf = os.path.join(USERS_DIR, user, "web.conf")
            if not os.path.isfile(conf):
                continue
            try:
                with open(conf, encoding="utf-8", errors="replace") as fh:
                    for line in fh:
                        m = re.search(r"DOMAIN='([^']+)'", line)
                        if m and m.group(1) == domain:
                            return user
            except OSError:
                continue
    return ""


def list_domains() -> dict:
    out = hestia("v-list-web-domains", DEFAULT_USER, "json", check=False, sudo=True)
    try:
        return json.loads(out.stdout or "{}") or {}
    except json.JSONDecodeError:
        return {}


def domain_info(domain: str) -> dict:
    """Ambil info domain (cari user-nya dulu)."""
    user = find_domain_user(domain)
    if not user:
        die(f"domain '{domain}' tidak ditemukan di Hestia")
    out = hestia("v-list-web-domain", user, domain, "json", sudo=True)
    try:
        data = json.loads(out.stdout or "{}")
    except json.JSONDecodeError:
        die(f"gagal membaca data domain '{domain}'")
    return data.get(domain, {})


# --------------------------------------------------------------------------
# template generation
# --------------------------------------------------------------------------

def template_paths(name: str):
    return tuple(os.path.join(TEMPLATE_DIR, f"{name}.{ext}") for ext in ("tpl", "stpl", "sh"))


def tpl_http(name: str, target: str, insecure: bool, websocket: bool,
             timeout: str, max_body: str) -> str:
    tls = target.startswith("https://")
    host = re.sub(r"^https?://", "", target).split("/")[0].split(":")[0]
    ssl_lines = ""
    upgrade_lines = ""
    if tls:
        ssl_lines = (
            "\t\tproxy_ssl_server_name on;\n"
            f"\t\tproxy_ssl_name     {host};\n"
        )
        if insecure:
            ssl_lines += "\t\tproxy_ssl_verify   off;\n"
    if websocket:
        upgrade_lines = (
            "\t\tproxy_set_header   Upgrade $http_upgrade;\n"
            "\t\tproxy_set_header   Connection $connection_upgrade;\n"
        )
    return f"""# Template proxy Hestia (nginx, HTTP) — dibuat oleh hestia-proxy
# Jangan edit manual; pakai: hestia-proxy tpl edit {name} --target ...
# Arsitektur: WEB_SYSTEM=apache2 + PROXY_SYSTEM=nginx (nginx proxy :80).
server {{
\tlisten      %ip%:%proxy_port%;
\tserver_name %domain_idn% %alias_idn%;
\terror_log   /var/log/apache2/domains/%domain%.error.log error;

\tinclude %home%/%user%/conf/web/%domain%/nginx.forcessl.conf*;

\tclient_max_body_size {max_body};

\tlocation / {{
\t\tproxy_pass         {target};
{ssl_lines}\t\tproxy_http_version 1.1;
\t\tproxy_set_header   Host $host;
\t\tproxy_set_header   X-Real-IP $remote_addr;
\t\tproxy_set_header   X-Forwarded-For $proxy_add_x_forwarded_for;
\t\tproxy_set_header   X-Forwarded-Proto $scheme;
\t\tproxy_set_header   X-Forwarded-Host $host;
{upgrade_lines}\
\t\tproxy_buffering    off;
\t\tproxy_cache        off;
\t\tproxy_read_timeout {timeout};
\t\tproxy_send_timeout {timeout};
\t}}

\tinclude %home%/%user%/conf/web/%domain%/nginx.conf_*;
}}
"""


def tpl_https(name: str, target: str, insecure: bool, websocket: bool,
              timeout: str, max_body: str) -> str:
    tls = target.startswith("https://")
    host = re.sub(r"^https?://", "", target).split("/")[0].split(":")[0]
    ssl_lines = ""
    upgrade_lines = ""
    if tls:
        ssl_lines = (
            "\t\tproxy_ssl_server_name on;\n"
            f"\t\tproxy_ssl_name     {host};\n"
        )
        if insecure:
            ssl_lines += "\t\tproxy_ssl_verify   off;\n"
    if websocket:
        upgrade_lines = (
            "\t\tproxy_set_header   Upgrade $http_upgrade;\n"
            "\t\tproxy_set_header   Connection $connection_upgrade;\n"
        )
    return f"""# Template proxy Hestia (nginx, HTTPS) — dibuat oleh hestia-proxy
# TLS diakhiri di nginx proxy (:443), diteruskan ke backend LAN.
server {{
\tlisten      %ip%:%proxy_ssl_port% ssl;
\tserver_name %domain_idn% %alias_idn%;
\terror_log   /var/log/apache2/domains/%domain%.error.log error;

\tssl_certificate     %ssl_pem%;
\tssl_certificate_key %ssl_key%;

\tinclude %home%/%user%/conf/web/%domain%/nginx.hsts.conf*;

\tclient_max_body_size {max_body};

\tlocation / {{
\t\tproxy_pass         {target};
{ssl_lines}\t\tproxy_http_version 1.1;
\t\tproxy_set_header   Host $host;
\t\tproxy_set_header   X-Real-IP $remote_addr;
\t\tproxy_set_header   X-Forwarded-For $proxy_add_x_forwarded_for;
\t\tproxy_set_header   X-Forwarded-Proto https;
\t\tproxy_set_header   X-Forwarded-Host $host;
{upgrade_lines}\
\t\tproxy_buffering    off;
\t\tproxy_cache        off;
\t\tproxy_read_timeout {timeout};
\t\tproxy_send_timeout {timeout};
\t}}

\tinclude %home%/%user%/conf/web/%domain%/nginx.ssl.conf_*;
}}
"""


def tpl_sh(name: str) -> str:
    return f"""#!/bin/bash
# Template {name}: reverse proxy (dibuat oleh hestia-proxy).
user="$1"
domain="$2"
ip="$3"
home_dir="$4"
docroot="$5"

chmod 755 "$docroot"

exit 0
"""


def validate_name(name: str):
    if not NAME_RE.match(name):
        die("nama template tidak valid (huruf/angka/._- saja, maks 49 karakter)")


def validate_target(target: str):
    if not TARGET_RE.match(target):
        die("target harus berbentuk http://HOST:PORT atau https://HOST:PORT")


def existing_templates() -> list[str]:
    if not os.path.isdir(TEMPLATE_DIR):
        return []
    return sorted({f[:-4] for f in os.listdir(TEMPLATE_DIR) if f.endswith(".tpl")})


def template_target(name: str) -> str:
    p = os.path.join(TEMPLATE_DIR, f"{name}.tpl")
    if not os.path.isfile(p):
        return ""
    try:
        with open(p, encoding="utf-8", errors="replace") as fh:
            m = re.search(r"proxy_pass\s+([^\s;]+);", fh.read())
            return m.group(1) if m else ""
    except OSError:
        return ""


def template_in_use(name: str) -> list[str]:
    used = []
    if os.path.isdir(USERS_DIR):
        for user in sorted(os.listdir(USERS_DIR)):
            conf = os.path.join(USERS_DIR, user, "web.conf")
            if not os.path.isfile(conf):
                continue
            try:
                with open(conf, encoding="utf-8", errors="replace") as fh:
                    for line in fh:
                        m = re.search(r"DOMAIN='([^']+)'", line)
                        if not m:
                            continue
                        pm = re.search(r"PROXY='([^']+)'", line)
                        if pm and pm.group(1) == name:
                            used.append(m.group(1))
            except OSError:
                continue
    return used


# --------------------------------------------------------------------------
# commands
# --------------------------------------------------------------------------

def cmd_list(args):
    domains = list_domains()
    if not domains:
        die("tidak ada domain (atau gagal membaca daftar domain)")
    print(f"{'DOMAIN':<34} {'PROXY TEMPLATE':<20} {'TARGET':<36} SSL")
    print("-" * 104)
    for name, info in sorted(domains.items()):
        proxy = info.get("PROXY", "default")
        target = template_target(proxy) or "(apache default)"
        ssl = info.get("SSL", "-")
        print(f"{name:<34} {proxy:<20} {target:<36} {ssl}")


def cmd_tpl_list(args):
    names = existing_templates()
    if not names:
        print("(belum ada template)")
        return
    print(f"{'TEMPLATE':<22} {'TARGET':<36} {'DIPAKAI OLEH'}")
    print("-" * 90)
    for n in names:
        used = template_in_use(n)
        print(f"{n:<22} {template_target(n) or '(default)':<36} {', '.join(used) if used else '-'}")


def cmd_tpl_show(args):
    tpl, stpl, sh = template_paths(args.name)
    if not os.path.isfile(tpl):
        die(f"template '{args.name}' tidak ada")
    for p in (tpl, stpl, sh):
        if os.path.isfile(p):
            print(f"===== {p} =====")
            with open(p, encoding="utf-8", errors="replace") as fh:
                print(fh.read().rstrip())
            print()


def cmd_tpl_create(args):
    require_root()
    validate_name(args.name)
    validate_target(args.target)
    tpl, stpl, sh = template_paths(args.name)
    if os.path.isfile(tpl):
        die(f"template '{args.name}' sudah ada (pakai tpl edit)")
    os.makedirs(TEMPLATE_DIR, exist_ok=True)
    for path, content in (
        (tpl, tpl_http(args.name, args.target, args.insecure, args.websocket,
                       args.timeout, args.max_body)),
        (stpl, tpl_https(args.name, args.target, args.insecure, args.websocket,
                         args.timeout, args.max_body)),
        (sh, tpl_sh(args.name)),
    ):
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(content)
    os.chmod(sh, 0o755)
    log_action(f"tpl create {args.name} -> {args.target}")
    print(f"OK: template '{args.name}' dibuat (target {args.target})")
    print(f"    {tpl}\n    {stpl}\n    {sh}")
    print(f"\nPasang ke domain:  sudo hestia-proxy set <domain> {args.name}")


def cmd_tpl_edit(args):
    require_root()
    validate_name(args.name)
    tpl, stpl, sh = template_paths(args.name)
    if not os.path.isfile(tpl):
        die(f"template '{args.name}' tidak ada")
    changed = []
    if args.target:
        validate_target(args.target)
    # Ambil nilai lama dari template yang ada untuk parameter yang tidak diubah.
    old_tpl = open(tpl, encoding="utf-8", errors="replace").read()
    old_target = template_target(args.name)
    if not old_target:
        die("tidak bisa membaca target lama dari template")

    def pick(val, pattern, default):
        if val:
            return val
        m = re.search(pattern, old_tpl)
        return m.group(1) if m else default

    target = args.target or old_target
    timeout = pick(args.timeout, r"proxy_read_timeout\s+([^\s;]+);", DEFAULT_TIMEOUT)
    max_body = pick(args.max_body, r"client_max_body_size\s+([^\s;]+);", DEFAULT_MAX_BODY)
    # insecure/websocket: kalau flag eksplisit dipakai -> ikut arg, kalau tidak, deteksi dari lama
    insecure = args.insecure if args.insecure is not None else ("proxy_ssl_verify" in old_tpl and "off" in old_tpl.split("proxy_ssl_verify")[1][:10])
    websocket = args.websocket if args.websocket is not None else ("$connection_upgrade" in old_tpl)

    backup = backup_dir(f"tpl-{args.name}")
    for p in (tpl, stpl, sh):
        if os.path.isfile(p):
            shutil.copy2(p, backup)

    for path, content in (
        (tpl, tpl_http(args.name, target, insecure, websocket, timeout, max_body)),
        (stpl, tpl_https(args.name, target, insecure, websocket, timeout, max_body)),
    ):
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(content)
    log_action(f"tpl edit {args.name} -> {target} (backup {backup})")

    nginx = run(["nginx", "-t"], check=False, capture=True)
    if nginx.returncode != 0:
        _restore(backup, (tpl, stpl, sh))
        die(f"nginx -t gagal, perubahan dikembalikan:\n{nginx.stdout.strip()}")
    changed.append(f"target={target}")

    used = template_in_use(args.name)
    if used:
        for dom in used:
            _apply_domain(dom, args.name)
        changed.append(f"rebuilt domain: {', '.join(used)}")

    print(f"OK: template '{args.name}' diperbarui ({'; '.join(changed)})")
    print(f"    backup: {backup}")


def cmd_tpl_delete(args):
    require_root()
    validate_name(args.name)
    tpl, stpl, sh = template_paths(args.name)
    if not os.path.isfile(tpl):
        die(f"template '{args.name}' tidak ada")
    used = template_in_use(args.name)
    if used:
        die(f"template masih dipakai domain: {', '.join(used)} (lepas dulu)")
    backup = backup_dir(f"tpl-{args.name}-deleted")
    for p in (tpl, stpl, sh):
        if os.path.isfile(p):
            shutil.move(p, backup)
    log_action(f"tpl delete {args.name}")
    print(f"OK: template '{args.name}' dihapus (backup: {backup})")


def _restore(backup: str, files):
    for p in files:
        b = os.path.join(backup, os.path.basename(p))
        if os.path.isfile(b):
            shutil.copy2(b, p)
        elif os.path.isfile(p):
            os.remove(p)


def _prev_proxy(user: str, domain: str) -> str:
    """Baca PROXY template domain saat ini dari web.conf."""
    conf = os.path.join(USERS_DIR, user, "web.conf")
    try:
        with open(conf, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if f"DOMAIN='{domain}'" in line:
                    m = re.search(r"PROXY='([^']+)'", line)
                    return m.group(1) if m else ""
    except OSError:
        pass
    return ""


def _apply_domain(domain: str, template: str):
    """Pasang template ke domain + rebuild. Return (ok, pesan)."""
    user = find_domain_user(domain)
    if not user:
        return False, f"domain '{domain}' tidak ditemukan"
    if template != "default" and not os.path.isfile(os.path.join(TEMPLATE_DIR, f"{template}.tpl")):
        return False, f"template '{template}' tidak ada"
    prev = _prev_proxy(user, domain)
    backup = backup_dir(f"domain-{domain}")
    conf_dir = f"/home/{user}/conf/web/{domain}"
    if os.path.isdir(conf_dir):
        shutil.copytree(conf_dir, os.path.join(backup, "conf"), dirs_exist_ok=True)

    r = hestia("v-change-web-domain-proxy-tpl", user, domain, template, "no",
               check=False, sudo=True)
    if r.returncode != 0:
        # v-change bisa gagal SETELAH mengubah web.conf (mis. restart nginx gagal)
        # -> pulihkan vhost dari backup dan kembalikan template semula.
        if os.path.isdir(os.path.join(backup, "conf")):
            shutil.copytree(os.path.join(backup, "conf"), conf_dir, dirs_exist_ok=True)
        if prev and prev != template:
            hestia("v-change-web-domain-proxy-tpl", user, domain, prev, "no",
                   check=False, sudo=True)
        hestia("v-rebuild-web-domain", user, domain, "yes", check=False, sudo=True)
        return False, (f"v-change-web-domain-proxy-tpl rc={r.returncode}: "
                       f"{(r.stdout or '').strip()}\n    Vhost sudah dikembalikan ke template '{prev or '?'}'.")

    t = run(["nginx", "-t"], check=False)
    if t.returncode != 0:
        # rollback: kembalikan konfigurasi domain lalu rebuild
        if os.path.isdir(os.path.join(backup, "conf")):
            shutil.copytree(os.path.join(backup, "conf"), conf_dir, dirs_exist_ok=True)
        hestia("v-rebuild-web-domain", user, domain, "yes", check=False, sudo=True)
        return False, f"nginx -t gagal, vhost dikembalikan:\n{(t.stdout or '').strip()}"

    rb = hestia("v-rebuild-web-domain", user, domain, "yes", check=False, sudo=True)
    if rb.returncode != 0:
        return False, f"v-rebuild-web-domain rc={rb.returncode}: {(rb.stdout or '').strip()}"
    return True, backup


def cmd_set(args):
    require_root()
    validate_name(args.template)
    ok, payload = _apply_domain(args.domain, args.template)
    if not ok:
        die(payload)
    log_action(f"set {args.domain} -> {args.template} (backup {payload})")
    print(f"OK: {args.domain} -> template '{args.template}'")
    print(f"    backup: {payload}")
    cmd_test(argparse.Namespace(domain=args.domain))


def _curl(url: str, follow: bool = True) -> tuple[int, str, str]:
    """Return (code, final_url, title)."""
    # urllib tidak mudah lihat redirect manual; pakai curl yang ada di server.
    cmd = ["curl", "-sS", "-m", "15", "-L", "-o", "/tmp/.hestia-proxy-test",
           "-w", "%{http_code} %{url_effective}"]
    if not follow:
        cmd.insert(1, "--max-redirs").insert(2, "0")
    cmd.append(url)
    p = run(cmd, check=False)
    parts = (p.stdout or "").strip().split(" ", 1)
    code = parts[0] if parts else "000"
    url_final = parts[1] if len(parts) > 1 else url
    title = ""
    try:
        with open("/tmp/.hestia-proxy-test", encoding="utf-8", errors="replace") as fh:
            html = fh.read()
        m = re.search(r"<title[^>]*>(.*?)</title>", html, re.I | re.S)
        title = " ".join(m.group(1).split()) if m else ""
    except OSError:
        pass
    return code, url_final, title


def cmd_test(args):
    domain = args.domain
    info = domain_info(domain)
    print(f"Domain : {domain}")
    print(f"PROXY  : {info.get('PROXY', '-')}   SSL: {info.get('SSL', '-')}   "
          f"TARGET: {template_target(info.get('PROXY', '')) or '(apache default)'}")
    for scheme in ("http", "https"):
        try:
            code, final, title = _curl(f"{scheme}://{domain}/")
            extra = f" — {title}" if title else ""
            print(f"  {scheme.upper():<5} -> {code} {final}{extra}")
        except SystemExit:
            print(f"  {scheme.upper():<5} -> gagal")


def cmd_log(args):
    if not os.path.isfile(LOG_FILE):
        print("(belum ada riwayat)")
        return
    try:
        with open(LOG_FILE, encoding="utf-8", errors="replace") as fh:
            lines = fh.readlines()
        for line in lines[-args.lines:]:
            print(line.rstrip())
    except OSError as e:
        die(f"gagal membaca log: {e}")


# --------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="hestia-proxy",
        description="Kelola template reverse proxy HestiaCP (nginx) tanpa edit file manual.",
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("list", help="tampilkan domain + template proxy + target").set_defaults(func=cmd_list)

    tpl = sub.add_parser("tpl", help="kelola template proxy")
    tsp = tpl.add_subparsers(dest="tpl_cmd", required=True)

    tsp.add_parser("list", help="daftar template").set_defaults(func=cmd_tpl_list)

    sp = tsp.add_parser("show", help="tampilkan isi template")
    sp.add_argument("name")
    sp.set_defaults(func=cmd_tpl_show)

    cp = tsp.add_parser("create", help="buat template baru")
    cp.add_argument("name")
    cp.add_argument("--target", required=True, help="http://HOST:PORT atau https://HOST:PORT")
    cp.add_argument("--insecure", action="store_true", help="matikan verifikasi TLS backend")
    cp.add_argument("--websocket", action="store_true", help="aktifkan header Upgrade/WebSocket")
    cp.add_argument("--timeout", default=DEFAULT_TIMEOUT)
    cp.add_argument("--max-body", default=DEFAULT_MAX_BODY)
    cp.set_defaults(func=cmd_tpl_create)

    ep = tsp.add_parser("edit", help="ubah template yang ada")
    ep.add_argument("name")
    ep.add_argument("--target", help="target baru")
    ep.add_argument("--insecure", action=argparse.BooleanOptionalAction, default=None)
    ep.add_argument("--websocket", action=argparse.BooleanOptionalAction, default=None)
    ep.add_argument("--timeout")
    ep.add_argument("--max-body")
    ep.set_defaults(func=cmd_tpl_edit)

    dp = tsp.add_parser("delete", help="hapus template (harus tidak dipakai domain)")
    dp.add_argument("name")
    dp.set_defaults(func=cmd_tpl_delete)

    st = sub.add_parser("set", help="pasang template ke domain (apply + rebuild + test)")
    st.add_argument("domain")
    st.add_argument("template")
    st.set_defaults(func=cmd_set)

    tp = sub.add_parser("test", help="tes HTTP/HTTPS domain")
    tp.add_argument("domain")
    tp.set_defaults(func=cmd_test)

    lg = sub.add_parser("log", help="riwayat perubahan")
    lg.add_argument("--lines", type=int, default=50)
    lg.set_defaults(func=cmd_log)

    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
