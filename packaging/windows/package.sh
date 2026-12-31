#!/usr/bin/env bash
# Builds dist/bbport-windows/ (and dist/bbport-windows.zip): Bloodborne.exe (the launcher, frozen
# with PyInstaller so players need no Python), bb-probe.exe with the MSYS2 CLANG64 DLLs it needs,
# the preparation scripts and run.py. Run from an MSYS2 CLANG64 shell after `bash build.sh`.
# Freezing uses Windows Python 3.14 only (PYTHON_VERSION below; python.org's installer or the Python
# install manager, `py -3.14`; WINPYTHON overrides) and a private venv in
# out/pyenv with PyInstaller. Includes the pinned fsr4vk provider and licenses, plus a
# corresponding-source ZIP beside the Windows ZIP. FSR 4 assets in fsr4_shaders/ are included when present.
set -euo pipefail
cd -- "$(dirname -- "$0")/../.."
source ./msys2-env.sh
zip_only=0
if [[ ${1:-} == --zip-only ]]; then
    zip_only=1
elif [[ $# != 0 ]]; then
    echo 'Usage: bash packaging/windows/package.sh [--zip-only]' >&2
    exit 1
fi
[[ -f out/bb-probe.exe && -f out/bb-gpu-capabilities.exe && -f out/bb-fg401-capabilities.exe && -f out/bb-play.exe ]] || { echo 'Build first: bash build.sh' >&2; exit 1; }

# A Windows Python (not MSYS2's) for PyInstaller, always of this minor version: it names the DLL in _internal
# (python314.dll). 1.9.5 was frozen with 3.12 and 1.9.6 with 3.14, whichever was found first, and an installation
# with files of both cannot start ("Failed to import encodings module"). Change it on purpose, with a release.
PYTHON_VERSION=3.14
python=${WINPYTHON:-}
if [[ -z $python ]]; then
    folder=Python${PYTHON_VERSION/./}
    local_appdata=${LOCALAPPDATA:-/c/Users/$USER/AppData/Local}
    for candidate in "/c/$folder/python.exe" "/c/Program Files/$folder/python.exe" \
                     "$local_appdata/Programs/Python/$folder/python.exe" \
                     "$local_appdata/Python/pythoncore-$PYTHON_VERSION-64/python.exe"; do
        [[ -x $candidate ]] && python=$candidate
    done
fi
# The Python launcher knows the versions the Python install manager put elsewhere.
if [[ -z $python ]] && command -v py >/dev/null 2>&1; then
    found_py=$(py -"$PYTHON_VERSION" -c 'import sys; print(sys.executable)' 2>/dev/null | tr -d '\r' || true)
    if [[ -n $found_py ]]; then python=$(cygpath -u "$found_py"); fi
fi
[[ -n $python ]] || {
    echo "Need Python $PYTHON_VERSION for Windows (python.org) or WINPYTHON=path\\to\\python.exe" >&2; exit 1; }
minor_of() { "$1" -c 'import sys; print("%d.%d" % sys.version_info[:2])' | tr -d '\r'; }
found=$(minor_of "$python")
if [[ $found != "$PYTHON_VERSION" ]]; then
    echo "$python is Python $found; the launcher is frozen with Python $PYTHON_VERSION (PYTHON_VERSION in $0)" >&2
    exit 1
fi
# Windows Python needs USERPROFILE (some MSYS2 shells start without it).
export USERPROFILE=${USERPROFILE:-$(cygpath -w "/c/Users/$(id -un)")}
# A venv made with another Python earlier would freeze that one: it is made anew.
if [[ -x out/pyenv/Scripts/python.exe && $(minor_of out/pyenv/Scripts/python.exe) != "$PYTHON_VERSION" ]]; then
    echo "out/pyenv has Python $(minor_of out/pyenv/Scripts/python.exe): made anew with $PYTHON_VERSION" >&2
    rm -rf out/pyenv
fi
if [[ ! -x out/pyenv/Scripts/python.exe ]]; then
    "$python" -m venv out/pyenv
fi
# Pillow draws the launcher's look (launcher/bbport_theme.py) and scales the cover art.
out/pyenv/Scripts/python.exe -m pip install -q --disable-pip-version-check pyinstaller pillow
echo "Freezing the launcher with Python $(minor_of out/pyenv/Scripts/python.exe)," \
     "PyInstaller $(out/pyenv/Scripts/python.exe -m PyInstaller --version | tr -d '\r')"
# The scripts run inside Bloodborne.exe (--script): the standard modules they import come along.
hidden=()
for module in argparse base64 bisect collections contextlib hashlib json re shutil struct tempfile \
              xml.etree.ElementTree urllib.request ctypes.wintypes; do
    hidden+=(--hidden-import "$module")
done
# Fail in a console-only frozen check before launching any windowed test. This
# catches missing SSL data/native libraries that an unfrozen Python test misses.
out/pyenv/Scripts/python.exe -m PyInstaller --noconfirm --clean --log-level WARN --console \
    --name launcher-runtime-check --distpath out/pyi-check --workpath out/pyi-check-work \
    --specpath out/pyi-check-work --paths "$(cygpath -w "$PWD/launcher")" \
    "$(cygpath -w "$PWD/packaging/windows/check_launcher_runtime.py")"
out/pyi-check/launcher-runtime-check/launcher-runtime-check.exe
out/pyenv/Scripts/python.exe -m PyInstaller --noconfirm --clean --log-level WARN --windowed \
    --name Bloodborne --icon "$(cygpath -w "$PWD/launcher/bloodborne.ico")" --distpath out/pyi-dist \
    --workpath out/pyi-work --specpath out/pyi-work --paths "$(cygpath -w "$PWD/scripts")" "${hidden[@]}" \
    --add-data "$(cygpath -w "$PWD/launcher/assets");assets" \
    "$(cygpath -w "$PWD/launcher/bbport_launcher_win.py")"
# Compare native files/data first, then check Python imports in the actual bundle
# through its existing --script role. The console runner limits it to 30 seconds.
out/pyi-check/launcher-runtime-check/launcher-runtime-check.exe --launcher \
    "$(cygpath -w "$PWD/out/pyi-dist/Bloodborne/Bloodborne.exe")" \
    "$(cygpath -w "$PWD/packaging/windows/check_launcher_runtime.py")"

# The package is assembled in a fresh staging folder and zipped from there; dist/bbport-windows
# (a playable copy that may hold saves and settings) is only refreshed afterwards.
dest=out/stage/bbport-windows
rm -rf -- out/stage
mkdir -p "$dest/bin" "$dest/launcher"
cp -r out/pyi-dist/Bloodborne/. "$dest/"
llvm-strip -o "$dest/Play Bloodborne.exe" out/bb-play.exe
cp launcher/bloodborne.ico launcher/bloodborne.png "$dest/launcher/"
# The executables without debug information (out/ keeps the symbols for crash reports).
for exe in bb-probe.exe bb-gpu-capabilities.exe bb-fg401-capabilities.exe; do
    llvm-strip --strip-debug -o "$dest/bin/$exe" "out/$exe"
done
# Every DLL the executables load from the CLANG64 tree (SDL3, FFmpeg, ...). Not the Vulkan loader:
# the game uses the one the graphics driver installs in System32, as every release so far. On a PC
# with a graphics driver ldd finds that one; a build machine without one (CI) would ship CLANG64's.
ldd "$dest/bin/bb-probe.exe" "$dest/bin/bb-gpu-capabilities.exe" "$dest/bin/bb-fg401-capabilities.exe" |
    awk '/\/clang64\/bin\// && !/vulkan-1\.dll/ {print $3}' | sort -u | while read -r dll; do
        cp -u "$dll" "$dest/bin/"
    done
cp -r scripts patches "$dest/"
# FSR 4.1.1: the original AMD DX12 runtime, loaded dynamically beside bb-probe.exe.
# The first build downloads AMD's SDK archive; subsequent builds verify the cached DLL.
out/pyenv/Scripts/python.exe packaging/windows/fetch_fsr411_dx12.py
cp out/fsr411-dx12/amd_fidelityfx_upscaler_dx12.dll "$dest/bin/"
# SDK 2.4 is separate: retain the original FSR4.1.1 and FG libraries above/below.
out/pyenv/Scripts/python.exe packaging/windows/fetch_fsr24_upscaling.py
mkdir -p "$dest/bin/fsr24"
cp out/fsr24/amd_fidelityfx_upscaler_dx12.dll out/fsr24/amd_fidelityfx_upscaler_vk.dll "$dest/bin/fsr24/"
out/pyenv/Scripts/python.exe packaging/windows/fetch_fg401_dx12.py
cp out/fsr411-dx12/amd_fidelityfx_framegeneration_dx12.dll \
   out/fsr411-dx12/amd_fidelityfx_loader_dx12.dll out/fsr411-dx12/D3D12Core.dll "$dest/bin/"
# SDK 2.4 FG is independent from the retained upscaling and 4.0.1 libraries.
out/pyenv/Scripts/python.exe packaging/windows/fetch_fg402_sdk24.py
mkdir -p "$dest/bin/fsr24"
cp out/fsr24/amd_fidelityfx_framegeneration_dx12.dll "$dest/bin/fsr24/"
# Vulkan FSR 4.1.1: share the launcher's pinned provider and file checks. Cache the
# provider and its corresponding source so subsequent package builds work offline.
out/pyenv/Scripts/python.exe packaging/windows/prepare_fsr4vk.py --stage "$dest/fsr4vk"
# Legacy CPU (Intel 3rd generation and older): the translation plan scripts/cpu_compat.py applies.
mkdir -p "$dest/tools" && cp tools/legacy-cpu-plan.json "$dest/tools/"
cp run.py LICENSE README.md packaging/windows/README-Windows.txt "$dest/"
cp recomplauncher.json "$dest/"
# Offline Chalice Glyphs (docs/LOCAL_CHALICE.md): the glyph catalog beside bb-probe.exe.
mkdir -p "$dest/bin/LocalChalice"
cp data/local_chalice/catalog.bin "$dest/bin/LocalChalice/"
# Player help only; technical validation stays in docs/development in the repository.
mkdir -p "$dest/docs"
cp docs/RX6000_OBJECT_MOTION.md "$dest/docs/"
# The BB Report Tool the Discord helpers ask for: Help > Save a report runs it; a double-click does too.
cp packaging/windows/BB-Report-Tool.bat "$dest/"
# Seamless co-op (BBSC 1.0.0's co-op, github.com/CLSAMG22/BBSC, GPL-2.0) for the launcher's Seamless co-op page
# (launcher/bbport_yharnam.py): this port's own engine built with BBSC's co-op and network code, a program of its
# own (out/bb-probe-seamless.exe; the normal bb-probe.exe never changes), and from BBSC's release (out/seamless,
# scripts/fetch_yharnam.py) only what the launcher uses: the event tool and its reference, the party HUD patcher
# and its icons, BBSC's licences. Named files only: out/seamless may hold a launcher's game view (junctions into
# the whole game, which cp -r follows: it filled the disk once).
# Without them, 0.0.2's launcher and mod from out/bbsc, which run this port's engine; neither when both are missing.
# BB_SEAMLESS_EXE names the seamless engine when it was built elsewhere (its own source copy).
seamless_exe=${BB_SEAMLESS_EXE:-out/bb-probe-seamless.exe}
if [[ -f $seamless_exe && -f out/seamless/tools/party_boss_events.py ]]; then
    llvm-strip --strip-debug -o "$dest/bin/bb-probe-seamless.exe" "$seamless_exe"
    # The CLANG64 DLLs it loads besides the normal engine's (BBSC's network code: abseil's logging).
    ldd "$dest/bin/bb-probe-seamless.exe" | awk '/\/clang64\/bin\// && !/vulkan-1\.dll/ {print $3}' | sort -u |
        while read -r dll; do cp -u "$dll" "$dest/bin/"; done
    mkdir -p "$dest/seamless/tools" "$dest/seamless/scripts"
    cp out/seamless/tools/party_boss_events.py "$dest/seamless/tools/"
    cp out/seamless/scripts/hud_patch.py out/seamless/scripts/party_hud_icons.bin "$dest/seamless/scripts/"
    for name in event-reference.json LICENSE CREDITS.txt VERSION.txt bbport-seamless.txt; do
        if [[ -f out/seamless/$name ]]; then cp "out/seamless/$name" "$dest/seamless/"; fi
    done
    if [[ -d out/seamless/licenses ]]; then cp -r out/seamless/licenses "$dest/seamless/"; fi
elif [[ -f out/bbsc/bbsc-launch.exe ]]; then
    cp -r out/bbsc "$dest/bbsc"
fi
if [[ -d fsr4_shaders ]]; then cp -r fsr4_shaders "$dest/"; fi
# PLAY BETA (launcher/bbport_two_play.py): the new engine, a program of its own made elsewhere. BB_NEW_ENGINE names its
# folder (bb-probe.exe, engine.ini, engine\). Without it the launcher has its one PLAY.
if [[ -n ${BB_NEW_ENGINE:-} ]]; then
    [[ -f $BB_NEW_ENGINE/bb-probe.exe ]] || { echo "No bb-probe.exe in BB_NEW_ENGINE ($BB_NEW_ENGINE)" >&2; exit 1; }
    mkdir -p "$dest/bin-new-engine"
    cp -r "$BB_NEW_ENGINE/." "$dest/bin-new-engine/"
else
    echo "BB_NEW_ENGINE is not set: no PLAY BETA in this package" >&2
fi
# DLSS (NVIDIA RTX): the MSVC-built bridge and NVIDIA's runtime, next to bb-probe.exe
# (packaging/windows/build_dlss.sh). Without them the DLSS option stays unavailable.
if [[ -f out/bbport_dlss.dll && -f out/nvngx_dlss.dll ]]; then
    cp out/bbport_dlss.dll out/nvngx_dlss.dll "$dest/bin/"
    if [[ -f out/nvngx_dlssg.dll ]]; then cp out/nvngx_dlssg.dll "$dest/bin/"; fi
    mkdir -p "$dest/licenses" && cp out/NVIDIA-DLSS-LICENSE.txt "$dest/licenses/"
    cp gpu/dlss_bridge/LICENSE.txt "$dest/licenses/bbport_dlss-LICENSE.txt"
else
    echo "DLSS bridge not built (packaging/windows/build_dlss.sh): no DLSS in this package" >&2
fi
# Online co-op: the libraries compiled in (wepoll, cpp-httplib) and the MSYS2 DLLs it loads.
mkdir -p "$dest/licenses"
cp gpu/third_party/wepoll/LICENSE "$dest/licenses/wepoll-LICENSE.txt"
cp gpu/third_party/httplib/LICENSE "$dest/licenses/cpp-httplib-LICENSE.txt"
cp packaging/windows/licenses/*.txt "$dest/licenses/"
cp packaging/windows/licenses/AMD-FSR-SDK-*.md "$dest/licenses/"
cp data/local_chalice/LICENSE-BB.Chalices.Reborn.txt "$dest/licenses/"
# Setup and provider requirements must be available in the downloaded package too.
mkdir -p "$dest/docs"
cp docs/FSR41_WINDOWS.md docs/FSR411_WINDOWS.md docs/OBJECT_MOTION_CACHE.md docs/ML_FRAME_GENERATION_WINDOWS.md "$dest/docs/"
cp docs/FSR24_UPSCALING.md "$dest/docs/"
cp docs/SDK24_ML_FG.md "$dest/docs/"
mkdir -p "$dest/docs/benchmarks"
cp docs/benchmarks/fsr411-vulkan-20261016.json "$dest/docs/benchmarks/"
cp docs/benchmarks/object-motion-cache-20261016.json docs/benchmarks/fsr-sewer-20261016.json "$dest/docs/benchmarks/"
cp docs/benchmarks/fsr411-sharpen-warehouse-20261020.json "$dest/docs/benchmarks/"
cp docs/benchmarks/ml-fg401-20261017.json "$dest/docs/benchmarks/"
cp docs/benchmarks/mlfg-sharpen-warehouse-20261020.json "$dest/docs/benchmarks/"
cp docs/benchmarks/ml-fg401-profile.ini "$dest/docs/benchmarks/"
cp launcher/assets/fonts/Cinzel-OFL.txt "$dest/licenses/Cinzel-OFL.txt"  # the launcher's fonts
cp launcher/assets/fonts/Inter-LICENSE.txt "$dest/licenses/Inter-OFL.txt"
# Where the online code comes from (shadPS4 0.20, Awaken's port).
cp gpu/bbnet/SHADNET-PORT.md "$dest/licenses/online-code-NOTICE.md"
for package in protobuf abseil-cpp openssl miniupnpc zlib; do
    license=/clang64/share/licenses/$package/LICENSE
    if [[ -f $license ]]; then cp "$license" "$dest/licenses/$package-LICENSE.txt"; fi
done
find "$dest" -name __pycache__ -prune -exec rm -r {} +
# The program files of this version (bbport-files.json): run.py and Help find mixed versions with it.
out/pyenv/Scripts/python.exe scripts/package_files.py --write "$dest" "$(sed -n "s/^VERSION = '\(.*\)'$/\1/p" launcher/bbport_launcher_win.py)"
if [[ -d $dest/bin-new-engine ]]; then  # its programs belong to this version as well
    out/pyenv/Scripts/python.exe -c 'import json, sys; from pathlib import Path; sys.path.insert(0, "scripts")
from package_files import MANIFEST, SKIP, digest
port = Path(sys.argv[1]); listed = json.loads((port / MANIFEST).read_text(encoding="utf-8"))
for path in sorted((port / "bin-new-engine").rglob("*")):
    if path.suffix.lower() in (".exe", ".dll") and not path.name.lower().startswith(SKIP):
        listed["files"][path.relative_to(port).as_posix()] = digest(path)
(port / MANIFEST).write_text(json.dumps(listed, indent=1) + "\n", encoding="utf-8")' "$dest"
fi
mkdir -p dist
# Publish this source archive alongside the Windows ZIP; SOURCE.txt names both the
# companion archive and its original download. Keep it outside the playable folder.
cp out/fsr4vk/fsr4vk-v0.4.3-amdfix-src.zip dist/
rm -f dist/bbport-windows.zip
# Use the same Python as the frozen launcher build; no PowerShell Archive module
# dependency (and no Compress-Archive 2 GiB per-file limit).
out/pyenv/Scripts/python.exe -c \
    "import shutil; shutil.make_archive('dist/bbport-windows', 'zip', 'out/stage')"

# Build/CI validation can create the ZIP without touching a playable copy.
if [[ $zip_only == 1 ]]; then
    du -sh "$dest" dist/bbport-windows.zip
    exit 0
fi

# Refresh dist/bbport-windows, keeping what players create there (saves, settings, mods), and
# only while nothing runs from it: deleting a running launcher's files breaks it.
play=dist/bbport-windows
running=$(powershell -NoProfile -Command \
    "@(Get-Process | Where-Object { \$_.Path -like '$(cygpath -w "$PWD/$play")\\*' }).Count" | tr -d '\r')
if [[ ${running:-0} != 0 ]]; then
    echo "dist/bbport-windows is in use ($running processes): not refreshed; the zip is ready." >&2
else
    mkdir -p "$play"
    # BBSC writes its own data beside its program (the save backups before it changes a character, logs,
    # its world state): kept too, only its program files are replaced.
    if [[ -d $play/bbsc ]]; then
        find "$play/bbsc" -mindepth 1 -maxdepth 1 -type f -exec rm -f {} +
    fi
    # seamless\ holds the player's BBSC characters (user) and the co-op game view, junctions into the game that
    # rm -rf walks into: only its program goes, link-safe (bbport_yharnam.clear_program).
    if [[ -d $play/seamless ]]; then
        out/pyenv/Scripts/python.exe -I -c 'import sys; sys.path.insert(0, "launcher"); import bbport_yharnam
bbport_yharnam.clear_program(sys.argv[1])' "$play/seamless"
    fi
    find "$play" -mindepth 1 -maxdepth 1 ! -name user ! -name mods ! -name bbport.ini ! -name bbsc ! -name seamless \
        ! -name fsr4vk ! -name input.ini ! -name mods.json ! -name patches.json ! -name last_run.log -exec rm -rf {} +
    cp -r "$dest/." "$play/"
fi
du -sh "$dest" dist/bbport-windows.zip
