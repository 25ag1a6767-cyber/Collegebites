import { describe, expect, it } from "vitest";
import { computeClockOffsetMs, computeServerSyncedCountdown, formatMmSs } from "./countdown";

describe("30-minute authoritative server-synced countdown", () => {
  const paidIso = "2026-12-03T10:00:00.000Z";
  const deadlineIso = "2026-12-03T10:30:00.000Z";

  it("ticks continuously second by second without resetting on refresh or device switch", () => {
    const t1 = new Date("2026-12-03T10:00:01.000Z").getTime();
    const t2 = new Date("2026-12-03T10:00:02.000Z").getTime();

    const s1 = computeServerSyncedCountdown({
      status: "PLACED",
      paidAtIso: paidIso,
      createdAtIso: paidIso,
      prepDeadlineIso: deadlineIso,
      nowMs: t1,
    });
    const s2 = computeServerSyncedCountdown({
      status: "PLACED",
      paidAtIso: paidIso,
      createdAtIso: paidIso,
      prepDeadlineIso: deadlineIso,
      nowMs: t2,
    });

    expect(s1.formatted).toBe("29:59");
    expect(s2.formatted).toBe("29:58");
    expect(s1.stage).toBe("normal");
    expect(s2.remainingSeconds).toBe(s1.remainingSeconds - 1);
  });

  it("compensates for skewed client device clocks using server_time offset", () => {
    // True server time is 10:15:00Z, but device clock is 5 minutes fast (10:20:00Z)
    const serverTimeIso = "2026-12-03T10:15:00.000Z";
    const skewedDeviceNowMs = new Date("2026-12-03T10:20:00.000Z").getTime();
    const offsetMs = computeClockOffsetMs(serverTimeIso, skewedDeviceNowMs);

    const snap = computeServerSyncedCountdown({
      status: "PLACED",
      paidAtIso: paidIso,
      createdAtIso: paidIso,
      prepDeadlineIso: deadlineIso,
      clockOffsetMs: offsetMs,
      nowMs: skewedDeviceNowMs,
    });

    expect(snap.remainingSeconds).toBe(900); // 15:00 remaining despite skewed device clock
    expect(snap.formatted).toBe("15:00");
    expect(snap.stage).toBe("normal");
  });

  it("transitions accurately through 10m warning, 5m warning, and DELAYED at 00:00", () => {
    const at10m = computeServerSyncedCountdown({
      status: "PLACED",
      paidAtIso: paidIso,
      createdAtIso: paidIso,
      prepDeadlineIso: deadlineIso,
      nowMs: new Date("2026-12-03T10:20:00.000Z").getTime(),
    });
    expect(at10m.formatted).toBe("10:00");
    expect(at10m.stage).toBe("warning_10m");

    const at5m = computeServerSyncedCountdown({
      status: "PLACED",
      paidAtIso: paidIso,
      createdAtIso: paidIso,
      prepDeadlineIso: deadlineIso,
      nowMs: new Date("2026-12-03T10:25:00.000Z").getTime(),
    });
    expect(at5m.formatted).toBe("05:00");
    expect(at5m.stage).toBe("warning_5m");

    const pastDeadline = computeServerSyncedCountdown({
      status: "PLACED",
      paidAtIso: paidIso,
      createdAtIso: paidIso,
      prepDeadlineIso: deadlineIso,
      nowMs: new Date("2026-12-03T10:34:00.000Z").getTime(),
    });
    expect(pastDeadline.formatted).toBe("00:00");
    expect(pastDeadline.remainingSeconds).toBe(0);
    expect(pastDeadline.stage).toBe("delayed");
    expect(pastDeadline.progressPct).toBe(100);
  });

  it("stays ready or collected when kitchen marks order READY even past 30 minutes", () => {
    const readyLate = computeServerSyncedCountdown({
      status: "READY",
      paidAtIso: paidIso,
      createdAtIso: paidIso,
      prepDeadlineIso: deadlineIso,
      isDelayed: true,
      nowMs: new Date("2026-12-03T10:40:00.000Z").getTime(),
    });
    expect(readyLate.stage).toBe("ready");
    expect(readyLate.formatted).toBe("00:00");
    expect(formatMmSs(59)).toBe("00:59");
  });
});
