const { execFileSync } = require('node:child_process');
const crypto = require('node:crypto');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { requireVersionCode } = require('./details');

const architectures = {
  arm64_v8a: 'arm64-v8a',
  'arm64-v8a': 'arm64-v8a',
  armeabi_v7a: 'armeabi-v7a',
  'armeabi-v7a': 'armeabi-v7a',
  x86_64: 'x86_64',
  x86: 'x86',
  universal: 'universal',
};

function detectArchitectures(directory, versionCode) {
  const found = new Set();
  const pattern = /^com\.roblox\.client(?:-config)?[-_.](arm64[_-]v8a|armeabi[_-]v7a|x86_64|x86|universal)(?:-(\d+))?\.apk$/i;
  for (const entry of fs.readdirSync(directory, { withFileTypes: true })) {
    if (!entry.isFile()) continue;
    const match = entry.name.match(pattern);
    if (!match || (match[2] && match[2] !== versionCode)) continue;
    found.add(architectures[match[1].toLowerCase()]);
  }
  return [...found].sort();
}

function findIcon(decodedDirectory, manifest) {
  const match = manifest.match(/\bandroid:icon\s*=\s*["']@(mipmap|drawable)\/([\w]+)["']/);
  if (!match) return '';
  const [, type, name] = match;
  const resourceDirectory = path.join(decodedDirectory, 'res');
  if (!fs.existsSync(resourceDirectory)) return '';

  const extensions = ['.png', '.webp', '.jpg', '.jpeg', '.xml'];
  const candidates = [];
  for (const directory of fs.readdirSync(resourceDirectory, { withFileTypes: true })) {
    if (!directory.isDirectory()) continue;
    if (directory.name !== type && !directory.name.startsWith(`${type}-`)) continue;
    const directoryPath = path.join(resourceDirectory, directory.name);
    for (const file of fs.readdirSync(directoryPath, { withFileTypes: true })) {
      const extension = path.extname(file.name);
      if (file.isFile() && extensions.includes(extension) && path.basename(file.name, extension) === name) {
        candidates.push(path.join(directoryPath, file.name));
      }
    }
  }
  candidates.sort((left, right) =>
    extensions.indexOf(path.extname(left)) - extensions.indexOf(path.extname(right)) ||
    left.localeCompare(right)
  );
  return candidates[0] || '';
}

function buildMetadata(directory, decodedDirectory, info, versionCode, updatedOn = '') {
  const requestedCode = requireVersionCode(versionCode);
  const actualCode = requireVersionCode(info.versionInfo?.versionCode);
  if (actualCode !== requestedCode) throw new Error('APK version does not match VERSION_CODE.');
  const versionName = String(info.versionInfo?.versionName ?? '').trim();
  if (!versionName) throw new Error('APK version name is missing.');

  const manifest = fs.readFileSync(path.join(decodedDirectory, 'AndroidManifest.xml'), 'utf8');
  const packageName = manifest.match(/\bpackage\s*=\s*["']([^"']+)["']/)?.[1];
  if (packageName !== 'com.roblox.client') throw new Error('Unexpected APK package name.');
  const icon = findIcon(decodedDirectory, manifest);
  const detectedArchitectures = detectArchitectures(directory, requestedCode);
  const metadata = {
    apk: `com.roblox.client-${requestedCode}.apk`,
    package: packageName,
    versionCode: actualCode,
    versionName,
    minSdk: String(info.sdkInfo?.minSdkVersion ?? ''),
    targetSdk: String(info.sdkInfo?.targetSdkVersion ?? ''),
    icon: icon ? `/${path.relative(decodedDirectory, icon).split(path.sep).join('/')}` : '',
    iconMd5: icon ? crypto.createHash('md5').update(fs.readFileSync(icon)).digest('hex') : '',
    updatedOn,
  };
  if (detectedArchitectures.length) metadata.architectures = detectedArchitectures;
  return metadata;
}

function generateMetadata() {
  const versionCode = requireVersionCode(process.env.VERSION_CODE);
  const directory = process.cwd();
  const apk = path.join(directory, `com.roblox.client-${versionCode}.apk`);
  if (!fs.existsSync(apk) || !fs.statSync(apk).isFile()) {
    throw new Error(`APK file not found: ${path.basename(apk)}`);
  }

  const yaml = require('yaml');
  const temporaryDirectory = fs.mkdtempSync(path.join(os.tmpdir(), 'android-runner-'));
  try {
    execFileSync('apktool', ['d', '-f', '-o', temporaryDirectory, apk], { stdio: 'inherit' });
    const info = yaml.parse(fs.readFileSync(path.join(temporaryDirectory, 'apktool.yml'), 'utf8'));
    if (!info || typeof info !== 'object') throw new Error('Invalid apktool metadata.');
    const metadata = buildMetadata(directory, temporaryDirectory, info, versionCode, process.env.UPDATED_ON || '');
    fs.writeFileSync(path.join(directory, 'manifest.json'), `${JSON.stringify(metadata, null, 2)}\n`);
    console.log(`Created manifest.json for ${metadata.versionName}.`);
  } finally {
    fs.rmSync(temporaryDirectory, { recursive: true, force: true });
  }
}

if (require.main === module) {
  try {
    generateMetadata();
  } catch (error) {
    console.error(`Failed to generate metadata: ${error.message}`);
    process.exitCode = 1;
  }
}

module.exports = { detectArchitectures, findIcon, buildMetadata };
