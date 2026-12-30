#!/bin/bash
set -euo pipefail
root=$(realpath "$1")
sources=$(realpath "$2")
manifest=$(realpath "$3")
helper=$(realpath "$4")
packager=$(realpath "${5:-$(dirname "$helper")/pack-linux.cjs}")
cd "$root"

export PATH="$root/.offline/bin:$root/.offline/node/bin:$PATH"
export HOME="$root/.offline/home"
export XDG_CACHE_HOME="$root/.offline/cache"
export XDG_RUNTIME_DIR="$root/.offline/run"
mkdir -p -m 700 "$XDG_RUNTIME_DIR"
export PNPM_HOME="$root/.offline/pnpm-home"
export PNPM_CONFIG_STORE_DIR="$root/.offline/store"
export PNPM_CONFIG_OFFLINE=true
export PNPM_CONFIG_MANAGE_PACKAGE_MANAGER_VERSIONS=false
export PNPM_CONFIG_VERIFY_DEPS_BEFORE_RUN=false
export PNPM_CONFIG_IGNORE_SCRIPTS=false
export HUSKY=0
export CI=1
export ELECTRON_SKIP_BINARY_DOWNLOAD=1
export PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1
export VORTEX_ELECTRON_REBUILD=defer
export NO_PARALLEL=1
export VORTEX_SKIP_SUBMODULES=1
export NX_DAEMON=false
export NX_ISOLATE_PLUGINS=false
export NX_NO_CLOUD=true
export NX_SKIP_NX_CACHE=true
export NX_PARALLEL=2
export NX_TUI=false
export NODE_OPTIONS="--max-old-space-size=4096"
export npm_config_cache="$root/.offline/npm-cache"
export npm_config_nodedir="$root/.offline/node"
export npm_config_build_from_source=true
export npm_config_jobs=2
export npm_config_offline=true
export DOTNET_ROOT=$(dirname "$(readlink -f /usr/bin/dotnet)")
export DOTNET_ROOT_X64="$DOTNET_ROOT"
export DOTNET_CLI_HOME="$root/.offline/dotnet-home"
export DOTNET_CLI_TELEMETRY_OPTOUT=1
export DOTNET_SKIP_FIRST_TIME_EXPERIENCE=1
export DOTNET_NOLOGO=1
export DOTNET_MULTILEVEL_LOOKUP=0
export NUGET_PACKAGES="$root/.offline/nuget"
export NuGetAudit=false
mkdir -p "$HOME" "$XDG_CACHE_HOME" "$PNPM_HOME" "$DOTNET_CLI_HOME" "$NUGET_PACKAGES"

node -e 'if (process.versions.node.split(".")[0] !== "24") throw new Error("Node 24 required")'
test "$(pnpm --version)" = 11.10.0
[[ $(dotnet --version) == 10.* ]]

# Local tarballs -> content-addressed store. This performs no resolution and
# executes no dependency scripts. Frozen installation uses the original SRIs.
python3 "$helper" seed --manifest "$manifest" --sources "$sources" --root "$root"
# Unpack first, patch native install hooks without changing the lockfile or
# verified store, then run the normal approved dependency lifecycle builds.
pnpm install --offline --frozen-lockfile --ignore-scripts
python3 "$helper" system-loot --root "$root"
python3 "$helper" font-scanner --root "$root"
pnpm rebuild --recursive --pending
# theme-switcher's Nx task copies this file before the final Electron rebuild.
test -s extensions/theme-switcher/node_modules/font-scanner/build/Release/fontmanager.node

# Electron's installer is deliberately skipped; supply its already-verified
# distribution for tools which inspect the executable path.
electron_dir=$(node -p 'require("node:path").dirname(require.resolve("electron/package.json", {paths:["./src/main"]}))')
electron_version=$(node -p 'require(process.argv[1]).version' "$electron_dir/package.json")
ln -sfn "$root/.offline/electron" "$electron_dir/dist"
# Electron 45 reads path.txt verbatim, including any trailing newline.
printf '%s' electron > "$electron_dir/path.txt"
node -e 'const fs = require("node:fs"); fs.accessSync(require(process.argv[1]), fs.constants.X_OK)' "$electron_dir"

export NODE_ENV=production
pnpm nx run @vortex/main:build --parallel=2 --skip-nx-cache
pnpm run assets

# Use pnpm 11's lockfile-based deployment, as in upstream publish. Legacy
# deploy re-resolves workspace dependencies and needs online registry metadata.
# The default pnpm reporter can crash during hoisted deployment on Fedora.
# Avoid repeating lifecycle hooks before the Electron ABI rebuild.
export PNPM_CONFIG_CHILD_CONCURRENCY=1
export PNPM_CONFIG_NETWORK_CONCURRENCY=1
PNPM_CONFIG_INJECT_WORKSPACE_PACKAGES=true PNPM_CONFIG_NODE_LINKER=hoisted \
  pnpm --filter @vortex/main deploy --reporter=ndjson --ignore-scripts --prod --offline ./src/main/dist \
  > "$root/.offline/deploy.ndjson" || {
    tail -n 25 "$root/.offline/deploy.ndjson" >&2
    exit 1
  }
node ./src/main/dist/prepare-dist-package.mjs
python3 "$helper" system-bindings --root "$root"
# Stage the Linux companion normally copied by the FOMOD install hook.
fomod=src/main/dist/node_modules/@nexusmods/fomod-installer-native
cp "$fomod/prebuilds/linux-x64/ModInstaller.Native.so" "$fomod/"

# Rebuild the final application's native modules for the exact Electron ABI.
# nodedir contains the prefetched Electron headers; prebuild downloads are off.
export npm_config_nodedir="$root/.offline/electron-headers"
export npm_config_runtime=electron
export npm_config_target="$electron_version"
(
  cd src/main/dist
  rebuild="$root/src/main/node_modules/.bin/electron-rebuild"
  rebuild_args=(--force --version "$electron_version" --arch x64 --sequential)
  # Match the native modules selected by VortexLinux. winapi-bindings exports an empty object here.
  "$rebuild" "${rebuild_args[@]}" --only @nexusmods/fomod-installer-native,drivelist,xxhash-addon,@parcel/watcher
  # LevelDB/Snappy can crash when built with more aggressive ISA settings.
  CFLAGS="${CFLAGS:-} -march=x86-64 -mtune=generic" \
    CXXFLAGS="${CXXFLAGS:-} -march=x86-64 -mtune=generic" \
    "$rebuild" "${rebuild_args[@]}" --only leveldown
)
python3 "$helper" finalize-tree --root "$root"

# Package the production deployment directly with the pinned asar library.
# No installer-builder helper or secondary runtime download is executed.
node "$packager" "$root"
python3 "$helper" check --root "$root"
