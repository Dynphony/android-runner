const { parseDetails, requireDetail, requireVersionCode } = require('./details');

function escapeMarkdown(value) {
  return value.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/\\/g, '\\\\').replace(/\|/g, '\\|')
    .replace(/`/g, '\\`').replace(/\*/g, '\\*').replace(/_/g, '\\_')
    .replace(/\[/g, '\\[').replace(/\]/g, '\\]');
}

function formatRelease(output) {
  const details = parseDetails(output);
  const rows = [
    ['Version code', requireVersionCode(requireDetail(details, 'version code'))],
    ['Version name', requireDetail(details, 'version name')],
    ['Size', requireDetail(details, 'size').replace(/\bmegabytes?\b/i, 'MB')],
    ['Offered by', requireDetail(details, 'offered by')],
  ];
  return ['| Field | Value |', '| --- | --- |', ...rows.map(([label, value]) =>
    `| ${label} | ${escapeMarkdown(value)} |`
  )].join('\n');
}

if (require.main === module) {
  try {
    console.log(formatRelease(process.env.APP_OUTPUT));
  } catch (error) {
    console.error(`Failed to format release: ${error.message}`);
    process.exitCode = 1;
  }
}

module.exports = { formatRelease };
