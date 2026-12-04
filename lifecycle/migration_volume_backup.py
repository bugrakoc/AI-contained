# SPDX-License-Identifier: GPL-3.0-only
"""Internal stopped-state volume backup/restore adapter.

Caller must hold lifecycle lock, keep both deployments fenced, supply a
quiescence check (including reviewed external containers), and record intent.
Never restore into a production volume. No cleanup or deployment authority.
"""
import json
import os
from pathlib import Path
import re
from lifecycle import adoption_preview as adoption, backup_preview as bp
from lifecycle import migration_config as cfg, migration_storage as storage
from lifecycle import core_build

Error = cfg.Error
ROOT = Path(__file__).resolve().parents[1]
KEYS = tuple(sorted(bp.WRITABLE))
VOLUME_FMT = ('{"Name":{{json .Name}},"Driver":{{json .Driver}},'
              '"Options":{{json .Options}},"Mountpoint":{{json .Mountpoint}}}')
LABEL = "io.ai-contained.migration-restore"
WORKER = """
import json,os,sys
from pathlib import Path
sys.path.insert(0,sys.argv[1])
from lifecycle import migration_archive as a
if os.getuid()!=0:
    raise SystemExit(2)
action=sys.argv[2]
path,archive=map(Path,sys.argv[3:5])
if action=='inventory':
    entries=a.inventory(path)
    result={'inventory_sha256':a.digest_json(entries),
            'entries':len(entries['entries']),
            'symlinks':sum('target' in item for item in entries['entries'].values())}
elif action=='create':
    result=a.create(path,archive)
elif action=='restore':
    receipt=json.loads(sys.argv[5])
    a.restore_empty(path,archive,receipt)
    result={'inventory_sha256':receipt['inventory_sha256']}
elif action=='verify':
    receipt=json.loads(sys.argv[5])
    with a.verified_stream(archive) as stream:
        a.verify(stream,receipt)
    result={'inventory_sha256':a.digest_json(a.inventory(path))}
else:
    raise SystemExit(2)
print(json.dumps(result,sort_keys=True))
"""


def namespace_digest(podman):
    maps = {k: storage.mapping(podman("unshare", "cat", "/proc/self/" + k + "_map"))
            for k in ("uid", "gid")}
    return core_build.canonical(maps)


def worker(podman, action, path, archive, receipt=None):
    return json.loads(podman("unshare", "python3", "-B", "-c", WORKER, str(ROOT),
                             action, str(path), str(archive),
                             json.dumps(receipt, sort_keys=True)))


def path_for(podman, name):
    store = podman("info", "--format", "{{.Store.VolumePath}}")
    info = json.loads(podman("volume", "inspect", "--format", VOLUME_FMT, name))
    path = storage.volume_path(store, name, info)
    probe = json.loads(podman("unshare", "python3", "-B", "-c", storage.PATH_PROBE, str(path)))
    if probe["namespace_root"] is not True or probe["nested_mount"] is not False:
        raise Error("Unsafe volume storage root")
    if podman("ps", "--all", "--filter", "volume=" + name, "--format", "{{.Names}}"):
        raise Error("Volume has a container consumer")
    return path, probe


def measure(podman, path):
    base = ("unshare", "/usr/bin/du", "--summarize", "--one-file-system",
            "--count-links", "--block-size=1")
    apparent = bp.parse_du(podman(*base, "--apparent-size", "--", str(path)), str(path))
    allocated = bp.parse_du(podman(*base, "--", str(path)), str(path))
    return max(apparent, allocated)


def capacity(podman, root, paths):
    # Combine archive and restore requirements on shared filesystems, and
    # require an independent reserve on each filesystem actually used.
    root = cfg.safe_dir(root, private=True)
    fs = os.statvfs(root)
    device = root.stat().st_dev
    required = {device: 0}
    available = {device: fs.f_bavail * fs.f_frsize}
    for key, (path, probe) in paths.items():
        size = measure(podman, path)
        dev = probe["device"]
        required[device] += size
        required[dev] = required.get(dev, 0) + size
        available[dev] = min(available.get(dev, probe["available_bytes"]),
                             probe["available_bytes"])
    if any(available[dev] < amount + bp.RESERVE for dev, amount in required.items()):
        raise Error("Insufficient stopped-state backup or restore capacity")
    return {"estimated_bytes": sum(required.values()), "filesystems": len(required)}


class Backups:
    """One transaction only. Partial artifacts deliberately retained."""
    def __init__(self, root, podman, quiescent, mapping_sha256, transaction_sha256):
        self.root = cfg.safe_dir(root, private=True)
        if not all(re.fullmatch(r"[0-9a-f]{64}", d) for d in
                   (mapping_sha256, transaction_sha256)):
            raise Error("Invalid backup identity")
        self.podman = podman
        self.quiescent = quiescent
        self.mapping = mapping_sha256
        self.token = transaction_sha256
        self.archives = self.root / "archives"
        self.receipts = {}
        self.restored_receipt = None

    def check(self):
        if self.quiescent() is not True or namespace_digest(self.podman) != self.mapping:
            raise Error("Backup quiescence or namespace mapping changed")
        return True

    def source(self, key):
        if key not in KEYS:
            raise Error("Unexpected backup key")
        return path_for(self.podman, adoption.VOLUMES[key])

    def create(self):
        self.check()
        sources = {key: self.source(key) for key in KEYS}
        capacity(self.podman, self.root, sources)
        self.archives.mkdir(mode=0o700)
        cfg.sync_dir(self.root)
        for key in KEYS:
            self.check()
            path, probe = self.source(key)
            if path != sources[key][0] or probe["device"] != sources[key][1]["device"]:
                raise Error("Volume storage identity changed")
            archive = self.archives / (key + ".tar")
            receipt = worker(self.podman, "create", path, archive)
            self.check()
            cfg.write_exclusive(self.archives / (key + ".json"),
                                json.dumps(receipt, sort_keys=True).encode())
            self.receipts[key] = receipt

    def verify_existing(self, key, receipt):
        self.check()
        path, _ = self.source(key)
        actual = worker(self.podman, "verify", path, self.archives / (key + ".tar"), receipt)
        if actual != {"inventory_sha256": receipt["inventory_sha256"]}:
            raise Error("Existing backup or original inventory changed: " + key)
        return self.check()

    def resume(self, existing, pending):
        """Explicitly approved incomplete prefix only; never overwrite files."""
        self.check()
        cfg.safe_dir(self.archives, private=True)
        if (set(existing) != set(KEYS[:len(existing)]) or
                set(pending) != set(KEYS) - set(existing) or not existing or not pending):
            raise Error("Invalid backup continuation partition")
        wanted = {key + suffix for key in existing for suffix in (".tar", ".json")}
        if {p.name for p in self.archives.iterdir()} != wanted:
            raise Error("Unexpected existing archive inventory")
        sources = {key: self.source(key) for key in KEYS}
        capacity(self.podman, self.root, sources)
        for key, receipt in sorted(existing.items()):
            raw, mode = cfg.read_file(self.archives / (key + ".json"), private=True)
            if mode != 0o600 or json.loads(raw) != receipt:
                raise Error("Existing receipt changed")
            self.verify_existing(key, receipt)
            self.receipts[key] = receipt
        for key in sorted(pending):
            self.check()
            path, _ = self.source(key)
            current = worker(self.podman, "inventory", path, self.archives / (key + ".tar"))
            if current != pending[key]:
                raise Error("Pending source changed after review: " + key)
            receipt = worker(self.podman, "create", path, self.archives / (key + ".tar"))
            self.check()
            if receipt["inventory_sha256"] != current["inventory_sha256"]:
                raise Error("Source changed during continuation: " + key)
            cfg.write_exclusive(self.archives / (key + ".json"),
                                json.dumps(receipt, sort_keys=True).encode())
            self.receipts[key] = receipt

    def verify(self):
        self.check()
        if set(self.receipts) != set(KEYS):
            raise Error("Incomplete backup receipts")
        expected = {key + suffix for key in KEYS for suffix in (".tar", ".json")}
        if {p.name for p in self.archives.iterdir()} != expected:
            raise Error("Unexpected archive inventory")
        for key, receipt in sorted(self.receipts.items()):
            self.check()
            data, mode = cfg.read_file(self.archives / (key + ".json"), private=True)
            if mode != 0o600 or json.loads(data) != receipt:
                raise Error("Archive receipt changed")
            path, _ = self.source(key)
            actual = worker(self.podman, "verify", path, self.archives / (key + ".tar"), receipt)
            if actual != {"inventory_sha256": receipt["inventory_sha256"]}:
                raise Error("Source or archive verification failed")
        return self.check()

    def restore_disposable(self):
        if self.verify() is not True:
            raise Error("Backup verification failed")
        # Reserve a fresh named local volume per source; no production path
        # is ever an extraction target. Keep copies for operator review.
        restored = {}
        for key in KEYS:
            self.check()
            name = "ai-contained-m3-restore-" + self.token[:24] + "-" + key
            if name in adoption.VOLUMES.values() or name in self.podman(
                    "volume", "ls", "--format", "{{.Name}}").splitlines():
                raise Error("Disposable restore volume collision")
            if self.podman("volume", "create", "--label", LABEL + "=" + self.token, name) != name:
                raise Error("Unexpected disposable volume creation result")
            if self.podman("volume", "inspect", "--format",
                           '{{index .Labels "' + LABEL + '"}}', name) != self.token:
                raise Error("Disposable volume ownership mismatch")
            path, probe = path_for(self.podman, name)
            if any(path == self.source(k)[0] for k in KEYS):
                raise Error("Disposable target overlaps source")
            receipt = self.receipts[key]
            if probe["available_bytes"] < receipt["logical_bytes"] + bp.RESERVE:
                raise Error("Insufficient disposable restore capacity")
            self.check()
            result = worker(self.podman, "restore", path, self.archives / (key + ".tar"), receipt)
            if result != {"inventory_sha256": receipt["inventory_sha256"]}:
                raise Error("Disposable restore inventory mismatch")
            self.check()
            restored[key] = {"volume": name, **result}
            cfg.write_exclusive(self.root / ("restore-" + key + ".json"),
                                json.dumps(restored[key], sort_keys=True).encode())
        if self.verify() is not True:
            raise Error("Post-restore source verification failed")
        record = {"schema": 1, "transaction_sha256": self.token, "restored": restored}
        record["receipt_sha256"] = core_build.canonical(record)
        cfg.write_exclusive(self.root / "restore-receipt.json",
                            json.dumps(record, sort_keys=True).encode())
        self.restored_receipt = record
        return record

    def verify_restored(self):
        if self.verify() is not True or self.restored_receipt is None:
            raise Error("No complete restoration evidence")
        raw, mode = cfg.read_file(self.root / "restore-receipt.json", private=True)
        record = json.loads(raw)
        if mode != 0o600 or record != self.restored_receipt:
            raise Error("Restoration receipt changed")
        body = dict(record)
        digest = body.pop("receipt_sha256", None)
        if (digest != core_build.canonical(body) or body["transaction_sha256"] != self.token
                or set(body["restored"]) != set(KEYS)):
            raise Error("Invalid restoration receipt")
        for key in KEYS:
            self.check()
            item = body["restored"][key]
            name = "ai-contained-m3-restore-" + self.token[:24] + "-" + key
            expected = {"volume": name, "inventory_sha256": self.receipts[key]["inventory_sha256"]}
            raw, mode = cfg.read_file(self.root / ("restore-" + key + ".json"), private=True)
            if mode != 0o600 or item != expected or json.loads(raw) != expected:
                raise Error("Disposable restore receipt mismatch")
            if self.podman("volume", "inspect", "--format",
                           '{{index .Labels "' + LABEL + '"}}', name) != self.token:
                raise Error("Disposable restore ownership changed")
            path, _ = path_for(self.podman, name)
            actual = worker(self.podman, "verify", path, self.archives / (key + ".tar"),
                            self.receipts[key])
            if actual != {"inventory_sha256": expected["inventory_sha256"]}:
                raise Error("Disposable restored contents changed")
        return self.check()
