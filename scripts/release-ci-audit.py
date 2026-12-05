#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Review a same-job built image without starting or publishing it."""
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import tempfile
import importlib.util

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lifecycle import artifacts, core_build, preview

spec = importlib.util.spec_from_file_location("release_ci_build",
    Path(__file__).with_name("release-ci-build.py"))
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)

# Explicit upstream immutable release versions, not latest or install scripts.
VERSIONS = {"syft": "1.57.2", "grype": "0.122.0"}
ERROR = core_build.BuildError
DIGEST = re.compile(r"[a-f0-9]{64}")


def run(*args, env=None, timeout=1200):
    subprocess.run(args, env=env, stdin=subprocess.DEVNULL,
                   check=True, timeout=timeout)


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def fetch(url, target):
    run("curl", "--fail", "--silent", "--show-error", "--location",
        "--proto", "=https", "--proto-redir", "=https", "--max-time", "180",
        "--output", str(target), url, timeout=200)


def checksum(text, name):
    found = []
    for line in text.splitlines():
        fields = line.split()
        if len(fields) == 2 and fields[1].lstrip("*") == name:
            found.append(fields[0])
    if len(found) != 1 or not DIGEST.fullmatch(found[0]):
        raise ERROR("Missing or ambiguous upstream scanner checksum")
    return found[0]


def install_scanner(tool, work):
    version = VERSIONS[tool]
    stem = tool+"_"+version
    name = stem+"_linux_amd64.tar.gz"
    root = "https://github.com/anchore/"+tool+"/releases/download/v"+version+"/"
    archive, checksums = work/name, work/(stem+"_checksums.txt")
    fetch(root+name, archive)
    fetch(root+checksums.name, checksums)
    digest = checksum(checksums.read_text(), name)
    if sha(archive) != digest:
        raise ERROR("Scanner archive checksum mismatch")
    # Extract only the named binary, never arbitrary archive paths.
    output = work/tool
    with tarfile.open(archive, "r:gz") as tar:
        members = [m for m in tar.getmembers() if m.name in (tool, "./"+tool)]
        if len(members) != 1 or not members[0].isfile() or not 0 < members[0].size <= 256*1024**2:
            raise ERROR("Unexpected scanner binary archive")
        with tar.extractfile(members[0]) as source, output.open("xb") as dest:
            while block := source.read(1024*1024):
                dest.write(block)
    output.chmod(0o700)
    return output, {"version":version, "archive_sha256":digest,
                    "binary_sha256":sha(output),
                    "checksum_source":root+checksums.name,
                    "independent_signature_verified":False}


def read_json(path):
    return json.loads(path.read_text())


def write_json(path, value):
    with path.open("x") as stream:
        json.dump(value, stream, sort_keys=True, indent=2)
        stream.write("\n")


def verify_archive(archive, image):
    # Verify the selected config in the OCI archive is the exact built
    # image before sending it to a scanner. No archive extraction.
    with tarfile.open(archive, "r:") as tar:
        def member(name):
            matches = [m for m in tar.getmembers() if m.name in (name, "./"+name)]
            if len(matches) != 1 or not matches[0].isfile() or matches[0].size > 8*1024**2:
                raise ERROR("Unexpected OCI archive metadata")
            with tar.extractfile(matches[0]) as stream:
                return stream.read()
        def blob(descriptor):
            digest = descriptor["digest"]
            if not re.fullmatch(r"sha256:[a-f0-9]{64}", digest):
                raise ERROR("Unexpected OCI descriptor")
            raw = member("blobs/sha256/"+digest[7:])
            if hashlib.sha256(raw).hexdigest() != digest[7:] or len(raw) != descriptor["size"]:
                raise ERROR("OCI descriptor content differs")
            return raw
        index = json.loads(member("index.json"))
        if len(index["manifests"]) != 1:
            raise ERROR("Expected one platform image")
        descriptor = index["manifests"][0]
        manifest = json.loads(blob(descriptor))
        config = json.loads(blob(manifest["config"]))
        if manifest["config"]["digest"] != "sha256:"+image or (
                config.get("os"),config.get("architecture")) != ("linux","amd64"):
            raise ERROR("Archive config identity or platform differs")
        return {"archive_manifest_digest":descriptor["digest"],
                "image_id":image,"layers":len(manifest["layers"]),
                "archive_bytes":archive.stat().st_size}


def verify_layout(layout, image):
    # Read the OCI directory directly instead of extracting a large outer tar.
    # The normal scanner protections remain enabled. Validate every referenced
    # blob, including large layers, with streaming hashes and a finite budget.
    def regular(path):
        if path.is_symlink() or not path.is_file():
            raise ERROR("Unexpected OCI layout file")
        return path.stat().st_size
    for directory in (layout, layout/"blobs", layout/"blobs"/"sha256"):
        if directory.is_symlink() or not directory.is_dir():
            raise ERROR("Unexpected OCI layout directory")
    def metadata(path):
        if regular(path)>8*1024**2:
            raise ERROR("Oversized OCI metadata")
        return json.loads(path.read_bytes())
    def blob(descriptor, is_metadata=False):
        digest = descriptor["digest"]
        if not re.fullmatch(r"sha256:[a-f0-9]{64}",digest):
            raise ERROR("Unexpected OCI descriptor")
        path=layout/"blobs"/"sha256"/digest[7:]
        size=regular(path)
        if size!=descriptor["size"] or not 0<size<=8*1024**3:
            raise ERROR("OCI blob size differs or exceeds audit budget")
        if is_metadata and size>8*1024**2:
            raise ERROR("Oversized OCI metadata")
        if sha(path)!=digest[7:]:
            raise ERROR("OCI blob content differs")
        return metadata(path) if is_metadata else size
    index=metadata(layout/"index.json")
    if len(index["manifests"])!=1:
        raise ERROR("Expected one platform image")
    descriptor=index["manifests"][0]
    manifest=blob(descriptor,True)
    config=blob(manifest["config"],True)
    if manifest["config"]["digest"]!="sha256:"+image or (
            config.get("os"),config.get("architecture"))!=("linux","amd64"):
        raise ERROR("Layout config identity or platform differs")
    layers=manifest["layers"]
    if not 0<len(layers)<=128 or sum(row["size"] for row in layers)>16*1024**3:
        raise ERROR("OCI layers exceed audit budget")
    total=sum(blob(row) for row in layers)
    return {"archive_manifest_digest":descriptor["digest"],"image_id":image,
            "layers":len(layers),"compressed_layer_bytes":total,
            "source_format":"oci-dir"}


def summarize(sbom, scan):
    packages = sbom.get("artifacts")
    matches = scan.get("matches")
    if not isinstance(packages,list) or not packages or not isinstance(matches,list):
        raise ERROR("Missing package inventory or vulnerability matches")
    missing = sum(not p.get("licenses") for p in packages)
    counts = Counter()
    fixed = Counter()
    packages_high = Counter()
    for match in matches:
        vuln = match["vulnerability"]
        severity = vuln.get("severity","Unknown").lower()
        counts[severity] += 1
        if vuln.get("fix",{}).get("state") == "fixed":
            fixed[severity] += 1
        if severity in ("critical","high"):
            pkg = match["artifact"]
            packages_high[(pkg.get("name",""),pkg.get("version",""))] += 1
    return {"packages":len(packages),"package_types":dict(Counter(p.get("type","unknown") for p in packages)),
            "packages_without_detected_license":missing,"severity_matches":dict(counts),
            "matches_with_known_fix":dict(fixed),
            "ignored_matches":len(scan.get("ignoredMatches",[])),
            "top_high_critical_packages":[{"name":name,"version":version,"matches":n}
                 for (name,version),n in packages_high.most_common(20)]}


def audit(component):
    source = builder.require_runner()
    evidence = Path(os.environ["RUNNER_TEMP"])/"ai-contained-release-audit"
    record = read_json(evidence/"build-record.json")
    actual,image = artifacts.validate_record(record,builder.podman)
    if actual != component:
        raise ERROR("Build record is for another component")
    base = record["plan"]["acquisition"]["base"] if component=="execution" else record["plan"]["base"]
    # Select public provenance labels only; never emit inherited environment variables.
    labels = {}
    sources = [("base",base["id"]),("built",image)]
    if "ollama_source" in record["plan"]:
        sources.append(("ollama_source",record["plan"]["ollama_source"]["id"]))
    for key,ref in sources:
        raw = json.loads(builder.podman("image","inspect","--format","{{json .Labels}}",ref)) or {}
        labels[key] = {k:raw[k] for k in ("org.opencontainers.image.source",
            "org.opencontainers.image.revision","org.opencontainers.image.version",
            "org.opencontainers.image.licenses","io.ai-contained.component",
            "io.ai-contained.build-plan") if k in raw}
    write_json(evidence/"image-labels.json",labels)
    with tempfile.TemporaryDirectory(prefix="release-scan-",dir=os.environ["RUNNER_TEMP"]) as tmp:
        work = Path(tmp)
        syft, syft_info = install_scanner("syft",work)
        grype, grype_info = install_scanner("grype",work)
        flatten = os.environ.get("FLATTEN_WEBUI") == "true"
        if flatten and (component != "webui" or record["plan"].get("experimental")):
            raise ERROR("Flattening requires standard WebUI")
        if "ollama_source" in record["plan"] or flatten:
            layout=work/"image-layout"
            # Podman permits --compress only with docker-dir, not oci-dir.
            run("podman","--remote=false","save","--format","oci-dir",
                "--output",str(layout),image)
            identity=verify_layout(layout,image)
            scan_target="oci-dir:"+str(layout)
        else:
            archive = work/"image.tar"
            run("podman","--remote=false","save","--format","oci-archive",
                "--output",str(archive),image)
            identity = verify_archive(archive,image)
            scan_target="oci-archive:"+str(archive)
        env = dict(os.environ, SYFT_CHECK_FOR_APP_UPDATE="false",
            GRYPE_CHECK_FOR_APP_UPDATE="false", GRYPE_DB_CACHE_DIR=str(work/"grype-db"),
            GRYPE_DB_VALIDATE_AGE="true", GRYPE_DB_AUTO_UPDATE="false")
        # An explicit fresh database is required; failure is not a clean result.
        run(str(grype),"db","update",env=env)
        with (evidence/"grype-db-status.json").open("x") as stream:
            subprocess.run((str(grype),"db","status","--output","json"),
                env=env,stdin=subprocess.DEVNULL,stdout=stream,check=True,timeout=60)
        scopes = {}
        for scope in ("squashed","all-layers"):
            sbom = evidence/(scope+".syft.json")
            report = evidence/(scope+".grype.json")
            run(str(syft),"scan",scan_target,"--scope",scope,
                "--output","syft-json="+str(sbom),env=env)
            # Keep full native reports; no suppression or severity threshold.
            with report.open("x") as stream:
                subprocess.run((str(grype),"sbom:"+str(sbom),"--output","json"),
                    env=env,stdin=subprocess.DEVNULL,stdout=stream,check=True,timeout=1200)
            scopes[scope] = summarize(read_json(sbom),read_json(report))
        summary = {"operation":"hosted-image-audit","source_commit":source,
            "component":component,"archive":identity,"upstream_reference":base["reference"],
            "experimental":record["plan"].get("experimental",False),
            "ollama_source":record["plan"].get("ollama_source"),
            "scanner_tools":{"syft":syft_info,"grype":grype_info},"scopes":scopes,
            "license_clearance":False,"security_clearance":False,"published":False}
        if artifacts.validate_record(record,builder.podman)!=(component,image):
            raise ERROR("Local image identity changed")
        write_json(evidence/"audit-summary.json",summary)
        if flatten:
            spec = importlib.util.spec_from_file_location("release_flatten",
                Path(__file__).with_name("release-ci-flatten.py"))
            experiment = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(experiment)
            result = experiment.prepare(builder, record, work)
            flat = result["flattened_image_id"]
            flat_layout = work/"flattened-layout"
            run("podman","--remote=false","save","--format","oci-dir",
                "--output",str(flat_layout),flat)
            flat_identity = verify_layout(flat_layout,flat)
            if flat_identity["layers"] != 1:
                raise ERROR("Flattened image must have exactly one layer")
            def config_from(oci):
                index = read_json(oci/"index.json")
                def blob(descriptor):
                    return read_json(oci/"blobs"/"sha256"/descriptor["digest"][7:])
                return blob(blob(index["manifests"][0])["config"])
            if experiment.comparable_config(config_from(layout)) != experiment.comparable_config(config_from(flat_layout)):
                raise ERROR("Flattened OCI runtime config differs")
            result["functional_smoke"] = experiment.smoke(flat, record["plan"])
            result["original_archive"] = identity
            result["flattened_archive"] = flat_identity
            result["oci_config_equal_except_created_history_rootfs"] = True
            flat_scopes = {}
            for scope in ("squashed","all-layers"):
                sbom = evidence/("flattened-"+scope+".syft.json")
                report = evidence/("flattened-"+scope+".grype.json")
                run(str(syft),"scan","oci-dir:"+str(flat_layout),"--scope",scope,
                    "--output","syft-json="+str(sbom),env=env)
                with report.open("x") as stream:
                    subprocess.run((str(grype),"sbom:"+str(sbom),"--output","json"),
                        env=env,stdin=subprocess.DEVNULL,stdout=stream,check=True,timeout=1200)
                flat_scopes[scope] = summarize(read_json(sbom),read_json(report))
            result["original_scopes"] = scopes
            result["flattened_scopes"] = flat_scopes
            if artifacts.validate_record(record,builder.podman)!=(component,image):
                raise ERROR("Original build identity changed during experiment")
            write_json(evidence/"flatten-experiment.json",result)
            print(json.dumps(result,sort_keys=True),flush=True)
        write_json(evidence/"report-checksums.json",{p.name:sha(p) for p in sorted(evidence.iterdir())})
        print(json.dumps(summary,sort_keys=True),flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("component", choices=preview.COMPONENTS)
    audit(parser.parse_args().component)
