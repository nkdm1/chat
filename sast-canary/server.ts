// INTENTIONALLY VULNERABLE: tests the SAST gate. Do not merge.
import { exec } from "node:child_process";
import { createServer } from "node:http";

createServer((req, res) => {
  exec(`ping -c 1 ${req.url}`, (_error, stdout) => res.end(stdout));
}).listen(3001);