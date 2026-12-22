# Vortex for Fedora

Community RPM of [Nexus Mods Vortex 2.12.0](https://github.com/Nexus-Mods/Vortex/releases/tag/v2.12.0) with the Linux patches from [VortexLinux 2.12.0-2](https://github.com/Arkazzae/VortexLinux/releases/tag/v2.12.0-2). Build scripts are adapted from [the openSUSE package](https://src.opensuse.org/Vertigo.Red/vortex).

## Installation

Once Vortex is published for your Fedora release, run

```sh
sudo dnf copr enable vertigo-red/packages
sudo dnf install vortex
```

Launch Vortex from the application menu or run `vortex`. The desktop entry handles `nxm://` links. The launcher defaults to X11 under XWayland. Use `VORTEX_OZONE_PLATFORM=auto vortex` to let Electron select the backend.

The Linux probe uses Fedora's .NET 10 runtime. Some Windows helpers also need Windows .NET under Wine. Run `vortex --setup-windows-dotnet` to download the pinned Microsoft archives, verify their SHA-512 digests and install them for the current user. The files go under `$XDG_DATA_HOME/vortex-linux/dotnet-win-x64` (by default `~/.local/share/vortex-linux/dotnet-win-x64`). Set `VORTEX_DOTNET_WIN_ROOT` to use an existing installation. Archive support depends on Fedora's 7-Zip codecs.

## Building

Target x86_64 on Fedora 44, Fedora 45 and Rawhide. Build [libloot](https://github.com/fedora-rpms/libloot) in [vertigo-red/packages](https://copr.fedorainfracloud.org/coprs/vertigo-red/packages/) first. The same project supplies libloot-devel (0.29.8 or later in the 0.29 series) for compilation and libloot.so.0 at runtime.

Use Git, branch `main`, the repository root, `vortex.spec` and **make srpm**. To prepare the source RPM locally on Fedora, run

```sh
make -f .copr/Makefile srpm outdir="$PWD/srpms"
```

The Makefile verifies the two release archives, derives npm inputs from the upstream lockfile and verifies them alongside the pinned tools. The RPM build uses Fedora Node.js 24, .NET SDK 10 and libloot. Electron 45.4.1, its headers, pnpm 11.10.0, DuckDB and extension-specific helpers are pinned separately. See the installed sources.json for the dependency inventory. The package checks native bindings, system LOOT linkage and the DuckDB extension before producing the RPM.
