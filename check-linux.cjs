// Run with the packaged Electron. Plain Node cannot resolve modules inside ASAR.
const assert = require('node:assert/strict');
const {execFileSync} = require('node:child_process');
const fs = require('node:fs');
const {createRequire} = require('node:module');
const os = require('node:os');
const path = require('node:path');
const {promisify} = require('node:util');

const archive = path.resolve(process.argv[2]);
const unpacked = archive + '.unpacked';
const load = createRequire(path.join(archive, 'package.json'));

async function database(directory) {
  const db = load('leveldown')(directory);
  const call = (method, ...args) => promisify(db[method].bind(db))(...args);
  const value = 'Vortex Linux '.repeat(1024);
  await call('open', {compression: true});
  try {
    await call('put', Buffer.from('profile'), Buffer.from(value), {});
    await call('compactRange', Buffer.from('a'), Buffer.from('z'));
  } finally {
    await call('close');
  }

  // Open the same on-disk database through Vortex's DuckDB migration path.
  const {DuckDBInstance} = load('@duckdb/node-api');
  const instance = await DuckDBInstance.create(':memory:', {
    allow_unsigned_extensions: 'true',
    extension_directory: path.join(unpacked, 'duckdb-extensions'),
    threads: '2',
  });
  const connection = await instance.connect();
  try {
    await connection.run('LOAD level_pivot');
    await connection.run(`ATTACH '${directory.replaceAll("'", "''")}' AS smoke (TYPE level_pivot)`);
    await connection.run("CALL level_pivot_create_table('smoke', 'kv', NULL, ['key', 'value'], table_mode := 'raw')");
    const result = await connection.runAndReadAll("SELECT value FROM smoke.kv WHERE key = 'profile'");
    assert.deepEqual(result.getRows(), [[value]]);
  } finally {
    connection.closeSync();
    instance.closeSync();
  }
}

async function check() {
  assert.equal(process.versions.electron, '45.4.1');
  const bindings = fs.readdirSync(unpacked, {recursive: true}).filter(p => p.endsWith('.node'));
  for (const binding of bindings) require(path.join(unpacked, binding));
  assert.ok(require(path.join(unpacked, 'assets/loot/build/Release/node-loot.node')).IsCompatible(0, 29, 8));
  load('drivelist');
  load('@parcel/watcher');
  createRequire(load.resolve('sass'))('@parcel/watcher');
  assert.equal(load('xxhash-addon').XXHash64.hash(Buffer.from('vortex')).toString('hex'), '08c21cb72e7b6c80');
  console.log(`Loaded ${bindings.length} native bindings with Electron ${process.versions.electron}`);

  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'vortex-check-'));
  try {
    const seven = load('7z-bin');
    assert.equal(seven, '/usr/bin/7z');
    fs.writeFileSync(path.join(root, 'sample.txt'), 'Vortex');
    execFileSync(seven, ['a', 'test.7z', 'sample.txt'], {cwd: root});
    assert.equal(execFileSync(seven, ['e', '-so', 'test.7z'], {cwd: root, encoding: 'utf8'}), 'Vortex');
    await database(path.join(root, 'leveldb'));
    console.log('System 7-Zip round trip and LevelDB to DuckDB migration passed');
  } finally {
    fs.rmSync(root, {recursive: true, force: true});
  }
}

check().then(() => process.exit(0), error => { console.error(error); process.exit(1); });
