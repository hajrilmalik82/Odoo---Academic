# Campus Academic ERP (SIAKAD) — Odoo 19

Suite modul ERP Akademik Perguruan Tinggi (SIAKAD) untuk **Odoo 19** (Single-Company Architecture).

## Arsitektur Modul

| Modul | Peran | Dependensi Utama |
|---|---|---|
| `campus_core` | Master data akademik (Fakultas, Prodi, Mata Kuliah, Tahun Ajaran, Kelas, Jadwal, Ruangan), KRS, KHS, Transkrip PDF, RBAC inti. | `base`, `hr`, `mail` |
| `campus_employees` | Peran akademik dosen & staf TU (`hr.employee`), yurisdiksi berbasis `campus.jurisdiction`, penugasan dosen wali, guard mutasi/arsip dosen. | `campus_core`, `hr` |
| `campus_pmb` | Penerimaan Mahasiswa Baru (PMB), biaya & verifikasi berkas, REST API publik (`/api/admission/*`), provisioning NIM & akun portal via `auth_signup`. | `campus_core`, `campus_employees`, `auth_signup`, `portal` |
| `campus_portal` | Portal Mahasiswa (`/my/krs`, `/my/khs`) untuk pengisian KRS mandiri, cek kuota kursi, dan unduh PDF KRS/KHS/Transkrip. | `campus_core`, `portal` |
| `campus_thesis` | Manajemen Skripsi/Tugas Akhir, bimbingan, verifikasi berkas Yudisium, persetujuan berjenjang (Pembimbing → PA → Dekan), dan jadwal Wisuda. | `campus_core`, `campus_employees`, `portal` |
| `campus_website` | Halaman depan dokumentasi SIAKAD dan tata letak website produksi. | `campus_core`, `website` |
| `campus_portfolio_demo` | *(Opsional / Demo Only)* Showcase portofolio & sidebar demo login. **Jangan dipasang di database produksi.** | `campus_core`, `campus_website` |

```text
campus_core
 ├── campus_employees
 │    ├── campus_pmb
 │    └── campus_thesis (also depends on portal)
 ├── campus_portal (depends on portal)
 └── campus_website (depends on website)
      └── campus_portfolio_demo (demo only, also depends on campus_core)
```

## Instalasi

```bash
$HOME/odoo-dev/odoo-19/venv-19/bin/python $HOME/odoo-dev/odoo-19/odoo-bin \
  -c $HOME/odoo-dev/odoo-19/odoo.conf \
  -d <database> \
  -i campus_core,campus_website,campus_employees,campus_pmb,campus_portal,campus_thesis \
  --stop-after-init
```

Tambahkan `--with-demo` jika ingin memuat data contoh kampus.

## Catatan Keamanan Produksi

1. **Single-Company:** Suite ini dirancang untuk deployment satu institusi (single-company).
2. **CORS PMB (`campus_pmb.cors_origin`):** Default bersifat **fail-closed** (`""`). Konfigurasikan parameter sistem `campus_pmb.cors_origin` dengan daftar origin frontend PMB yang diizinkan (dipisah koma) sebelum mengaktifkan form publik.
3. **Reverse Proxy & Rate Limiting:** Aktifkan `proxy_mode = True` di `odoo.conf` dan pasang rate limiting di Nginx/WAF untuk endpoint publik `/api/admission/submit`.
4. **Modul Demo & Third-Party:** Jangan memasang `campus_portfolio_demo` pada database produksi. Modul pihak ketiga/pengembangan (seperti `login_as_any_user` dan `web_responsive`) sebaiknya dipisahkan ke direktori `extra-addons` tersendiri saat deployment produksi.

## Menjalankan Test Suite & Quality Gate

```bash
# Backend & route tests untuk seluruh 6 modul inti
./jalankan-test.sh -d academic-19

# Uji modul tertentu saat pengembangan
./jalankan-test.sh -d academic-19 -u campus_core

# Static linter (ruff + pylint-odoo + validasi XML)
./jalankan-lint.sh
```

## Sinkronisasi Terjemahan (`.pot` / `id.po`)

Setelah mengubah string UI/error, ekspor ulang `.pot` per modul dari database yang sudah ter-upgrade:

```bash
$HOME/odoo-dev/odoo-19/venv-19/bin/python $HOME/odoo-dev/odoo-19/odoo-bin i18n export \
  -c $HOME/odoo-dev/odoo-19/odoo.conf -d academic-19 \
  campus_core campus_employees campus_pmb campus_portal campus_thesis campus_website
```
