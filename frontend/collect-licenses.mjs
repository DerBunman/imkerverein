import { existsSync, readFileSync, readdirSync, statSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';

const lock = JSON.parse(readFileSync('package-lock.json', 'utf8'));
const sections = ['Imkerverein editor: third-party package license notices'];
for (const [path, metadata] of Object.entries(lock.packages)) {
  if (!path || metadata.dev || !existsSync(path)) continue;
  const pkg = JSON.parse(readFileSync(join(path, 'package.json'), 'utf8'));
  const files = readdirSync(path).filter(name => /^(licen[cs]e|copying|notice)/i.test(name)
    && statSync(join(path, name)).isFile());
  if (!files.length) throw new Error(`No distributed license text for ${pkg.name}@${pkg.version}`);
  sections.push(`\n--- ${pkg.name}@${pkg.version} (${pkg.license}) ---\n`);
  for (const name of files) sections.push(readFileSync(join(path, name), 'utf8'));
}
writeFileSync('dist/LICENSES.txt', sections.join('\n'));
