export interface DiffSegment {
  type: "equal" | "removed" | "added";
  text: string;
}

/**
 * Compute an LCS token-level diff (preserving whitespace) for clear Before/After comparison.
 */
export function computeWordDiff(before: string, after: string): DiffSegment[] {
  if (before === after) {
    return [{ type: "equal", text: before }];
  }

  const a = before.split(/(\s+)/).filter((t) => t.length > 0);
  const b = after.split(/(\s+)/).filter((t) => t.length > 0);

  const m = a.length;
  const n = b.length;
  const dp: number[][] = Array.from({ length: m + 1 }, () => Array<number>(n + 1).fill(0));

  for (let i = m - 1; i >= 0; i--) {
    for (let j = n - 1; j >= 0; j--) {
      if (a[i] === b[j]) {
        dp[i][j] = 1 + dp[i + 1][j + 1];
      } else {
        dp[i][j] = Math.max(dp[i + 1][j], dp[i][j + 1]);
      }
    }
  }

  const segments: DiffSegment[] = [];
  let i = 0;
  let j = 0;
  while (i < m && j < n) {
    if (a[i] === b[j]) {
      segments.push({ type: "equal", text: a[i] });
      i++;
      j++;
    } else if (dp[i + 1][j] >= dp[i][j + 1]) {
      segments.push({ type: "removed", text: a[i] });
      i++;
    } else {
      segments.push({ type: "added", text: b[j] });
      j++;
    }
  }
  while (i < m) {
    segments.push({ type: "removed", text: a[i++] });
  }
  while (j < n) {
    segments.push({ type: "added", text: b[j++] });
  }

  // Merge adjacent segments of identical type
  const merged: DiffSegment[] = [];
  for (const seg of segments) {
    const prev = merged[merged.length - 1];
    if (prev && prev.type === seg.type) {
      prev.text += seg.text;
    } else {
      merged.push({ ...seg });
    }
  }
  return merged;
}
