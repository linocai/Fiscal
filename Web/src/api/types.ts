/**
 * Complete TypeScript contracts matching Fiscal V2.5.0 MCP read-only & export tools
 * and `/auth/panel/*` authentication endpoints.
 */

export type PanelScope = "read:reports" | "read:ledger" | "export:reports";

export interface PanelSessionMeta {
  label: string;
  scopes: string[];
  issued_at: string;
  session_expires_at: string;
  absolute_expires_at: string;
}

export interface StoredPanelSession extends PanelSessionMeta {
  session_token: string;
}

export type SpendingBasis = "net" | "personal";

// ---------------------------------------------------------------------------
// Accounts & Credit Cycles
// ---------------------------------------------------------------------------

export type AccountKind = "cash" | "debit" | "credit";
export type CreditCycleMode = "statement_day_cutoff" | "previous_calendar_month" | "on_demand";
export type CreditCycleStatus = "open" | "billed" | "partial" | "settled" | "overdue";

export interface CreditOpenCycle {
  cycle_id: string;
  period_start: string;
  period_end: string;
  statement_date: string;
  due_date: string;
  purchase_minor: number;
  opening_minor: number;
  installment_principal_minor: number;
  installment_fee_minor: number;
  amount_due_minor: number;
  repaid_minor: number;
  remaining_minor: number;
  status: CreditCycleStatus | string;
  is_overdue: boolean;
}

export interface AccountItem {
  id: string;
  name: string;
  kind: AccountKind;
  institution: string | null;
  last_four: string | null;
  cycle_mode: CreditCycleMode | null;
  statement_day: number | null;
  due_day: number | null;
  opening_balance_as_of_date: string | null;
  current_balance_minor: number;
  credit_limit_minor: number | null;
  archived_at: string | null;
  open_cycles?: CreditOpenCycle[];
}

export interface AccountsListResponse {
  items: AccountItem[];
  data_revision?: number;
}

// ---------------------------------------------------------------------------
// Categories
// ---------------------------------------------------------------------------

export type CategoryDirection = "income" | "expense";

export interface CategoryItem {
  id: string;
  name: string;
  direction: CategoryDirection;
  parent_id: string | null;
  icon: string | null;
  color_hex: string | null;
  aliases: string[] | null;
  examples: string[] | null;
  is_balance_adjustment: boolean;
  sort_order: number | null;
  archived_at: string | null;
}

export interface CategoriesListResponse {
  items: CategoryItem[];
  data_revision?: number;
}

// ---------------------------------------------------------------------------
// Cash Flow Outlook (/reports/facts -> fiscal_get_cash_flow_outlook)
// ---------------------------------------------------------------------------

export interface FactsMeta {
  timezone: "Asia/Shanghai";
  currency: "CNY";
  as_of: string;
  data_revision: number;
  schema_version: string;
}

export interface FactsWindow {
  date_from: string;
  date_to: string;
}

export interface CashFacts {
  current_balance_minor: number;
}

export interface CreditFacts {
  current_debt_minor: number;
}

export interface ReimbursementFacts {
  outstanding_minor: number;
}

export interface CompletenessFacts {
  uncategorized_transaction_count: number;
  uncategorized_transaction_amount_minor: number;
}

export type KnownFutureSourceType = "credit_cycle" | "reimbursement_claim" | "cash_flow_item";
export type KnownFutureDirection = "inflow" | "outflow";
export type KnownFutureCertainty = "exact_due" | "confirmed" | "expected" | "scheduled";

export interface KnownFutureEvent {
  source_type: KnownFutureSourceType;
  source_id: string;
  date: string;
  direction: KnownFutureDirection;
  amount_minor: number;
  certainty: KnownFutureCertainty;
  title: string;
  deep_link: string;
  account_id: string | null;
  claim_id: string | null;
  cycle_id: string | null;
}

export interface KnownFutureTotals {
  exact_due_outflow_minor: number;
  confirmed_outflow_minor: number;
  expected_outflow_minor: number;
  scheduled_outflow_minor: number;
  confirmed_inflow_minor: number;
  expected_inflow_minor: number;
  scheduled_inflow_minor: number;
  after_confirmed_outflow_minor: number;
}

export interface DisposableFacts {
  date_from: string;
  date_to: string;
  current_cash_minor: number;
  expected_inflow_minor: number;
  expected_outflow_minor: number;
  projected_balance_minor: number;
  undated_inflow_minor: number;
  unscheduled_credit_debt_minor: number;
  overdue_outflow_minor: number;
}

export interface CashFlowOutlookFacts {
  meta: FactsMeta;
  window: FactsWindow;
  cash: CashFacts;
  credit: CreditFacts;
  reimbursements: ReimbursementFacts;
  completeness: CompletenessFacts;
  future: KnownFutureTotals;
  disposable: DisposableFacts;
  known_future_events: KnownFutureEvent[];
}

// ---------------------------------------------------------------------------
// Period Reports V2 (monthly / yearly / drill-down / monthly trend)
// ---------------------------------------------------------------------------

export type ReportPeriodKind = "month" | "year";
export type BalanceKnowledgeStatus = "known" | "unknown";

export interface ReportMetaV2 {
  period_kind: ReportPeriodKind;
  period: string;
  date_from: string;
  date_to: string;
  timezone: "Asia/Shanghai";
  currency: "CNY";
  as_of: string;
  data_revision: number;
  report_schema_version: string;
  generated_at: string;
}

export interface ReportSummary {
  income_minor: number;
  gross_consumption_minor: number;
  merchant_refund_minor: number;
  net_consumption_minor: number;
  expected_reimbursement_minor: number;
  received_reimbursement_minor: number;
  personal_expected_minor: number;
  personal_realized_minor: number;
  net_income_expense_minor: number;
  cash_inflow_minor: number;
  cash_outflow_minor: number;
  cash_net_minor: number;
  internal_transfer_inflow_minor: number;
  internal_transfer_outflow_minor: number;
  credit_debt_at_period_end_minor: number | null;
  credit_debt_at_period_end_status?: BalanceKnowledgeStatus;
  unknown_balance_account_ids?: string[];
  balance_unavailable_reason?: string | null;
  reimbursement_outstanding_at_period_end_minor: number;
}

export interface ReportAccountBalance {
  account_id: string;
  account_name: string;
  account_kind: AccountKind;
  opening_balance_minor: number | null;
  closing_balance_minor: number | null;
  opening_balance_status?: BalanceKnowledgeStatus;
  closing_balance_status?: BalanceKnowledgeStatus;
  balance_as_of_date?: string | null;
  balance_unavailable_reason?: string | null;
  period_inflow_minor: number;
  period_outflow_minor: number;
  internal_transfer_inflow_minor: number;
  internal_transfer_outflow_minor: number;
}

export interface ReportCategoryTotalV2 {
  category_id: string | null;
  category_name: string;
  gross_consumption_minor: number;
  merchant_refund_minor: number;
  net_consumption_minor: number;
  expected_reimbursement_minor: number;
  received_reimbursement_minor: number;
  personal_expected_minor: number;
  personal_realized_minor: number;
  transaction_count: number;
}

export interface ReportMerchantTotal {
  merchant_id: string | null;
  merchant_name: string;
  net_consumption_minor: number;
  transaction_count: number;
}

export interface ReportSourceTotal {
  source: TransactionSource | string;
  transaction_count: number;
}

export interface ReportCompleteness {
  uncategorized_transaction_count: number;
}

export interface ReportDailyPointV2 {
  date: string;
  gross_consumption_minor: number;
  merchant_refund_minor: number;
  net_consumption_minor: number;
  expected_reimbursement_minor: number;
  received_reimbursement_minor: number;
  personal_expected_minor: number;
  personal_realized_minor: number;
}

export interface DebtCycleRow {
  cycle_id: string;
  account_id: string;
  account_name: string;
  period_start: string;
  period_end: string;
  statement_date: string;
  due_date: string;
  amount_due_minor: number;
  repaid_minor: number;
  remaining_minor: number;
  status: CreditCycleStatus | string;
  is_overdue: boolean;
}

export interface InstallmentPeriod {
  id: string;
  plan_id: string;
  sequence: number;
  scheduled_cycle_id: string;
  effective_cycle_id: string;
  scheduled_statement_date: string;
  effective_statement_date: string;
  due_date: string;
  principal_minor: number;
  fee_minor: number;
  amount_due_minor: number;
  locked: boolean;
  status: string;
  cycle_status: string;
  cancelled_at: string | null;
  settled_early_at: string | null;
  version: number;
  created_at: string;
  updated_at: string;
}

export interface InstallmentTeaser {
  plan_id: string;
  title: string;
  status: InstallmentPlanStatus;
  installment_count: number;
  future_count: number;
  future_scheduled_gross_minor: number;
  next_period: InstallmentPeriod | null;
}

export interface InstallmentLiabilityGroup {
  month: string;
  principal_scheduled_gross_minor: number;
  fee_scheduled_gross_minor: number;
  total_scheduled_gross_minor: number;
  period_count: number;
  plans: InstallmentTeaser[];
}

export interface PeriodReportV2 {
  meta: ReportMetaV2;
  summary: ReportSummary;
  accounts: ReportAccountBalance[];
  categories: ReportCategoryTotalV2[];
  merchants: ReportMerchantTotal[];
  sources: ReportSourceTotal[];
  completeness: ReportCompleteness;
  daily: ReportDailyPointV2[];
  known_future_events: KnownFutureEvent[];
  debt_cycles: DebtCycleRow[];
  installments: InstallmentLiabilityGroup[];
  drill_down_path: string;
}

export interface PeriodReportDrillDownItemV2 {
  transaction_id: string;
  occurred_at: string;
  business_date: string;
  title: string;
  kind: TransactionKind;
  source: TransactionSource | string;
  category_id: string | null;
  category_name: string | null;
  merchant_id: string | null;
  merchant_name: string | null;
  account_id: string | null;
  account_name: string | null;
  destination_account_id: string | null;
  destination_account_name: string | null;
  external_cash_amount_minor: number;
  gross_consumption_minor: number;
  merchant_refund_minor: number;
  net_consumption_minor: number;
  expected_reimbursement_minor: number;
  received_reimbursement_minor: number;
  personal_expected_minor: number;
  personal_realized_minor: number;
  status: "active" | "voided";
  voided_at: string | null;
  account_archived: boolean;
  category_archived: boolean;
}

export interface PeriodReportDrillDownPageV2 {
  meta: ReportMetaV2;
  dimension: "ledger";
  category_id: string | null;
  account_id: string | null;
  merchant_id: string | null;
  source: TransactionSource | null;
  items: PeriodReportDrillDownItemV2[];
  next_cursor: string | null;
}

export interface PeriodDrillDownParams {
  period_kind: ReportPeriodKind;
  period: string;
  expected_data_revision: number;
  category_id?: string | null;
  account_id?: string | null;
  merchant_id?: string | null;
  source?: TransactionSource | null;
  cursor?: string | null;
  limit?: number;
}

export interface MonthlyTrendItem {
  period: string;
  income_minor: number;
  gross_consumption_minor: number;
  merchant_refund_minor: number;
  net_consumption_minor: number;
  expected_reimbursement_minor: number;
  received_reimbursement_minor: number;
  personal_expected_minor: number;
  personal_realized_minor: number;
  net_income_expense_minor: number;
  cash_inflow_minor: number;
  cash_outflow_minor: number;
  cash_net_minor: number;
}

export interface MonthlyTrendResponse {
  months: number;
  start_month: string;
  end_month: string;
  data_revision: number | null;
  revision_consistent: boolean;
  items: MonthlyTrendItem[];
}

// ---------------------------------------------------------------------------
// Spending Report (fiscal_get_spending_report)
// ---------------------------------------------------------------------------

export interface SpendingAmounts {
  gross_consumption_minor: number;
  merchant_refund_minor: number;
  net_consumption_minor: number;
  expected_reimbursement_minor: number;
  received_reimbursement_minor: number;
  personal_expected_minor: number;
  personal_realized_minor: number;
}

export interface SpendingBucket extends SpendingAmounts {
  category_id: string | null;
  root_category_id: string | null;
  name: string;
  icon: string | null;
  color_hex: string | null;
  transaction_count: number;
}

export interface SpendingCategoryRoot extends SpendingBucket {
  direct: SpendingBucket;
  children: SpendingBucket[];
}

export interface SpendingTrendPoint extends SpendingAmounts {
  date: string;
}

export interface SpendingReport extends SpendingAmounts {
  meta: {
    timezone: "Asia/Shanghai";
    currency: "CNY";
    date_from: string;
    date_to: string;
    as_of: string;
  };
  uncategorized: SpendingBucket;
  categories: SpendingCategoryRoot[];
  trend: SpendingTrendPoint[];
  data_revision?: number;
}

// ---------------------------------------------------------------------------
// Cash Flow Items (fiscal_list_cash_flow_items)
// ---------------------------------------------------------------------------

export type CashFlowDirection = "inflow" | "outflow" | "transfer";
export type CashFlowSystemKind = "credit_cycle" | "reimbursement";
export type CashFlowStatus = "expected" | "confirmed" | "completed" | "cancelled" | string;

export interface CashFlowCreditCyclePart {
  cycle_id: string;
  remaining_minor: number;
  period_start: string;
  period_end: string;
  statement_date: string;
  due_date: string;
}

export interface CashFlowItem {
  id: string;
  manual_item_id: string | null;
  system_kind: CashFlowSystemKind | null;
  system_reference_id: string | null;
  series_id: string | null;
  title: string;
  note: string | null;
  direction: CashFlowDirection;
  planned_amount_minor: number;
  expected_date: string | null;
  account_id: string | null;
  destination_account_id: string | null;
  category_id: string | null;
  status: CashFlowStatus;
  source: string;
  version: number;
  linked_transaction_id: string | null;
  settled_amount_minor: number;
  remaining_amount_minor: number;
  settlement_transaction_ids: string[];
  actual_amount_minor: number | null;
  actual_date: string | null;
  is_overdue: boolean;
  actions: string[];
  credit_cycle_parts: CashFlowCreditCyclePart[];
  created_at: string | null;
  updated_at: string | null;
}

export interface CashFlowSummary {
  date_from: string;
  date_to: string;
  inflow_minor: number;
  outflow_minor: number;
  net_minor: number;
}

export interface CashFlowActiveResponse {
  summary?: CashFlowSummary;
  month?: string;
  items: CashFlowItem[];
  data_revision?: number;
}

// ---------------------------------------------------------------------------
// Ledger Transactions (fiscal_search_ledger / credit-cycle transactions)
// ---------------------------------------------------------------------------

export type TransactionKind =
  | "income"
  | "expense"
  | "transfer"
  | "credit_purchase"
  | "repayment"
  | "borrowing"
  | "loan_principal"
  | "credit_principal_waiver"
  | "credit_fee_refund"
  | "credit_settlement_fee"
  | "installment_fee"
  | "installment_refund"
  | "reimbursement_receipt";

export type TransactionSource =
  | "manual"
  | "system"
  | "ai_text"
  | "ocr"
  | "legacy_import"
  | "cash_flow"
  | "statement_import";

export type TransactionClassification = "all" | "categorized" | "uncategorized";

export interface PostingItem {
  id: string;
  account_id: string;
  role: string;
  amount_minor: number;
  position: number;
}

export type InstallmentLedgerRole =
  | "purchase"
  | "fee"
  | "principal_refund"
  | "fee_refund"
  | "settlement_repayment";

export interface TransactionInstallmentRelation {
  plan_id: string;
  role: InstallmentLedgerRole | string;
  plan_title: string;
  plan_status: InstallmentPlanStatus | string;
}

export type ReimbursementRelationRole = "expense" | "receipt";

export interface TransactionReimbursementRelation {
  role: ReimbursementRelationRole | string;
  claim_id: string;
  claim_title: string;
  claim_status: ReimbursementStatus | string;
  counterparty_name: string;
  receipt_id: string | null;
  allocated_minor: number;
  received_minor: number;
  outstanding_minor: number;
}

export interface TransactionItem {
  id: string;
  kind: TransactionKind;
  amount_minor: number;
  occurred_at: string;
  business_date: string;
  title: string;
  note: string | null;
  category_id: string | null;
  account_id: string | null;
  destination_account_id: string | null;
  credit_cycle_id: string | null;
  source: TransactionSource | string;
  postings: PostingItem[];
  version: number;
  voided_at: string | null;
  created_at: string;
  updated_at: string;
  installment_plan_id: string | null;
  installment_relation?: TransactionInstallmentRelation | null;
  reimbursement_relations?: TransactionReimbursementRelation[];
}

export interface TransactionPage {
  items: TransactionItem[];
  next_cursor: string | null;
  data_revision?: number;
}

export interface LedgerFilterParams {
  date_from?: string;
  date_to?: string;
  amount_min_minor?: number;
  amount_max_minor?: number;
  category_id?: string;
  account_id?: string;
  query?: string;
  kind?: TransactionKind;
  source?: TransactionSource;
  include_voided?: boolean;
  classification?: TransactionClassification;
}

export interface LedgerSearchParams extends LedgerFilterParams {
  cursor?: string | null;
  limit?: number;
}

// ---------------------------------------------------------------------------
// Reimbursements & Installments
// ---------------------------------------------------------------------------

export type ReimbursementStatus =
  | "draft"
  | "pending"
  | "partial_received"
  | "received"
  | "cancelled"
  | "partially_received_cancelled";

export interface ReimbursementAllocation {
  id: string;
  transaction_id: string;
  expense_title: string;
  expense_amount_minor: number;
  amount_minor: number;
  received_minor: number;
  outstanding_minor: number;
  locked: boolean;
  position: number;
}

export interface ReimbursementClaim {
  id: string;
  title: string;
  note: string | null;
  counterparty_name: string;
  expected_date: string | null;
  status: ReimbursementStatus;
  total_claimed_minor: number;
  received_minor: number;
  outstanding_minor: number;
  expense_count: number;
  receipt_count: number;
  expenses: ReimbursementAllocation[];
  version: number;
  submitted_at: string | null;
  cancelled_at: string | null;
  voided_at: string | null;
  archived_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface ReimbursementListResponse {
  items: ReimbursementClaim[];
  next_cursor?: string | null;
  data_revision?: number;
}

export interface ReimbursementListParams {
  status?: ReimbursementStatus;
  query?: string;
  expense_transaction_id?: string;
  include_archived?: boolean;
  include_voided?: boolean;
  cursor?: string | null;
  limit?: number;
}

export type InstallmentPlanStatus =
  | "active"
  | "completed"
  | "settled_early"
  | "partially_cancelled"
  | "cancelled";

export interface InstallmentPlan {
  id: string;
  purchase_transaction_id: string;
  credit_account_id: string;
  fee_transaction_id: string | null;
  fee_category_id: string | null;
  fee_occurred_at: string | null;
  title: string;
  status: InstallmentPlanStatus;
  principal_minor: number;
  fee_minor: number;
  total_financed_minor: number;
  installment_count: number;
  start_statement_date: string;
  locked_count: number;
  future_count: number;
  cancelled_count: number;
  cycle_settled_count: number;
  scheduled_gross_minor: number;
  future_scheduled_gross_minor: number;
  next_period: InstallmentPeriod | null;
  periods: InstallmentPeriod[];
  version: number;
  created_at: string;
  updated_at: string;
}

export interface InstallmentPlanPage {
  items: InstallmentPlan[];
  next_cursor: string | null;
  data_revision?: number;
}

export interface InstallmentLiabilitiesResponse {
  account_id: string | null;
  total_future_scheduled_gross_minor: number;
  groups: InstallmentLiabilityGroup[];
  as_of?: string;
  data_revision?: number;
}

// ---------------------------------------------------------------------------
// CSV Exports
// ---------------------------------------------------------------------------

export interface ReportCsvExportResult {
  format: "csv";
  period: string;
  data_revision: number | null;
  content_base64: string;
}

export interface TransactionsCsvExportResult {
  format: "csv";
  filename: string;
  data_revision: number | null;
  content_base64: string;
}
