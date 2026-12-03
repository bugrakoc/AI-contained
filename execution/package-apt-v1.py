# SPDX-License-Identifier: GPL-3.0-only
"""Reviewed APT acquisition/install helper. Runs inside maintenance containers only."""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile

BUNDLE = Path("/bundle")
NAME = re.compile(r"[a-z0-9][a-z0-9+.-]*[a-z0-9]")
VERSION = re.compile(r"(?:[0-9]+:)?[0-9][A-Za-z0-9.+~:-]*")
HASH = re.compile(r"[0-9a-f]{64}")
ARCHIVE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+%~-]{0,239}\.deb")
KEYRING = "/usr/share/keyrings/debian-archive-keyring.gpg"
SOURCES = (
    "deb [arch=amd64 signed-by=" + KEYRING + "] https://deb.debian.org/debian trixie main\n"
    "deb [arch=amd64 signed-by=" + KEYRING + "] https://deb.debian.org/debian trixie-updates main\n"
    "deb [arch=amd64 signed-by=" + KEYRING + "] https://deb.debian.org/debian-security trixie-security main\n"
)
ENV = dict(os.environ, LC_ALL="C", DEBIAN_FRONTEND="noninteractive")


def run(*args, cwd=None):
    return subprocess.check_output(args, cwd=cwd, env=ENV, text=True,
                                   stdin=subprocess.DEVNULL, timeout=900)


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def read_lock():
    rows = json.loads((BUNDLE / "lock.json").read_text(encoding="ascii"))
    require(type(rows) is list and 1 <= len(rows) <= 256, "Invalid APT lock")
    names, hashes = set(), set()
    for row in rows:
        require(type(row) is dict and set(row)=={"name","version","sha256"}, "Invalid APT lock row")
        n,v,h = row["name"],row["version"],row["sha256"]
        require(all(type(s) is str for s in (n,v,h)) and NAME.fullmatch(n)
                and VERSION.fullmatch(v) and not v.endswith(("+","-"))
                and v.count(":")<=1 and HASH.fullmatch(h)
                and n not in names and h not in hashes, "Invalid exact APT selection")
        names.add(n)
        hashes.add(h)
    return rows


def inventory():
    result = {}
    output = run("dpkg-query","-W","-f=\x24{db:Status-Status}\t\x24{Package}\t\x24{Version}\t\x24{Architecture}\n")
    for line in output.splitlines():
        status,name,version,arch = line.split("\t")
        if status != "installed":
            continue
        require(name not in result and arch in ("amd64","all"), "Unsupported installed APT inventory")
        result[name]=version
    require(bool(result) and not run("dpkg","--audit").strip(), "Inconsistent base dpkg database")
    return result


def additions(before, rows):
    expected = {r["name"]:r["version"] for r in rows}
    require(not before.keys() & expected.keys(), "Existing package replacement refused")
    return expected


def simulation(output, expected):
    found = {}
    for line in output.splitlines():
        if line.startswith(("Remv ","Purg ")):
            raise RuntimeError("APT simulation requests removal")
        if line.startswith("Inst "):
            match = re.fullmatch(r"Inst ([^ ]+) \(([^ ]+) .+\)",line)
            require(match is not None, "Unexpected APT simulation or upgrade")
            name,version=match.groups()
            require(name not in found, "Duplicate simulated package")
            found[name]=version
    require(found==expected, "APT simulation differs from reviewed additions")


def apt_options(tmp, online):
    lists = tmp / "lists"
    lists.mkdir(mode=0o755)
    (lists / "partial").mkdir(mode=0o755)
    source=tmp/"sources.list"
    source.write_text(SOURCES if online else "",encoding="ascii")
    return [
        "-o","Dir::Etc::sourcelist="+str(source),
        "-o","Dir::Etc::sourceparts=-",
        "-o","Dir::State::lists="+str(lists),
        "-o","Dir::Cache::pkgcache=",
        "-o","Dir::Cache::srcpkgcache=",
        "-o","APT::Get::AllowUnauthenticated=false",
        "-o","Acquire::AllowInsecureRepositories=false",
        "-o","Acquire::AllowDowngradeToInsecureRepositories=false",
        "-o","Acquire::Check-Valid-Until=true",
        "-o","Acquire::Check-Date=true",
        "-o","Acquire::https::Verify-Peer=true",
        "-o","Acquire::https::Verify-Host=true",
        "-o","Acquire::Retries=0",
        "-o","APT::Update::Error-Mode=any",
        "-o","Acquire::Languages=none",
    ]


def signed_metadata(output,row):
    for stanza in output.split("\n\n"):
        fields={}
        for line in stanza.splitlines():
            if line and not line[0].isspace() and ": " in line:
                key,value=line.split(": ",1)
                fields[key]=value
        if (fields.get("Package"),fields.get("Version"),fields.get("SHA256")) == (
                row["name"],row["version"],row["sha256"]) and fields.get("Architecture") in ("amd64","all"):
            return
    raise RuntimeError("Reviewed hash/version not in signed APT index")


def archive_check(rows):
    expected={r["name"]:(r["version"],r["sha256"]) for r in rows}
    paths=sorted((BUNDLE/"debs").iterdir())
    require(len(paths)==len(rows), "Unexpected archive count")
    seen=set()
    total=0
    for path in paths:
        info=path.lstat()
        require(ARCHIVE.fullmatch(path.name) and stat.S_ISREG(info.st_mode)
                and info.st_nlink==1 and info.st_size>0, "Unsafe Debian archive")
        total+=info.st_size
        require(total<=2*1024**3, "APT bundle size exceeded")
        with path.open("rb") as stream:
            digest=hashlib.file_digest(stream,"sha256").hexdigest()
        name=run("dpkg-deb","-f",str(path),"Package").strip()
        version=run("dpkg-deb","-f",str(path),"Version").strip()
        arch=run("dpkg-deb","-f",str(path),"Architecture").strip()
        require(name not in seen and expected.get(name)==(version,digest)
                and arch in ("amd64","all"),"Archive metadata or hash differs from reviewed lock")
        seen.add(name)
    return [str(p) for p in paths]


def acquire(rows,tmp):
    require(Path(KEYRING).is_file(),"Debian archive keyring missing")
    before=inventory()
    expected=additions(before,rows)
    opts=apt_options(tmp,True)
    specs=[r["name"]+"="+r["version"] for r in rows]
    run("apt-get",*opts,"update")
    simulation(run("apt-get",*opts,"-s","--no-install-recommends","--no-remove","install",*specs),expected)
    for row,spec in zip(rows,specs):
        signed_metadata(run("apt-cache",*opts,"show",spec),row)
    debs=BUNDLE/"debs"
    # Only the disposable output directory is writable by _apt.
    BUNDLE.chmod(0o755)
    debs.chmod(0o1777)
    try:
        run("apt-get",*opts,"download",*specs,cwd=debs)
    finally:
        debs.chmod(0o755)
        BUNDLE.chmod(0o700)
    for path in archive_check(rows):
        os.chown(path,0,0,follow_symlinks=False)
    require(inventory()==before,"Acquisition changed installed packages")


def install(rows,tmp):
    before=inventory()
    expected=additions(before,rows)
    paths=archive_check(rows)
    opts=apt_options(tmp,False)
    simulation(run("apt-get",*opts,"-s","--no-install-recommends","--no-remove","install",*paths),expected)
    policy=Path("/usr/sbin/policy-rc.d")
    original=None
    if os.path.lexists(policy):
        require(policy.is_file() and not policy.is_symlink(),"Unsupported policy-rc.d")
        original=(policy.read_bytes(),stat.S_IMODE(policy.stat().st_mode))
    policy.write_text("#!/bin/sh\nexit 101\n")
    policy.chmod(0o755)
    try:
        run("apt-get",*opts,"-y","--no-install-recommends","--no-remove","install",*paths)
    finally:
        require(policy.is_file() and not policy.is_symlink(),"Package modified service policy unexpectedly")
        if original is None:
            policy.unlink()
        else:
            policy.write_bytes(original[0])
            policy.chmod(original[1])
    require(inventory()=={**before,**expected},"Installed APT inventory differs from reviewed additions")
    run("apt-get",*opts,"check")
    record=Path("/opt/ai-contained/apt-packages-v1.json")
    require(not os.path.lexists(record),"APT derivative receipt already present")
    record.write_text(json.dumps(rows,sort_keys=True)+"\n")


def main():
    require(os.getuid()==0 and sys.argv[1:] in (["acquire"],["install"]),"Invalid APT maintenance invocation")
    rows=read_lock()
    with tempfile.TemporaryDirectory(prefix="ai-contained-apt-") as directory:
        tmp=Path(directory)
        tmp.chmod(0o755)
        if sys.argv[1]=="acquire":
            acquire(rows,tmp)
        else:
            install(rows,tmp)
    print("PASS exact APT maintenance operation")


if __name__=="__main__":
    main()
