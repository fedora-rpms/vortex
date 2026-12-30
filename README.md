# Vortex for Fedora

Community RPM of [Nexus Mods Vortex 2.12.0](https://github.com/Nexus-Mods/Vortex/releases/tag/v2.12.0) with the Linux patches from [VortexLinux 2.12.0-2](https://github.com/Arkazzae/VortexLinux/releases/tag/v2.12.0-2). Build scripts are adapted from [the openSUSE package](https://src.opensuse.org/Vertigo.Red/vortex).

## Installation

Once Vortex is published for your Fedora release, run

```sh
sudo dnf copr enable vertigo-red/packages
sudo dnf install vortex
```

Launch Vortex from the application menu or run `vortex`. The desktop entry handles `nxm://` links. Electron selects Wayland or X11 automatically. If a driver or window manager has trouble with native Wayland, try `VORTEX_OZONE_PLATFORM=x11 vortex` for XWayland. See `man vortex` for launcher options.

Use DNF to update the RPM. VortexLinux checks GitHub for its own AppImage and Arch releases. Automatic notifications for those releases are off for new profiles. Existing preferences and the manual check in Settings are preserved.

The Linux probe uses Fedora's .NET 10 runtime. Some Windows helpers also need Windows .NET under Wine. Run `vortex --setup-windows-dotnet` to download the pinned Microsoft archives, verify their SHA-512 digests and install them for the current user. The files go under `$XDG_DATA_HOME/vortex-linux/dotnet-win-x64` (by default `~/.local/share/vortex-linux/dotnet-win-x64`). Set `VORTEX_DOTNET_WIN_ROOT` to use an existing installation. Archive support depends on Fedora's 7-Zip codecs.

## Building

Target x86_64 on Fedora 44, Fedora 45 and Rawhide. Build [libloot](https://github.com/fedora-rpms/libloot) in [vertigo-red/packages](https://copr.fedorainfracloud.org/coprs/vertigo-red/packages/) first. The same project supplies libloot-devel (0.29.8 or later in the 0.29 series) for compilation and libloot.so.0 at runtime.

Use Git, branch `main`, the repository root, `vortex.spec` and **make srpm**. To prepare the source RPM locally on Fedora, run

```sh
make -f .copr/Makefile srpm outdir="$PWD/srpms"
```

The Makefile is the network stage. It checks both release archives against `.copr/sources.sha256`, collects the Linux x86_64 inputs from `pnpm-lock.yaml` and `.copr/extras.json`, verifies each digest and creates `vortex-deps.tar.gz` for the SRPM. Keep networking disabled for the binary build. During `%prep` the build reconstructs the manifest from the source lockfile, verifies the inputs again and applies all 43 VortexLinux patches. The installed inventory is in `/usr/share/doc/vortex/sources.json`.

### Dependency choices

- Fedora supplies Node.js 24 for the build, .NET 10, 7-Zip, fontconfig, udev and the Vulkan loader. Native bindings use system libloot, LevelDB (with Snappy) and xxHash. Both Parcel watchers are rebuilt for Electron from source.
- The pinned pnpm 11.10.0 store format and Electron 45.4.1 headers must match the tools and runtime used here. Switching Electron major versions also requires rebuilding native modules and retesting the application.
- DuckDB 1.5.1 and the Nexus Mods `level_pivot` extension must match. Stripping the extension destroys its metadata. Other pinned inputs include the FOMOD native companion, ARCtool and QuickBMS. The optional Windows .NET setup runs only on explicit request and is independent of the RPM build.

### Package tests

`%check` validates the desktop and AppStream files and checks native linkage and the unmodified DuckDB extension. It runs the packaged Electron in Node mode without a display. Tests load every native binding, exercise system 7-Zip and xxHash, read a compressed LevelDB database through DuckDB and check the Linux integration, LOOT worker, FOMOD installer and .NET probe. The LOOT test uses a local Unix socket. No game installation, network access or Windows runtime is required.
