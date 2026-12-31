# Claude Guest Pass Hunter Pro

Satu repo gabungan dari ide-ide repo monitor guest pass publik
(taintedsilk/claude-pass-radar, mosesfawole/claude-referral-monitor,
lynx-maker/claude-referral-monitor, rullxd/claude-pass-hunter), ditulis
ulang sebagai satu tool Python stdlib-only. Bukan copy kode mereka.

## Yang digabung

- **Sumber paralel**: directory claudecoworkcourse, Reddit RSS, grep.app,
  Hacker News, preview channel Telegram publik (`t.me/s/...`), plus feed
  tambahan lewat `EXTRA_FEEDS`.
- **Alert-first**: kode baru langsung dikirim mentah ke Telegram/Discord
  berlabel belum terverifikasi, verifikasi menyusul. Kode guest pass habis
  dalam hitungan menit, jadi kecepatan di atas kepastian. Set
  `ALERT_BEFORE_VERIFY=0` kalau hanya mau alert yang terverifikasi valid.
- **Verifikasi**: endpoint API referral dulu, fallback penanda teks di
  halaman referral. Hasilnya valid/invalid/unverified, dicatat di state.
- **Dedupe persisten** di `state.json` (kode, sumber, status, first_seen).
  Kode dicatat sebelum alert, jadi tidak pernah terkirim dua kali.
- **Dua mode jalan**: loop lokal tiap 60 detik (minimum 20), atau
  `--once` buat GitHub Actions tiap 5 menit (workflow sudah termasuk,
  state disimpan lewat actions/cache).

## Yang sengaja tidak ada

Threads dan X dengan sesi login. Threads Recent `claude.ai/referral`
tiap 1 menit memang jalur paling produktif, tapi butuh sesi akun, jadi
tetap dipegang agent yang punya konektor resmi, bukan script yang
menyimpan cookie. Repo ini menutup semua sumber publiknya.

## Cara jalan

```bash
python3 hunter.py --sources          # daftar sumber
python3 hunter.py --once --dry-run   # tes scan tanpa alert

export TELEGRAM_BOT_TOKEN="token-bot-kamu"
export TELEGRAM_CHAT_ID="chat-id-kamu"
# opsional: export DISCORD_WEBHOOK_URL="..."
python3 hunter.py --interval 60
```

Permanen di VPS/Hermes: pakai systemd user service dengan
`ExecStart=/usr/bin/python3 .../hunter.py --interval 60`,
`Restart=always`, dan `loginctl enable-linger $USER`.

Di GitHub: push repo ini (public biar Actions gratis), isi secrets
`TELEGRAM_BOT_TOKEN` + `TELEGRAM_CHAT_ID` (dan/atau
`DISCORD_WEBHOOK_URL`), lalu Actions → Run workflow buat tes.
Catatan: jadwal Actions minimum 5 menit dan bisa telat saat beban tinggi,
jadi mode lokal 60 detik tetap lebih cepat.

## Konfigurasi env

| Env | Default | Fungsi |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID` | - | Alert Telegram |
| `DISCORD_WEBHOOK_URL` | - | Alert Discord |
| `TELEGRAM_CHANNELS` | `claudereferrallinks,aiatmax` | Channel publik yang dipantau |
| `EXTRA_FEEDS` | - | URL RSS/teks tambahan, pisah koma |
| `ALERT_BEFORE_VERIFY` | `1` | `0` = hanya alert terverifikasi valid |

## Tes

```bash
python3 -m unittest discover tests
```

## Aturan main

Token jangan ditulis ke file/commit. Sumber yang kena 403/429 dicatat
sebagai terblokir dan scan lanjut ke sumber lain. Kode termasking tidak
ditebak. Alert terkirim bukan berarti kode berhasil diklaim.
