#!/bin/sh
# Installs the Blood compiler that blood/toolchain.sha256 pins into ~/.blood.
#
# The program that it builds goes to everyone who installs the package, so it must be this compiler.
set -eu

case "$(uname -sm)" in
    "Linux x86_64") system=linux-x86_64 ;;
    "Linux aarch64") system=linux-arm64 ;;
    "Darwin arm64") system=macos-arm64 ;;
    *)
        echo "blood/toolchain.sha256 has no compiler for $(uname -sm)" >&2
        exit 1
        ;;
esac

pin=$(grep -- "-${system}\.tar\.gz\$" "$(dirname "$0")/../blood/toolchain.sha256")
digest=${pin%% *}
archive=${pin##* }
version=${archive#blood-}
version=${version%-"${system}".tar.gz}

mkdir -p "${HOME}/.blood/bin" "${HOME}/.blood/toolchains"
cd "${HOME}/.blood"
if [ ! -d "toolchains/v${version}" ]; then
    new=$(mktemp -d "${HOME}/.blood/new.XXXXXX")
    trap 'rm -rf "${new}"' EXIT
    curl --fail --silent --show-error --location --proto '=https' --retry 3 \
        --output "${new}/${archive}" "https://anoma.ly/release/blood/files/${digest}/${archive}"
    (cd "${new}" && echo "${pin}" | shasum --algorithm 256 --check)
    mkdir "${new}/toolchain"
    tar -xzf "${new}/${archive}" -C "${new}/toolchain"
    mv "${new}/toolchain" "toolchains/v${version}"
fi

# An installed Blood finds the version that a package pins, so leave its default alone
[ -e default ] || ln -s "toolchains/v${version}" default
[ -e bin/blood ] || ln -s ../default/blood bin/blood

echo "Blood ${version} is in ~/.blood. Add ~/.blood/bin to PATH to use it."
