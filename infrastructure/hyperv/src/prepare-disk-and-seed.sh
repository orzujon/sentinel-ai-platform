#!/usr/bin/env bash
# Runs inside the configured Ubuntu WSL controller; called by the Hyper-V provisioner.
set -euo pipefail
mode="${1:?mode}"; shift
check_binding() {
    local target="${1:?path}" expected="${2:?Windows path}" current actual
    current="$target"
    while [[ "$current" != / && "$current" != . ]]; do
        [[ ! -L "$current" ]] || { echo 'BLOCKED: symlink in WSL path ancestry' >&2; exit 7; }
        current=$(dirname -- "$current")
    done
    actual=$(wslpath -w "$(realpath -m -- "$target")")
    actual=${actual//\\//}; expected=${expected//\\//}
    [[ "${actual,,}" == "${expected,,}" ]] || { echo 'BLOCKED: WSL mount differs from Windows path' >&2; exit 7; }
}
case "$mode" in
  check)
    command -v qemu-img >/dev/null || { echo 'MISSING: qemu-img (install qemu-utils in Ubuntu WSL)' >&2; exit 3; }
    command -v cloud-localds >/dev/null || { echo 'MISSING: cloud-localds (install cloud-image-utils in Ubuntu WSL)' >&2; exit 3; }
    command -v wslpath >/dev/null
    command -v realpath >/dev/null
    command -v sha256sum >/dev/null
    ;;
  disk)
    src="${1:?src .img}"; target="${2:?dest .vhdx}"
    digest="${3:?pinned digest}"; windows_src="${4:?Windows source}"; windows_target="${5:?Windows target}"
    check_binding "$src" "$windows_src"
    check_binding "$target" "$windows_target"
    [[ -f "$src" && ! -e "$target" ]] || { echo 'Source missing or destination exists' >&2; exit 4; }
    [[ "$(sha256sum -- "$src" | cut -d ' ' -f1)" == "$digest" ]] || { echo 'BLOCKED: WSL image digest differs' >&2; exit 7; }
    qemu-img info -f qcow2 "$src" >/dev/null
    qemu-img convert -p -f qcow2 -O vhdx -o subformat=dynamic "$src" "$target"
    qemu-img info -f vhdx "$target" >/dev/null
    ;;
  seed)
    user_data="${1:?user-data}"; meta_data="${2:?meta-data}"; network_config="${3:?network-config}"; iso="${4:?seed.iso}"
    check_binding "$user_data" "${5:?Windows user-data}"
    check_binding "$meta_data" "${6:?Windows meta-data}"
    check_binding "$network_config" "${7:?Windows network-config}"
    check_binding "$iso" "${8:?Windows seed}"
    [[ -f "$user_data" && -f "$meta_data" && -f "$network_config" && ! -e "$iso" ]] || { echo 'Missing seed input or destination already exists' >&2; exit 5; }
    cloud-localds --network-config="$network_config" "$iso" "$user_data" "$meta_data"
    [[ -s "$iso" ]] || { echo 'Seed ISO empty' >&2; exit 6; }
    ;;
  *) echo "Unsupported mode: $mode" >&2; exit 2;;
esac
