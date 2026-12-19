# Katalog template scene 3D

Salinan kanonik manifest template 3D. Kodenya ada di `udienz/video-engines`
(`workers/render/local/remotion/src/three/templates/`); folder ini hanya memuat manifest yang dibaca
planner (`scripts/template_catalog.py`).

Satu folder per template, berisi `template.json`: id, versi, kata kunci, jenis shot yang cocok,
durasi maksimum dan durasi minimum yang disarankan, parameter beserta rentangnya, dan kamera bawaan. `deterministic` harus `true`.

Aturan pemilihan: planner mencocokkan kata kunci dengan teks shot dan `emphasis`. Skor tertinggi menang;
seri atau tanpa kecocokan membuat shot tetap 2D. Sejak [Engines #404](https://github.com/udienz/video-engines/pull/404),
`min_ms` dan `max_ms` menjadi saran keterbacaan bagi worker. Jika durasi shot hasil penyelarasan
narasi berada di luar rentang itu, worker tetap merender shot dan menyesuaikan laju animasinya.
Saat memilih template, planner masih memakai `max_ms` seperti dijelaskan di bawah.

Label bukti untuk gambar 3D hanya `konseptual`, `rekonstruksi`, atau `data-derived`.

`SHA256SUMS` mengunci isi manifest. Ubah manifest, lalu jalankan ulang `sha256sum */template.json > SHA256SUMS`
di folder ini. Salinan di engines harus sama persis; tes di kedua repo membandingkan checksum.

Mode planner (`plan_visuals.py --three-d`): `off` tanpa 3D; `match` hanya bila kata kunci shot cocok (seri atau tanpa
kecocokan tetap 2D); `prefer` (bawaan CLI) juga memakai kata kunci seluruh narasi adegan bagi shot yang tidak cocok sendiri,
dan mengubah shot ilustratif (`footage_illustrative`, `still_image`) menjadi 3D berlabel `konseptual` dengan syarat yang
sama. Bila shot maupun adegan tidak cocok dengan template mana pun, shot tetap 2D. Shot lebih panjang dari `max_ms` template tidak dipilih untuk template itu; durasi pendek tidak pernah menolak 3D.
Bila dua template sama kuat, `prefer` memilih yang `priority` di manifestnya lebih tinggi (bawaan 0; `phyllotaxis` 1); tanpa keunggulan satu template, shot tetap 2D. Planner belum mengisi `params` dari narasi: parameter selain bawaan diisi tangan di `animation_brief.render.params`.

Template: `orbit_object` (satu objek berputar), `exploded_assembly` (bagian rakitan bergeser), `phyllotaxis` (daun atau biji
muncul satu per satu mengelilingi batang dengan sudut tetap; `angle_deg` bawaan 137,5, `count`, `item`, `reveal`). Label bukti
untuk `phyllotaxis` adalah `konseptual`: ini model, bukan pengukuran.

`solar_system` (Matahari–Bumi, rambatan sinyal, lintasan tangensial) dipakai untuk diagram eksperimen pikiran. Jarak dan waktunya skematis, bukan skala fisik. Label buktinya `konseptual`.

Untuk shot konseptual berdurasi 2 sampai 20 detik, gunakan `phone_mockup@1` untuk ponsel dengan layar sintetis (`turns`), `city_blocks@1` untuk gedung dengan tata letak tetap menurut seed (`floors`), dan `wave_field@1` untuk gelombang pada kisi (`cycles`). Ketiganya menerima `color` dan `background`.

Studio packaging reads explicit owner selections from `.studio/scene-visuals.json`.
Sculta and uploaded models are carried by SHA-256 and packaged offline.
The planner can discover procedural templates by scene keywords. Model showcase
and scale comparison require explicit model selection. Check corresponding
manifest hashes in both Engines adapters before merging a catalog change.

For Studio Full 3D, use `compose@1` with `perspective` when reviewed templates cannot fit every scene. Keep requested motion. Add a character only when the brief or narrative requires it; depict the subject itself for science scenes, never a filler mascot. Use an appropriate approved character asset where supported, or a `figure` for a necessary character outside a fixed cast. See the [compose contract](../compose/README.md).
