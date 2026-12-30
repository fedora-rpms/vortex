#!/usr/bin/env python3
"""Clean a copied production tree before ASAR packaging; validate its ELF files."""
import argparse
import filecmp
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess


SCM_FILES = {".gitignore", ".gitattributes", ".gitmodules", ".gitkeep",
             ".npmignore", ".travis.yml", ".hgignore", ".DS_Store", "Thumbs.db"}
BUILD_DIRS = {".git", ".github", ".svn", ".hg", ".deps", "obj.target", "__pycache__"}
# Only install hooks use these tools. node-gyp-build is a runtime loader and stays.
BUILD_PACKAGES = ("electron", "@electron/get", "@electron-internal/extract-zip",
                  "node-gyp", "autogypi", "prebuild-install",
                  "winapi-bindings/node_modules/prebuild-install")


def elf(path):
    with path.open("rb") as handle:
        return handle.read(4) == b"\x7fELF"


def rpath(path):
    return subprocess.check_output(["patchelf", "--print-rpath", str(path)], text=True).strip()


def portable_rpath(value):
    return all(part.startswith(("$ORIGIN", "${ORIGIN}"))
               for part in value.split(":") if part)


def clean_deployment_metadata(app):
    """Keep local pnpm and node-gyp paths out of the installed ASAR."""
    modules = app / "node_modules"
    for name in (".modules.yaml", ".pnpm-workspace-state-v1.json", ".pnpm/lock.yaml"):
        (modules / name).unlink(missing_ok=True)

    # pnpm deploy records workspace packages as name@file:///build/path.
    # Report the versions of the actual deployed modules instead.
    manifest = app / "package.json"
    package = json.loads(manifest.read_text())
    for name, spec in package["dependencies"].items():
        if spec.startswith(f"{name}@file:///"):
            installed = json.loads((modules / name / "package.json").read_text())
            if installed["name"] != name or not installed["version"]:
                raise RuntimeError(f"Unexpected deployed workspace package: {name}")
            package["dependencies"][name] = installed["version"]
    manifest.write_text(json.dumps(package, ensure_ascii=False, indent=2) + "\n")


def prune_native_copies(modules):
    # Electron supplies require("electron") itself. Its npm bootstrap package
    # would try to download another runtime. ps-list uses ps on Linux.
    for subdir in (*BUILD_PACKAGES, "ps-list/vendor"):
        folder = modules / subdir
        if folder.is_dir():
            shutil.rmtree(folder)

    # @parcel/watcher prefers the registry binary even after a source build.
    # Keep both the direct and Sass-specific builds, each at its own version.
    for prebuilt in list(modules.rglob("@parcel/watcher-linux-x64-glibc")):
        if not (prebuilt.parent / "watcher/build/Release/watcher.node").is_file():
            raise RuntimeError(f"No source build to replace {prebuilt}")
        shutil.rmtree(prebuilt)

    # electron-rebuild also caches an exact copy under bin/linux-x64-<ABI>.
    # The shipped loaders all resolve their binding from build/Release.
    for copy in modules.rglob("bin/linux-x64-*/*.node"):
        release = copy.parents[2] / "build/Release"
        if any(filecmp.cmp(copy, binding, shallow=False) for binding in release.glob("*.node")):
            copy.unlink()
    for archive in modules.glob("drivelist/build/Release/**/nothing.a"):
        archive.unlink()


def package_paths(modules):
    # Traverse actual dependencies, excluding example projects and test fixtures.
    for glob in ("*/package.json", "@*/*/package.json"):
        for path in sorted(modules.glob(glob)):
            yield path
            yield from package_paths(path.parent / "node_modules")


def collect_licenses(modules, output):
    """Make deployed npm notices readable without extracting app.asar."""
    texts = {}
    for path in package_paths(modules):
        folder = path.parent
        data = json.loads(path.read_text())
        package = f"{data['name']}@{data['version']}"
        for notice in sorted(folder.iterdir()):
            if notice.is_file() and notice.stem.lower() in {"license", "licence", "copying", "notice"}:
                texts.setdefault(notice.read_bytes(), set()).add(package)
    if not texts:
        raise RuntimeError("No npm license files found")
    with output.open("wb") as stream:
        for content, packages in texts.items():
            stream.write(("\n" + ", ".join(sorted(packages)) + "\n\n").encode())
            stream.write(content + b"\n")


def clean(app):
    clean_deployment_metadata(app)
    prune_native_copies(app / "node_modules")
    native = app / "node_modules/@nexusmods/fomod-installer-native"
    if native.exists():
        rebuilt = native / "build/Release/modinstaller.node"
        if not rebuilt.is_file():
            raise RuntimeError("Refusing to remove FOMOD prebuilds without a rebuilt binding")
        # node-gyp-build can load build/Release. Keep that binding, its companion
        # library and the JS loader.
        for name in ["prebuilds", "src-native"]:
            path = native / name
            if path.is_dir():
                shutil.rmtree(path)
        for path in list(native.iterdir()):
            if path.is_file() and (path.name in {"install.js", "binding.gyp"}
                                   or path.suffix.lower() in {".h", ".hpp", ".cpp", ".lib"}):
                path.unlink()
        package = native / "package.json"
        data = json.loads(package.read_text())
        data.pop("scripts", None)
        package.write_text(json.dumps(data, indent=2) + "\n")

    # Preserve each JS package's API while delegating execution to Fedora 7zip.
    # No archiver binary or platform-specific executable remains in the ASAR.
    for package in list(app.rglob("package.json")):
        metadata = json.loads(package.read_text())
        name = metadata.get("name")
        folder = package.parent
        if name not in {"7z-bin", "7zip-bin"}:
            continue
        for child in list(folder.iterdir()):
            if child.is_dir():
                shutil.rmtree(child)
        if name == "7z-bin":
            (folder / "index.js").write_text('module.exports = "/usr/bin/7z";\n')
        else:
            (folder / "index.js").write_text('const path = require("node:path");\n'
                                             'exports.path7za = "/usr/bin/7z";\n'
                                             'exports.path7x = path.join(__dirname, "7x.sh");\n')
            wrapper = folder / "7x.sh"
            wrapper.write_text('#!/bin/sh\n'
                'sz_program=${SZA_PATH:-/usr/bin/7z}\n'
                'sz_type=${SZA_ARCHIVE_TYPE:-xz}\n'
                'case $1 in\n'
                '  -d) "$sz_program" e -si -so -t${sz_type} ;;\n'
                '   *) "$sz_program" a f -si -so -t${sz_type} -mx${SZA_COMPRESSION_LEVEL:-9} ;;\n'
                'esac 2> /dev/null\n')
            wrapper.chmod(0o755)
        metadata.pop("bin", None)
        metadata.pop("scripts", None)
        package.write_text(json.dumps(metadata, indent=2) + "\n")

    # The binding is linked to /usr/lib64/libloot.so.0, supplied by libloot.
    for path in list(app.rglob("libloot.so*")):
        if path.is_file() or path.is_symlink():
            path.unlink()

    for directory, dirs, files in os.walk(app, topdown=True, followlinks=False):
        parent = Path(directory)
        # Preserve build/Release and any JS loaders beside the generated files.
        if parent.name == "build" and "config.gypi" in files:
            config = parent / "config.gypi"
            if config.read_bytes().startswith(b"# Do not edit. File was generated by node-gyp"):
                for name in ("config.gypi", "Makefile"):
                    if name in files:
                        (parent / name).unlink()
                        files.remove(name)
        for name in list(dirs):
            if name in BUILD_DIRS or (parent.name == "node_modules" and name == ".bin"):
                path = parent / name
                if path.is_symlink():
                    path.unlink()
                else:
                    shutil.rmtree(path)
                dirs.remove(name)
        for name in files:
            path = parent / name
            if path.is_symlink():
                continue
            if name.endswith((".target.mk", ".Makefile")) and path.read_bytes().startswith(
                    b"# This file is generated by gyp"):
                path.unlink()
                continue
            if name in SCM_FILES or name == ".forge-meta":
                path.unlink()
                continue
            if not path.stat().st_mode & stat.S_IXUSR and name.endswith((".js", ".cjs", ".mjs", ".d.ts")):
                contents = path.read_bytes()
                if contents.startswith(b"#!"):
                    path.write_bytes(contents.partition(b"\n")[2])
            # Strip shared libraries before ASAR records their size and hashes.
            # DuckDB's .duckdb_extension contains an appended metadata footer.
            if (name.endswith((".node", ".so")) or ".so." in name) and elf(path):
                if name.endswith(".node") and not portable_rpath(rpath(path)):
                    # Preserve the local companion-library search without any
                    # reference to either our build root or an upstream runner.
                    temporary = path.with_name(path.name + ".relocating")
                    shutil.copy2(path, temporary)
                    os.replace(temporary, path)
                    subprocess.run(["patchelf", "--set-rpath", "$ORIGIN:$ORIGIN/../..", str(path)], check=True)
                subprocess.run(["strip", "--strip-unneeded", str(path)], check=True)
    verify(app)
    print("Production tree cleaned; LOOT and 7-Zip use system packages")


def verify(app):
    failures = []
    for directory, dirs, files in os.walk(app, followlinks=False):
        parent = Path(directory)
        for name in dirs:
            if name in BUILD_DIRS or (parent.name == "node_modules" and name == ".bin"):
                failures.append(f"Build-only directory: {parent / name}")
        for name in files:
            path = parent / name
            if path.is_symlink():
                continue
            if name in SCM_FILES or name == ".forge-meta":
                failures.append(f"Build/SCM metadata: {path}")
            if name.endswith(".node") and elf(path) and not portable_rpath(rpath(path)):
                failures.append(f"Non-portable RPATH: {path}")
            if not path.stat().st_mode & stat.S_IXUSR and name.endswith((".js", ".cjs", ".mjs", ".d.ts")):
                with path.open("rb") as handle:
                    if handle.read(2) == b"#!":
                        failures.append(f"Non-executable script: {path}")
    native = app / "node_modules/@nexusmods/fomod-installer-native"
    for name in ["prebuilds", "src-native", "install.js", "binding.gyp", "ModInstaller.Native.h"]:
        if (native / name).exists():
            failures.append(f"Unused FOMOD build input: {native / name}")
    if list(app.rglob("libloot.so*")):
        failures.append("Bundled libloot is forbidden")
    modules = app / "node_modules"
    for name in (*BUILD_PACKAGES, "leveldown/prebuilds", "leveldown/deps",
                 "xxhash-addon/prebuilds", "xxhash-addon/xxHash", "ps-list/vendor"):
        if (modules / name).exists():
            failures.append(f"Unexpected runtime files: {name}")
    for pattern in ("@parcel/watcher-linux-x64-glibc", "bin/linux-x64-*/*.node"):
        failures.extend(f"Unexpected prebuild or cache: {p}" for p in modules.rglob(pattern))
    for package in app.rglob("package.json"):
        metadata = json.loads(package.read_text())
        if metadata.get("name") in {"7z-bin", "7zip-bin"}:
            folder = package.parent
            if any(p.is_dir() for p in folder.iterdir()):
                failures.append(f"Bundled archiver directory: {folder}")
            if '/usr/bin/7z' not in (folder / "index.js").read_text():
                failures.append(f"Archiver is not delegated to the system: {folder}")
    if failures:
        raise RuntimeError("\n".join(failures))
    print("Production-tree checks passed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app", type=Path, required=True)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if args.check:
        verify(args.app.resolve())
    else:
        app = args.app.resolve()
        clean(app)
        collect_licenses(app / "node_modules", app.parent / "NODE-LICENSES.txt")


if __name__ == "__main__":
    main()
