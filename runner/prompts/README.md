# Prompt

Kumpulan prompt yang dapat digunakan kembali dan memiliki versi:
- [Editorial Intake](editorial-intake.md) — membantu agent mengubah ide menjadi draf Topic.
- [Studio develop](studio-develop.md), [revise](studio-revise.md), [translate](studio-translate.md), [discover](studio-discover.md), [scene_visual](studio-scene_visual.md) — prompt tugas Video Studio yang dijalankan runner lewat `claude -p` (mode Studio di skill `video-write`, `video-rewrite`, `video-translate`).
- [Scheduler harian](scheduler-daily.md) — prompt baseline scheduler editorial harian (`claude -p` di host). `run.sh` di claude-project membacanya dari clone scheduler (`prompts/scheduler-daily.md`) dan keluar dengan galat bila berkas hilang atau kosong.

Prompt tidak menggantikan kebijakan kanonis dalam Piagam Editorial, siklus hidup, profil brand, dan standar riset. Selalu baca sumber tersebut sebelum menjalankan prompt.
