export type CountdownStage = "ready" | "collected" | "cancelled" | "delayed" | "warning_5m" | "warning_10m" | "normal";

export interface CountdownInput {
  status: string;
  paidAtIso?: string | null;
  confirmedAtIso?: string | null;
  createdAtIso: string;
  prepDeadlineIso?: string | null;
  estimatedPickupIso?: string | null;
  isDelayed?: boolean;
  clockOffsetMs?: number;
  nowMs: number;
}

export interface CountdownSnapshot {
  remainingSeconds: number;
  elapsedSeconds: number;
  formatted: string;
  progressPct: number;
  stage: CountdownStage;
  targetMs: number;
}

export const PREP_SLA_SECONDS = 30 * 60;
export const WARNING_10_SECONDS = 10 * 60;
export const WARNING_5_SECONDS = 5 * 60;

export function formatMmSs(totalSeconds: number): string {
  const safe = Math.max(0, Math.floor(totalSeconds));
  const mins = Math.floor(safe / 60);
  const secs = safe % 60;
  return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
}

export function computeClockOffsetMs(serverTimeIso: string | null | undefined, clientNowMs: number): number {
  if (!serverTimeIso) return 0;
  const serverMs = new Date(serverTimeIso).getTime();
  if (!Number.isFinite(serverMs)) return 0;
  return serverMs - clientNowMs;
}

/**
 * Compute authoritative server-anchored 30-minute countdown snapshot.
 * Never resets on page refresh, reopen, device switch, or offline reconnect because
 * it strictly evaluates against backend-authoritative `prep_deadline_at` (paid_at + 30m)
 * adjusted by server clock offset.
 */
export function computeServerSyncedCountdown(input: CountdownInput): CountdownSnapshot {
  const syncedNowMs = input.nowMs + (input.clockOffsetMs || 0);
  const startMs = new Date(input.paidAtIso || input.confirmedAtIso || input.createdAtIso).getTime();
  const targetMs = input.prepDeadlineIso
    ? new Date(input.prepDeadlineIso).getTime()
    : input.estimatedPickupIso
    ? new Date(input.estimatedPickupIso).getTime()
    : startMs + PREP_SLA_SECONDS * 1000;

  const totalWindowSecs = Math.max(60, Math.round((targetMs - startMs) / 1000));
  const elapsedSeconds = Math.max(0, Math.floor((syncedNowMs - startMs) / 1000));
  const remainingSeconds = Math.max(0, Math.ceil((targetMs - syncedNowMs) / 1000));

  let stage: CountdownStage = "normal";
  if (input.status === "COMPLETED") {
    stage = "collected";
  } else if (input.status === "READY") {
    stage = "ready";
  } else if (["CANCELLED", "REJECTED", "PAYMENT_FAILED"].includes(input.status)) {
    stage = "cancelled";
  } else if (input.isDelayed || remainingSeconds <= 0) {
    stage = "delayed";
  } else if (remainingSeconds <= WARNING_5_SECONDS) {
    stage = "warning_5m";
  } else if (remainingSeconds <= WARNING_10_SECONDS) {
    stage = "warning_10m";
  }

  const progressPct =
    stage === "ready" || stage === "collected" || stage === "delayed"
      ? 100
      : Math.min(99, Math.max(1, Math.round(((totalWindowSecs - remainingSeconds) / totalWindowSecs) * 100)));

  return {
    remainingSeconds: stage === "ready" || stage === "collected" ? 0 : remainingSeconds,
    elapsedSeconds,
    formatted: formatMmSs(stage === "ready" || stage === "collected" ? 0 : remainingSeconds),
    progressPct,
    stage,
    targetMs,
  };
}
