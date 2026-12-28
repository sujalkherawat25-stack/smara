// What the client desk's worker sends to the window (crm_desk.manage).

export type Step = { id?: string; due: string; purpose: string; kind: string; at_time: string };
export type Deal = { client: string; name: string; title: string; stage: string; value: number; chance: number; why: string[];
  quiet_days: number; stale: boolean; overdue: boolean; origin: string; next: Step | null; plan: { plan: string; next_on: string } | null };
export type TodayItem = { client: string; name: string; follow_up: string; kind: string; what: string; due: string; at: string; late: boolean;
  worth: number; chance: number | null };
export type Person = { id: string; name: string; city: string; kind: string };
export type Pipeline = {
  today: TodayItem[]; deals: Deal[];
  stages: Array<{ stage: string; title: string; count: number; value: number; weighted: number }>;
  totals: { open: number; value: number; weighted: number; won_30_days: { count: number; value: number };
    lost_30_days: { count: number; value: number }; win_rate_30_days: number | null };
  settings: { read_email: boolean; inbox_error: string; auto_plans: boolean };
  duplicates: Array<{ keep: Person; other: Person; why: string }>;
};

export type Found = { id: string; kind: string; name: string; city: string; stage: string; contact: { phone: string; email: string } | null };
export type ClientView = {
  id: string; kind: string; name: string; city: string; stage: string; origin: string; chance: number | null; why: string[];
  contacts: Array<{ id: string; name: string; phone: string; email: string; opted_out: number }>;
  deal: { title: string; stage: string; value: number } | null;
  open_follow_ups: Array<{ id: string; due: string; purpose: string; kind: string; at_time: string }>;
  plan: { plan: string; step: number; next_on: string } | null;
  quotes: Array<{ number: string; date: string; valid_until: string; total: number; state: string }>;
  invoices: Array<{ number: string; amount: number; paid: number; due: string }>;
  timeline: Array<{ at: number; kind: string; text: string; flagged?: boolean }>;
};
export type Preview = { client: string; template: string; to: string; channel: string; subject: string; text: string; attachment: string;
  check: string; already: string };

export type Call = <T>(action: string, values?: Record<string, unknown>) => Promise<T>;
export const problemText = (reason: unknown) => String(reason).replace(/^Error:\s*/, "").slice(0, 200);
