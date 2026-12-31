// The one node of a test run, started by NodeRun in test_close_day.py. It runs each script unchanged in a fresh worker
// thread with its own globals, so a replaced Date.now or setTimeout ends with its run.
// stdin: "run" with the script and its arguments, "kill", or a line for the script. stdout: one JSON message per line.
const { createInterface } = require('node:readline');
const { Worker } = require('node:worker_threads');

const send = message => process.stdout.write(JSON.stringify(message) + '\n');
let worker;

const run = ([script, ...argv]) => {
  worker = new Worker(script, { argv, stdin: true, stdout: true, stderr: true });
  worker.stdout.setEncoding('utf8').on('data', stdout => send({ stdout }));
  worker.stderr.setEncoding('utf8').on('data', stderr => send({ stderr }));
  // NodeRun gets the words of an error from a real process.
  worker.on('error', () => {});
  worker.on('exit', code => send({ code }));
};

createInterface({ input: process.stdin }).on('line', line => {
  if (line.startsWith('run ')) run(JSON.parse(line.slice(4)));
  else if (line === 'kill') worker.terminate();
  else worker.stdin.write(line + '\n');
}).on('close', () => process.exit());
