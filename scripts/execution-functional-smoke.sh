#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Offline functional tests with synthetic files; no persistent mounts.
set -euo pipefail
[[ -z "${CONTAINER_HOST:-}" && -z "${CONTAINER_CONNECTION:-}" ]]
podman() { command podman --remote=false "$@"; }
[[ $EUID != 0 && "$(podman info --format '{{.Host.Security.Rootless}}')" == true ]] || { echo 'Rootless Podman required.' >&2; exit 1; }
[[ "$(getenforce)" == Enforcing ]] || { echo 'SELinux must be enforcing.' >&2; exit 1; }
image=localhost/ai-contained-execution:m2-candidate
case "${1:-}" in
    "") [[ $# == 0 ]] || exit 2 ;;
    --m3-reviewed)
        [[ $# == 1 ]] || exit 2
        source "$(dirname -- "${BASH_SOURCE[0]}")/m3-smoke-image.sh"
        image=$(m3_execution_image)
        echo "Testing immutable M3 Execution image: $image"
        ;;
    *) echo "Usage: $0 [--m3-reviewed]" >&2; exit 2 ;;
esac
podman image exists "$image"
podman run --rm -i --pull=never --network=none --read-only \
    --cap-drop=all --security-opt=no-new-privileges --init \
    --memory=2g --memory-swap=2g --pids-limit=128 \
    --tmpfs /home/user:rw,nosuid,nodev,noexec,size=256m,mode=1777 \
    --entrypoint python "$image" - <<'PY'
import os
import sys
import subprocess
import tempfile
from pathlib import Path
from importlib.metadata import version

assert os.getuid() == 1001
assert os.getgid() == 0
assert sys.version_info[:2] == (3, 12)
assert os.statvfs("/app").f_flag & os.ST_RDONLY
assert os.environ["PIP_NO_INDEX"] == "1"
assert not Path("/dev/nvidia0").exists()
status = dict(line.split(":", 1) for line in Path("/proc/self/status").read_text().splitlines() if ":" in line)
assert int(status["CapEff"].strip(), 16) == 0
assert status["NoNewPrivs"].strip() == "1"
print("PASS candidate runtime restrictions")
assert version("open-terminal") == "0.18.8"
for line in Path("/opt/ai-contained/build/requirements.lock").read_text().splitlines():
    name, expected = line.split()[0].split("==")
    assert version(name) == expected, (name, version(name), expected)
def run(*args, timeout=90):
    return subprocess.check_output(args, stderr=subprocess.STDOUT, text=True, timeout=timeout)
assert "No broken requirements found" in run(sys.executable, "-m", "pip", "check")
print("PASS pinned Python versions and dependency consistency")
with tempfile.TemporaryDirectory(prefix="m2-functional-", dir="/home/user") as tmp:
    root = Path(tmp)
    os.chdir(root)
    os.environ["MPLCONFIGDIR"] = str(root / "mpl")
    os.environ["XDG_CACHE_HOME"] = str(root / "cache")
    os.environ["XDG_CONFIG_HOME"] = str(root / "config")
    from docx import Document
    from openpyxl import Workbook, load_workbook
    from pptx import Presentation
    from pptx.util import Inches
    from pypdf import PdfReader
    from PIL import Image, ImageDraw, ImageFont
    import numpy as np
    import pandas as pd
    from scipy import stats
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    marker = "AI contained synthetic document"
    doc = Document()
    doc.add_paragraph(marker)
    doc.save("sample.docx")
    assert Document("sample.docx").paragraphs[0].text == marker
    assert marker in run("pandoc", "sample.docx", "-t", "plain")
    assert "Microsoft Word" in run("file", "sample.docx") or "Zip archive" in run("file", "sample.docx")
    print("PASS DOCX, file identification and Pandoc")

    def convert(source, target, outdir):
        outdir.mkdir(exist_ok=True)
        output = run("libreoffice", "-env:UserInstallation=" + (root / "lo-profile").as_uri(),
                     "--headless", "--norestore", "--convert-to", target,
                     "--outdir", str(outdir), str(root / source), timeout=120)
        dest = outdir / (Path(source).stem + "." + target.split(":")[0])
        assert dest.is_file() and dest.stat().st_size > 0, output
        return dest
    pdf = convert("sample.docx", "pdf", root / "pdf")
    assert marker in PdfReader(pdf).pages[0].extract_text()
    assert marker in run("pdftotext", str(pdf), "-")
    assert "Pages:" in run("pdfinfo", str(pdf))
    run("pdftoppm", "-f", "1", "-l", "1", "-r", "90", "-png", str(pdf), "render")
    with Image.open("render-1.png") as rendered:
        assert rendered.width > 100 and rendered.height > 100
    print("PASS LibreOffice DOCX-to-PDF, pypdf, Poppler text and raster rendering")

    wb = Workbook()
    ws = wb.active
    ws.append([17, 23, "=A1*B1"])
    wb.save("sample.xlsx")
    assert load_workbook("sample.xlsx").active["C1"].value == "=A1*B1"
    recalculated = convert("sample.xlsx", "xlsx", root / "recalc")
    assert load_workbook(recalculated, data_only=True).active["C1"].value == 391
    print("PASS XLSX creation and LibreOffice formula recalculation")

    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    slide.shapes.add_textbox(Inches(1), Inches(1), Inches(7), Inches(1)).text_frame.text = marker
    prs.save("presentation.pptx")
    assert len(Presentation("presentation.pptx").slides) == 1
    slide_pdf = convert("presentation.pptx", "pdf", root / "pdf")
    assert len(PdfReader(slide_pdf).pages) == 1
    assert marker in run("pdftotext", str(slide_pdf), "-")
    print("PASS PPTX creation and LibreOffice presentation conversion")

    langs = run("tesseract", "--list-langs").splitlines()
    assert {"eng", "tur"}.issubset(set(langs)), langs
    font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 58)
    for lang, phrase in [("eng", "HELLO WORLD 123"), ("tur", "TÜRKÇE ÖLÇÜM")]:
        img = Image.new("RGB", (1000, 150), "white")
        ImageDraw.Draw(img).text((30, 35), phrase, font=font, fill="black")
        img.save(lang + ".png")
        result = run("tesseract", lang + ".png", "stdout", "-l", lang, "--psm", "7")
        assert phrase in " ".join(result.split()), (lang, result)
    print("PASS English and Turkish OCR")

    values = np.array([1., 2., 3., 4., 5.])
    frame = pd.DataFrame({"value": values})
    assert frame["value"].mean() == 3
    assert np.isclose(stats.linregress(values, 2*values+1).slope, 2)
    plt.plot(values, 2*values+1)
    plt.savefig("plot.png")
    plt.close()
    with Image.open("plot.png") as plot:
        assert plot.width > 100
    print("PASS NumPy, pandas, SciPy and headless Matplotlib")

    run("ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
        "sine=frequency=440:sample_rate=48000:duration=1", "-c:a", "pcm_s16le", "tone.wav")
    run("ffmpeg", "-nostdin", "-v", "error", "-i", "tone.wav", "-c:a", "flac", "tone.flac")
    probe = run("ffprobe", "-v", "error", "-select_streams", "a:0",
                "-show_entries", "stream=codec_name,sample_rate", "-of", "default=nw=1", "tone.flac")
    assert "codec_name=flac" in probe and "sample_rate=48000" in probe, probe
    def pcm_hash(path):
        return run("ffmpeg", "-nostdin", "-v", "error", "-i", path,
                   "-map", "0:a:0", "-c:a", "pcm_s16le", "-f", "hash", "-hash", "sha256", "-")
    assert pcm_hash("tone.wav") == pcm_hash("tone.flac")
    print("PASS FFmpeg and FFprobe lossless audio round trip")
print("All offline functional tests passed.")
PY
echo 'Disposable functional test completed; no persistent data modified.'
