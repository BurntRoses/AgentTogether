'use strict';

// This process uses a private pipe to its parent. Never include credential data in errors.
try {
  require('./quiet-guard.node');
  const [binding, service, account] = process.argv.slice(2);
  const {Entry} = require(binding);
  const secret = new Entry(service, account).getSecret();
  if (secret !== null) process.stdout.write(Buffer.from(secret));
} catch {
  process.exitCode = 1;
}
