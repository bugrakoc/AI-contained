#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Hosted-only cumulative WebUI security remediation experiment; never deploy or publish."""
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lifecycle import artifacts, core_build, execution_build, preview

spec = importlib.util.spec_from_file_location(
    "release_ci_build", Path(__file__).with_name("release-ci-build.py"))
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)
ERROR = core_build.BuildError
VERSION = "3.5.10-1~deb13u1"
NAMES = ("libssl-dev", "libssl3t64", "openssl", "openssl-provider-legacy")
LIMIT = 16 * 1024**2
INPUTS = {"archives.sha256": "core/webui-security.sha256",
          "acquire.sh": "core/webui-security-acquire.sh",
          "install.sh": "core/webui-security-install.sh",
          "python-requirements.txt": "core/webui-python-security.txt",
          "python-security.py": "core/webui-python-security.py"}

python_spec = importlib.util.spec_from_file_location("webui_python_security", preview.ROOT / INPUTS["python-security.py"])
python_security = importlib.util.module_from_spec(python_spec)
python_spec.loader.exec_module(python_security)


def security_plan(files):
    expected = {name + "_" + VERSION + "_amd64.deb" for name in NAMES}
    archives = {}
    for line in files["archives.sha256"].decode("ascii").splitlines():
        m = re.fullmatch(r"([0-9a-f]{64})  ([a-z0-9_.~+-]+\.deb)", line)
        if not m or m[2] not in expected or m[2] in archives:
            raise ERROR("Unexpected WebUI archive lock")
        archives[m[2]] = m[1]
    if set(archives) != expected:
        raise ERROR("Incomplete WebUI archive lock")
    return {"packages": dict.fromkeys(NAMES, VERSION), "archives": archives,
            "acquisition_network": "pasta", "archive_limit_bytes": LIMIT}


def prepare(inspect):
    plan, context = core_build.prepare("webui", inspect)
    files = {key: (preview.ROOT / path).read_bytes() for key, path in INPUTS.items()}
    marker = b"FROM ${BASE_IMAGE} AS core_base\n"
    if context["Containerfile"].count(marker) != 1:
        raise ERROR("Unexpected WebUI base recipe")
    context["Containerfile"] = context["Containerfile"].replace(
        marker, marker + b"USER 0:0\nRUN /bin/sh /bundle/install.sh && python -I /bundle/python-security.py install\n")
    plan.pop("candidate")
    plan.pop("plan_sha256")
    plan.update(experimental=True, security=security_plan(files),
                python_security=python_security.plan(files["python-requirements.txt"]))
    plan["inputs"].update({path: preview.digest(files[key]) for key, path in INPUTS.items()})
    plan["inputs"]["scripts/release-ci-webui-security.py"] = preview.digest(Path(__file__).read_bytes())
    plan["context"] = {k: preview.digest(v) for k, v in context.items()}
    plan["candidate"] = "localhost/ai-contained-webui:security-" + core_build.canonical(plan)[:24]
    plan["plan_sha256"] = core_build.canonical(plan)
    return plan, context, files


def verify_bundle(bundle, plan):
    execution_build.directory(bundle)
    if {p.name for p in bundle.iterdir()} != {*INPUTS, "debs", "wheels"}:
        raise ERROR("Unexpected WebUI bundle layout")
    for name, path in INPUTS.items():
        if preview.digest(execution_build.regular(bundle / name, 1024**2)) != plan["inputs"][path]:
            raise ERROR("WebUI bundle input changed")
    debs = bundle / "debs"
    execution_build.directory(debs)
    archives = plan["security"]["archives"]
    if {p.name for p in debs.iterdir()} != set(archives):
        raise ERROR("Unexpected WebUI archive inventory")
    total = 0
    for name, expected in sorted(archives.items()):
        digest, size = execution_build.archive_digest(debs / name, LIMIT - total)
        if digest != expected:
            raise ERROR("WebUI archive digest differs")
        total += size
    python_security.verify(bundle, plan["python_security"])


def main():
    source = builder.require_runner()
    builder.podman("pull", "--platform", "linux/amd64", core_build.PINS["webui"])
    inspect = lambda ref: core_build.image_info(builder.podman, ref)
    plan, context, files = prepare(inspect)
    print(json.dumps({"operation": "experimental-webui-security", "plan": plan}, sort_keys=True), flush=True)
    with core_build.lock_runtime(), tempfile.TemporaryDirectory(
            prefix="webui-security-", dir=os.environ["RUNNER_TEMP"]) as tmp:
        if prepare(inspect) != (plan, context, files) or builder.exists(plan["candidate"]):
            raise ERROR("WebUI plan changed or candidate exists")
        root = Path(tmp)
        bundle = root / "bundle"
        bundle.mkdir(mode=0o755)
        (bundle / "debs").mkdir(mode=0o755)
        (bundle / "wheels").mkdir(mode=0o755)
        for name, data in files.items():
            (bundle / name).write_bytes(data)
        builder.execute_reviewed("run", "--rm", "--pull=never", "--user", "0:0",
            "--network=pasta", "--security-opt=no-new-privileges", "--http-proxy=false",
            "--env-host=false", "--image-volume=ignore", "--memory=2g", "--memory-swap=2g",
            "--pids-limit=128", "--volume", str(bundle)+":/bundle:rw,Z", "--entrypoint", "/bin/sh",
            plan["base"]["id"], "-c", "/bin/sh /bundle/acquire.sh && python -I /bundle/python-security.py acquire && chown -hR 0:0 /bundle")
        verify_bundle(bundle, plan)
        if prepare(inspect) != (plan, context, files) or builder.exists(plan["candidate"]):
            raise ERROR("WebUI plan changed during acquisition")
        stage = root / "context"
        stage.mkdir(mode=0o700)
        for name, data in context.items():
            (stage / name).write_bytes(data)
        iid = root / "image-id"
        builder.execute_reviewed("build", "--pull=never", "--network=none", "--http-proxy=false",
            "--no-cache", "--layers=false", "--rm=true", "--force-rm=true", "--platform", "linux/amd64",
            "--iidfile", str(iid), "--build-arg", "BASE_IMAGE="+plan["base"]["id"],
            "--volume", str(bundle)+":/bundle:ro,Z",
            "--label", "io.ai-contained.component=webui",
            "--label", "io.ai-contained.build-plan="+plan["plan_sha256"],
            "--label", "io.ai-contained.experimental=webui-security",
            "--tag", plan["candidate"], "--file", str(stage/"Containerfile"), str(stage))
        image = preview.normalize_id(iid.read_text().strip())
        if prepare(inspect) != (plan, context, files) or inspect(image) != inspect(plan["candidate"]):
            raise ERROR("WebUI build identity changed")
        verify_bundle(bundle, plan)
    record = {"schema": 1, "kind": "local-controlled-build-record", "plan": plan,
              "output_image_id": image, "platform": "linux/amd64", "runtime_validated": False,
              "independent_attestation": False, "deployment_authorized": False}
    if artifacts.validate_record(record, builder.podman) != ("webui", image):
        raise ERROR("WebUI artifact identity differs")
    evidence = Path(os.environ["RUNNER_TEMP"])/"ai-contained-release-audit"
    evidence.mkdir(mode=0o700)
    (evidence/"build-record.json").write_text(json.dumps(record, sort_keys=True)+"\n")
    smoke_result = smoke(image, plan)
    (evidence/"webui-security-smoke.json").write_text(json.dumps(smoke_result, sort_keys=True)+"\n")
    print(json.dumps({"operation": "webui-security-experiment", "source_commit": source,
        "image_id": image, "image_size_bytes": int(builder.podman(
            "image", "inspect", "--format", "{{.Size}}", image)), "published": False}, sort_keys=True), flush=True)


def smoke(image, plan):
    probe = """import ssl, subprocess, sys, io, time, json
from importlib.metadata import version
for name in sys.argv[2:6]:
    assert subprocess.check_output(['dpkg-query','-W','-f=${Version}',name],text=True)==sys.argv[1]
for name, expected in json.loads(sys.argv[6]).items():
    assert version(name)==expected
import aiohttp, uvicorn, yarl, multidict
import jwt
from authlib.integrations.starlette_client import OAuth, StarletteOAuth2App
from authlib.oidc.core import UserInfo
from joserfc import jwt as jose_jwt
from joserfc.jwk import OctKey
from joserfc.jws import JWSRegistry
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.backends.openssl.backend import backend
from pypdf import PdfReader, PdfWriter
secret=b'x'*32
claims={'sub':'test','exp':int(time.time())+60}
token=jwt.encode(claims, secret, algorithm='HS256')
assert jwt.decode(token, secret, algorithms=['HS256'])==claims
try:
    jwt.decode(token, b'y'*32, algorithms=['HS256'])
except jwt.InvalidSignatureError:
    pass
else:
    raise AssertionError('Wrong signing key accepted')
expired=jwt.encode({'sub':'test','exp':int(time.time())-60},secret,algorithm='HS256')
try:
    jwt.decode(expired,secret,algorithms=['HS256'])
except jwt.ExpiredSignatureError:
    pass
else:
    raise AssertionError('Expired token accepted')
key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
assert jwt.decode(jwt.encode(claims,key,algorithm='RS256'),key.public_key(),algorithms=['RS256'])==claims
octkey=OctKey.import_key(secret)
assert jose_jwt.decode(jose_jwt.encode({'alg':'HS256'},claims,octkey),octkey).claims==claims
f=Fernet(Fernet.generate_key())
assert f.decrypt(f.encrypt(b'test'))==b'test'
aes=AESGCM(AESGCM.generate_key(bit_length=256))
assert aes.decrypt(b'1'*12,aes.encrypt(b'1'*12,b'test',None),None)==b'test'
w=PdfWriter()
w.add_blank_page(width=100,height=100)
w.encrypt('test-password',algorithm='AES-256')
buffer=io.BytesIO()
w.write(buffer)
buffer.seek(0)
reader=PdfReader(buffer)
assert reader.is_encrypted and reader.decrypt('test-password') and len(reader.pages)==1
print(ssl.OPENSSL_VERSION)
print(backend.openssl_version_text())
print('PASS exact OpenSSL and Python versions, relay imports, JWT, JOSE, AES, Fernet and encrypted PDF smoke')

import math, os
from pathlib import Path
import numpy as np
import playwright
from playwright.sync_api import sync_playwright
from sentence_transformers import SentenceTransformer
from unstructured.partition.html import partition_html
import spacy
import nh3
node = Path(playwright.__file__).parent / 'driver' / 'node'
assert subprocess.check_output([str(node), '--version'], text=True, timeout=10).strip() == 'v26.14.0'
with sync_playwright() as pw:
    assert pw.chromium.name == 'chromium'
    assert pw.firefox.name == 'firefox'
print('PASS bundled Node 26.14.0 and Playwright driver handshake')
clean = nh3.clean('<p>Safe text</p><script>bad()</script>')
assert 'Safe text' in clean and '<script' not in clean
assert spacy.util.is_package('en_core_web_sm')
assert version('en-core-web-sm') == '3.8.0'
elements = partition_html(text='<html><body><h1>Qualification</h1><p>Local document parsing works.</p></body></html>', languages=['eng'])
assert any('Local document parsing works.' in str(e) for e in elements)
print('PASS local HTML partition and sanitizer')
for env_name in ('RAG_EMBEDDING_MODEL', 'AUXILIARY_EMBEDDING_MODEL'):
    model_name = os.environ[env_name]
    model = SentenceTransformer(model_name, device='cpu', local_files_only=True, trust_remote_code=False)
    vectors = model.encode(['Local inference', 'Offline document retrieval'], show_progress_bar=False)
    assert vectors.ndim == 2 and vectors.shape[0] == 2 and vectors.shape[1] > 0
    assert np.isfinite(vectors).all() and np.linalg.norm(vectors, axis=1).min() > 0
    print('PASS cached CPU embedding', model_name, vectors.shape)
    del model, vectors

# Ordinary CPU deployment smoke only; never modify FIPS or host policy.
import av, cv2, tempfile, wave
from faster_whisper.audio import decode_audio
from rapidocr import RapidOCR
assert version('av') == '14.0.1'
assert version('faster-whisper') == '1.2.1'
print('Retained upstream PyAV:', av.__version__, av.library_versions, flush=True)
assert av.library_versions['libavcodec'][0] == 61
info = cv2.getBuildInformation()
print(info[info.find('Video I/O:'):info.find('Video I/O:')+1300], flush=True)
codec_line = next(line for line in info.splitlines() if line.strip().startswith('avcodec:'))
assert '63.' in codec_line and 'YES' in codec_line
# Real application audio decoder: mono 8 kHz PCM to float32 16 kHz.
source = io.BytesIO()
samples = (np.sin(np.arange(8000) * (2*np.pi*440/8000))*12000).astype('<i2')
with wave.open(source, 'wb') as writer:
    writer.setnchannels(1)
    writer.setsampwidth(2)
    writer.setframerate(8000)
    writer.writeframes(samples.tobytes())
source.seek(0)
decoded = decode_audio(source, sampling_rate=16000)
assert decoded.dtype == np.float32 and abs(decoded.size-16000) <= 32
assert np.isfinite(decoded).all() and np.max(np.abs(decoded)) > 0.2
print('PASS faster-whisper PyAV audio decode and resample', flush=True)
# Native OpenCV image operations used by OCR preprocessing.
image = np.zeros((96, 128, 3), dtype=np.uint8)
cv2.rectangle(image, (10, 10), (70, 60), (255,255,255), -1)
ok, encoded = cv2.imencode('.png', image)
assert ok and np.array_equal(cv2.imdecode(encoded, cv2.IMREAD_COLOR), image)
gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
assert cv2.resize(gray, (64,48)).shape == (48,64)
contours, _ = cv2.findContours(gray, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
assert len(contours) == 1 and cv2.contourArea(contours[0]) > 2000
print('PASS OpenCV image round trip and OCR preprocessing; RapidOCR import', flush=True)
# Independent synthetic media fixture via the unchanged system FFmpeg.
with tempfile.TemporaryDirectory(prefix='webui-media-') as directory:
    path = str(Path(directory)/'fixture.mp4')
    subprocess.run(['ffmpeg','-hide_banner','-loglevel','error','-nostdin',
                    '-f','lavfi','-i','color=c=red:s=128x96:r=5:d=1',
                    '-c:v','mpeg4','-pix_fmt','yuv420p','-threads','1',path],
                   check=True, timeout=30)
    with av.open(path, mode='r') as container:
        frames = [f.to_ndarray(format='rgb24') for f in container.decode(video=0)]
    assert len(frames)==5 and all(f.shape==(96,128,3) for f in frames)
    assert frames[0][:,:,0].mean() > 180 and frames[0][:,:,2].mean() < 40
    capture = cv2.VideoCapture(path, cv2.CAP_FFMPEG)
    try:
        assert capture.isOpened() and capture.getBackendName()=='FFMPEG'
        frames = []
        while True:
            ok, frame = capture.read()
            if not ok:
                break
            frames.append(frame)
            assert len(frames) <= 5
        assert len(frames)==5 and all(f.shape==(96,128,3) for f in frames)
        assert frames[0][:,:,2].mean() > 180 and frames[0][:,:,0].mean() < 40
    finally:
        capture.release()
print('PASS independent local MP4 decoding through PyAV and OpenCV FFmpeg backend', flush=True)
"""
    try:
        output = builder.podman("run", "--rm", "--pull=never", "--network=none", "--read-only",
            "--cap-drop=all", "--security-opt=no-new-privileges", "--http-proxy=false", "--env-host=false",
            "--image-volume=ignore", "--memory=6g", "--memory-swap=6g", "--pids-limit=256",
            "--tmpfs", "/tmp:rw,nosuid,nodev,noexec,size=128m",
            "--env", "HF_HUB_OFFLINE=1", "--env", "TRANSFORMERS_OFFLINE=1",
            "--env", "HF_HUB_DISABLE_TELEMETRY=1", "--env", "OMP_NUM_THREADS=2",
            "--env", "MKL_NUM_THREADS=2", "--env", "TOKENIZERS_PARALLELISM=false",
            "--entrypoint", "python", image, "-I", "-u", "-c", probe, VERSION, *NAMES,
            json.dumps(plan["python_security"]["new"], sort_keys=True))
    except subprocess.CalledProcessError as exc:
        # Retain completed synthetic smoke observations even on a later failure.
        if exc.stdout:
            print(exc.stdout, flush=True)
        raise
    print(output, flush=True)
    return {
        "exact_debian_versions": True, "exact_python_versions": True, "relay_imports": True,
        "jwt_jose_crypto_pdf_smoke": True, "node_driver_handshake": True,
        "local_html_partition": True, "spacy_model_preinstalled": True, "cached_cpu_embeddings": True,
        "multimedia_decode_smoke": True, "opencv_preprocessing_smoke": True,
        "pyav_upstream_pin_retained": True,
        "fips_tested": False, "whisper_transcription_tested": False, "rapidocr_inference_tested": False,
        "browser_launch_tested": False, "application_startup_tested": False,
        "published": False, "output": output}


if __name__ == "__main__":
    main()
