"""How the dashboard presents a managed setting: category, level, plain title, help and unit.

Only presentation lives here. The key, type, bounds and default stay in ``app_settings`` and are
the server's; this table never decides what a value may be. A key missing from the table still
shows, in the category of its group, as an advanced setting with its technical description.
"""

from __future__ import annotations

from typing import Literal, NamedTuple

Category = Literal["ai", "video", "suara", "penerbitan", "notifikasi", "sistem"]
Level = Literal["basic", "advanced"]

CATEGORIES: tuple[tuple[Category, str], ...] = (
    ("ai", "AI & Biaya"),
    ("video", "Video"),
    ("suara", "Suara"),
    ("penerbitan", "Penerbitan"),
    ("notifikasi", "Notifikasi"),
    ("sistem", "Sistem"),
)

# Where a group of settings lives when its keys have no entry below.
GROUP_CATEGORY: dict[str, Category] = {
    "Intake": "sistem",
    "Sistem": "sistem",
    "Notifikasi": "notifikasi",
    "Studio": "ai",
    "Studio: Produksi": "video",
    "Skill": "ai",
    "Visual: Akuisisi": "ai",
    "Visual: Model 3D": "video",
    "Visual: Batas": "video",
    "Visual: Karakter": "video",
    "Proteksi video": "video",
    "Publikasi": "penerbitan",
    "Eksekusi": "sistem",
    "Batas waktu": "sistem",
}


class Label(NamedTuple):
    category: Category
    level: Level
    title: str
    help: str = ""
    unit: str = ""


B: Level = "basic"
A: Level = "advanced"

LABELS: dict[str, Label] = {
    # AI & Biaya
    "studio.token.video_million": Label(
        "ai",
        B,
        "Batas token per video",
        "Produksi berhenti dan memberi tahu Anda saat batas tercapai. Kosong: tanpa batas.",
        "juta token",
    ),
    "studio.token.daily_million": Label(
        "ai",
        B,
        "Batas token per hari",
        "Berlaku untuk semua video, termasuk yang terjadwal. Kosong: tanpa batas.",
        "juta token",
    ),
    "studio.token.price_idr": Label(
        "ai",
        A,
        "Harga sejuta token",
        "Dipakai untuk memperkirakan biaya sesi penulisan.",
        "rupiah",
    ),
    "studio.skills.repo_url": Label(
        "ai", A, "Repositori skill", "Skill di folder skills/ dipasang dan diperbarui otomatis."
    ),
    "studio.skills.repo_ref": Label("ai", A, "Branch repositori skill"),
    "studio.skills.sync_minutes": Label("ai", A, "Jeda cek repositori skill", "", "menit"),
    "studio.cost.video_usd": Label("ai", A, "Batas biaya per video", "Kosong: tanpa batas.", "USD"),
    "studio.cost.daily_usd": Label("ai", A, "Batas biaya per hari", "Kosong: tanpa batas.", "USD"),
    "studio.cost.preset_daily_usd": Label(
        "ai", A, "Batas biaya harian per preset", "Kosong: tanpa batas.", "USD"
    ),
    "studio.image.base_url": Label(
        "ai", A, "Alamat penyedia AI gambar", "Ubah hanya bila memakai router sendiri."
    ),
    "studio.image.model": Label("ai", A, "Model AI gambar"),
    "studio.image.price_usd": Label("ai", A, "Harga satu gambar AI", "Untuk catatan biaya.", "USD"),
    "studio.image.fallback_base_url": Label("ai", A, "Alamat penyedia gambar cadangan"),
    "studio.image.fallback_model": Label("ai", A, "Model gambar cadangan"),
    "studio.session.limit_minutes": Label(
        "ai",
        A,
        "Batas waktu menulis",
        "Sesi penulisan yang lebih lama dihentikan.",
        "menit",
    ),
    "studio.skill.repair_attempts": Label(
        "ai", A, "Percobaan AI memperbaiki rujukan skill", "", "kali"
    ),
    "visual.acquire.enabled": Label(
        "ai", A, "Cari model 3D dengan AI", "Mati: hanya jalur pabrik yang dipakai."
    ),
    "visual.acquire.max_tokens": Label(
        "ai",
        A,
        "Batas token per pencarian model 3D",
        "Pencarian berhenti bila melewati batas ini. Tidak bisa melebihi batas bawaan.",
        "token",
    ),
    "visual.acquire.max_minutes": Label("ai", A, "Batas waktu per pencarian model 3D", "", "menit"),
    "visual.acquire.max_download_mb": Label(
        "ai", A, "File model terbesar yang diunduh pencarian", "", "MB"
    ),
    "visual.acquire.router_base_url": Label("ai", A, "Alamat penyedia pencarian model"),
    "visual.acquire.router_model": Label("ai", A, "Model pencarian model 3D"),
    # Video
    "studio.image.strategy": Label(
        "video",
        B,
        "Sumber gambar pertama",
        "Yang dicoba lebih dulu untuk adegan tanpa foto.",
    ),
    "studio.render.renderer": Label(
        "video", A, "Mesin render", "Otomatis memilih mesin yang terpasang."
    ),
    "studio.render.long_limit_minutes": Label(
        "video",
        A,
        "Durasi maksimum video panjang",
        "Video lebih panjang butuh waktu render lebih lama.",
        "menit",
    ),
    "studio.animation.2d_enabled": Label(
        "video", B, "Animasi 2D", "Izinkan video beranimasi 2D bila ada worker yang cocok."
    ),
    "studio.package.nearby_picture": Label(
        "video",
        B,
        "Adegan tanpa gambar",
        "Meminjam gambar adegan terdekat, dengan peringatan, daripada menahan video.",
    ),
    "studio.schedule.backlog_limit": Label(
        "video",
        A,
        "Antrean video terjadwal",
        "Jadwal berhenti menambah video bila sebanyak ini belum diproses.",
        "video",
    ),
    "protection.logo.width_percent": Label(
        "video", A, "Lebar logo", "Persen dari lebar video.", "%"
    ),
    "protection.logo.opacity": Label("video", A, "Kepekatan logo"),
    "visual.model3d.generate": Label(
        "video",
        A,
        "Buat model 3D bila tidak ditemukan",
        "Hasilnya diberi label skematis.",
    ),
    "visual.model3d.wait_minutes": Label(
        "video",
        A,
        "Tunggu model 3D",
        "Setelah itu video memakai gambar.",
        "menit",
    ),
    "visual.model3d.generate_minutes": Label(
        "video", A, "Tambahan waktu membuat model 3D", "", "menit"
    ),
    "visual.model3d.shrink_minutes": Label("video", A, "Waktu mengecilkan model 3D", "", "menit"),
    "visual.model3d.max_source_triangles": Label(
        "video", A, "Batas face model katalog sebelum dikecilkan", "", "face"
    ),
    "visual.model3d.max_render_triangles": Label(
        "video", A, "Batas face model 3D saat render", "", "face"
    ),
    "visual.model3d.spin_rpm": Label(
        "video", A, "Kecepatan putar model 3D", "Putaran kaku bila beat tidak menyebut rpm.", "rpm"
    ),
    "visual.model3d.judge_model": Label("video", A, "Model penilai model 3D"),
    # Suara
    "studio.tts.voice": Label("suara", B, "Suara narator", "Berlaku mulai video berikutnya."),
    "studio.tts.engine": Label("suara", A, "Mesin suara"),
    "studio.tts.model": Label("suara", A, "Model suara"),
    # Penerbitan
    "studio.publish.privacy": Label(
        "penerbitan",
        B,
        "Unggah otomatis",
        "Video yang diunggah tanpa persetujuan Anda selalu privat.",
    ),
    "publish.youtube.privacy": Label(
        "penerbitan",
        B,
        "Siapa yang bisa melihat di YouTube",
        "Video publik selalu menunggu persetujuan Anda.",
    ),
    "publish.youtube.category_id": Label(
        "penerbitan", B, "Kategori YouTube", "Dipakai bila video tidak menentukannya."
    ),
    "publish.tiktok.enabled": Label("penerbitan", A, "Kirim ke TikTok"),
    "publish.tiktok.media_origin": Label("penerbitan", A, "Alamat media TikTok"),
    "publish.tiktok.media_ttl_minutes": Label(
        "penerbitan", A, "Masa berlaku tautan media TikTok", "", "menit"
    ),
    # Notifikasi
    "notify.telegram_chat_id": Label(
        "notifikasi", B, "Chat Telegram", "Tujuan pesan. Angka, atau @nama kanal."
    ),
    "notify.critical": Label("notifikasi", B, "Gangguan besar"),
    "notify.action": Label(
        "notifikasi", B, "Video perlu tindakan saya", "Misalnya saldo AI habis."
    ),
    "notify.failure": Label("notifikasi", B, "Tugas gagal atau tertahan"),
    "notify.publication": Label("notifikasi", B, "Hasil penerbitan"),
    "notify.completion": Label("notifikasi", B, "Video selesai", "Dikirim dalam ringkasan."),
    "notify.recovery": Label("notifikasi", A, "Pemulihan otomatis", "Dikirim dalam ringkasan."),
    "notify.daily": Label("notifikasi", A, "Ringkasan harian"),
    "notify.weekly": Label("notifikasi", A, "Ringkasan mingguan"),
    "notify.repeat": Label("notifikasi", A, "Ulangi pengingat selama masih tertahan"),
    "notify.quiet": Label(
        "notifikasi", A, "Jam tenang", "Pesan ditunda sampai selesai, kecuali gangguan besar."
    ),
    "notify.quiet_start": Label("notifikasi", A, "Jam tenang mulai"),
    "notify.quiet_hours": Label("notifikasi", A, "Lama jam tenang", "", "jam"),
    "notify.timezone": Label("notifikasi", A, "Zona waktu notifikasi"),
    "notify.daily_at": Label("notifikasi", A, "Jam ringkasan harian"),
    "notify.weekly_at": Label("notifikasi", A, "Jam ringkasan mingguan"),
    "notify.weekday": Label("notifikasi", A, "Hari ringkasan mingguan"),
    "notify.dashboard_base_url": Label(
        "notifikasi", A, "Alamat dasbor di pesan", "Tautan yang dikirim dalam notifikasi."
    ),
    "exec.hold_reminder_seconds": Label("notifikasi", A, "Pengingat tugas tertahan", "", "detik"),
    # Sistem
    "features.publishing": Label(
        "penerbitan",
        B,
        "Unggah ke tujuan",
        "Mati: tidak ada video yang dikirim ke tujuan mana pun, sampai Anda menyalakannya lagi. "
        "Video publik tetap butuh persetujuan Anda.",
    ),
    "system.session_hours": Label(
        "sistem",
        B,
        "Lama login",
        "Setelah itu Anda diminta masuk lagi. Berlaku untuk login berikutnya.",
        "jam",
    ),
    "intake.workflow_key": Label("sistem", A, "Alur untuk paket editorial"),
    "intake.render_workflow_key": Label("sistem", A, "Alur untuk paket dengan bahan render"),
    "studio.submission.max_kib": Label(
        "sistem", A, "Ukuran kiriman editorial terbesar", "Dari agen luar.", "KiB"
    ),
    "exec.max_executions": Label(
        "sistem", A, "Percobaan per tugas", "Percobaan pertama ditambah ulangannya.", "kali"
    ),
    "exec.worker_concurrency": Label("sistem", A, "Tugas bersamaan per worker", "", "tugas"),
}
