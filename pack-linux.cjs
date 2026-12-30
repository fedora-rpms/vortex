#!/usr/bin/env node
// Package an already-built production deployment using the upstream Electron
// ZIP and @electron/asar. Avoid electron-builder 24's duplicate native-file
// collector on pnpm 11's hoisted Linux deployment (EEXIST while unpacking).
const fs = require('node:fs/promises');
const path = require('node:path');
const {createRequire} = require('node:module');
const {execFileSync} = require('node:child_process');

async function main() {
  const root = path.resolve(process.argv[2]);
  const app = path.join(root, '.offline/app-stage');
  const output = path.join(root, 'dist/linux-unpacked');
  const mainRequire = createRequire(path.join(root, 'src/main/package.json'));
  const rebuildRequire = createRequire(mainRequire.resolve('@electron/rebuild'));
  const asar = rebuildRequire('@electron/asar');
  await fs.mkdir(app, {recursive: true});
  await fs.cp(path.join(root, 'src/main/dist/build'), app, {recursive: true});
  await fs.cp(path.join(root, 'src/main/dist/node_modules'), path.join(app, 'node_modules'), {recursive: true});
  const pkgPath = path.join(app, 'package.json');
  const pkg = JSON.parse(await fs.readFile(pkgPath, 'utf8'));
  pkg.name = 'Vortex';
  pkg.productName = 'Vortex';
  pkg.description = 'Nexus Mods mod manager';
  delete pkg.devDependencies;
  delete pkg.scripts;
  delete pkg.nx;
  await fs.writeFile(pkgPath, JSON.stringify(pkg, null, 2) + '\n');

  // Clean before creating ASAR: its integrity metadata must describe the
  // final bytes, including patched native RPATHs and system-archiver JS paths.
  execFileSync('python3', [path.join(__dirname, 'package-cleanup.py'),
    '--app', app], {stdio: 'inherit'});

  await fs.mkdir(output, {recursive: true});
  await fs.cp(path.join(root, '.offline/electron'), output, {recursive: true});
  await fs.rename(path.join(output, 'electron'), path.join(output, 'vortex'));
  const resources = path.join(output, 'resources');
  await fs.rm(path.join(resources, 'default_app.asar'));
  const directories = [
    'assets', 'bundledPlugins', 'duckdb-extensions',
    'node_modules/7z-bin', 'node_modules/7zip-bin', 'node_modules/bootstrap-sass/assets/stylesheets',
    'node_modules/json-socket', 'node_modules/react-select/scss',
    'node_modules/@nexusmods/fomod-installer-ipc/dist',
    'node_modules/@nexusmods/fomod-installer-native',
  ];
  const archive = path.join(resources, 'app.asar');
  await asar.createPackageWithOptions(app, archive, {
    // asar matches absolute filenames with matchBase=true. Basename patterns
    // also match when the staging directory itself is hidden (.offline).
    unpack: '{*.node,*.so,*.so.*,*.dll,*.exe,LICENSE.md,7x.sh}',
    unpackDir: '{' + directories.join(',') + '}',
  });
  if (!asar.statFile(archive, 'hash-worker.cjs').size) {
    throw new Error('Empty hash worker in app.asar');
  }
  await fs.cp(path.join(root, 'locales'), path.join(resources, 'locales'), {recursive: true});
  await fs.rm(app, {recursive: true});
  console.log('Packaged native Linux Vortex using pinned Electron and @electron/asar');
}
main().catch(error => { console.error(error); process.exitCode = 1; });
