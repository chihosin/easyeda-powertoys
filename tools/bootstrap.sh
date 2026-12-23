#!/bin/sh
# The release builder appends the Python manager and invokes main last.
set -eu

main() {
    umask 077
    root="$HOME/.local/share/easyeda-powertoys/managed"
    case "$(uname -s)-$(uname -m)" in
        Darwin-arm64)
            target=aarch64-apple-darwin
            digest=743f85035a1996ecb350659e01cd9faea9709829be09b1b4b03c73eaf3c9cd73 ;;
        Darwin-x86_64)
            target=x86_64-apple-darwin
            digest=b0f52b0e3945b4107d89024ea38e625683011fbfc05a0d98f9fa2d6dcee28c66 ;;
        Linux-x86_64)
            target=x86_64-unknown-linux-gnu
            digest=f68d291c75783122dad58ab77def0e13f3233f358731db5d6d7e8715603b928f ;;
        Linux-aarch64)
            target=aarch64-unknown-linux-gnu
            digest=4bb69cf95ed13f23713bb7bc09f241896ea0c75b7c557e615a20604b82f9c403 ;;
        *) echo 'Unsupported system or architecture.' >&2; exit 1 ;;
    esac
    if [ -L "$root" ] || { [ -e "$root" ] && [ ! -f "$root/.powertoys-v1" ]; }; then
        echo "Refusing to replace $root" >&2
        exit 1
    fi
    if [ ! -d "$root" ]; then
        for name in easyeda-powertoys easyeda-cruncher ecr easyeda-kitherm easyeda-openems; do
            bin="$HOME/.local/bin/$name"
            if [ -e "$bin" ] || [ -L "$bin" ]; then
                echo "Existing command $bin. Move it or uninstall it with its original manager first." >&2
                exit 1
            fi
        done
        mkdir -p "$(dirname "$root")"
        mkdir "$root"
        touch "$root/.powertoys-v1"
    fi
    tmp=$(mktemp -d "$root/bootstrap.XXXXXXXX")
    trap 'rm -rf "$tmp"' EXIT
    curl -fsSL --retry 2 "https://github.com/astral-sh/uv/releases/download/0.13.5/uv-$target.tar.gz" -o "$tmp/uv.tar.gz"
    (
        cd "$tmp"
        if command -v sha256sum >/dev/null; then
            printf '%s  uv.tar.gz\n' "$digest" | sha256sum -c -
        else
            printf '%s  uv.tar.gz\n' "$digest" | shasum -a 256 -c -
        fi
        tar -xzf uv.tar.gz "uv-$target/uv"
    )
    uv="$tmp/uv-$target/uv"
    export UV_PYTHON_INSTALL_DIR="$root/python" UV_CACHE_DIR="$root/cache" UV_NO_CONFIG=1
    "$uv" python install --no-bin 3.12
    python=$("$uv" python find --managed-python --system 3.12)
    write_manager > "$tmp/manager.py"
    "$python" -IB "$tmp/manager.py" "$root" "$uv" "$@"
}
