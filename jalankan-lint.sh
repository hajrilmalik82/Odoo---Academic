#!/usr/bin/env bash
#
# Jalankan static quality gate (ruff, pylint-odoo, dan validasi XML)
# untuk seluruh 7 modul kustom Campus Academic ERP (Odoo 19).
# Tidak menyentuh database dan tidak mengubah file kode.
#
#   ./jalankan-lint.sh
#
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

ODOO_DIR="${ODOO_DIR:-$HOME/odoo-dev/odoo-19}"
VENV_BIN="${VENV_BIN:-$ODOO_DIR/venv-19/bin}"
PYTHON="${PYTHON:-$VENV_BIN/python}"
RUFF="${RUFF:-$VENV_BIN/ruff}"
PYLINT="${PYLINT:-$VENV_BIN/pylint}"

MODUL=(
    campus_core
    campus_employees
    campus_pmb
    campus_portal
    campus_thesis
    campus_website
    campus_analytics
    campus_portfolio_demo
)

# Aturan administratif OCA & kosmetik yang tidak relevan untuk proyek non-OCA:
#   C8101: manifest-required-author (mewajibkan 'Odoo Community Association (OCA)')
#   C8103: manifest-deprecated-key ('description' di manifest)
#   C8116: manifest-superfluous-key ('installable'/'application'/'auto_install')
#   W8113: attribute-string-redundant (string='Subject' pada subject_id)
#   W8163: no-search-all (tabel lookup kecil seperti grade scale & credit limit)
#   W8301: translation-not-lazy (% di luar env._() yang masih valid di Odoo 19)
#   W8106: method-required-super (copy() yang sengaja menolak duplikasi)
#   E8140: no-raise-unlink (guard unlink bisnis yang sengaja melempar ValidationError)
#   R8180: consider-merging-classes-inherited (pemecahan SRP hr.employee yang disengaja)
#   W8150: odoo-addons-relative-import (import lintas/absolut di test)
PYLINT_SKIP="C8101,C8103,C8116,W8113,W8163,W8301,W8106,E8140,R8180,W8150"

OVERALL=0

echo "========================================"
echo "[1/3] Ruff (Python static check)"
echo "========================================"
if [ -x "$RUFF" ]; then
    if "$RUFF" check .; then
        echo "HIJAU [RUFF]: 0 error"
    else
        echo "MERAH [RUFF]: ditemukan peringatan di atas"
        OVERALL=1
    fi
else
    echo "LEWATI [RUFF]: tidak ditemukan di $RUFF (pasang: $VENV_BIN/pip install ruff)"
    OVERALL=1
fi
echo

echo "========================================"
echo "[2/3] Pylint-Odoo (Odoo 19 rules)"
echo "========================================"
if [ -x "$PYLINT" ]; then
    if "$PYLINT" --load-plugins=pylint_odoo -d all -e odoolint -d "$PYLINT_SKIP" "${MODUL[@]}"; then
        echo "HIJAU [PYLINT-ODOO]: lolos 100%"
    else
        echo "MERAH [PYLINT-ODOO]: ditemukan peringatan di atas"
        OVERALL=1
    fi
else
    echo "MERAH [PYLINT-ODOO]: tidak ditemukan di $PYLINT (pasang: $VENV_BIN/pip install pylint-odoo)"
    OVERALL=1
fi
echo

echo "========================================"
echo "[3/3] Validasi XML (semua modul kampus)"
echo "========================================"
if "$PYTHON" -c "
import pathlib, sys, xml.etree.ElementTree as ET
root = pathlib.Path('.')
count = 0
for mod in sys.argv[1:]:
    for x in sorted((root / mod).rglob('*.xml')):
        ET.parse(str(x))
        count += 1
print(f'HIJAU [XML]: {count} file XML valid')
" "${MODUL[@]}"; then
    :
else
    echo "MERAH [XML]: ada file XML yang tidak valid"
    OVERALL=1
fi
echo

if [ "$OVERALL" -eq 0 ]; then
    echo "========================================"
    echo "HASIL AKHIR: HIJAU (semua lint lolos)"
    echo "========================================"
else
    echo "========================================"
    echo "HASIL AKHIR: MERAH (periksa temuan di atas)"
    echo "========================================"
fi
exit "$OVERALL"
