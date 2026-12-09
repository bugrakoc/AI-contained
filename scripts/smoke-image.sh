#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Resolve the attached installation's reviewed image, without selecting a tag.
execution_image() {
    local root
    root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
    (cd "$root" && python3 -B - <<'PY'
from lifecycle.host import Host
from lifecycle import artifacts
h=Host()
h.host_check()
v=h.read()
if v.get("state","installed")!="installed" or "execution" not in v["images"]:
    raise SystemExit("Attached Execution installation required")
image=v["images"]["execution"]
artifacts.read(h.data,image,"execution",h.podman)
print(image)
PY
)
}
