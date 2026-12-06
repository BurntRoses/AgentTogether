'use strict';
const {spawn} = require('node:child_process');
const {createInterface} = require('node:readline');
const path = require('node:path');

function startBroker(python, resources, database, port = 0) {
  return new Promise((resolve, reject) => {
    const child = spawn(python, ['-I', '-B', '-u', path.join(resources, 'broker_start.py'),
      '--db', database, '--port', String(port)], {
      windowsHide: true, stdio: ['pipe', 'pipe', 'ignore'],
      env: {...process.env, PYTHONUTF8: '1', AGENTTOGETHER_PUBLIC_URL: ''},
    });
    const output = createInterface({input: child.stdout});
    function stop() { child.stdin.end(); }
    const timer = setTimeout(() => { stop(); reject(new Error('本机服务启动超时。')); }, 15000);
    child.stdin.on('error', () => {});
    child.once('error', () => { clearTimeout(timer); reject(new Error('无法启动安装包内的运行环境。')); });
    child.once('exit', () => { clearTimeout(timer); reject(new Error('本机服务未能启动，请检查端口和数据目录。')); });
    output.once('line', line => {
      clearTimeout(timer);
      const match = /^AgentTogether (http:\/\/127\.0\.0\.1:([1-9][0-9]{0,4}))$/.exec(line);
      if (!match || (port && Number(match[2]) !== port)) {
        stop();
        reject(new Error('本机服务没有返回预期地址。'));
      } else {
        resolve({origin: match[1], port: Number(match[2]), stop, child});
      }
    });
  });
}
module.exports = {startBroker};
