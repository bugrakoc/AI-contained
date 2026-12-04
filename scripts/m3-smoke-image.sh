#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Source only from the disposable smoke scripts. No deployment authority.
# Operator-specific reviewed candidate, not a portable image lock.
m3_execution_image() {
    local ref=localhost/ai-contained-execution:m3-0e6f2a70e98b15054b91120b
    local expected=aa370b90746db9c90b9dbff168cbce751d339fcad4790cbe750f154818bc8397
    local actual
    actual=$(podman image inspect --format '{{.Id}}' "$ref") || return 1
    [[ "${actual#sha256:}" == "$expected" ]] || {
        echo 'M3 Execution image identity mismatch' >&2; return 1;
    }
    [[ "$(podman image inspect --format '{{index .Labels "io.ai-contained.build-plan"}}' "$expected")" == 8029a8e358b6672ca914a3b3e08cd9024bf605743897b00d92d436c6ec42cae0 ]] || {
        echo 'M3 Execution build-plan label mismatch' >&2; return 1;
    }
    printf '%s\n' "$expected"
}
