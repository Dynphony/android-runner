const fs = require('node:fs');
const { parseDetails, requireDetail, requireVersionCode } = require('./details');

function formatDate(value) {
  const months = ['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec'];
  const match = value.trim().match(/^([a-z]{3})\s+(\d{1,2}),?\s+(\d{4})$/i);
  if (!match) throw new Error('Updated date must use a format such as Nov 17, 2026.');
  const month = months.indexOf(match[1].toLowerCase());
  const day = Number(match[2]);
  const year = Number(match[3]);
  const date = new Date(Date.UTC(year, month, day));
  if (month < 0 || date.getUTCFullYear() !== year || date.getUTCMonth() !== month || date.getUTCDate() !== day) {
    throw new Error('Updated date is invalid.');
  }
  return `${String(month + 1).padStart(2, '0')}/${String(day).padStart(2, '0')}/${year}`;
}

function createRow(output, manifest, repository = '') {
  const details = parseDetails(output);
  const versionCode = requireVersionCode(requireDetail(details, 'version code'));
  const versionName = requireDetail(details, 'version name');
  if (!manifest || String(manifest.versionCode) !== versionCode || manifest.versionName !== versionName) {
    throw new Error('Manifest version does not match the Play response.');
  }
  return [
    versionName,
    versionCode,
    formatDate(requireDetail(details, 'updated on')),
    'Yes',
    manifest.minSdk ? `API ${manifest.minSdk}` : '',
    manifest.targetSdk ? `API ${manifest.targetSdk}` : '',
    '',
    repository ? `https://github.com/${repository}/releases/tag/${versionCode}` : '',
    JSON.stringify({ iconMd5: manifest.iconMd5 || '', architectures: manifest.architectures || [] }),
  ];
}

async function appendRow() {
  const spreadsheetId = process.env.GOOGLE_SHEET_ID?.trim();
  if (!spreadsheetId) throw new Error('GOOGLE_SHEET_ID is required.');
  if (!process.env.GOOGLE_CREDENTIALS) throw new Error('GOOGLE_CREDENTIALS is required.');
  let credentials;
  try {
    credentials = JSON.parse(process.env.GOOGLE_CREDENTIALS);
  } catch {
    throw new Error('GOOGLE_CREDENTIALS must contain valid JSON.');
  }
  if (!credentials || typeof credentials !== 'object' || Array.isArray(credentials)) {
    throw new Error('GOOGLE_CREDENTIALS must contain a JSON object.');
  }
  const manifest = JSON.parse(fs.readFileSync('manifest.json', 'utf8'));
  const row = createRow(process.env.APP_OUTPUT, manifest, process.env.GITHUB_REPOSITORY);
  const { google } = require('googleapis');
  const auth = new google.auth.GoogleAuth({
    credentials,
    scopes: ['https://www.googleapis.com/auth/spreadsheets'],
  });
  const sheets = google.sheets({ version: 'v4', auth: await auth.getClient() });
  await sheets.spreadsheets.values.append({
    spreadsheetId,
    range: 'Roblox',
    valueInputOption: 'RAW',
    insertDataOption: 'INSERT_ROWS',
    requestBody: { values: [row] },
  });
  console.log('Appended release to Google Sheets.');
}

if (require.main === module) {
  appendRow().catch((error) => {
    console.error(`Failed to append sheet row: ${error.message}`);
    process.exitCode = 1;
  });
}

module.exports = { formatDate, createRow };
