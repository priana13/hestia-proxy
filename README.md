# hestia-proxy

CLI Python untuk mengelola template reverse proxy HestiaCP (nginx) tanpa edit file manual.

Pola yang dipakai sama dengan template manual `aboe-hermes`:

- template HTTP  → `/usr/local/hestia/data/templates/web/nginx/<nama>.tpl`
- template HTTPS → `/usr/local/hestia/data/templates/web/nginx/<nama>.stpl`
- hook           → `/usr/local/hestia/data/templates/web/nginx/<nama>.sh`
- pasang domain  → `v-change-web-domain-proxy-tpl <user> <domain> <template> no`
- rebuild        → `v-rebuild-web-domain <user> <domain> yes`

## Instalasi

### 1. Ambil project (pilih salah satu)

**a. Clone dari GitHub**

```bash
git clone <url-repo> hestia-proxy
cd hestia-proxy
```

**b. Tanpa git — unduh langsung** (jika repo public):

```bash
curl -fsSL -o hestia-proxy.py <raw-url>/hestia-proxy.py
```

**c. Dari server lain via SCP** (jika repo masih privat):

```bash
scp -r hestia-proxy/ user@server-hestia:/tmp/hestia-proxy
```

### 2. Install (di server HestiaCP, sebagai root)

```bash
cd hestia-proxy
sudo ./install.sh          # otomatis copy ke /usr/local/bin + chmod 755 + cek compile
```

Atau manual:

```bash
sudo mkdir -p /root/hestia-proxy-backup
sudo touch /var/log/hestia-proxy.log
sudo chmod 640 /var/log/hestia-proxy.log
sudo install -m 755 hestia-proxy.py /usr/local/bin/hestia-proxy
```

Untuk update ke versi baru: cukup `git pull` lalu `sudo ./install.sh` lagi (versi lama
di-backup otomatis ke `/usr/local/bin/hestia-proxy.bak.*`).

## Penggunaan

```bash
# daftar domain: domain, template proxy, target, SSL
sudo hestia-proxy list

# daftar template
sudo hestia-proxy tpl list
sudo hestia-proxy tpl show aboe-hermes

# buat template baru
sudo hestia-proxy tpl create toko \
  --target http://192.168.95.120:8080 \
  --websocket

# ubah template (target/opsi). Domain pemakai otomatis di-rebuild.
sudo hestia-proxy tpl edit toko --target https://192.168.31.21:8443 --insecure

# hapus template (ditolak bila masih dipakai domain)
sudo hestia-proxy tpl delete toko

# pasang template ke domain:
# validasi -> backup -> apply -> nginx -t -> rebuild -> tes HTTP/HTTPS
sudo hestia-proxy set aboe.new.cd aboe-hermes

# tes cepat domain
sudo hestia-proxy test aboe.new.cd

# riwayat perubahan
sudo hestia-proxy log --lines 50
```

### Opsi `tpl create` / `tpl edit`

| Opsi | Default | Keterangan |
|---|---|---|
| `--target URL` | (wajib saat create) | `http://HOST:PORT` atau `https://HOST:PORT` |
| `--insecure` | off | matikan verifikasi sertifikat TLS backend (untuk cert self-signed) |
| `--websocket` | off | tambah header `Upgrade` / `Connection` WebSocket |
| `--timeout` | `3600s` | `proxy_read_timeout` & `proxy_send_timeout` |
| `--max-body` | `100m` | `client_max_body_size` |

Untuk `tpl edit`, `--insecure` dan `--websocket` punya pasangan `--no-insecure` / `--no-websocket`.

## Pengaman

- Semua perubahan mem-backup vhost (`/home/<user>/conf/web/<domain>`) dan template ke
  `/root/hestia-proxy-backup/<timestamp>-<label>/` sebelum diubah.
- `nginx -t` selalu divalidasi. Bila gagal, vhost dipulihkan otomatis dan template
  dikembalikan ke template sebelumnya.
- `tpl delete` ditolak kalau template masih dipakai domain.
- Semua aksi dicatat di `/var/log/hestia-proxy.log`.
- Hanya menyentuh domain yang diminta.

## Prasyarat

- Domain harus **sudah terdaftar di HestiaCP Web panel** (menu Web → Add Web Domain, atau
  `v-add-web-domain <user> <domain>`) sebelum dipasangkan template proxy.
  `hestia-proxy set` hanya mengatur mapping proxy (template nginx) untuk domain yang
  sudah ada; ia **tidak** membuat domain baru.
- Butuh Python 3 (stdlib saja, tanpa dependensi eksternal) dan akses root/sudo.
- Domain dicari otomatis di `/usr/local/hestia/data/users/*/web.conf`.
