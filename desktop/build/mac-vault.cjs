'use strict';
const fs = require('node:fs');
const path = require('node:path');
const {execFileSync} = require('node:child_process');

function buildMacVault(destination, arch) {
  fs.mkdirSync(destination, {recursive:true});
  execFileSync('/usr/bin/clang', [
    '-arch', arch, '-bundle', '-undefined', 'dynamic_lookup', '-framework', 'Security',
    '-Wno-deprecated-declarations', '-I', require('node-api-headers').include_dir,
    path.join(__dirname, 'mac-vault-guard.c'), '-o', path.join(destination, 'quiet-guard.node')
  ]);
  fs.copyFileSync(path.join(__dirname, 'mac-vault-reader.cjs'), path.join(destination, 'mac-vault-reader.cjs'));
  return destination;
}

if (require.main === module && process.platform === 'darwin') {
  buildMacVault(path.join(__dirname, '../node_modules/.cache/mac-vault'), process.arch);
}
module.exports = {buildMacVault};
