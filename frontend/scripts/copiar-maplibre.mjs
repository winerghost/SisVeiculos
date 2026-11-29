// Copia o worker do MapLibre (ESM autocontido) para public/vendor/, para ser servido da própria
// origem: o CSP só aceita worker-src 'self' (sem blob:). Roda sozinho antes de `dev` e `build`.
// A pasta leva a versão, a mesma que a tela usa (getVersion() da biblioteca).
import { copyFileSync, mkdirSync, readFileSync, rmSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const raiz = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const pacote = path.join(raiz, 'node_modules', 'maplibre-gl');
const { version } = JSON.parse(readFileSync(path.join(pacote, 'package.json'), 'utf8'));
const origem = path.join(pacote, 'dist', 'maplibre-gl-worker.mjs');

// Se uma versão futura voltar a importar outro arquivo, o build falha aqui, e não em produção.
// Olha só o início da linha: no meio do código minificado há textos parecidos (ex.: "-from`").
if (/^\s*import\s*(\{|\*|["'`]|[\w$]+\s+from\b)/m.test(readFileSync(origem, 'utf8'))) {
  throw new Error('O worker do MapLibre importa outro módulo: copie-o também em copiar-maplibre.');
}

const vendor = path.join(raiz, 'public', 'vendor');
const destino = path.join(vendor, `maplibre-gl-${version}`);
rmSync(vendor, { recursive: true, force: true });
mkdirSync(destino, { recursive: true });
copyFileSync(origem, path.join(destino, 'maplibre-gl-worker.mjs'));
// A licença (BSD-3) acompanha a cópia distribuída.
copyFileSync(path.join(pacote, 'LICENSE.txt'), path.join(destino, 'LICENSE.txt'));
