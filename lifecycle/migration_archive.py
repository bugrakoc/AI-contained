# SPDX-License-Identifier: GPL-3.0-only
"""Internal archive adapter for quiescent, owned volumes in podman unshare.

Not an importer of arbitrary tar files. Caller must fence writers, verify
volume ownership and namespace mapping, hold the lifecycle lock and check
capacity on both filesystems. No production CLI is wired to this module.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tarfile
import tempfile

from lifecycle import core_build

Error = core_build.BuildError
MAX_ENTRIES = 200_000
ACL = {"system.posix_acl_access", "system.posix_acl_default"}
TAR = "/usr/bin/tar"


def digest_json(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=True,
                                     separators=(",", ":")).encode()).hexdigest()


def directory(path, private=False):
    path = Path(path)
    info = path.lstat()
    if (not path.is_absolute() or path.resolve() != path or not stat.S_ISDIR(info.st_mode)):
        raise Error("Unsafe archive or volume directory")
    if private and (info.st_uid != os.getuid() or info.st_mode & 0o077):
        raise Error("Archive directory must be private and owned")
    return path


def member_path(name):
    if not isinstance(name, str) or not name or name.startswith("/") or "\\" in name:
        raise Error("Unsafe archive member path")
    if any(ord(c) < 32 or ord(c) == 127 for c in name):
        raise Error("Control character in archive member path")
    # GNU tar emits ./ and ./name. No traversal or ambiguous inner components.
    name = name.removeprefix("./").removesuffix("/")
    if name in ("", "."):
        return "."
    if any(part in ("", ".", "..") for part in name.split("/")):
        raise Error("Unsafe archive member path")
    return name


def link_error(message,member):
    error=Error(message)
    if member is not None:
        # The worker traceback goes to its bounded private diagnostic, not
        # the CLI's public message. Never report target contents or escapes.
        error.add_note("Archive member (relative): "+repr(member[:512]))
    return error


def symlink_target(name,member=None):
    # Link text is not a member name. Preserve it verbatim; validate its
    # resolution against the complete inventory below, never the host FS.
    if (not isinstance(name, str) or not name or name.startswith("/")
            or "\\" in name or any(ord(c) < 32 or ord(c) == 127 for c in name)
            or any(not p for p in name.removesuffix("/").split("/"))):
        raise link_error("Unsupported symbolic link target syntax (absolute or unsafe target); review affected volume privately, never skip links during backup",member)
    return name


def validate_symlinks(nodes):
    """Resolve links in a closed archive tree, not via os.path.realpath.

    A parent component is interpreted AFTER expanding earlier links.
    Missing nodes, loops, non-directory traversal, and escaping the root
    are refused. No extraction member may have a symlink parent.
    """
    for name, (kind, _) in nodes.items():
        if name != "." and any(nodes.get(str(p), (None, None))[0] != "dir"
                               for p in Path(name).parents):
            raise Error("Archive member has non-directory or missing parent")
        if kind != "symlink":
            continue
        resolved = name.split("/")[:-1]
        pending = symlink_target(nodes[name][1],name).split("/")
        expansions = 0
        steps = 0
        while pending:
            steps += 1
            if steps > 8192:
                raise link_error("Excessive symbolic link resolution",name)
            part, pending = pending[0], pending[1:]
            if part in (".", ""):
                continue
            if part == "..":
                if not resolved:
                    raise link_error("Symbolic link escapes volume root",name)
                resolved.pop()
                continue
            path = "/".join(resolved + [part])
            node = nodes.get(path)
            if node is None:
                raise link_error("Symbolic link target missing from volume inventory; review dangling links in the affected volume before an approved retry",name)
            typ, link = node
            if typ == "symlink":
                expansions += 1
                if expansions > 40:
                    raise link_error("Cyclic or excessive symbolic link chain",name)
                pending = symlink_target(link,name).split("/") + pending
            else:
                if pending and typ != "dir":
                    raise link_error("Symbolic link traverses non-directory",name)
                resolved.append(part)
        # A directory link may resolve to the volume root. No extraction
        # can traverse it because member-parent validation above is strict.


def inventory_nodes(entries):
    kinds = {stat.S_IFDIR: "dir", stat.S_IFREG: "file", stat.S_IFLNK: "symlink"}
    return {name: (kinds[item["kind"]], item.get("target"))
            for name, item in entries.items()}


def nested_mounts(root):
    # st_dev alone cannot detect bind mounts on the same filesystem.
    for line in Path("/proc/self/mountinfo").read_text().splitlines():
        fields = line.split()
        if len(fields) < 10:
            raise Error("Malformed mount inventory")
        mount = Path(re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), fields[4]))
        if mount != root and root in mount.parents:
            raise Error("Nested mount in archive volume")


def inventory(root):
    root = directory(root)
    nested_mounts(root)
    dev = root.lstat().st_dev
    entries, links, pending = {}, {}, [root]
    while pending:
        p = pending.pop()
        rel = str(p.relative_to(root))
        if member_path(rel) != rel or len(entries) >= MAX_ENTRIES:
            raise Error("Unsupported path or excessive volume inventory")
        info = p.lstat()
        kind = stat.S_IFMT(info.st_mode)
        if info.st_dev != dev or info.st_mode & (stat.S_ISUID | stat.S_ISGID):
            raise Error("Unsupported filesystem boundary or set-ID file")
        item = {"kind": kind, "uid": info.st_uid, "gid": info.st_gid,
                "mode": stat.S_IMODE(info.st_mode), "mtime_ns": info.st_mtime_ns}
        if stat.S_ISREG(kind):
            fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, "rb") as stream:
                before = os.fstat(stream.fileno())
                if (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) != (
                        info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns):
                    raise Error("Volume file changed during inventory")
                item["sha256"] = hashlib.file_digest(stream, "sha256").hexdigest()
                after = os.fstat(stream.fileno())
                if (after.st_size, after.st_mtime_ns, after.st_ctime_ns) != (
                        before.st_size, before.st_mtime_ns, before.st_ctime_ns):
                    raise Error("Volume file changed during inventory")
            item["size"] = info.st_size
            links.setdefault((info.st_dev, info.st_ino), []).append((rel, info.st_nlink))
        elif stat.S_ISLNK(kind):
            item["target"] = symlink_target(os.readlink(p),rel)
        elif stat.S_ISDIR(kind):
            pending.extend(p.iterdir())
        else:
            raise Error("Unsupported special file in volume")
        attrs = {}
        for name in os.listxattr(p, follow_symlinks=False):
            if name == "security.selinux":
                continue  # destination must receive a fresh Podman label
            if name not in ACL and not name.startswith("user."):
                raise Error("Unsupported extended attribute in volume")
            attrs[name] = os.getxattr(p, name, follow_symlinks=False).hex()
        item["xattrs"] = attrs
        entries[rel] = item
    groups = []
    for paths in links.values():
        if any(count != len(paths) for _, count in paths):
            raise Error("Hard link outside archived volume")
        if len(paths) > 1:
            groups.append(sorted(name for name, _ in paths))
    validate_symlinks(inventory_nodes(entries))
    return {"entries": entries, "hardlinks": sorted(groups)}


def archive_members(stream, limit):
    """Validate the exact locally generated tar before GNU tar reads it."""
    stream.seek(0)
    members = {}
    logical = 0
    with tarfile.open(fileobj=stream, mode="r:") as archive:
        for item in archive:
            name = member_path(item.name)
            if name in members or len(members) >= MAX_ENTRIES:
                raise Error("Duplicate or excessive archive members")
            if item.mode & (stat.S_ISUID | stat.S_ISGID) or min(item.uid, item.gid, item.size) < 0:
                raise Error("Unsafe archive ownership or mode")
            if item.type not in (tarfile.REGTYPE, tarfile.AREGTYPE, tarfile.GNUTYPE_SPARSE,
                                 tarfile.DIRTYPE, tarfile.SYMTYPE, tarfile.LNKTYPE):
                raise Error("Unsupported archive member type")
            for key in item.pax_headers:
                if (key not in {"path", "linkpath", "size", "uid", "gid", "uname", "gname",
                                "mtime", "atime", "ctime", "SCHILY.acl.access", "SCHILY.acl.default",
                                "GNU.sparse.major", "GNU.sparse.minor", "GNU.sparse.name",
                                "GNU.sparse.realsize"}
                        and not key.startswith("SCHILY.xattr.user.")):
                    raise Error("Unreviewed PAX metadata")
            if item.issym():
                symlink_target(item.linkname,name)
            elif item.islnk():
                target = member_path(item.linkname)
                if target not in members or members[target][0] != "file":
                    raise Error("Unsafe hard link target or ordering")
            elif item.isreg():
                logical += item.size
                if logical > limit:
                    raise Error("Archive logical size exceeds reviewed limit")
            kind = ("dir" if item.isdir() else "file" if item.isreg()
                    else "symlink" if item.issym() else "hardlink")
            members[name] = (kind, item.linkname if item.issym() else None)
    if members.get(".") != ("dir", None):
        raise Error("Missing archive root directory")
    validate_symlinks(members)
    stream.seek(0)
    return len(members)


def tar_run(args, diagnostic_dir, **kwargs):
    # Do not inherit TAR_OPTIONS or host proxy variables.
    result = subprocess.run([TAR, *args], env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"},
                            stderr=subprocess.PIPE, timeout=600, check=False, **kwargs)
    if result.returncode:
        # Persist diagnostics privately; never echo production filenames.
        directory(diagnostic_dir, private=True)
        fd, name = tempfile.mkstemp(prefix="tar-failure-", suffix=".log", dir=diagnostic_dir)
        with os.fdopen(fd, "wb") as log:
            log.write(result.stderr[-65536:])
            log.flush()
            os.fsync(log.fileno())
        raise Error("GNU tar failed (exit " + str(result.returncode)
                    + "); private diagnostic: " + Path(name).name)


def verified_stream(path):
    path = Path(path)
    directory(path.parent, private=True)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_mode & 0o077 or info.st_nlink != 1):
            raise Error("Unsafe archive file")
        return os.fdopen(fd, "rb", buffering=0)
    except BaseException:
        os.close(fd)
        raise


def verify(stream, receipt):
    if not isinstance(receipt, dict) or set(receipt) != {
            "schema", "archive_bytes", "archive_sha256", "inventory_sha256", "entries", "logical_bytes"}:
        raise Error("Invalid archive receipt")
    if (receipt["schema"] != 1 or any(type(receipt[k]) is not int or receipt[k] < 0
            for k in ("archive_bytes", "entries", "logical_bytes"))
            or not all(isinstance(receipt[k], str) and re.fullmatch(r"[0-9a-f]{64}", receipt[k])
                       for k in ("archive_sha256", "inventory_sha256"))):
        raise Error("Malformed archive receipt")
    stream.seek(0)
    if (os.fstat(stream.fileno()).st_size != receipt["archive_bytes"]
            or hashlib.file_digest(stream, "sha256").hexdigest() != receipt["archive_sha256"]):
        raise Error("Archive receipt digest or size mismatch")
    if archive_members(stream, receipt["logical_bytes"]) != receipt["entries"]:
        raise Error("Archive member count mismatch")


def create(source, archive):
    source = directory(source)
    archive = Path(archive)
    parent = directory(archive.parent, private=True)
    if parent == source or source in parent.parents:
        raise Error("Archive must not be inside source volume")
    before = inventory(source)
    fd = os.open(archive, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as stream:
        tar_run(["--format=pax", "--numeric-owner", "--acls", "--xattrs",
                 "--xattrs-include=user.*", "--sparse", "--one-file-system",
                 "-cf", "-", "-C", str(source), "."],
                diagnostic_dir=parent, stdin=subprocess.DEVNULL, stdout=stream)
        stream.flush()
        os.fsync(stream.fileno())
    if inventory(source) != before:
        raise Error("Source inventory changed during archive creation")
    with verified_stream(archive) as stream:
        receipt = {"schema": 1, "archive_bytes": os.fstat(stream.fileno()).st_size,
                   "archive_sha256": hashlib.file_digest(stream, "sha256").hexdigest(),
                   "inventory_sha256": digest_json(before), "entries": len(before["entries"]),
                   "logical_bytes": sum(v.get("size", 0) for v in before["entries"].values())}
        verify(stream, receipt)
    return receipt


def restore_empty(target, archive, receipt):
    target = directory(target)
    archive = Path(archive)
    if target == archive.parent or target in archive.parent.parents:
        raise Error("Archive must not be inside restore target")
    nested_mounts(target)
    if any(target.iterdir()):
        raise Error("Restore target is not empty")
    with verified_stream(archive) as stream:
        verify(stream, receipt)
        # subprocess inherits the kernel file offset, not a Python buffer's
        # logical position. Explicitly rewind the unbuffered verified FD.
        if os.lseek(stream.fileno(), 0, os.SEEK_SET) != 0:
            raise Error("Unable to rewind verified archive")
        # Same open descriptor used for checking and extraction. No arbitrary
        # supplied archives, no overwrite of a nonempty volume.
        tar_run(["--numeric-owner", "--same-owner", "--same-permissions",
                 "--acls", "--xattrs", "--xattrs-include=user.*",
                 "--delay-directory-restore", "-xf", "-", "-C", str(target)],
                diagnostic_dir=archive.parent, stdin=stream, stdout=subprocess.DEVNULL)
    result = inventory(target)
    if (len(result["entries"]) != receipt["entries"]
            or digest_json(result) != receipt["inventory_sha256"]):
        raise Error("Restored inventory differs from source")
    return result
