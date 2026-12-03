const { randomUUID } = require('node:crypto');
const fs = require('node:fs');

function parseDetails(output) {
  if (typeof output !== 'string' || !output.trim()) {
    throw new Error('APP_OUTPUT is required.');
  }

  const details = Object.create(null);
  for (const line of output.split(/\r?\n/)) {
    const separator = line.indexOf(':');
    if (separator < 0) continue;
    const key = line.slice(0, separator).trim().toLowerCase();
    if (key && !Object.hasOwn(details, key)) {
      details[key] = line.slice(separator + 1).trim();
    }
  }
  return details;
}

function requireDetail(details, key) {
  const value = details[key];
  if (!value) throw new Error(`Missing Play field: ${key}`);
  return value;
}

function requireVersionCode(value) {
  const code = String(value ?? '').trim();
  if (!/^[1-9]\d*$/.test(code)) {
    throw new Error('Version code must be a positive integer.');
  }
  return code;
}

function writeOutputs(output, destination, requestedCode = '') {
  if (!destination) throw new Error('GITHUB_OUTPUT is required.');
  const details = parseDetails(output);
  const values = {
    VERSION_CODE: requireVersionCode(requireDetail(details, 'version code')),
    VERSION_NAME: requireDetail(details, 'version name'),
    UPDATED_ON: requireDetail(details, 'updated on'),
    APP_OUTPUT: output,
  };
  if (requestedCode && values.VERSION_CODE !== requireVersionCode(requestedCode)) {
    throw new Error('Google Play returned a different version than requested.');
  }
  const delimiter = `play_${randomUUID()}`;
  const records = Object.entries(values).map(([key, value]) =>
    `${key}<<${delimiter}\n${value}\n${delimiter}\n`
  );
  fs.appendFileSync(destination, records.join(''));
}

if (require.main === module) {
  try {
    writeOutputs(process.env.APP_OUTPUT, process.env.GITHUB_OUTPUT, process.env.REQUESTED_VERSION_CODE);
  } catch (error) {
    console.error(error.message);
    process.exitCode = 1;
  }
}

module.exports = { parseDetails, requireDetail, requireVersionCode, writeOutputs };
