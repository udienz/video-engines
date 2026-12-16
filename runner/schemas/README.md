# Schemas

Skema editorial menggunakan JSON Schema Draft 2020-12. Skema ini merupakan validasi awal struktur editorial, bukan kontrak API final Video Engines.

- editorial-entity.schema.json — metadata umum.
- topic.schema.json — Topic.
- taxonomy.schema.json — bentuk klasifikasi taxonomy pada Topic.
- research-package.schema.json — Research Package, claim ledger, dan source register.
- editorial-concept.schema.json — Editorial Concept.
- story-treatment.schema.json — Story Treatment.
- deliverable-brief.schema.json — Deliverable Brief.
- production-handoff.schema.json — Production Handoff.
- production-handoff.v2.schema.json — Production Handoff versi 2 untuk satu Video (`id` = `video_id`); salinan bagian `package` kontrak intake versi 2 Video Engines.
- family.schema.json, video.schema.json, series.schema.json — front matter `FAMILY.md`, `VIDEO.md`, dan `series/SER-*.md` ([Layout Video](../docs/video-layout.md)). Aturan lintas berkas (keunikan, susunan `video_id`) diperiksa `scripts/video_manifest.py validate`.
- visual-plan.v1.schema.json — Visual Plan, disimpan di `video.visual_plan` pada `deliverables/*.scenes.json`. Aturan yang tidak bisa dinyatakan skema (kontinuitas waktu, batas durasi, pengulangan asset, integritas bukti) ada di `scripts/visual_plan.py`.
- studio-preset.v1.schema.json — preset format untuk Studio (`config/presets/*.json`), disinkronkan ke Video Engines lewat `python -m ve_api.studio.presets sync`. Salinan persis kontrak `studio-preset.v1` di Video Engines.

Taxonomy hanya didefinisikan pada Topic. Research Package dan Concept merujuk melalui `topic_id`; Story Treatment melalui Concept; Deliverable dan Production Handoff mengikuti relasi Topic/Deliverable. Jangan menduplikasi taxonomy di artefak turunan.

Validasi skema tidak otomatis memeriksa apakah referensi ID benar-benar ada, apakah sumber mendukung klaim, apakah aset memiliki hak, atau apakah approver berwenang. Pemeriksaan lintas dokumen dan review manusia tetap diperlukan. Perubahan kontrak handoff harus dikoordinasikan dengan Video Engines.
