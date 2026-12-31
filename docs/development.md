# Lingkungan Developer

Panduan menjalankan fondasi Milestone 1 di komputer sendiri. Semua perintah di sini sudah dijalankan pada 1 Desember 2026 (lihat [Implementation Roadmap](implementation-roadmap.md) untuk buktinya). Stack mengikuti [MVP Implementation Stack](decisions/mvp-implementation-stack.md).

## Yang sudah ada

- Layanan Python: API (port 8000), Worker Gateway (8100), Orchestrator (8200), dan dispatch agent (8300); dua yang terakhir tidak dipublikasikan ke host. Satu worker echo untuk pengembangan dan satu worker FFmpeg (profil `media`).
- Skema PostgreSQL dengan migrasi Alembic (`packages/persistence`) dan kontrak berversi (`packages/contracts`).
- Mesin workflow: draft, validasi ketat, publish, rollback, proyeksi, dan pembuatan instance ([Workflow Engine](architecture/workflow-engine.md)), dipakai lewat [Owner API](architecture/owner-api.md).
- QC teknis, gerbang approval, dan publishing handoff ([QC and approval](architecture/qc-and-approval.md)), serta [dashboard](../apps/dashboard/README.md).
- Eksekusi task: state machine, attempt dengan lease dan fencing, penjadwal, outbox dispatch ke Dramatiq, rekonsiliasi, notifikasi HOLD, dan `/metrics` ([Task Execution](architecture/task-execution.md)).
- Worker Gateway ([Worker Gateway](architecture/worker-gateway.md)): autentikasi token per worker, registrasi, claim, heartbeat, progress, handoff artefak, hasil, dan pembatalan lewat HTTP.
- Dispatch agent per node ([Dispatch Agent](architecture/dispatch-agent.md)), SDK worker, worker echo, dan suite konformansi ([Worker Conformance](architecture/worker-conformance.md)).
- Artifact Storage di sebuah direktori ([Artifact Storage](architecture/artifact-storage.md)) dan intake editorial di API ([Editorial Intake](architecture/editorial-intake.md)).
- Setiap layanan punya `/healthz` dan `/readyz`, logging JSON dengan correlation ID, format galat yang stabil, dan validasi konfigurasi saat start.
- PostgreSQL 19 dan Redis 8.4 lewat Docker Compose.

- Worker suara Libra dan render Remotion atau HyperFrames (`workers/render`).
- Adaptor publikasi ([Publishing Adapters](architecture/publishing-adapters.md)).

Belum ada: uji NAS dan backup di host (sisa Milestone 6). Daftar bukti yang masih kurang ada di [release checklist](runbooks/release-checklist.md).

## Prasyarat

| Alat | Versi yang dipakai | Untuk |
|---|---|---|
| uv | 0.13.x | Python, dependensi, menjalankan alat |
| Python | 3.13 (uv bisa mengunduhnya) | layanan |
| Docker Engine dengan Compose v2 | Compose 2.17 atau lebih baru (butuh `--wait`) | PostgreSQL, Redis, image layanan |
| GNU make | apa saja | perintah developer |
| Node.js | 22.12 atau lebih baru | dashboard |
| Corepack dengan pnpm 12 | pnpm 12.17.0 dipatok di workspace | dashboard |
| FFmpeg dan FFprobe | dari paket distro | tes integrasi adaptor media |

Tidak ada secret yang perlu Anda ketik. `config/.env.example` hanya berisi port dan placeholder. Password dan token adalah berkas yang dibangkitkan `make secrets` (lihat [Secret](#secret)).

## Langkah pertama

```bash
make setup     # uv sync --locked --all-packages
make check     # ruff, mypy strict, tes unit, pemeriksaan dokumentasi
make env       # salin config/.env.example ke .env (sekali saja)
make secrets   # bangkitkan password dan token sebagai berkas di ./secrets (make up juga memanggilnya)
make up        # build image, jalankan semua layanan, tunggu sampai healthy
```

Dashboard dikembangkan terpisah dari layanan Python:

```bash
make dashboard-setup
make dashboard-generate-api
corepack pnpm --filter @video-engines/dashboard dev
make dashboard-check
```

Dev server meneruskan `/api` ke API di port 8000. Login dan data operasional butuh konfigurasi pemilik; lihat [README dashboard](../apps/dashboard/README.md).

Cek layanan:

```bash
curl -s http://127.0.0.1:8000/readyz    # API
curl -s http://127.0.0.1:8100/readyz    # Worker Gateway
make ps
make logs
make down      # berhenti, volume database tetap ada
```

`/healthz` hanya menjawab bahwa proses hidup. `/readyz` memeriksa dependensi (PostgreSQL dan versi skema untuk ketiga layanan, ditambah Redis untuk Orchestrator) dengan batas waktu `VE_DEPENDENCY_TIMEOUT_SECONDS`, lalu mengembalikan 503 bila ada yang gagal. Isi respons hanya memuat kode alasan dan nama kelas galat, bukan pesan galat mentah.

## Database dan migrasi

`make up` menjalankan layanan sekali-jalan `migrate` yang menerapkan semua migrasi sebelum layanan lain dinyalakan. Di luar Compose:

```bash
set -a; . ./.env; . ./secrets/local.env; set +a
make db-upgrade      # terapkan migrasi
make db-check        # gagal bila schema.py berubah tanpa migrasi
make db-revision MSG="tambah kolom x"   # bangkitkan migrasi baru, lalu review
```

Migrasi hanya maju (tanpa downgrade). Aturan menambah migrasi ada di [README paket persistence](../packages/persistence/README.md), dan desain tabel di [Data Model](architecture/data-model.md).

## Workers

Worker Gateway menerima worker yang membawa token bearer sendiri ([Worker Gateway](architecture/worker-gateway.md)). Daftarkan worker dan tulis tokennya ke berkas (mode 0400):

```bash
set -a; . ./.env; . ./secrets/local.env; set +a
uv run python -m ve_worker_gateway.enroll enroll --node n1 --name w1 --token-file ./secrets/worker-w1.token
uv run python -m ve_worker_gateway.enroll enroll ... --rotate    # token baru, yang lama dicabut
uv run python -m ve_worker_gateway.enroll revoke --node n1 --name w1
```

Perintah `enroll` aman diulang: kalau berkas sudah berisi token yang masih berlaku, tidak ada yang berubah. Hanya nama yang dicetak, tidak pernah tokennya. Database hanya menyimpan SHA-256 token.

## Secret

Setiap secret adalah satu berkas, bukan variabel lingkungan (keputusan di [MVP Secret Handling](decisions/mvp-secret-handling.md)). Compose memasang tiap berkas di `/run/secrets` hanya pada layanan yang memerlukannya: worker tidak menerima secret database atau Redis. Nilai tidak muncul di `docker inspect`.

```bash
make secrets                                   # development: ./secrets, berkas bisa dibaca semua user
sudo make secrets SECRETS_DIR=/etc/video-engines/secrets SECRETS_MODE=   # host sungguhan
make secrets SECRETS_ARGS="--nodes node-a,node-b"   # satu akun Redis per node
make secrets SECRETS_ARGS="--rotate ve_node_token_dev-node"   # ganti satu secret
make secrets SECRETS_ARGS="--external"         # sekali isi: OIDC, bot Telegram, token Cloudflare
```

Token bot Telegram dipasang ke Orchestrator hanya kalau berkasnya ada: Makefile menambahkan `compose.telegram.yaml` sendiri. Isi juga `VE_NOTIFY_TELEGRAM_CHAT_ID` di `.env`, lalu `make up`.

Perintah ini idempoten: berkas yang sudah ada tidak pernah ditimpa kecuali disebut di `--rotate`. Yang tercetak hanya nama. Mode strict (tanpa `--dev`, butuh root) memberikan tiap berkas ke uid yang membacanya (10001 untuk layanan, 999 untuk berkas ACL Redis) dengan mode 0400; tes di `tests/integration/test_secrets_docker.py` membuktikan uid 10001 bisa membacanya dan uid lain tidak. Mengganti password database lewat `--rotate postgres_password` juga memerlukan `ALTER ROLE` di PostgreSQL.

Yang dibangkitkan: `postgres_password`, `ve_database_url`, `redis_admin_password` (akun darurat, tidak dipasang di layanan mana pun), `ve_redis_url_orchestrator`, `ve_redis_url_<node>`, `ve_node_token_<node>`, dan `redis_acl` (hanya hash, tanpa password terang). Orchestrator boleh menerbitkan ke semua antrean; agent satu node hanya boleh menyentuh antrean node itu. Token worker diterbitkan oleh `enroll` (lihat [Workers](#workers)). Di development, `secrets/local.env` berisi URL untuk menjalankan layanan dan tes di luar Compose.

`ve_credential_key` (dibuat `make secrets`, hanya dipasang di API dan Orchestrator) adalah kunci yang mengenkripsi kredensial yang diisi dari dashboard: token platform, token bot Telegram, URL webhook. Kunci ini harus ikut backup, terpisah dari backup database; tanpa kunci itu, semua kredensial harus diisi ulang. Untuk instalasi yang sudah berjalan, jalankan `make secrets` sekali lagi sebelum `make up` (idempotent: hanya berkas yang belum ada yang dibuat), karena Compose menolak berkas secret yang hilang. Tanpa kunci, dashboard tetap jalan tetapi menolak menyimpan kredensial dan menampilkan peringatan di Pengaturan.

Setelan yang diubah dari dashboard (`intake.workflow_key`, `notify.telegram_chat_id`, `notify.dashboard_base_url`) disimpan di database dan mengalahkan variabel lingkungan yang sepadan (`VE_INTAKE_WORKFLOW_KEY`, `VE_NOTIFY_TELEGRAM_CHAT_ID`, `VE_NOTIFY_DASHBOARD_BASE_URL`); variabel itu hanya nilai awal. Orchestrator membaca ulang setelan dan kredensial notifikasi pada tiap siklus, jadi tidak perlu restart. Nilai `VE_EXEC_*` yang skalar (heartbeat, lease, backoff, pembobotan, interval siklus) dan batas waktu tiap kelas task (`exec.timeout.<kelas>`) juga bisa diubah dari dashboard, dengan batas yang sama seperti model `ExecutionSettings`. Orchestrator membacanya ulang tiap siklus; Worker Gateway dan API membacanya ulang paling lama tiap 5 detik. `priority_levels` dan `dispatch_queue` tetap di lingkungan.

Batas token ada di grup "Studio" (Pengaturan, AI & Biaya): `studio.token.video_million` (bawaan `12`, juta token per video) dan `studio.token.daily_million` (bawaan kosong, tanpa batas); `0` berarti tanpa batas.

Setelan produksi Studio (Pengaturan, AI & Biaya dan Video) hanya ada di database, tanpa variabel lingkungan; yang kosong memakai bawaan di bawah. Rinciannya di [Studio](architecture/studio.md#production-settings).

| Setelan | Bawaan | Isi |
|---|---|---|
| `studio.image.base_url` | kosong (gambar AI dari klaim mati; runner memakai variabel lamanya) | alamat router gambar kompatibel OpenAI, berakhiran `/v1` |
| `studio.image.model` | kosong | nama model dari router; tombol "Uji koneksi" menawarkan daftarnya |
| `studio.image.price_usd` | kosong (biaya gambar tidak dicatat) | harga satu gambar, 0 sampai 100 USD, untuk buku biaya |
| `studio.token.price_idr` | `230` | rupiah per 1 juta token, 0 sampai 10.000.000, untuk memperkirakan biaya sesi yang penyedianya tidak melaporkan harga; `0` menyembunyikan perkiraan |
| `studio.image.strategy` | `ai_first` | `ai_first` atau `stock_first` |
| `studio.render.renderer` | `auto` | `auto`, `hyperframes`, atau `remotion`; `auto` memakai renderer pertama di worker yang mampu menggambar bundel, pilihan eksplisit tidak pernah diganti |
| `studio.package.nearby_picture` | `true` | adegan tanpa gambar memakai gambar adegan terdekat dan ditandai saat tinjauan; foto dan adegan bukti tetap menahan. `false`: paket ditahan sampai gambarnya ada |
| `studio.tts.engine`, `studio.tts.model`, `studio.tts.voice` | kosong (suara workflow produksi) | profil produksi Libra; audio historis tetap digunakan ulang dari artefak valid |

Grup "Visual: Batas" diubah di Visual Asset Studio, halaman Pengaturan, dan berlaku untuk impor atau pratinjau berikutnya tanpa memulai ulang server. Yang kosong memakai variabel `VE_VISUAL_*` atau bawaan ini:

| Setelan | Bawaan | Isi |
|---|---|---|
| `visual.import.max_items` | `50` | item paling banyak dalam satu impor, 1 sampai 500 |
| `visual.import.max_file_mb` | `100` | berkas terbesar satu item, 1 sampai 100; worker render tidak menerima model yang lebih besar |
| `visual.import.max_texture` | `4096` | sisi terpanjang tekstur di model GLB yang diimpor: `1024`, `2048`, atau `4096`; 4096 adalah batas worker render |
| `visual.preview.seconds` | `5` | panjang cuplikan pratinjau, 1 sampai 20 detik |
| `visual.preview.size` | `1080x1920` | bentuk pratinjau, `1080x1920` atau `1920x1080` |

Batas impor hanya berlaku untuk berkas yang Anda impor sendiri. Model dari pencarian katalog dan aset bawaan rilis memakai batas server. Item yang ditolak (`file.too_large`, `visual.url_too_large`, `texture.too_large`) bisa diulang setelah batasnya dinaikkan.

Kunci router gambar adalah kredensial `studio.image_api_key`, diisi di tab yang sama dan butuh `ve_credential_key`.

Upload ke YouTube berjalan di Orchestrator dan menyalakan dirinya sendiri begitu klien OAuth Google diisi dan tujuan disambungkan; langkah penyiapan dan batasnya ada di [Publishing Adapters](architecture/publishing-adapters.md). Orchestrator mendapat volume `staging` dan `objects` hanya-baca untuk membaca video yang akan diunggah (penyimpanan menolak bekerja kalau salah satu penanda areanya tidak terlihat).

Pustaka HTTP (`httpx`, `httpcore`) hanya mencatat peringatan ke atas, karena URL permintaan bisa memuat secret, misalnya token bot Telegram.

Sandi restic diisi dari dashboard, lalu `make restic-password RESTIC_PASSWORD_DIR=/etc/video-engines` menulis berkas yang dibaca skrip backup lewat kontainer sekali jalan (lihat [Backup](../infrastructure/backup/README.md)). Mengganti kunci enkripsi: buat kunci baru ke berkas lain, jalankan `python -m ve_orchestrator.credential_tool rekey --new-key-file <berkas>` (di kontainer `api` dengan kunci lama terpasang), lalu ganti berkas `ve_credential_key` dengan kunci baru dan mulai ulang API dan Orchestrator. Semua kredensial diubah dalam satu transaksi; kalau satu kredensial tidak terbuka, tidak ada yang berubah.

Layanan membaca secret dari `VE_SECRETS_DIR` (satu atau beberapa direktori, dipisah `:`): berkas bernama sama dengan variabelnya dalam huruf kecil, misalnya `ve_database_url`. Variabel lingkungan tetap menang, jadi `.env` biasa tetap bisa dipakai.

## Ingress HTTPS

`make up` juga menjalankan Caddy sebagai satu pintu HTTPS ke API (`/api/*`) dan Worker Gateway (`/gateway/*`) di `https://127.0.0.1:8443`. `/metrics` tidak pernah diteruskan. Sertifikat dibuat Caddy dari CA internalnya; agar perangkat memercayainya:

```bash
make ingress-ca     # menulis secrets/video-engines-root.crt, mencetak fingerprint dan langkah per perangkat
curl --cacert secrets/video-engines-root.crt https://127.0.0.1:8443/api/healthz
```

Untuk melayani LAN, isi `VE_INGRESS_BIND` dan `VE_INGRESS_ADDRESS` di `.env` dengan alamat LAN host. Jalur remote lewat Cloudflare Tunnel dan detail lainnya ada di [HTTPS Ingress](architecture/ingress.md).

## Probe hardware worker

`make probe` menjalankan image media (FFmpeg dan VA-API) sekali tanpa device dan mencetak profil mesin sebagai JSON: CPU, memori, dan hasil probe. Di host dengan iGPU Intel, `VE_RENDER_GID=$(getent group render | cut -d: -f3) make probe-igpu` meneruskan satu render node (tanpa privileged, tanpa `/dev` penuh). Hasilnya dan cara membacanya ada di [Worker Hardware Profile](architecture/worker-hardware-profile.md).

## Worker dev dan smoke test

`make up` menjalankan satu node (`dev-node`) dengan dispatch agent dan worker echo. Worker berada di jaringan `workers` dan `node` saja: ia tidak bisa menjangkau PostgreSQL atau Redis, dan tidak memegang kredensial keduanya. Tokennya dibuat otomatis oleh layanan `enroll-worker` dan disimpan di volume `dev-secrets`. Token node dev adalah berkas secret yang hanya dipasang di agent dan worker node itu.

```bash
make up
make smoke     # satu task echo lewat scheduler, outbox, Redis, agent, Gateway, worker, artifact store
```

`make smoke` membuat workflow echo dengan satu keluaran (jadi staging dan promosi ikut teruji), memulainya, dan menunggu sampai `SUCCEEDED` (batas `SMOKE_TIMEOUT`, bawaan 90 detik). Kode keluar 0 berarti seluruh jalur bekerja. Aturan worker dan cara menguji worker baru ada di [Worker Conformance](architecture/worker-conformance.md).

## Artefak, worker media, dan intake

Artifact store di development adalah dua volume Compose: worker menulis ke `staging` dan hanya membaca `objects`. Layanan `storage-init` menandainya. Aturan dan variabelnya ada di [Artifact Storage](architecture/artifact-storage.md).

```bash
make up
make up-media     # worker FFmpeg di dev-node
make up-render    # worker render (image sekitar 1,7 GB)
make submitter    # opsional: token bagi sistem lain yang mengirim paket ke intake, di secrets/ve_submitter_token (aman diulang)
```

Intake memulai workflow yang disebut `VE_INTAKE_WORKFLOW_KEY` di `.env`. Bila kosong, API memakai workflow bawaan yang diterbitkannya setelah pemilik pertama dibuat; sebelum itu `POST /v1/intake` menjawab 503. Kontrak, pemeriksaan, dan contoh permintaan ada di [Editorial Intake](architecture/editorial-intake.md).

## Penjadwal dan notifikasi

Layanan Orchestrator menjalankan penjadwal di dalam prosesnya: tiap `VE_EXEC_TICK_INTERVAL_SECONDS` (bawaan 5 detik) ia merekonsiliasi, mendispatch, menerbitkan pesan outbox ke Redis (Dramatiq), dan mengirim notifikasi. Matikan dengan `VE_SCHEDULER_ENABLED=false`. Semua angka eksekusi adalah konfigurasi `VE_EXEC_*` dan daftar lengkapnya ada di [Task Execution](architecture/task-execution.md#configuration).

Notifikasi HOLD terkirim hanya jika salah satu saluran diisi di `.env`: `VE_NOTIFY_WEBHOOK_URL`, atau `VE_NOTIFY_TELEGRAM_BOT_TOKEN` bersama `VE_NOTIFY_TELEGRAM_CHAT_ID`. Tanpa itu, notifikasi tetap tersimpan di tabel `notification` dan tidak ada yang rusak. `VE_NOTIFY_DASHBOARD_BASE_URL` menambahkan tautan ke pesan. Selain HOLD, saluran yang sama membawa pesan Studio (video diterima, gagal, terbit, jadwal berjalan, jadwal terlewat); `VE_NOTIFY_SCHEDULE_MISSED_MINUTES` (bawaan 30) menentukan keterlambatan jadwal sebelum dianggap terlewat. Tombol "Kirim pesan uji" di Pengaturan, tab Notifikasi, mengirim satu pesan lewat setelan yang sudah tersimpan.

Metrik Prometheus ada di `/metrics` tiap layanan. Jangan diteruskan lewat ingress publik.

## CI

Ada dua workflow: `ci.yml` untuk pemeriksaan ringkas tiap pull request (target di bawah dua menit)
dan `release-validation.yml` untuk pemasangan bersih yang berat. Topologi development tidak lagi
dibangun dan dijalankan pada pull request biasa.

Seluruh suite hanya berjalan pada tag `v*` atau saat `ci.yml` dijalankan manual (kami memutuskan ini
pada 2026-12-31). Push ke `main` tidak menjalankan apa pun, karena tiap perubahan masuk lewat pull
request. Akibatnya, `main` yang hijau belum membuktikan tes integrasi lolos: pasang produksi hanya
dari tag yang `ci.yml` dan `release-validation.yml`-nya hijau, lihat
[Deployment](runbooks/deployment.md#release-tag).

### Pemeriksaan pull request

Job `what changed` membandingkan dua commit dengan `scripts/ci_changes.py` dan mencetak tujuh
keluaran: `backend`, `frontend`, `api`, `images`, `compose`, `render`, dan `integration`. Job lain menyalakan
dirinya dari keluaran itu lewat `if`, bukan filter path pada workflow: job yang dilewati dilaporkan
lolos, jadi pengecekan wajib tidak menunggu tanpa akhir.

| Job | Berjalan saat | Isi |
|---|---|---|
| `documentation check` | selalu | `scripts/check_docs.py`, sekitar sepuluh detik, tanpa dependensi |
| `lint, types, tests` | `backend` | ruff, mypy, unit dan contract, tanpa database, sekitar dua puluh detik |
| `PostgreSQL dan Redis integration tests` | `backend` | migrasi tanpa drift, lalu berkas `tests/integration/test_*.py` yang ikut berubah (keluaran `integration`); pada tag, run manual, atau perubahan berkas bersama seperti `conftest.py`, semua tes integrasi tanpa marker `ffmpeg` dan `maintenance`; direktori data PostgreSQL milik job ini ada di RAM karena suite membuat dan menghapus sekitar delapan ratus database, dan tiap `DROP DATABASE ... WITH (FORCE)` memaksa checkpoint |
| `dashboard lint, types, tests, and build` | `frontend` atau `api` | client hasil generate harus mutakhir, lalu `make dashboard-check` |
| `compose configuration` | `compose` | `make compose-config`, termasuk overlay OIDC, tanpa build dan tanpa boot |
| `build images` | `images` | `make images-build`; kalau yang berubah hanya input milik keluarga render (`workers/render/`, Dockerfile render dan TTS), cukup `make images-build-render` |

Yang dianggap dokumentasi hanya `*.md`, isi `docs/`, `LICENSE*`, `.editorconfig`, dan `.gitignore`;
berkas di bawah `tests/` juga tidak mengubah isi image (lihat `.dockerignore`). Selain itu, dan
untuk path yang belum dikenal, semua job backend berjalan; perubahan workflow, skrip, konfigurasi,
Dockerfile, dan `uv.lock` termasuk di dalamnya. Kalau daftar berkas tidak bisa ditentukan (cabang
baru, push pertama), semuanya juga berjalan.

### Validasi rilis

`.github/workflows/release-validation.yml` dijalankan manual dan pada tag `v*`. Isinya yang dulu
menjadi satu-satunya job berat di `ci.yml`: bangun dan jalankan seluruh topologi development,
`make smoke` lewat scheduler, Redis, agent, Gateway, worker, dan artifact store, probe media,
registrasi worker FFmpeg dan render, render offline nyata 1080x1920, batas tulis artifact store,
ingress HTTPS, dan `/metrics` yang tidak pernah dirutekan. Job `maintenance suite` di workflow yang
sama menjalankan `make test-maintenance`: impor legacy dan backfill yang tarifnya menit database.

### Profil tes

| Profil | Perintah | Isi |
|---|---|---|
| Fast | `make test-fast` | lint, typecheck, unit dan contract, tanpa database |
| Integration | `make test-integration-ci` | tes integrasi tanpa marker `ffmpeg` dan `maintenance` |
| Acceptance | `release-validation.yml`, atau `make up` lalu `make smoke` di host | topologi nyata, render, ingress |
| Maintenance | `make test-maintenance` | impor legacy, backfill, dan riwayat Studio |

`make test-integration` menjalankan semua tes integrasi, termasuk yang butuh FFmpeg; jalankan sekali
sebelum membuka pull request. Jangan menjalankan seluruh suite berulang kali di mesin ini: CI yang
menjalankannya.

### Keamanan workflow

Tidak ada `pull_request_target`, token workflow bawaan hanya baca (kecuali `upstream-watch.yml`
yang butuh `issues: write`), dan tidak ada secret di workflow, jadi pull request dari fork tidak
mendapat secret.

Branch `main` dilindungi ruleset `HEAD` (diperiksa 2026-12-06 lewat `gh api repos/udienz/video-engines/rulesets`):
tidak boleh dihapus, tidak boleh force push, dan perubahan harus lewat pull request (0 persetujuan).
Yang belum ada adalah pengecekan wajib. Pemeriksaan lewat `branches/main/protection` menjawab 404
karena itu API proteksi klasik, bukan ruleset; jangan menyimpulkan "tidak ada proteksi" dari
jawaban itu. Pengecekan wajib yang disarankan: `what changed`, `documentation check`,
`dashboard lint, types, tests, and build`, `lint, types, tests`, dan `PostgreSQL dan Redis integration tests`.
Ruleset itu tidak punya bypass actor, jadi pengecekan wajib juga menahan pull request Dependabot
(commit-nya `[skip ci]`, tidak ada check yang berjalan) sampai pemilik mengubah ruleset atau
menjalankan CI untuknya; itu keputusan pemilik.

### Pemantauan rilis upstream

`.github/workflows/upstream-watch.yml` berjalan sekali sehari (04:17 UTC) dan bisa dijalankan
manual. Isinya `scripts/upstream_watch.py` dengan daftar di `config/upstream-watch.json`: baca
versi yang dipin dari berkas yang mem-pin, ambil rilis stabil terbaru dari GitHub Releases, lalu
buat atau perbarui satu issue pelacak per dependensi. Yang dipantau: Sculta, Hullyeah, BoneDry,
Clipen, RootCause, dan Jolteon. Dua yang terakhir dipin ke commit karena belum punya rilis:
yang dilaporkan adalah commit terbaru di branch bawaannya, sampai ada rilis stabil. Tanpa Docker,
tanpa instalasi workspace, tanpa token AI. Prosedur upgrade dan rollback Sculta ada di
[Optional Sculta authoring](decisions/sculta.md#upgrade-procedure-and-rollback); untuk engine lain,
berkas yang perlu diubah tertulis di issue-nya.

### Pemindaian rahasia dan audit dependensi

Job `secret scan` di `ci.yml` memindai setiap commit pull request dengan gitleaks. Kunci yang
di-commit lalu dihapus tetap ketahuan, karena riwayatnya publik. Nilai karangan di tes dan contoh
didaftar di [`.gitleaks.toml`](../.gitleaks.toml), hanya untuk aturan tebakan umum; pola kunci
sungguhan tetap diperiksa di sana. Bila yang ditemukan kunci asli: cabut kuncinya dulu, baru
bersihkan commit-nya.

`.github/workflows/dependency-audit.yml` berjalan setiap Senin dan bisa dijalankan manual. Isinya
memeriksa berkas lock Python, dashboard, dan kedua renderer terhadap kerentanan yang sudah
diumumkan. Temuan membuat run gagal. Pengecualian ditulis di workflow itu:

| Temuan | Alasan | Tinjau lagi |
|---|---|---|
| CVE-2026-137940 (Pillow) | Hanya mengenai `ImageMath`, yang tidak dipakai repositori ini, dan belum ada versi perbaikannya | 31 Maret 2027 |

### Dependabot

[`.github/dependabot.yml`](../.github/dependabot.yml) memeriksa paket Python (uv), npm, GitHub
Actions, image Docker, dan image Compose setiap Senin (Asia/Jakarta). Pembaruan minor dan patch
digabung satu pull request per ekosistem; pembaruan major datang sendiri-sendiri.

Pesan commit Dependabot diawali `[skip ci]`, jadi **CI tidak berjalan** pada pull request-nya, dan
juga tidak pada push ke `main` setelah di-merge (judul pull request ikut ke pesan merge commit).
Sebelum merge, jalankan CI secara manual pada branch itu, dari tab Actions ("Run workflow") atau:

```bash
gh workflow run ci --ref <branch-dependabot>
```

Tombol ini hanya ada di branch yang workflow-nya sudah memuat `workflow_dispatch`; branch lama
perlu di-rebase dulu (komentar `@dependabot rebase`). Image tunnel (`tunnel.Dockerfile`) tidak
dibangun CI. Kenaikan major PostgreSQL butuh migrasi data (lihat
[runbook VPS](runbooks/temporary-vps.md#upgrade-postgresql-16-to-19)), jadi jangan di-merge begitu
saja.

## Pemeriksaan dokumentasi

```bash
make docs-check
```

Memeriksa tautan relatif dan anchor yang rusak, dokumen orphan (tidak bisa dicapai dari `README.md`, `CLAUDE.md`, atau `AGENTS.md`), dan tautan ke dokumen di `docs/archive/`. Aturannya ada di bagian "Documentation rules" pada [CLAUDE.md](../CLAUDE.md). Pemeriksaan ini juga berjalan di CI.

## Tes integrasi

Tes integrasi butuh PostgreSQL dan Redis sungguhan, dan sebagian butuh FFmpeg. Paling mudah memakai Compose yang sedang berjalan:

```bash
make up
set -a; . ./.env; . ./secrets/local.env; set +a
make test-integration
```

Tes database membuat dan menghapus database sendiri, jadi role di `VE_TEST_DATABASE_URL` harus boleh `CREATE DATABASE`. Tanpa `VE_TEST_DATABASE_URL` dan `VE_TEST_REDIS_URL`, tes integrasi dilewati. CI memasang `VE_REQUIRE_INTEGRATION=1` sehingga variabel yang hilang membuat tes gagal, bukan dilewati diam-diam.

**Tes FFmpeg dijalankan di lokal, bukan di CI** (kami memutuskan ini pada 2026-12-02, issue #122). Dua puluh dua tes yang butuh program `ffmpeg` dan `ffprobe` (adaptor transcode, QC, dan alur end-to-end) diberi marker `ffmpeg`. `make test-integration` menjalankan semuanya. Jalankan di lokal sebelum deploy, atau bila perubahan menyentuh kode yang dicakup tes FFmpeg; untuk perubahan lain, jalankan hanya berkas tes yang terkena (CI menjalankan seluruh suite pada tag rilis). CI menjalankan `make test-integration-ci`, yang melewati marker itu, dan tidak memasang FFmpeg: pemasangan lewat apt sering memakan 7 sampai 11 menit. Tes yang butuh FFmpeg tetapi lupa diberi marker gagal di CI, jadi marker tidak bisa terlupa. Versi FFmpeg berbeda di tiap tempat (image worker 5.1, Ubuntu 6.1, VM pengembangan 7.1), jadi hasil lokal belum membuktikan versi produksi.

### Kecepatan dan paralel

- **Satu database per tes.** Fixture sesi `migrated_template` memigrasi satu database template ke `head`; `fresh_database_url` dan `engine` menyalinnya (`CREATE DATABASE ... TEMPLATE`), jadi database tes sudah termigrasi. Tes yang butuh database kosong (tes migrasi, pemeriksaan skema yang hilang) memakai `empty_database_url`. Database tes dihapus oleh empat thread latar (`Dropper` di `tests/integration/conftest.py`; penghapusan serentak berbagi checkpoint) yang ditunggu di akhir sesi; penghapusan yang gagal tidak menggagalkan tes.
- **Paralel dengan pytest-xdist.** `make test`, `make test-integration`, dan `make test-integration-ci` memakai `-n $(PYTEST_WORKERS) --dist loadfile`: satu berkas tes selalu berjalan di satu worker, sehingga fixture modul (Caddy di `test_ingress.py`, Docker di `test_secrets_docker.py`) tidak dibangun dua kali. Bawaan lokal adalah jumlah core dikurangi satu; CI memasang `PYTEST_WORKERS=4` (runner repositori publik punya 4 vCPU); `PYTEST_WORKERS=0` menjalankan serial. Tiap worker punya template database sendiri (namanya memuat id worker), database tes sendiri dengan nama unik, dan database logis Redis sendiri (`/N` untuk worker `gwN`, dari `VE_TEST_REDIS_URL`; Redis punya 16, jadi paling banyak 16 worker). Tes tidak boleh memakai port tetap, path tetap di `/tmp`, atau nama container tetap: pakai `tmp_path`, port 0, dan nama dengan `uuid`. Id parametrize harus sama di semua worker, jadi jangan memakai `uuid4()` atau waktu di dalam nilai `parametrize`.
- **Hanya berkas yang terkait.** Secara lokal jalankan hanya berkas tes yang terkait perubahan; seluruh suite hanya antara 01:00 dan 05:00 WIB (CI menjalankannya pada tag rilis). Memperbaiki atau memperluas tes yang ada didahulukan; berkas atau fungsi tes baru hanya untuk perilaku yang belum dicakup dan untuk pemeriksaan mutasi pada pengaman, dengan alasannya di deskripsi PR.
- **Ukuran waktu** (langkah tes di CI, runner 4 vCPU): sebelum, tes unit 33 detik dan tes integrasi 251 sampai 335 detik; sesudah (PR #310, run 48946702076): tes unit 17 detik dan tes integrasi 127 detik (733 tes, 4 worker); job `lint, types, tests` 3 menit 7 detik. Keluaran `--durations=25` di log CI mencetak 25 tes paling lambat di akhir tiap langkah. Sekitar 75 detik dari suite adalah penantian nyata di tes conformance dan worker jarak jauh (lease 3 detik, penutupan proses); tes itu menguji waktu, jadi jangan dipercepat dengan memendekkan lease.

## Menjalankan satu layanan tanpa Docker

```bash
set -a; . ./.env; . ./secrets/local.env; set +a
uv run python -m ve_api            # atau ve_orchestrator, ve_worker_gateway
```

Layanan membaca variabel berawalan `VE_`. Tanpa konfigurasi wajib, proses berhenti dengan kode keluar 2 dan log yang menyebut nama variabelnya, tanpa menampilkan nilainya. Dengan `VE_ENVIRONMENT=prod`, nilai yang masih memuat `change-me` ditolak.

## Konfigurasi

| Variabel | Default | Keterangan |
|---|---|---|
| `VE_ENVIRONMENT` | `dev` | `dev`, `test`, atau `prod` |
| `VE_LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR` |
| `VE_LOG_FORMAT` | `json` | `json` atau `console` |
| `VE_HTTP_HOST` | `127.0.0.1` (`0.0.0.0` di image) | alamat bind |
| `VE_HTTP_PORT` | 8000, 8100, 8200 | per layanan |
| `VE_DEPENDENCY_TIMEOUT_SECONDS` | `2` | batas tiap pemeriksaan readiness |
| `VE_DATABASE_URL` | wajib | `postgresql://...` |
| `VE_REDIS_URL` | wajib untuk Orchestrator | `redis://...` atau `rediss://...` |
| `VE_STORAGE_DIR` | `/var/lib/video-engines/artifacts` | artifact store; variabel `VE_STORAGE_*` lain di [Artifact Storage](architecture/artifact-storage.md#configuration) |
| `VE_SEED_DEFAULTS` | `1` | API menambahkan preset, workflow, dan kredensial Studio yang belum ada ([Pemasangan pertama](architecture/studio.md#first-start)); `0` mematikannya |
| `VE_INTAKE_WORKFLOW_KEY` | kosong | workflow yang dimulai intake; kosong berarti workflow bawaan, yang diterbitkan setelah pemilik pertama dibuat |
| `VE_INTAKE_RENDER_WORKFLOW_KEY` | kosong | workflow untuk paket yang membawa aset berperan `render-bundle`; kosong berarti paket itu memakai workflow di atas |
| `VE_INTAKE_MAX_BODY_BYTES` | 1048576 | batas ukuran permintaan intake |

## Tata letak kode

```
pyproject.toml              root workspace uv, konfigurasi ruff, mypy, pytest
uv.lock                     lockfile, selalu di-commit
packages/shared/            ve_shared: config, logging, errors, health, token, service (app factory)
packages/artifact-storage/  ve_artifacts: interface penyimpanan dan adaptor filesystem
packages/worker-sdk/        ve_worker: klien Gateway dan agent, run loop, antarmuka adaptor
packages/contracts/         ve_contracts: JSON Schema, model Pydantic, JSON kanonis dan SHA-256
packages/persistence/       ve_persistence: skema tabel, migrasi, readiness skema
services/api/               ve_api
services/orchestrator/      ve_orchestrator
services/worker-gateway/    ve_worker_gateway
services/dispatch-agent/    ve_dispatch_agent
workers/dev/                worker echo untuk pengembangan
workers/media/              ve_worker_media: adaptor FFmpeg
workers/render/             ve_worker_render: worker render (Remotion) dan worker TTS (Libra, `VE_RENDER_TASK=tts`); proyek Node di remotion/
tests/unit/                 tes tanpa layanan luar
tests/contract/             fixture kontrak: JSON Schema dan Pydantic harus sepakat
tests/integration/          tes dengan PostgreSQL dan Redis sungguhan (marker integration)
infrastructure/docker/      Dockerfile layanan Python, worker media, worker render, dan tunnel
infrastructure/compose/     compose.dev.yaml
.github/workflows/ci.yml    lint, tipe, tes unit, tes integrasi, build image, boot Compose
```

## Catatan untuk jaringan dengan proxy TLS

Build image mengunduh paket dari PyPI. Di jaringan yang memasang proxy TLS sendiri, langkah `pip install uv` dan `uv sync` di dalam build gagal dengan galat sertifikat. Dockerfile di repo tidak menangani hal ini. Untuk lingkungan seperti itu, buat salinan Dockerfile lokal yang memasang CA proxy di tahap build. Jangan mematikan verifikasi TLS.

Docker Hub juga bisa membalas `429 Too Many Requests` untuk pull anonim. Base image Python bisa diganti tanpa mengubah file lewat `--build-arg PYTHON_IMAGE=...`, misalnya ke mirror yang memuat tag yang sama.

## Variabel lain

Variabel yang dipakai kode atau Compose di luar tabel dan dokumen layanan. Contoh nilai rahasia sengaja tidak ditulis.

| Variabel | Dipakai oleh | Arti |
|---|---|---|
| `VE_CREDENTIAL_KEY` | API, Orchestrator | Kunci enkripsi kredensial dashboard, 32 byte base64url. Dibaca dari berkas secret `ve_credential_key`; jangan ditaruh di `.env` |
| `VE_PUBLISH_MODE` | `scripts/release_manifest.py` | Dicatat di manifest rilis bila diisi |
| `VE_BOOTSTRAP_OWNER` | `scripts/preprod_bootstrap.py` | Identitas pemilik uji PREPROD dan Visual Lab (bawaan `preprod-acceptance`) |
| `VE_VISUAL_LAB_ENV_FILE` | `scripts/visual_lab.py` | Berkas env Visual Lab (bawaan `.env.visual-lab`) |
| `VE_WORKER_DEV_IMAGE_TAG` | Compose PREPROD dan Visual Lab | Tag image `worker-dev`; kosong mengikuti `VE_IMAGE_TAG` |
| `VE_TTS_CONCURRENCY` | `compose.dell-node.yaml` | Jumlah narasi serentak di worker TTS (bawaan 1) |
| `VE_SERVICE_MODULE` | `python-service.Dockerfile` | Modul Python yang dijalankan container; diisi saat build, bukan oleh operator |
| `VE_INVENTORY_URL`, `VE_INVENTORY_TOKEN_FILE` | `runner/scripts/sync_inventory.py` | Alamat API inventaris dan berkas tokennya |
| `VE_STATUS_FILE`, `VE_STATUS_SCRIPT` | unit `ve-visual-resource-status` | Berkas status sumber daya dan skrip yang menulisnya |
| `VE_LOCAL_IMAGE_MODEL_DIR` | `services/image-local` | Folder model OpenVINO GenAI (wajib) |
| `VE_LOCAL_IMAGE_MODEL_ID`, `VE_LOCAL_IMAGE_DEVICE`, `VE_LOCAL_IMAGE_STEPS` | `services/image-local` | Id model (`sd15-local`), `GPU` atau `CPU`, langkah sampling (20) |
| `VE_LOCAL_IMAGE_TOKEN` | `services/image-local` | Bearer token; kosong mematikan autentikasi |
| `VE_LOCAL_IMAGE_STUCK_SECONDS`, `VE_LOCAL_IMAGE_MAX_FAILURES` | `services/image-local` | Batas satu generasi (900 detik) dan kegagalan sebelum mesin diganti (2) |
| `VE_LOCAL_IMAGE_HOST`, `VE_LOCAL_IMAGE_PORT`, `VE_LOCAL_IMAGE_CPUS` | `services/image-local`, Compose | Alamat dengar, port, batas CPU (4) |
| `VE_CHASE_PREVIEW`, `VE_CHASE_PREVIEW_DIR`, `VE_CHASE_IMAGE`, `VE_CHASE_INPUT_DIR` | `compose.chase-dev.yaml` | Hanya untuk pratinjau pengembangan chase |
