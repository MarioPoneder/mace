// MACE's estimates count bytes: a deliberately cautious stand-in for tokens that also sets
// the hard limit. A model's tokenizer turns about 4 bytes of text into one token, so show
// that, with the size of the text beside it.
function round(n: number): number {
  if (n < 1000) return Math.max(1, Math.round(n));
  const step = 10 ** (Math.floor(Math.log10(n)) - 1);
  return Math.round(n / step) * step;
}

function size(bytes: number): string {
  if (bytes < 1000) return bytes + " bytes";
  if (bytes < 1_000_000) return Math.round(bytes / 1000) + " KB";
  return (bytes / 1_000_000).toFixed(1) + " MB";
}

export function tokensText(bytes: number): string {
  return `about ${round(bytes / 4).toLocaleString()} tokens (${size(bytes)} of text)`;
}
