/**
 * Exact integer-fen currency formatters & Asia/Shanghai business date utilities.
 *
 * All money values from Fiscal Backend/MCP are exact integers in minor units (fen).
 * Never divide by 100 using floating point when formatting user-visible currency.
 */

const SHANGHAI_TZ = "Asia/Shanghai";

export interface FormatMinorOptions {
  /** Prefix with '+' for positive values and '-' for negative values. */
  signed?: boolean;
  /** Include the ¥ currency symbol. Defaults to true. */
  currency?: boolean;
  /** Render zero as '¥0.00' (default) or '—' when dashZero is true. */
  dashZero?: boolean;
}

/**
 * Format exact integer fen (minor units) to CNY string with thousands separators.
 * Uses pure integer arithmetic to avoid IEEE-754 floating-point drift.
 */
export function formatMinor(minor: number, options: FormatMinorOptions = {}): string {
  const { signed = false, currency = true, dashZero = false } = options;
  if (!Number.isFinite(minor)) {
    return "—";
  }

  const intMinor = Math.trunc(minor);
  if (intMinor === 0 && dashZero) {
    return "—";
  }

  const negative = intMinor < 0;
  const abs = Math.abs(intMinor);
  const yuan = Math.floor(abs / 100);
  const fen = abs % 100;

  const yuanStr = yuan.toString().replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  const fenStr = fen < 10 ? `0${fen}` : `${fen}`;
  const sign = negative ? "−" : signed && intMinor > 0 ? "+" : "";
  const prefix = currency ? "¥" : "";
  return `${sign}${prefix}${yuanStr}.${fenStr}`;
}

/**
 * Compact axis label formatter for charts (e.g. ¥1.2万, ¥8,000).
 * Only for ECharts axis ticks; tooltips and cards always use exact formatMinor.
 */
export function formatMinorAxis(minor: number): string {
  if (!Number.isFinite(minor)) return "";
  const intMinor = Math.trunc(minor);
  const negative = intMinor < 0;
  const abs = Math.abs(intMinor);
  const sign = negative ? "−" : "";

  if (abs === 0) return "¥0";
  if (abs >= 1_000_000) {
    // >= ¥10,000 -> show in 万 with 1 decimal (integer tenths of 万)
    const tenthsOfWan = Math.round(abs / 100_000);
    const whole = Math.floor(tenthsOfWan / 10);
    const frac = tenthsOfWan % 10;
    return `${sign}¥${whole}${frac === 0 ? "" : `.${frac}`}万`;
  }
  const yuan = Math.round(abs / 100);
  return `${sign}¥${yuan.toString().replace(/\B(?=(\d{3})+(?!\d))/g, ",")}`;
}

/**
 * Format percentage share from integer minor units.
 */
export function formatSharePercent(partMinor: number, totalMinor: number): string {
  if (!Number.isFinite(partMinor) || !Number.isFinite(totalMinor) || totalMinor <= 0) {
    return "0.0%";
  }
  const basisPoints = Math.round((Math.abs(partMinor) * 1000) / totalMinor);
  const whole = Math.floor(basisPoints / 10);
  const frac = basisPoints % 10;
  return `${whole}.${frac}%`;
}

/**
 * Format signed percentage (e.g. savings rate).
 */
export function formatRatePercent(numeratorMinor: number, denominatorMinor: number): string {
  if (!Number.isFinite(numeratorMinor) || !Number.isFinite(denominatorMinor) || denominatorMinor <= 0) {
    return "—";
  }
  const negative = numeratorMinor < 0;
  const basisPoints = Math.round((Math.abs(numeratorMinor) * 1000) / denominatorMinor);
  const whole = Math.floor(basisPoints / 10);
  const frac = basisPoints % 10;
  return `${negative ? "−" : ""}${whole}.${frac}%`;
}

/**
 * Current Asia/Shanghai business date as YYYY-MM-DD.
 */
export function shanghaiToday(now: Date = new Date()): string {
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: SHANGHAI_TZ,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).formatToParts(now);

  const year = parts.find((p) => p.type === "year")?.value ?? "2026";
  const month = parts.find((p) => p.type === "month")?.value ?? "01";
  const day = parts.find((p) => p.type === "day")?.value ?? "01";
  return `${year}-${month}-${day}`;
}

export function shanghaiCurrentMonth(now: Date = new Date()): string {
  return shanghaiToday(now).slice(0, 7);
}

export function shanghaiCurrentYear(now: Date = new Date()): string {
  return shanghaiToday(now).slice(0, 4);
}

/**
 * Parse YYYY-MM-DD as UTC midnight timestamp for timezone-independent day diffing.
 */
function isoDateToUtcDay(isoDate: string): number | null {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(isoDate);
  if (!match) return null;
  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  return Math.floor(Date.UTC(year, month - 1, day) / 86_400_000);
}

/**
 * Signed day delta (toDate - fromDate) for YYYY-MM-DD strings.
 */
export function daysBetweenIsoDates(fromDate: string, toDate: string): number {
  const a = isoDateToUtcDay(fromDate);
  const b = isoDateToUtcDay(toDate);
  if (a === null || b === null) return 0;
  return b - a;
}

/**
 * Number of elapsed days in a YYYY-MM period relative to Asia/Shanghai today.
 */
export function daysElapsedInPeriod(period: string, todayIso: string): number {
  const match = /^(\d{4})-(\d{2})$/.exec(period);
  if (!match) return 30;
  const year = Number(match[1]);
  const month = Number(match[2]);
  const daysInMonth = new Date(Date.UTC(year, month, 0)).getUTCDate();

  if (period === todayIso.slice(0, 7)) {
    const day = Number(todayIso.slice(8, 10));
    return Math.max(1, Math.min(day, daysInMonth));
  }
  return daysInMonth;
}

export function formatMonthZh(period: string): string {
  const match = /^(\d{4})-(\d{2})$/.exec(period);
  if (!match) return period;
  return `${match[1]}年${Number(match[2])}月`;
}

export function formatMonthShort(period: string): string {
  const match = /^(\d{4})-(\d{2})$/.exec(period);
  if (!match) return period;
  return `${match[1].slice(2)}/${match[2]}`;
}

export function formatDateShort(isoDate: string | null | undefined): string {
  if (!isoDate) return "未定日期";
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(isoDate);
  if (!match) return isoDate;
  return `${match[2]}-${match[3]}`;
}

export function formatDateTimeShanghai(isoTimestamp: string | null | undefined): string {
  if (!isoTimestamp) return "—";
  const date = new Date(isoTimestamp);
  if (Number.isNaN(date.getTime())) return "—";
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: SHANGHAI_TZ,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).formatToParts(date);

  const get = (type: string) => parts.find((p) => p.type === type)?.value ?? "";
  return `${get("month")}-${get("day")} ${get("hour")}:${get("minute")}`;
}

export function formatRelativeDueLabel(isoDate: string | null | undefined, todayIso: string): string {
  if (!isoDate) return "未定日期";
  const diff = daysBetweenIsoDates(todayIso, isoDate);
  if (diff < 0) return `已逾期 ${Math.abs(diff)} 天`;
  if (diff === 0) return "今日到期";
  if (diff === 1) return "明日到期";
  return `${diff} 天后`;
}

export function formatSessionRemaining(expiresAtIso: string | null | undefined): string {
  if (!expiresAtIso) return "会话有效";
  const targetMs = Date.parse(expiresAtIso);
  if (Number.isNaN(targetMs)) return "会话有效";
  const diffMs = targetMs - Date.now();
  if (diffMs <= 0) return "即将过期";
  const hours = Math.floor(diffMs / 3_600_000);
  if (hours < 24) {
    return `约 ${Math.max(1, hours)} 小时后过期`;
  }
  const days = Math.ceil(hours / 24);
  return `剩余约 ${days} 天`;
}

/**
 * Validate and sanitize a backend category color_hex; fallback to restrained slate.
 */
export function safeCategoryColor(colorHex: string | null | undefined, fallback = "#64748B"): string {
  if (typeof colorHex === "string" && /^#[0-9A-Fa-f]{6}$/.test(colorHex.trim())) {
    return colorHex.trim();
  }
  return fallback;
}
