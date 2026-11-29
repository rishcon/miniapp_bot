#!/usr/bin/env node
// Запускает bash-скрипт через Git Bash, а не через `bash` из PATH.
// На Windows `bash` часто указывает на WSL-лаунчер (C:\Windows\System32\bash.exe),
// который без настроенного WSL падает с «execvpe(/bin/bash) failed».
// Использование: node scripts/run-bash.mjs scripts/tunnel.sh [аргументы]
// Путь к Git Bash можно задать переменной GIT_BASH.
import { execFileSync, spawn } from 'node:child_process';
import { existsSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';

function findGitBash() {
  if (process.env.GIT_BASH && existsSync(process.env.GIT_BASH)) return process.env.GIT_BASH;
  if (process.platform !== 'win32') return 'bash';

  const candidates = [];
  try {
    // git.exe лежит в ...\Git\cmd, ...\Git\bin или ...\Git\mingw64\bin — корень Git на два уровня выше или на один
    const gitExes = execFileSync('where', ['git'], { encoding: 'utf8' }).split(/\r?\n/).filter(Boolean);
    for (const gitExe of gitExes) {
      for (const up of [1, 2]) {
        const root = resolve(dirname(gitExe), ...Array(up).fill('..'));
        candidates.push(join(root, 'bin', 'bash.exe'), join(root, 'usr', 'bin', 'bash.exe'));
      }
    }
  } catch {
    // git не в PATH — пробуем стандартные места установки
  }
  candidates.push(
    'C:\\Program Files\\Git\\bin\\bash.exe',
    'C:\\Program Files\\Git\\usr\\bin\\bash.exe',
    'C:\\Program Files (x86)\\Git\\bin\\bash.exe',
  );
  return candidates.find((p) => existsSync(p)) ?? null;
}

const [script, ...rest] = process.argv.slice(2);
if (!script) {
  console.error('Использование: node scripts/run-bash.mjs <скрипт.sh> [аргументы]');
  process.exit(2);
}

const bash = findGitBash();
if (!bash) {
  console.error('Не найден Git Bash. Установите Git for Windows (https://git-scm.com) или задайте переменную GIT_BASH.');
  process.exit(1);
}

const child = spawn(bash, [script, ...rest], { stdio: 'inherit', env: process.env });
for (const signal of ['SIGINT', 'SIGTERM']) {
  process.on(signal, () => child.kill(signal));
}
child.on('exit', (code, signal) => {
  process.exit(code ?? (signal ? 1 : 0));
});
