#!/bin/sh
# Installs the Blood compiler that blood/toolchain.sha256 pins into ~/.blood.
#
# The program that it builds goes to everyone who installs the package, so it must be this compiler.
set -eu

case "$(uname -sm)" in
    "Linux x86_64") system=linux-x86_64 ;;
    "Linux aarch64") system=linux-arm64 ;;
    "Darwin arm64") system=macos-arm64 ;;
    "MINGW"*" x86_64") system=windows-x86_64 ;;
    *)
        echo "blood/toolchain.sha256 has no compiler for $(uname -sm)" >&2
        exit 1
        ;;
esac

pin=$(grep -- "-${system}\." "$(dirname "$0")/../blood/toolchain.sha256")
digest=${pin%% *}
archive=${pin##* }
version=${archive#blood-}
version=${version%%-"${system}".*}

mkdir -p "${HOME}/.blood/bin" "${HOME}/.blood/toolchains"
cd "${HOME}/.blood"
if [ ! -d "toolchains/v${version}" ]; then
    new=$(mktemp -d "${HOME}/.blood/new.XXXXXX")
    trap 'rm -rf "${new}"' EXIT
    curl --fail --silent --show-error --location --proto '=https' --retry 3 \
        --output "${new}/${archive}" "https://anoma.ly/release/blood/files/${digest}/${archive}"
    # Git Bash has no shasum, and the sha256sum of macOS takes other options
    if command -v shasum >/dev/null; then
        (cd "${new}" && echo "${pin}" | shasum --algorithm 256 --check)
    else
        (cd "${new}" && echo "${pin}" | sha256sum --check)
    fi
    mkdir "${new}/toolchain"
    case "${archive}" in
        # Git Bash has no unzip, but the tar of Windows reads a zip file
        *.zip) (cd "${new}/toolchain" && "$(cygpath --sysdir)/tar.exe" -xf "../${archive}") ;;
        *) tar -xzf "${new}/${archive}" -C "${new}/toolchain" ;;
    esac
    mv "${new}/toolchain" "toolchains/v${version}"
fi

bin="${HOME}/.blood/bin"
if [ "${system}" = windows-x86_64 ]; then
    # The compiler finds its library beside it, and Git Bash copies a file instead of linking it
    # An installed Blood stays as it is
    [ -f bin/blood.exe ] || {
        printf '#!/bin/sh\nexec "%s" "$@"\n' "${HOME}/.blood/toolchains/v${version}/bin/blood.exe" >bin/blood
        chmod +x bin/blood
    }
else
    # An installed Blood starts the version that a package pins, or says that the pin is too old for it.
    # So leave its default alone
    [ -e default ] || ln -s "toolchains/v${version}" default
    [ -e bin/blood ] || ln -s ../default/blood bin/blood
fi

if [ -n "${GITHUB_PATH:-}" ]; then
    case "${system}" in
        windows-*) cygpath --windows "${bin}" ;;
        *) echo "${bin}" ;;
    esac >>"${GITHUB_PATH}"
fi
echo "Blood ${version} is in ~/.blood. Add ${bin} to PATH to use it."
