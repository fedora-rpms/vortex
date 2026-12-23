%global debug_package %{nil}
# Keep private SONAMEs out of Provides, but retain automatic host-library Requires.
%global __provides_exclude_from ^%{_libdir}/vortex/.*
# Keep only application-private Electron/FOMOD/DuckDB SONAMEs out of Requires.
# libloot and Vulkan are supplied by ordinary system packages.
%global __requires_exclude ^((lib(EGL|GLESv2|ffmpeg|vk_swiftshader|duckdb)[.]so([.][0-9]+)*)|ModInstaller[.]Native[.]so)([(].*[)])?$
%global _build_id_links none

Name:           vortex
Version:        2.12.0
Release:        1%{?dist}
Summary:        Nexus Mods mod manager (native Linux community build)
License:        GPL-3.0-only AND MIT AND BSD-3-Clause AND Apache-2.0
URL:            https://github.com/Nexus-Mods/Vortex
ExclusiveArch:  x86_64

Source0:        https://codeload.github.com/Nexus-Mods/Vortex/tar.gz/refs/tags/v%{version}#/vortex-%{version}.tar.gz
Source1:        https://codeload.github.com/Arkazzae/VortexLinux/tar.gz/refs/tags/v%{version}-2#/vortex-linux-%{version}-2.tar.gz
Source2:        vortex-deps.tar
Source10:       offline.py
Source11:       build-offline.sh
Source13:       vortex.desktop
Source14:       vortex-launcher
Source15:       README.md
Source18:       pack-linux.cjs
Source19:       package-cleanup.py
Source20:       vortex-windows-dotnet
Source21:       com.nexusmods.vortex.metainfo.xml
# Native files are stripped before ASAR writes integrity metadata.
# Post-processing DuckDB extensions would damage their metadata trailers.
%global __brp_strip %{nil}
%global __brp_strip_comment_note %{nil}
%global __brp_strip_lto %{nil}
%global __brp_mangle_shebangs %{nil}
%undefine __brp_add_determinism
%global _lto_cflags %{nil}

BuildRequires:  appstream
BuildRequires:  binutils
BuildRequires:  bsdtar
BuildRequires:  desktop-file-utils
BuildRequires:  diffutils
BuildRequires:  dotnet-sdk-10.0
BuildRequires:  findutils
BuildRequires:  gcc-c++
BuildRequires:  git-core
BuildRequires:  gzip
BuildRequires:  libloot-devel >= 0.29.8
BuildRequires:  libloot-devel < 0.30
BuildRequires:  make
BuildRequires:  nodejs24 >= 24.22.3
BuildRequires:  nodejs24-devel >= 24.22.3
BuildRequires:  nodejs24-npm
BuildRequires:  patchelf
BuildRequires:  pkgconfig(fontconfig)
BuildRequires:  pkgconfig(libudev)
BuildRequires:  python3-pyyaml
BuildRequires:  python3-setuptools
BuildRequires:  tar
BuildRequires:  which
Requires:       libloot%{?_isa} >= 0.29.8
Requires:       libloot%{?_isa} < 0.30
Requires:       dotnet-runtime-10.0
Requires:       7zip
Requires:       /usr/bin/curl
Requires:       ca-certificates
Requires:       coreutils
Requires:       glib2
Requires:       gtk3
Requires:       libnotify
Requires:       libsecret
Requires:       openssl-libs
Requires:       libicu
Requires:       vulkan-loader
Requires:       unzip
Requires:       wine
Requires:       xdg-utils
Recommends:     wine-mono
Recommends:     libayatana-appindicator3.so.1()(64bit)
Provides:       bundled(electron) = 45.4.1
Provides:       bundled(duckdb) = 1.5.1

%description
Vortex is the Nexus Mods mod manager. This Linux community build uses
VortexLinux compatibility patches for Wine and Proton, mod deployment
and Bethesda game support.

%prep
%setup -q -n Vortex-%{version} -a 2
python3 %{SOURCE10} verify --manifest vdeps/manifest.json --sources vdeps
python3 %{SOURCE10} prepare --manifest vdeps/manifest.json --sources vdeps --root "$PWD" --compatibility %{SOURCE1}

%build
%set_build_flags
bash %{SOURCE11} "$PWD" vdeps vdeps/manifest.json %{SOURCE10} %{SOURCE18}

%install
install -m 0644 src/renderer/node_modules/material-symbols/LICENSE LICENSE.material-symbols
install -d "%{buildroot}%{_libdir}/vortex"
cp -a dist/linux-unpacked/. "%{buildroot}%{_libdir}/vortex/"
# Electron expects the loader beside its executable; use the system Vulkan ABI.
rm "%{buildroot}%{_libdir}/vortex/libvulkan.so.1"
ln -s ../libvulkan.so.1 "%{buildroot}%{_libdir}/vortex/libvulkan.so.1"
install -Dm755 %{SOURCE14} "%{buildroot}%{_bindir}/vortex"
sed -i -e 's|@LIBDIR@|%{_libdir}|g' -e 's|@LIBEXECDIR@|%{_libexecdir}|g' "%{buildroot}%{_bindir}/vortex"
install -Dm755 %{SOURCE20} "%{buildroot}%{_libexecdir}/vortex/setup-windows-dotnet"
install -Dm644 %{SOURCE21} "%{buildroot}%{_datadir}/metainfo/com.nexusmods.vortex.metainfo.xml"
install -Dm644 %{SOURCE13} "%{buildroot}%{_datadir}/applications/com.nexusmods.vortex.desktop"
# Preserve existing nxm:// associations to the older desktop ID.
sed '/^MimeType=/a NoDisplay=true' %{SOURCE13} > "%{buildroot}%{_datadir}/applications/vortex.desktop"
install -Dm644 assets/images/vortex.png "%{buildroot}%{_datadir}/icons/hicolor/256x256/apps/vortex.png"
install -Dm644 vdeps/manifest.json "%{buildroot}%{_datadir}/doc/vortex/sources.json"
install -Dm644 %{SOURCE15} "%{buildroot}%{_datadir}/doc/vortex/README.md"
# Chromium uses its user-namespace sandbox. The setuid helper is unnecessary.
rm -f "%{buildroot}%{_libdir}/vortex/chrome-sandbox"
find "%{buildroot}%{_libdir}/vortex" -type d -exec chmod 0755 {} +
find "%{buildroot}%{_libdir}/vortex" -type f -exec chmod a+r,u+w,go-w {} +

%check
node-24 -e 'if (!require("./dist/linux-unpacked/resources/app.asar.unpacked/assets/loot/build/Release/node-loot.node").IsCompatible(0,29,8)) process.exit(1)'
desktop-file-validate "%{buildroot}%{_datadir}/applications/"*.desktop
appstreamcli validate --no-net "%{buildroot}%{_datadir}/metainfo/com.nexusmods.vortex.metainfo.xml"
sh -n "%{buildroot}%{_bindir}/vortex"
sh -n "%{buildroot}%{_libexecdir}/vortex/setup-windows-dotnet"
python3 %{SOURCE10} check --root "$PWD"
python3 %{SOURCE19} --app "$PWD/dist/linux-unpacked/resources/app.asar.unpacked" --check
# The installed DuckDB extension must keep its original bytes and metadata.
gzip -dc vdeps/duckdb-v1.5.1-linux_amd64-level_pivot.gz | cmp - "%{buildroot}%{_libdir}/vortex/resources/app.asar.unpacked/duckdb-extensions/v1.5.1/linux_amd64/level_pivot.duckdb_extension"
test ! -e "%{buildroot}%{_libdir}/vortex/chrome-sandbox"
test ! -d "%{buildroot}%{_libdir}/vortex/dotnet"
test -L "%{buildroot}%{_libdir}/vortex/libvulkan.so.1"
test "$(readlink "%{buildroot}%{_libdir}/vortex/libvulkan.so.1")" = ../libvulkan.so.1

%files
%license LICENSE.md LICENSE.material-symbols
%{_bindir}/vortex
%{_libdir}/vortex/
%{_libexecdir}/vortex/
%{_datadir}/metainfo/com.nexusmods.vortex.metainfo.xml
%{_datadir}/applications/com.nexusmods.vortex.desktop
%{_datadir}/applications/vortex.desktop
%{_datadir}/icons/hicolor/256x256/apps/vortex.png
%dir %{_datadir}/doc/vortex
%doc %{_datadir}/doc/vortex/sources.json
%doc %{_datadir}/doc/vortex/README.md

%changelog
* Tue Dec 22 2026 Vertigo.Red - 2.12.0-1
- Build Vortex from source with VortexLinux 2.12.0-2 and system libloot
