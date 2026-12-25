// Match a dated SFC observation to the HKEX instrument, never to the
// issuer's combined company capital or an inferred turnover denominator.
const DAY = 86400000;
export function verifiedShortRatio(row, history) {
  if (!row || row.ratio_quality !== "official" || row.short_shares == null ||
      row.short_ratio_pct == null || !(row.issued_shares > 0)) return null;
  const eligible = history.filter(h => h.stock_code === row.stock_code && h.effective_date <= row.report_date);
  const latest = eligible.at(-1);
  // A monthly confirmation should be available at least once in two months.
  if (!latest || Date.parse(row.report_date) - Date.parse(latest.effective_date) > 62 * DAY) return null;
  const sameDay = eligible.filter(h => h.effective_date === latest.effective_date &&
    h.source_priority === latest.source_priority);
  if (sameDay.some(h => Number(h.issued_shares_ex_treasury) !== Number(row.issued_shares) ||
      (h.share_class === "listed shares" && h.parser_version === "hkex-share-capital-v1"))) return null;
  const ratio = Number(row.short_ratio_pct);
  if (!Number.isFinite(ratio) || Math.abs(row.short_shares / row.issued_shares * 100 - ratio) > 5.001e-9) {
    throw new Error(`Inconsistent short ratio for ${row.stock_code} on ${row.report_date}`);
  }
  return ratio;
}

export function shortChange(current, previous) {
  // Subtract in stored units (numeric(14,8)) so equal changes tie exactly.
  return current === null || previous === null ? null :
    (Math.round(current * 1e8) - Math.round(previous * 1e8)) / 1e8;
}
