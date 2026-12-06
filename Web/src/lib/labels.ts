import type {
  AccountKind,
  InstallmentPlanStatus,
  ReimbursementStatus,
  TransactionKind,
} from "../api/types";

export const TRANSACTION_KIND_LABELS: Record<string, string> = {
  income: "收入",
  expense: "支出",
  credit_purchase: "信用消费",
  transfer: "转账",
  repayment: "信用还款",
  borrowing: "借款",
  loan_principal: "贷款本金",
  credit_principal_waiver: "本金减免",
  credit_fee_refund: "费用退还",
  credit_settlement_fee: "提前结清费",
  installment_fee: "分期手续费",
  installment_refund: "分期退款",
  reimbursement_receipt: "报销回款",
};

export const MANUAL_KIND_OPTIONS: Array<{ value: TransactionKind; label: string }> = [
  { value: "expense", label: "普通支出" },
  { value: "credit_purchase", label: "信用消费" },
  { value: "income", label: "收入" },
  { value: "transfer", label: "转账" },
  { value: "repayment", label: "信用还款" },
  { value: "borrowing", label: "借款" },
];

export const TRANSACTION_SOURCE_LABELS: Record<string, string> = {
  manual: "手工录入",
  system: "系统生成",
  ai_text: "AI 记账",
  ocr: "票据识别",
  legacy_import: "历史导入",
  cash_flow: "现金流结算",
  statement_import: "账单导入",
};

export const ACCOUNT_KIND_LABELS: Record<AccountKind, string> = {
  cash: "现金 / 钱包",
  debit: "储蓄卡",
  credit: "信用账户",
};

export const CREDIT_CYCLE_STATUS_LABELS: Record<string, string> = {
  open: "账期中",
  unpaid: "已出待还",
  billed: "已出待还",
  partial: "部分已还",
  settled: "已结清",
  paid: "已结清",
  overdue: "已逾期",
};

export const POSTING_ROLE_LABELS: Record<string, string> = {
  account: "主账户",
  source: "转出账户",
  destination: "目标账户",
  destination_account: "目标账户",
  credit_cycle: "信用账期",
  counterparty: "对手方",
};

export const REIMBURSEMENT_STATUS_LABELS: Record<ReimbursementStatus | string, string> = {
  draft: "草稿",
  pending: "待回款",
  partial_received: "部分回款",
  received: "已结清",
  cancelled: "已取消",
  partially_received_cancelled: "部分回款取消",
};

export const INSTALLMENT_PLAN_STATUS_LABELS: Record<InstallmentPlanStatus | string, string> = {
  active: "进行中",
  completed: "已完成",
  settled_early: "已提前结清",
  partially_cancelled: "部分取消",
  cancelled: "已取消",
};

export const INSTALLMENT_LEDGER_ROLE_LABELS: Record<string, string> = {
  purchase: "分期本金消费",
  fee: "分期手续费",
  principal_refund: "本金退款",
  fee_refund: "手续费退还",
  settlement_repayment: "提前结清还款",
};

export const INSTALLMENT_PERIOD_STATUS_LABELS: Record<string, string> = {
  scheduled: "待出账",
  billed: "已出账",
  partial: "部分已还",
  cycle_settled: "已结清",
  overdue: "已逾期",
  cancelled: "已取消",
  settled_early: "已提前结清",
};

export const CASH_FLOW_SOURCE_LABELS: Record<string, string> = {
  credit_cycle: "信用卡账期",
  reimbursement: "报销回款",
  manual: "手工计划",
  agent: "Agent 计划",
  system: "系统计划",
};

export const CASH_FLOW_STATUS_LABELS: Record<string, string> = {
  expected: "预计",
  confirmed: "已确认",
  completed: "已入账",
  cancelled: "已取消",
};

export function labelTransactionKind(kind: string): string {
  return TRANSACTION_KIND_LABELS[kind] ?? kind;
}

export function labelTransactionSource(source: string): string {
  return TRANSACTION_SOURCE_LABELS[source] ?? source;
}

export function labelPostingRole(role: string): string {
  return POSTING_ROLE_LABELS[role] ?? role;
}

export function labelCashFlowSource(source: string, systemKind?: string | null): string {
  if (systemKind === "credit_cycle" || source === "credit_cycle") return "信用卡账期";
  if (systemKind === "reimbursement" || source === "reimbursement") return "报销回款";
  return CASH_FLOW_SOURCE_LABELS[source] ?? source;
}

/**
 * Compute first and last ISO date (YYYY-MM-DD) for a YYYY-MM period.
 */
export function monthDateRange(period: string): { dateFrom: string; dateTo: string } | null {
  const match = /^(\d{4})-(0[1-9]|1[0-2])$/.exec(period);
  if (!match) return null;
  const year = Number(match[1]);
  const month = Number(match[2]);
  const lastDay = new Date(Date.UTC(year, month, 0)).getUTCDate();
  const dd = lastDay < 10 ? `0${lastDay}` : `${lastDay}`;
  return {
    dateFrom: `${match[1]}-${match[2]}-01`,
    dateTo: `${match[1]}-${match[2]}-${dd}`,
  };
}

/**
 * Shift a YYYY-MM string by deltaMonths (+1 / -1).
 */
export function shiftMonth(period: string, deltaMonths: number): string {
  const match = /^(\d{4})-(0[1-9]|1[0-2])$/.exec(period);
  if (!match) return period;
  const total = Number(match[1]) * 12 + (Number(match[2]) - 1) + deltaMonths;
  const nextYear = Math.floor(total / 12);
  const nextMonth = (total % 12) + 1;
  const mm = nextMonth < 10 ? `0${nextMonth}` : `${nextMonth}`;
  return `${String(nextYear).padStart(4, "0")}-${mm}`;
}

export function shiftYear(yearStr: string, deltaYears: number): string {
  const parsed = Number(yearStr);
  if (!Number.isInteger(parsed)) return yearStr;
  return String(Math.max(2000, Math.min(2100, parsed + deltaYears)));
}
