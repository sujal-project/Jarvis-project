/**
 * Merges this project's dependencies into a freshly `react-native init`'d
 * project's package.json, without clobbering the generated project's own
 * scaffolding fields (name, scripts added by the template, etc.).
 *
 * Usage: node merge-package-json.js <path-to-generated-package.json> <path-to-our-package.json>
 */
const fs = require('fs');

const [, , targetPath, sourcePath] = process.argv;
if (!targetPath || !sourcePath) {
  console.error('Usage: node merge-package-json.js <target> <source>');
  process.exit(1);
}

const target = JSON.parse(fs.readFileSync(targetPath, 'utf8'));
const source = JSON.parse(fs.readFileSync(sourcePath, 'utf8'));

target.dependencies = { ...target.dependencies, ...source.dependencies };

fs.writeFileSync(targetPath, JSON.stringify(target, null, 2) + '\n');
console.log(`Merged ${Object.keys(source.dependencies).length} dependencies into ${targetPath}`);
