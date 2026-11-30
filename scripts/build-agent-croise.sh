#!/usr/bin/env bash
# Produces agent.exe WITHOUT the VM, and drops it at the given destination.
#
# 🔴 WHY THIS SCRIPT EXISTS. The appliance used to be rebuilt around a binary
# nobody knew how to rebuild ("extracted before the wipe"). This script
# rebuilds it, and `hooks/agent_payload.py` publishes the result under
# /opt/nivuus/desk/agent, where the `console` package reads it.
#
# ⚠️ WHAT IT DOES NOT ESTABLISH: that the binary WORKS. It links; it is a
# mingw product where the old one was built on the VM with MSVC, and it has never
# run. See the spec § 4.3: the judge is a run on the VM.
set -euo pipefail
unset -f chpwd 2>/dev/null || true

CIBLE_RUST="${CIBLE_RUST:-x86_64-pc-windows-gnu}"
DESTINATION="${1:-}"

if [ -z "${DESTINATION}" ]; then
    echo "usage: $0 <destination>   (the directory to drop agent.exe into)" >&2
    echo "no default destination: a default would drop 20 MiB at a" >&2
    echo "place nobody asked for." >&2
    exit 2
fi

RACINE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${RACINE}"

if ! rustup target list --installed 2>/dev/null | grep -qx "${CIBLE_RUST}"; then
    echo "🔴 rustup target missing: ${CIBLE_RUST}" >&2
    echo "   install it: rustup target add ${CIBLE_RUST}" >&2
    exit 1
fi

if [ "${CIBLE_RUST}" = "x86_64-pc-windows-gnu" ] \
   && ! command -v x86_64-w64-mingw32-gcc >/dev/null 2>&1; then
    echo "🔴 linker missing: x86_64-w64-mingw32-gcc" >&2
    echo "   install it: apt install gcc-mingw-w64-x86-64" >&2
    exit 1
fi

# 🔴 REPRODUCIBILITY. The published binary is pinned by its sha256
# (hooks/agent_payload.py), so the same sources must give the same bytes
# whoever builds them and wherever. Each flag below fixes a measured cause;
# scripts/agent_pe_check.py refuses the binary if one comes back:
#   * --no-insert-timestamp: GNU ld writes the link time into the PE header
#     by default (and the header checksum covers it);
#   * --remap-path-prefix / -ffile-prefix-map: panic locations of registry
#     crates (Rust) and __FILE__ of the C dependencies built by cc/cmake
#     (opus) are absolute paths under CARGO_HOME. cc does not forward rustc's
#     remap to the C compiler, hence the target-scoped CFLAGS. The checkout
#     is remapped too, so a future build-script path cannot leak it.
# The symbol table is dropped by `strip` in Cargo.toml's release profile.
# ⚠️ NOT fixed here: GNU ld's PE linker script sorts the import table
# (`KEEP (SORT(*)(.idata$N))`) by input FILE PATH. Import libraries come from
# three directories - this checkout's target/ (rustc's raw-dylib libraries),
# CARGO_HOME (the prebuilt winapi-x86_64-pc-windows-gnu libraries, through
# vigem-client) and the mingw-w64 lib directory (/usr/lib/gcc/x86_64-w64-
# mingw32/...) - and their lexical ORDER decides the import table. Two builds
# give the same bytes when the three sort the same way, whatever the paths
# (production: /opt/... < /root/.cargo < /usr/lib/gcc). Another linker does
# not remove it: rust-lld (LLD 23.1.5) orders these GNU-style (dlltool)
# import libraries by input path too - measured on a one-DLL probe, the
# library under /tmp then under /var/tmp. The toolchain is an input too:
# rustc is pinned by rust-toolchain.toml; mingw-w64 (gcc, the CRT, binutils'
# ld and dlltool) and cmake come from the host and are printed below, so the
# build log says what to rebuild a published binary with.
# The flags are the script's own: an inherited RUSTFLAGS or CFLAGS would make
# the binary depend on the caller's shell, so it is refused, not merged.
for variable in RUSTFLAGS CARGO_ENCODED_RUSTFLAGS \
                CFLAGS "CFLAGS_${CIBLE_RUST//-/_}" "TARGET_CFLAGS"; do
    if [ -n "${!variable:-}" ]; then
        echo "🔴 ${variable} is set: the published agent must depend on the" >&2
        echo "   sources only. Unset it (this script sets its own flags)." >&2
        exit 1
    fi
done
# Both spellings of each directory are remapped: cargo hands the tools the
# path as written (CARGO_HOME, the script's cd), a symlink may resolve it.
mkdir -p "${CARGO_HOME:-${HOME}/.cargo}"
CARGO_HOME_AS_GIVEN="$(cd "${CARGO_HOME:-${HOME}/.cargo}" && pwd -L)"
CARGO_HOME_RESOLVED="$(cd "${CARGO_HOME_AS_GIVEN}" && pwd -P)"
RACINE_REELLE="$(pwd -P)"
SEP=$'\x1f'
RUST_REMAP=""
C_REMAP=""
for pair in "${CARGO_HOME_AS_GIVEN}=cargo-home" "${CARGO_HOME_RESOLVED}=cargo-home" \
             "${RACINE}=desk" "${RACINE_REELLE}=desk"; do
    case "${pair}" in
        *[[:space:]]*)
            echo "🔴 path contains whitespace, which CFLAGS cannot carry: ${pair%=*}" >&2
            exit 1 ;;
    esac
    RUST_REMAP="${RUST_REMAP}${SEP}--remap-path-prefix=${pair}"
    C_REMAP="${C_REMAP} -ffile-prefix-map=${pair}"
done
export CARGO_ENCODED_RUSTFLAGS="-Clink-arg=-Wl,--no-insert-timestamp${RUST_REMAP}"
export "CFLAGS_${CIBLE_RUST//-/_}=${C_REMAP# }"

RUSTC_VV="$(rustc -vV)"
echo "build inputs: rustc $(sed -n 's/^release: //p' <<<"${RUSTC_VV}") commit $(sed -n 's/^commit-hash: //p' <<<"${RUSTC_VV}")"
echo "build inputs: $(x86_64-w64-mingw32-gcc --version | head -n 1) | $(x86_64-w64-mingw32-ld --version | head -n 1) | $(cmake --version | head -n 1)"

# --locked: build from the dependency versions of the tracked Cargo.lock, the
# ones CI checked; cargo refuses instead of silently resolving newer ones.
cargo build --locked --release --target "${CIBLE_RUST}" -p agent

BINAIRE="target/${CIBLE_RUST}/release/agent.exe"
[ -f "${BINAIRE}" ] || { echo "🔴 cargo succeeded but ${BINAIRE} is absent" >&2; exit 1; }

python3 "${RACINE}/scripts/agent_pe_check.py" "${BINAIRE}" \
    --forbid "${CARGO_HOME_AS_GIVEN}" --forbid "${CARGO_HOME_RESOLVED}" \
    --forbid "${RACINE}" --forbid "${RACINE_REELLE}"

mkdir -p "${DESTINATION}"
cp "${BINAIRE}" "${DESTINATION}/agent.exe"
echo "agent.exe dropped: ${DESTINATION}/agent.exe ($(stat -c%s "${BINAIRE}") bytes)"
