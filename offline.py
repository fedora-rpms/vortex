#!/usr/bin/env python3
"""Local-only source verification, workspace preparation and package checks."""
import argparse
import ast
import base64
import gzip
import hashlib
import json
import os
import re
import shutil
from pathlib import Path
import subprocess
import sys
import tarfile
import zipfile

import yaml


def source_path(directory, name):
    return directory / name


def packages(lock):
    data = list(yaml.load_all(lock, Loader=getattr(yaml, 'CSafeLoader', yaml.SafeLoader)))[-1]
    for key, pkg in data['packages'].items():
        if key == 'node@runtime:24.22.3':
            continue
        if any((pkg.get(field) and target not in pkg[field] and
                any(not x.startswith('!') for x in pkg[field])) or
               '!' + target in pkg.get(field, []) for field, target in
               [('os', 'linux'), ('cpu', 'x64'), ('libc', 'glibc')]):
            continue
        res = pkg['resolution']
        url = res.get('tarball')
        if not url:
            name, version = key.rsplit('@', 1)
            url = f'https://registry.npmjs.org/{name}/-/{name.split("/")[-1]}-{version}.tgz'
        if not url.startswith(('https://codeload.github.com/', 'https://registry.npmjs.org/')):
            raise ValueError(url)
        filename = 'npm-' + hashlib.sha256(key.encode()).hexdigest()[:20] + '.tgz'
        yield dict(key=key, filename=filename, url=url, integrity=res['integrity'], kind='npm')


def make_manifest(lock, extras):
    entries = json.loads(extras.read_text()) + list(packages(lock))
    return dict(version="2.12.0", original_lock_sha256=hashlib.sha256(lock).hexdigest(),
                sources=entries)


def verify_entry(path, integrity):
    if ":" in integrity:
        algo, raw = integrity.split(":", 1)
        expected = bytes.fromhex(raw)
    else:
        algo, raw = integrity.split("-", 1)
        expected = base64.b64decode(raw, validate=True)
    if algo not in {"sha1", "sha256", "sha384", "sha512"}:
        raise ValueError(f"Unsupported digest: {algo}")
    digest = hashlib.new(algo)
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    if digest.digest() != expected:
        raise ValueError(f"INTEGRITY MISMATCH: {path.name} ({algo})")


def verify(manifest, directory):
    errors = []
    for entry in manifest["sources"]:
        try:
            verify_entry(source_path(directory, entry["filename"]), entry["integrity"])
        except (ValueError, FileNotFoundError) as exc:
            errors.append(str(exc))
    if errors:
        raise RuntimeError("\n".join(errors[:20]) + f"\n{len(errors)} source error(s)")
    print(f"Verified {len(manifest['sources'])} pinned source files", flush=True)


def extract_tar(path, destination, strip=0):
    destination.mkdir(parents=True, exist_ok=True)
    with tarfile.open(path) as archive:
        members = []
        for member in archive.getmembers():
            parts = Path(member.name).parts
            if len(parts) <= strip:
                continue
            member.name = str(Path(*parts[strip:]))
            members.append(member)
        archive.extractall(destination, members=members, filter="data")


def write_json(path, data):
    path.write_text(json.dumps(data, indent=2) + "\n")


def apply_compatibility_patches(path, root):
    with tarfile.open(path) as archive:
        patches = sorted(
            member.name for member in archive.getmembers()
            if member.isfile() and re.fullmatch(
                r"VortexLinux-2\.12\.0-2/patches/[0-9]{4}-[^/]+\.patch", member.name
            )
        )
        if len(patches) != 43:
            raise RuntimeError("The VortexLinux source archive must contain 43 compatibility patches")
        for name in patches:
            print(f"Applying {Path(name).name}", flush=True)
            with archive.extractfile(name) as patch:
                subprocess.run(
                    ["git", "apply", "--no-index", "--whitespace=nowarn"],
                    cwd=root, input=patch.read(), check=True,
                )


def prepare(manifest, sources, root, compatibility):
    lockpath = root / "pnpm-lock.yaml"
    original = lockpath.read_bytes()
    if hashlib.sha256(original).hexdigest() != manifest["original_lock_sha256"]:
        raise RuntimeError("Unexpected upstream lockfile; refusing to prepare")
    offline = root / ".offline"
    offline.mkdir(exist_ok=True)
    kinds = {e["kind"]: e for e in manifest["sources"] if e["kind"] != "npm"}
    apply_compatibility_patches(compatibility, root)
    # Keep upstream type checking, but serialize it with minification.
    # ForkTsChecker plus a Terser worker per CPU can exhaust the build VM.
    renderer = root / "src/renderer"
    scripts = renderer / "package.json"
    package = json.loads(scripts.read_text())
    build = package["scripts"]["build"]
    if build != "pnpm exec webpack --config ./webpack.config.cjs":
        raise RuntimeError("Unexpected renderer build command")
    package["scripts"]["build"] = package["scripts"]["typecheck"] + " && " + build
    write_json(scripts, package)
    webpack = renderer / "webpack.config.cjs"
    config = webpack.read_text()
    for old, new, count in [('[new ForkTsCheckerWebpackPlugin()]', '[]', 1),
                            ('...(enableHMR ? { transpileOnly: true } : {})', 'transpileOnly: true', 1),
                            ('parallel: true', 'parallel: false', 1),
                            ('sourceMap: true', 'sourceMap: false', 2),
                            ('devtool: "source-map"', 'devtool: false', 1)]:
        if config.count(old) != count:
            raise RuntimeError(f"Unexpected renderer webpack setting: {old}")
        config = config.replace(old, new)
    webpack.write_text(config)
    for kind, directory, strip in [
        ("pnpm", "pnpm", 1),
        ("electron-headers", "electron-headers", 1),
    ]:
        extract_tar(source_path(sources, kinds[kind]["filename"]), offline / directory, strip)
    stage_system_node(offline)
    with zipfile.ZipFile(source_path(sources, kinds["electron"]["filename"])) as archive:
        target = offline / "electron"
        target.mkdir(exist_ok=True)
        archive.extractall(target)
        for member in archive.infolist():
            mode = member.external_attr >> 16
            path = target / member.filename
            if path.is_file():
                path.chmod(mode & 0o777 or 0o644)
    (offline / "bin").mkdir(exist_ok=True)
    launcher = offline / "bin/pnpm"
    launcher.write_text('#!/bin/sh\nexec "' + str(offline / "node/bin/node") +
                        '" "' + str(offline / 'pnpm/bin/pnpm.cjs') + '" "$@"\n')
    launcher.chmod(0o755)

    # Use the repository Node binary on PATH instead of pnpm's automatic
    # runtime downloader. This is the only dependency removed from the graph.
    package_path = root / "package.json"
    package = json.loads(package_path.read_text())
    package.pop("devEngines", None)
    engines = package["engines"]
    engines.pop("runtime", None)
    # Keep the minimum from vortex.spec and accept Fedora's Node 24 updates.
    engines["node"] = ">=24.22.3 <25"
    write_json(package_path, package)
    workspace_path = root / "pnpm-workspace.yaml"
    workspace = yaml.safe_load(workspace_path.read_text())
    workspace["allowBuilds"].pop("node@runtime:24.22.3", None)
    workspace["managePackageManagerVersions"] = False
    workspace["verifyDepsBeforeRun"] = False
    # Registry age verification requests online metadata even with a frozen lock.
    # All tarballs are already pinned and checked against the upstream SRIs.
    workspace["minimumReleaseAge"] = 0
    workspace["minimumReleaseAgeStrict"] = False
    workspace_path.write_text(yaml.safe_dump(workspace, sort_keys=False, width=110))
    lock = list(yaml.safe_load_all(original))[-1]
    lock["importers"]["."].get("dependencies", {}).pop("node", None)
    for key in ["packages", "snapshots"]:
        lock[key].pop("node@runtime:24.22.3", None)
    lockpath.write_text(yaml.safe_dump(lock, sort_keys=False, width=160))

    # Fedora SDK includes native reference/host packs. Disabling single-file
    # publishing avoids the extra Microsoft.NET.ILLink.Tasks NuGet download.
    # All dotnetprobe outputs (.dll/runtimeconfig/deps/apphost) are copied by
    # upstream copy-assets.mjs, so framework-dependent publishing is supported.
    probe = root / "tools/dotnetprobe"
    csproj = probe / "dotnetprobe.csproj"
    text = csproj.read_text()
    expected = "<PublishSingleFile>true</PublishSingleFile>"
    if text.count(expected) != 1:
        raise RuntimeError("Unexpected dotnetprobe project")
    csproj.write_text(text.replace("net9.0", "net10.0").replace(expected, "<PublishSingleFile>false</PublishSingleFile>"))
    nuget = ('<?xml version="1.0" encoding="utf-8"?>\n<configuration>'
             '<packageSources><clear /></packageSources>'
             '<config><add key="globalPackagesFolder" value="' + str(offline / 'nuget') +
             '" /></config></configuration>\n')
    (probe / "nuget.config").write_text(nuget)
    (root / "NuGet.Config").write_text(nuget)
    write_json(root / "global.json", {"sdk": {"version": "10.0.100", "rollForward": "latestFeature"}})
    build_path = probe / "build.mjs"
    old = "dotnet publish -r ${runtimeIdentifier} -o dist"
    if build_path.read_text().count(old) != 1:
        raise RuntimeError("Unexpected dotnetprobe build command")
    build_path.write_text(build_path.read_text().replace(
        old, "dotnet publish -c Release --self-contained false "
        "-p:NuGetAudit=false -p:DebugType=None -o dist"))

    main = root / "src/main"
    duckdb = main / "build/duckdb-extensions/v1.5.1/linux_amd64/level_pivot.duckdb_extension"
    duckdb.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(source_path(sources, kinds["duckdb"]["filename"]), "rb") as source, duckdb.open("wb") as output:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            output.write(chunk)
    (main / "verify-offline-duckdb.mjs").write_text(
        'import {statSync} from "node:fs";\n'
        'const p = new URL("./build/duckdb-extensions/v1.5.1/linux_amd64/level_pivot.duckdb_extension", import.meta.url);\n'
        'if (statSync(p).size < 1024) throw new Error("Missing prefetched DuckDB extension");\n')
    pkg_path = main / "package.json"
    pkg = json.loads(pkg_path.read_text())
    pkg["scripts"]["download-duckdb-extensions"] = "node ./verify-offline-duckdb.mjs"
    pkg["version"] = manifest["version"]
    write_json(pkg_path, pkg)
    api_path = root / "packages/vortex-api/package.json"
    api = json.loads(api_path.read_text())
    api["version"] = manifest["version"]
    write_json(api_path, api)
    (root / ".local.env").write_text("NX_PARALLEL=2\n")
    assets_script = main / "copy-assets.mjs"
    assets_text = assets_script.read_text()
    bundled_copy = '  await copy(join(lootDir, "loot_api", library), join(ASSETS, "loot/build/Release", library));'
    if assets_text.count(bundled_copy) != 1:
        raise RuntimeError("Unexpected node-loot asset copier")
    assets_script.write_text(assets_text.replace(bundled_copy,
        '  // Linux node-loot links against the separately packaged system libloot.\n'
        '  if (process.platform === "win32") {\n' + bundled_copy + '\n  }'))
    (root / "src/renderer/src/extensions/updater/linuxBuild.ts").write_text(
        'export const LINUX_PACKAGE_VERSION: string = "2.12.0-2";\n')
    stage_helpers(manifest, sources, root)
    print("Prepared pinned toolchains and local-only workspace", flush=True)


def stage_system_node(offline, node=Path("/usr/bin/node-24"), include=Path("/usr/include/node")):
    if not node.is_file() or not (include / "node.h").is_file():
        raise RuntimeError("nodejs24 and nodejs24-devel are required")
    version = subprocess.check_output([str(node), "--version"], text=True).strip()
    if not version.startswith("v24."):
        raise RuntimeError(f"Expected the system Node 24, got {version}")
    target = offline / "node"
    (target / "bin").mkdir(parents=True)
    (target / "include").mkdir()
    (target / "bin/node").symlink_to(node.resolve())
    shutil.copytree(include, target / "include/node")
    cfg = target / "include/node/config.gypi"
    if not cfg.exists():
        cfg.symlink_to("config-x86_64.gypi")
    print(f"Using repository Node {version} and matching system development headers")


def replace_package_file(path, text):
    # A pnpm deployment can hardlink package files to its immutable store.
    temporary = path.with_name(path.name + ".system-patch")
    temporary.write_text(text)
    temporary.chmod(path.stat().st_mode & 0o777)
    os.replace(temporary, path)


def system_loot(root):
    node = root / ".offline/node/bin/node"
    expression = 'require("node:path").dirname(require.resolve("loot/package.json", {paths:["./src/renderer"]}))'
    package = Path(subprocess.check_output([str(node), "-p", expression], cwd=root, text=True).strip())
    gyp = package / "binding.gyp"
    text = gyp.read_text()
    if text.count('"./loot_api/include",') != 1 or text.count('"-L../loot_api",') != 1:
        raise RuntimeError("Unexpected pinned node-loot binding.gyp")
    text = text.replace('"./loot_api/include",', '').replace('"-L../loot_api",', '')
    if text.count('"-l:libloot.so.0"') != 1:
        raise RuntimeError("Unexpected node-loot Linux linker input")
    text = text.replace('"-l:libloot.so.0"', '"-lloot"')
    text, count = re.subn(r'"ldflags": \[\s*"-Wl,-rpath,[^\n]+"\s*\],', '"ldflags": [],', text)
    if count != 1:
        raise RuntimeError("Unexpected node-loot private RPATH")
    replace_package_file(gyp, text)
    path = package / "package.json"
    metadata = json.loads(path.read_text())
    metadata["scripts"]["install"] = "autogypi && node-gyp rebuild"
    replace_package_file(path, json.dumps(metadata, indent=2) + "\n")
    shutil.rmtree(package / "loot_api")
    print("Patched node-loot to use system headers/libloot and removed its bundled library")


def system_bindings(root):
    """Use Fedora's LevelDB (including Snappy) and xxHash in the production rebuild."""
    modules = root / "src/main/dist/node_modules"
    for name, version in (("leveldown", "5.6.0"), ("xxhash-addon", "2.1.0")):
        folder = modules / name
        meta = json.loads((folder / "package.json").read_text())
        if (meta["name"], meta["version"]) != (name, version):
            raise RuntimeError(f"Recheck system library support for {name}")
        gyp = folder / "binding.gyp"
        # Both pinned gyp files contain literal data, including comments.
        config = ast.literal_eval(gyp.read_text())
        target, = config["targets"]
        if name == "leveldown":
            if target.pop("dependencies") != ["<(module_root_dir)/deps/leveldb/leveldb.gyp:leveldb"]:
                raise RuntimeError("Unexpected leveldown dependencies")
            target["libraries"] = ["-lleveldb"]
            shutil.rmtree(folder / "deps")
        else:
            defaults = config["target_defaults"]
            defaults["include_dirs"].remove("xxHash")
            defaults["sources"].remove("xxHash/xxhash.c")
            # CPU dispatch belongs to the system libxxhash.
            if target["conditions"].pop(0)[1]["sources"] != ["xxHash/xxh_x86dispatch.c"]:
                raise RuntimeError("Unexpected xxHash CPU dispatch")
            target["libraries"] = ["-lxxhash"]
            shutil.rmtree(folder / "xxHash")
        replace_package_file(gyp, json.dumps(config, indent=2) + "\n")
        shutil.rmtree(folder / "prebuilds")
    print("Configured leveldown and xxhash-addon for system libraries")


def prepare_font_scanner(root):
    """Make the pinned binding.gyp-only package visible to pnpm rebuild."""
    node = root / ".offline/node/bin/node"
    expression = ('require("node:path").dirname(require.resolve("font-scanner/package.json", '
                  '{paths:["./extensions/theme-switcher"]}))')
    package = Path(subprocess.check_output([str(node), "-p", expression], cwd=root, text=True).strip())
    path = package / "package.json"
    metadata = json.loads(path.read_text())
    if (metadata.get("name"), metadata.get("version")) != ("font-scanner", "0.2.1"):
        raise RuntimeError("Unexpected pinned font-scanner package")
    if not (package / "binding.gyp").is_file() or metadata.get("scripts", {}).get("install"):
        raise RuntimeError("Unexpected font-scanner native install configuration")
    # pnpm 11.10 rebuild tests the manifest without a binding.gyp file index,
    # so its implicit node-gyp install hook is skipped even for a pending build.
    # Replace atomically: package.json may be hardlinked to the verified store.
    metadata.setdefault("scripts", {})["install"] = "node-gyp rebuild"
    replace_package_file(path, json.dumps(metadata, indent=2) + "\n")
    print("Enabled font-scanner's explicit offline node-gyp install hook")


def stage_helpers(manifest, sources, root):
    kinds = {e["kind"]: e for e in manifest["sources"] if e["kind"] != "npm"}
    seven = Path("/usr/bin/bsdtar")
    if not seven.is_file():
        raise RuntimeError("Missing bsdtar")
    arc = root / "extensions/mtframework-arc-support"
    quick = root / "extensions/quickbms-support"
    for folder in [arc, quick]:
        (folder / "dist").mkdir(exist_ok=True)
    archive = source_path(sources, kinds["arctool"]["filename"])
    for name, destination in [("ARCtool.exe", "ARCtool.exe"), ("readme.txt", "ARCtool-readme.txt")]:
        data = subprocess.check_output([str(seven), "-xOf", str(archive), name])
        (arc / "dist" / destination).write_bytes(data)
    with zipfile.ZipFile(source_path(sources, kinds["quickbms"]["filename"])) as archive:
        for name in ["quickbms_4gb_files.exe", "quickbms.txt"]:
            (quick / "dist" / name).write_bytes(archive.read(name))
    for folder, command, executable in [
        (arc, "node download_arctool.js", "ARCtool.exe"),
        (quick, "node download_dependencies.js", "quickbms_4gb_files.exe"),
    ]:
        pkg_path = folder / "package.json"
        pkg = json.loads(pkg_path.read_text())
        script = pkg["scripts"]["build"]
        if command not in script:
            raise RuntimeError(f"Unexpected helper build script: {folder.name}")
        pkg["scripts"]["build"] = script.replace(command, "node verify-offline-helper.cjs")
        write_json(pkg_path, pkg)
        (folder / "verify-offline-helper.cjs").write_text(
            'const fs = require("node:fs");\n'
            f'const file = "dist/{executable}";\n'
            'if (fs.readFileSync(file).subarray(0, 2).toString() !== "MZ") throw new Error("Missing prefetched helper: " + file);\n')


def seed(manifest, directory, root):
    offline = root / ".offline"
    isolated = offline / "seed"
    isolated.mkdir(exist_ok=True)
    write_json(isolated / "package.json", {"name": "offline-store-seed", "version": "1.0.0"})
    tarballs = [str(source_path(directory, e["filename"]).resolve()) for e in manifest["sources"] if e["kind"] == "npm"]
    pnpm = str(offline / "bin/pnpm")
    # Import local bytes with pnpm itself; keep its file hashing, executable
    # modes, manifest encoding and requiresBuild detection intact.
    subprocess.run([pnpm, "--store-dir", str(offline / "store"), "store", "add", *tarballs],
                   cwd=isolated, check=True)
    print(f"Seeded {len(tarballs)} local tarballs", flush=True)

    # pnpm 11 indexes content by BOTH integrity and package identity. store add
    # records file:<path>; frozen installs look up name@version or a Git URL.
    # Alias the same opaque pnpm-generated record, using the SAME Node/SQLite
    # implementation as pnpm. No file content or lockfile SRI is changed.
    aliases = []
    for entry in manifest["sources"]:
        if entry["kind"] != "npm":
            continue
        if "https://" in entry["key"]:
            package_id = "https://" + entry["key"].split("@https://", 1)[1]
            with tarfile.open(source_path(directory, entry["filename"])) as archive:
                item = next(m for m in archive if m.isfile() and m.name.count("/") == 1 and m.name.endswith("/package.json"))
                package = json.load(archive.extractfile(item))
                if "prepare" in package.get("scripts", {}):
                    raise RuntimeError(f"Git prepare hook needs explicit handling: {entry['key']}")
            keys = [package_id + "\tbuilt", package_id + "\tnot-built"]
        else:
            keys = [entry["integrity"] + "\t" + entry["key"]]
        aliases.append(dict(filename=entry["filename"], integrity=entry["integrity"], keys=keys))
    alias_file = offline / "store-aliases.json"
    write_json(alias_file, aliases)
    script = r"""
import {DatabaseSync} from 'node:sqlite';
import {readFileSync} from 'node:fs';
import path from 'node:path';
const db = new DatabaseSync(process.argv[2]);
db.exec('PRAGMA busy_timeout=5000; PRAGMA journal_mode=WAL');
const columns = db.prepare('PRAGMA table_info(package_index)').all();
if (columns.map(x => x.name).join(',') !== 'key,data') throw new Error('Unexpected pnpm store schema');
const imported = new Map();
for (const row of db.prepare('SELECT key,data FROM package_index').iterate()) {
  const [integrity, id] = row.key.split('\t');
  if (id.startsWith('file:')) imported.set(path.basename(id.slice(5)), {integrity, data:Buffer.from(row.data)});
}
const insert = db.prepare('INSERT OR IGNORE INTO package_index(key,data) VALUES (?,?)');
db.exec('BEGIN IMMEDIATE');
try {
  for (const entry of JSON.parse(readFileSync(process.argv[3], 'utf8'))) {
    const source = imported.get(entry.filename);
    if (!source || source.integrity !== entry.integrity) throw new Error('Store SRI mismatch: ' + entry.filename);
    for (const key of entry.keys) insert.run(key, source.data);
  }
  db.exec('COMMIT');
} catch (e) { db.exec('ROLLBACK'); throw e; }
const result = db.prepare('PRAGMA quick_check').get();
if (Object.values(result)[0] !== 'ok') throw new Error('Invalid pnpm store index');
db.exec('PRAGMA wal_checkpoint(TRUNCATE)');
db.close();
"""
    subprocess.run([str(offline / "node/bin/node"), "--input-type=module", "-",
                    str(offline / "store/v11/index.db"), str(alias_file)], input=script, text=True, check=True)
    print("Mapped local store records to pinned registry/Git identities", flush=True)


def check(root):
    pkg = root / "dist/linux-unpacked"
    for name in ["vortex", "resources/app.asar", "resources/app.asar.unpacked",
                 "resources/locales/en/common.json",
                 "resources/app.asar.unpacked/assets/dotnetprobe",
                 "resources/app.asar.unpacked/assets/fonts/material-symbols-outlined.woff2",
                 "resources/app.asar.unpacked/assets/linux-self-test.cjs",
                 "resources/app.asar.unpacked/assets/loot/build/Release/node-loot.node",
                 "resources/app.asar.unpacked/bundledPlugins/gamebryo-archive-support/index.cjs",
                 "resources/app.asar.unpacked/bundledPlugins/gamebryo-savegame-management/index.cjs",
                 "resources/app.asar.unpacked/duckdb-extensions/v1.5.1/linux_amd64/level_pivot.duckdb_extension",
                 "resources/app.asar.unpacked/node_modules/@duckdb/node-bindings-linux-x64/duckdb.node",
                 "resources/app.asar.unpacked/node_modules/@duckdb/node-bindings-linux-x64/libduckdb.so",
                 "resources/app.asar.unpacked/bundledPlugins/mtframework-arc-support/ARCtool.exe",
                 "resources/app.asar.unpacked/bundledPlugins/quickbms-support/quickbms_4gb_files.exe"]:
        if not (pkg / name).exists():
            raise RuntimeError(f"Missing package output: {name}")
    # Native modules must be real x86_64 ELF, not Windows PE or absent outputs.
    nodes = list((pkg / "resources/app.asar.unpacked").rglob("*.node"))
    if not nodes:
        raise RuntimeError("No packaged native modules")
    for expected in ["drivelist", "leveldown", "xxhash-addon", "fomod-installer-native", "fontmanager.node"]:
        if not any(expected in str(p) for p in nodes):
            raise RuntimeError(f"Missing native module: {expected}")
    for path in nodes:
        header = path.read_bytes()[:20]
        if header[:4] != b"\x7fELF" or header[4] != 2 or int.from_bytes(header[18:20], "little") != 62:
            raise RuntimeError(f"Not x86_64 ELF: {path}")
    unpacked = pkg / "resources/app.asar.unpacked"
    for binding, soname in [
        ("assets/loot/build/Release/node-loot.node", "libloot.so.0"),
        ("node_modules/leveldown/build/Release/leveldown.node", "libleveldb.so.1"),
        ("node_modules/xxhash-addon/build/Release/addon.node", "libxxhash.so.0"),
    ]:
        dynamic = subprocess.check_output(["readelf", "-d", unpacked / binding], text=True)
        if f"[{soname}]" not in dynamic:
            raise RuntimeError(f"{binding} is not linked to system {soname}")
    for library in ("libloot", "libleveldb", "libsnappy", "libxxhash"):
        if any(pkg.rglob(library + ".so*")):
            raise RuntimeError(f"A private {library} copy leaked into the application")
    for path in pkg.rglob("*"):
        if path.is_symlink() and not path.resolve().is_relative_to(pkg.resolve()):
            raise RuntimeError(f"External packaging symlink: {path}")
    print(f"Package layout and {len(nodes)} native ELF modules verified")


def finalize_tree(root):
    """Prune unusable prebuilds and make the FOMOD companion library relocatable."""
    deployed = root / "src/main/dist"
    for path in deployed.rglob("*.node"):
        header = path.read_bytes()[:20]
        compatible = (header[:4] == b"\x7fELF" and header[4] == 2 and
                      int.from_bytes(header[18:20], "little") == 62 and
                      "musl" not in str(path))
        if not compatible:
            path.unlink()
            continue
        rpath = subprocess.check_output(["patchelf", "--print-rpath", str(path)], text=True).strip()
        if any(part and not part.startswith(("$ORIGIN", "${ORIGIN}")) for part in rpath.split(":")):
            # Break deployment hardlinks before editing a binary, so the
            # integrity-checked content-addressed store stays untouched.
            temporary = path.with_name(path.name + ".relocating")
            temporary.write_bytes(path.read_bytes())
            temporary.chmod(path.stat().st_mode & 0o777)
            os.replace(temporary, path)
            subprocess.run(["patchelf", "--set-rpath", "$ORIGIN:$ORIGIN/../..", str(path)], check=True)
    print("Pruned foreign native prebuilds and fixed absolute build RPATHs", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["verify", "prepare", "seed", "finalize-tree", "system-loot", "system-bindings", "font-scanner", "check"])
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--sources", type=Path)
    parser.add_argument("--root", type=Path)
    parser.add_argument("--compatibility", type=Path)
    parser.add_argument("--extras", type=Path)
    args = parser.parse_args()
    manifest = json.loads(args.manifest.read_text()) if args.manifest else None
    root = args.root.resolve() if args.root else None
    sources = args.sources.resolve() if args.sources else None
    if args.action == "verify":
        if args.extras and manifest != make_manifest((root / "pnpm-lock.yaml").read_bytes(), args.extras):
            raise RuntimeError("Dependency manifest differs from the upstream lockfile or pinned tools")
        verify(manifest, sources)
    elif args.action == "prepare":
        prepare(manifest, sources, root, args.compatibility)
    elif args.action == "seed":
        seed(manifest, sources, root)
    elif args.action == "system-loot":
        system_loot(root)
    elif args.action == "system-bindings":
        system_bindings(root)
    elif args.action == "font-scanner":
        prepare_font_scanner(root)
    elif args.action == "finalize-tree":
        finalize_tree(root)
    else:
        check(root)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, RuntimeError, FileNotFoundError, subprocess.CalledProcessError) as exc:
        sys.exit(str(exc))
