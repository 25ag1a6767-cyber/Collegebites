import React, { useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Html5Qrcode } from "html5-qrcode";
import { AlertTriangle, Camera, CheckCircle2, QrCode, ShieldAlert, XCircle } from "lucide-react";
import { api, getApiError } from "../../api/client";
import { useRealtimeSync } from "../../hooks/useRealtimeSync";
import { useAppStore } from "../../store/useAppStore";
import type { Canteen } from "../../types";
import { BrandLogo } from "../../components/branding/BrandLogo";
import { Badge, Button, Card, Input, Select, useToast } from "../../components/ui/Primitives";
import { RealtimeStatusBadge } from "../../components/ui/RealtimeStatusBadge";

export const PickupScannerPage: React.FC = () => {
  const { pushToast } = useToast();
  const qc = useQueryClient();
  const { user, selectedCanteenId } = useAppStore();

  const { data: canteens = [] } = useQuery<Canteen[]>({
    queryKey: ["canteens"],
    queryFn: async () => (await api.get("/canteens")).data,
  });

  const [canteenId, setCanteenId] = useState(user?.assigned_canteen_id || selectedCanteenId || "");
  const activeCanteenId = canteenId || canteens[0]?.id || "";
  const { data: canteenDetail } = useQuery<Canteen>({
    queryKey: ["canteen-detail", activeCanteenId],
    enabled: Boolean(activeCanteenId),
    queryFn: async () => (await api.get(`/canteens/${activeCanteenId}`)).data,
  });

  const { status: boardSyncStatus, lastSyncedAt: boardSyncedAt } = useRealtimeSync({
    enabled: Boolean(activeCanteenId),
    ssePath: activeCanteenId ? `/realtime/board/stream?canteen_id=${activeCanteenId}` : null,
    wsPath: activeCanteenId ? `/ws/board/${activeCanteenId}` : null,
    queryKeys: [["pickup-scanner-board", activeCanteenId]],
    onSnapshot: (snap) => {
      qc.setQueryData(["pickup-scanner-board", activeCanteenId], snap);
    },
  });

  const { data: boardData, dataUpdatedAt: boardUpdatedAt, refetch: refetchBoard } = useQuery<{
    ready_for_pickup: { token_code: string; counter_name: string; order_status: string; ready_at?: string }[];
    now_preparing: { token_code: string; counter_name: string; order_status: string }[];
  }>({
    queryKey: ["pickup-scanner-board", activeCanteenId],
    enabled: Boolean(activeCanteenId),
    staleTime: 0,
    retry: false,
    refetchInterval: () =>
      typeof navigator !== "undefined" && navigator.onLine === false
        ? false
        : boardSyncStatus === "live"
        ? 15000
        : 2000,
    refetchIntervalInBackground: false,
    queryFn: async () =>
      (await api.get(`/pickup/board/${activeCanteenId}`, { headers: { "Cache-Control": "no-cache", Pragma: "no-cache" } })).data,
  });
  const effectiveBoardSyncedAt =
    boardUpdatedAt && (!boardSyncedAt || boardUpdatedAt > boardSyncedAt.getTime())
      ? new Date(boardUpdatedAt)
      : boardSyncedAt;

  const isManagerOrAdmin = Boolean(
    user?.roles?.some((r) => ["super_admin", "college_admin", "canteen_manager"].includes(r))
  );
  const lockedCounterId = !isManagerOrAdmin && user?.assigned_counter_id ? user.assigned_counter_id : "";
  const [counterId, setCounterId] = useState(lockedCounterId);
  const effectiveCounterId = lockedCounterId || counterId;
  const [manualInput, setManualInput] = useState("");
  const [verifyMode, setVerifyMode] = useState<"auto" | "qr" | "token" | "order" | "meal_plan">("auto");
  const [lastMethod, setLastMethod] = useState<"qr_scan" | "manual_token" | "order_number">("qr_scan");
  const [result, setResult] = useState<any>(null);
  const [mealPlanResult, setMealPlanResult] = useState<any>(null);
  const [cameraActive, setCameraActive] = useState(false);
  const [busy, setBusy] = useState(false);
  const scannerRef = useRef<Html5Qrcode | null>(null);
  const scannerInputRef = useRef<HTMLInputElement | null>(null);

  const runMealPlanEligibilityCheck = async (rawCode: string) => {
    setBusy(true);
    setResult(null);
    try {
      const res = await api.post("/meal-plans/verify-eligibility", {
        canteen_id: activeCanteenId,
        qr_payload: rawCode.trim(),
        redemption_code: rawCode.trim(),
        meals_to_deduct: 1,
      });
      setMealPlanResult(res.data);
    } catch (err) {
      setMealPlanResult(null);
      pushToast(getApiError(err, "Meal plan verification failed"), "error");
    } finally {
      setBusy(false);
    }
  };

  const confirmMealPlanRedemption = async () => {
    if (!mealPlanResult?.subscription) return;
    setBusy(true);
    try {
      const sub = mealPlanResult.subscription;
      const res = await api.post("/meal-plans/redeem", {
        canteen_id: activeCanteenId,
        subscription_id: sub.id,
        redemption_code: sub.redemption_code,
        meals_to_deduct: 1,
      });
      pushToast(`Meal redeemed! ${res.data.remaining_meals_after} meals remaining for ${sub.student_name}.`, "success");
      setMealPlanResult({
        ...mealPlanResult,
        redeemed: true,
        redemption_number: res.data.redemption_number,
        subscription: res.data.subscription,
      });
    } catch (err) {
      pushToast(getApiError(err, "Meal plan redemption failed"), "error");
    } finally {
      setBusy(false);
    }
  };

  const runVerification = async (payload: { qr_payload?: string; pickup_token?: string; order_number?: string }) => {
    const rawQr = (payload.qr_payload || payload.pickup_token || "").trim();
    if (
      verifyMode === "meal_plan" ||
      rawQr.startsWith("COLLEGEBITES:MEALPLAN:") ||
      rawQr.toUpperCase().startsWith("CBMP-") ||
      rawQr.toUpperCase().startsWith("MPS-")
    ) {
      await runMealPlanEligibilityCheck(rawQr);
      return;
    }
    setBusy(true);
    setMealPlanResult(null);
    if (payload.qr_payload) setLastMethod("qr_scan");
    else if (payload.pickup_token) setLastMethod("manual_token");
    else if (payload.order_number) setLastMethod("order_number");
    try {
      const res = await api.post("/pickup/verify", {
        ...payload,
        canteen_id: activeCanteenId || null,
        counter_id: effectiveCounterId || null,
      });
      setResult(res.data);
    } catch (err) {
      pushToast(getApiError(err, "Verification error"), "error");
    } finally {
      setBusy(false);
      setTimeout(() => scannerInputRef.current?.focus(), 60);
    }
  };

  useEffect(() => {
    const hash = window.location.hash || "";
    const qs = new URLSearchParams(window.location.search);
    const hashMatch = hash.match(/token=([^&]+)/);
    const rawTok = (hashMatch ? decodeURIComponent(hashMatch[1]) : "") || qs.get("token") || "";
    if (rawTok) {
      setVerifyMode("qr");
      setManualInput(rawTok);
      void runVerification({ qr_payload: rawTok });
    }
  }, []);

  const startCamera = () => {
    setCameraActive(true);
    setTimeout(async () => {
      try {
        const html5Qr = new Html5Qrcode("cb-qr-reader");
        scannerRef.current = html5Qr;
        await html5Qr.start(
          { facingMode: "environment" },
          { fps: 10, qrbox: { width: 240, height: 240 } },
          async (decodedText) => {
            try {
              await html5Qr.stop();
            } catch {
              // ignore stop race
            }
            setCameraActive(false);
            void runVerification({ qr_payload: decodedText });
          },
          () => {}
        );
      } catch {
        setCameraActive(false);
        pushToast("Camera unavailable; use manual QR/Token lookup.", "error");
      }
    }, 100);
  };

  const stopCamera = async () => {
    try {
      await scannerRef.current?.stop();
    } catch {
      // ignore
    }
    setCameraActive(false);
  };

  useEffect(() => {
    return () => {
      scannerRef.current?.stop().catch(() => {});
    };
  }, []);

  const handleManualSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    const raw = manualInput.trim();
    if (!raw) return;
    setManualInput("");
    if (verifyMode === "meal_plan") {
      void runMealPlanEligibilityCheck(raw);
    } else if (verifyMode === "qr") {
      void runVerification({ qr_payload: raw });
    } else if (verifyMode === "token") {
      void runVerification({ pickup_token: raw });
    } else if (verifyMode === "order") {
      void runVerification({ order_number: raw });
    } else {
      // Auto USB HID QR / Token detection
      const upper = raw.toUpperCase();
      if (upper.startsWith("COLLEGEBITES:MEALPLAN:") || upper.startsWith("CBMP-") || upper.startsWith("MPS-")) {
        void runMealPlanEligibilityCheck(raw);
      } else if (raw.startsWith("CBQR.") || raw.startsWith("CBK.") || raw.includes("#token=") || raw.includes("token=")) {
        void runVerification({ qr_payload: raw });
      } else if (upper.startsWith("CB-")) {
        void runVerification({ order_number: raw });
      } else {
        void runVerification({ pickup_token: raw });
      }
    }
  };

  const confirmHandover = async () => {
    if (!result?.order_id) return;
    setBusy(true);
    try {
      await api.post("/pickup/handover", {
        order_id: result.order_id,
        counter_id: effectiveCounterId || result.counter_id || null,
        verification_method: lastMethod,
      });
      pushToast(`Handover confirmed! Token ${result.pickup_token} marked COLLECTED.`, "success");
      setResult({
        ...result,
        can_handover: false,
        order_status: "COLLECTED",
        result_code: "COLLECTED",
        message: "Food handed over and order marked COLLECTED. Ready for next scan.",
      });
      refetchBoard();
      qc.invalidateQueries({ queryKey: ["public-pickup-board"] });
    } catch (err) {
      pushToast(getApiError(err, "Handover failed"), "error");
    } finally {
      setBusy(false);
      setTimeout(() => scannerInputRef.current?.focus(), 60);
    }
  };

  return (
    <div className="mx-auto max-w-4xl px-4 py-6 space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl bg-[#380106] p-4 text-white">
        <div className="flex items-center gap-3">
          <BrandLogo size="md" variant="dark" />
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="text-xl font-extrabold">QR Pickup Verification & Handover</h1>
              <RealtimeStatusBadge status={boardSyncStatus} lastSyncedAt={effectiveBoardSyncedAt} darkSurface connectedLabel="Live • 1s" />
            </div>
            <p className="text-xs text-[#fdedce]/80">
              Scanning verifies authenticity separately — staff must explicitly confirm food handover.
            </p>
          </div>
        </div>
        <div className="flex gap-2">
          <Select
            value={activeCanteenId}
            onChange={(e) => {
              setCanteenId(e.target.value);
              setCounterId("");
            }}
            className="w-44 bg-slate-800 border-slate-700 text-white"
          >
            {canteens.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
          </Select>
          <Select
            value={effectiveCounterId}
            disabled={Boolean(lockedCounterId)}
            onChange={(e) => setCounterId(e.target.value)}
            className="w-48 bg-slate-800 border-slate-700 text-white"
          >
            {!lockedCounterId && <option value="">Any Counter (Manager)</option>}
            {canteenDetail?.counters?.map((cnt) => (
              <option key={cnt.id} value={cnt.id}>
                {cnt.name} {lockedCounterId === cnt.id ? "(Locked)" : ""}
              </option>
            ))}
          </Select>
        </div>
      </div>

      <div className="grid gap-6 md:grid-cols-2">
        <Card className="p-5 space-y-4">
          <div className="flex items-center justify-between">
            <h2 className="font-bold text-slate-900">1. Scan QR or Enter Token</h2>
            {!cameraActive ? (
              <Button size="sm" variant="primary" onClick={startCamera}>
                <Camera className="h-4 w-4" /> Open Camera Scanner
              </Button>
            ) : (
              <Button size="sm" variant="danger" onClick={stopCamera}>
                Stop Camera
              </Button>
            )}
          </div>

          {cameraActive && <div id="cb-qr-reader" className="overflow-hidden rounded-xl border border-slate-300" />}

          <form onSubmit={handleManualSubmit} className="space-y-3 border-t border-slate-100 pt-3">
            <div className="flex flex-wrap gap-1.5">
              {[
                { k: "auto", l: "USB QR / Auto" },
                { k: "qr", l: "Pickup QR" },
                { k: "token", l: "Token" },
                { k: "order", l: "Order No" },
                { k: "meal_plan", l: "Meal Plan" },
              ].map((m) => (
                <button
                  key={m.k}
                  type="button"
                  onClick={() => setVerifyMode(m.k as any)}
                  className={`flex-1 rounded-lg py-1.5 px-2 text-xs font-bold ${
                    verifyMode === m.k ? "bg-[#380106] text-white" : "bg-slate-100 text-slate-600"
                  }`}
                >
                  {m.l}
                </button>
              ))}
            </div>
            <Input
              ref={scannerInputRef}
              autoFocus
              value={manualInput}
              onChange={(e) => setManualInput(e.target.value)}
              placeholder={
                verifyMode === "auto"
                  ? "Focus here for USB QR Scanner (CBQR..., Token A001, Order CB-...)"
                  : verifyMode === "token"
                  ? "e.g. A001"
                  : verifyMode === "order"
                  ? "e.g. CB-20261121-000001"
                  : verifyMode === "meal_plan"
                  ? "e.g. CBMP-1A2B3C4D or scan Meal Plan QR"
                  : "Paste Customer Pickup QR URL or CBQR...."
              }
            />
            <Button type="submit" className="w-full" disabled={busy}>
              <QrCode className="h-4 w-4" />
              {verifyMode === "meal_plan" ? "Verify Student Meal Plan Pass" : "Verify Customer Pickup QR / Token"}
            </Button>
          </form>
        </Card>

        <Card className="p-5 space-y-4">
          <h2 className="font-bold text-slate-900">2. Verification & Handover</h2>
          {mealPlanResult ? (
            <div className="space-y-3 text-xs">
              <div className="rounded-xl border border-emerald-300 bg-emerald-50 p-3.5 text-emerald-950 space-y-1">
                <div className="font-extrabold text-sm flex items-center gap-1.5">
                  <CheckCircle2 className="h-4 w-4 text-emerald-600" />
                  {mealPlanResult.redeemed ? "MEAL REDEEMED & DEDUCTED" : "ELIGIBLE STUDENT MEAL PLAN PASS"}
                </div>
                <div>Student: <strong>{mealPlanResult.subscription?.student_name}</strong></div>
                <div>Plan: <strong>{mealPlanResult.subscription?.meal_plan_name}</strong> ({mealPlanResult.subscription?.subscription_number})</div>
                <div>
                  Remaining Balance:{" "}
                  <strong className="text-base text-emerald-800">
                    {mealPlanResult.subscription?.remaining_meals} / {mealPlanResult.subscription?.total_meals} Meals
                  </strong>
                </div>
                {mealPlanResult.redemption_number && (
                  <div className="font-mono font-bold text-emerald-900">Redemption Receipt: {mealPlanResult.redemption_number}</div>
                )}
              </div>
              {!mealPlanResult.redeemed && (
                <Button
                  variant="success"
                  size="lg"
                  className="w-full"
                  disabled={busy}
                  onClick={confirmMealPlanRedemption}
                >
                  <CheckCircle2 className="h-4 w-4" /> Confirm Meal Redemption (-1 Meal)
                </Button>
              )}
            </div>
          ) : !result ? (
            <div className="py-12 text-center text-xs text-slate-400">
              Scan customer QR code or enter pickup token to inspect items & payment status.
            </div>
          ) : (
            <div className="space-y-4">
              <div
                className={`flex items-start gap-3 rounded-xl border p-3.5 text-sm ${
                  result.can_handover || result.result_code === "COMPLETED" || result.result_code === "COLLECTED"
                    ? "border-emerald-300 bg-emerald-50 text-emerald-900"
                    : result.result_code === "ORDER_NOT_READY" || result.result_code === "WRONG_COUNTER"
                    ? "border-amber-300 bg-amber-50 text-amber-950"
                    : "border-red-300 bg-red-50 text-red-900"
                }`}
              >
                {result.can_handover || result.result_code === "COMPLETED" || result.result_code === "COLLECTED" ? (
                  <CheckCircle2 className="h-5 w-5 shrink-0 text-emerald-600" />
                ) : result.result_code === "ORDER_NOT_READY" || result.result_code === "WRONG_COUNTER" ? (
                  <AlertTriangle className="h-5 w-5 shrink-0 text-amber-600" />
                ) : (
                  <XCircle className="h-5 w-5 shrink-0 text-red-600" />
                )}
                <div>
                  <div className="font-extrabold">{result.result_code}</div>
                  <div className="text-xs mt-0.5">{result.message}</div>
                  {result.previous_handover_at && (
                    <div className="text-xs font-bold mt-1">
                      Collected previously at: {new Date(result.previous_handover_at).toLocaleString()}
                    </div>
                  )}
                </div>
              </div>

              {result.order_number && (
                <div className="space-y-2 text-xs">
                  <div className="flex justify-between">
                    <span className="text-slate-500">Order / Token:</span>
                    <span className="font-extrabold text-slate-900">
                      {result.order_number} / {result.pickup_token}
                    </span>
                  </div>
                  <div className="flex justify-between">
                    <span className="text-slate-500">Assigned Counter:</span>
                    <span className="font-bold text-slate-900">{result.counter_name}</span>
                  </div>
                  <div className="flex justify-between">
                    <span className="text-slate-500">Payment / Status:</span>
                    <span className="flex gap-1.5">
                      <Badge tone="green">{result.payment_status}</Badge>
                      <Badge tone="blue">{result.order_status}</Badge>
                    </span>
                  </div>

                  {result.items?.length > 0 && (
                    <div className="rounded-xl border border-slate-200 bg-slate-50 p-3 space-y-1.5">
                      <div className="font-bold uppercase text-[10px] text-slate-500">Items to Hand Over</div>
                      {result.items.map((it: any, i: number) => (
                        <div key={i} className="font-semibold text-slate-900">
                          {it.quantity}× {it.item_name} {it.variant_name ? `(${it.variant_name})` : ""}
                          {it.customizations?.length > 0 && (
                            <div className="pl-3 font-normal text-slate-600">{it.customizations.join(", ")}</div>
                          )}
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )}

              {result.can_handover && (
                <Button variant="success" size="lg" className="w-full" disabled={busy} onClick={confirmHandover}>
                  <ShieldAlert className="h-4 w-4" /> Confirm Food Handover (Mark COLLECTED)
                </Button>
              )}
            </div>
          )}
        </Card>
      </div>

      <Card className="p-4 space-y-3">
        <div className="flex items-center justify-between">
          <h2 className="font-bold text-slate-900">
            Ready for Handover ({boardData?.ready_for_pickup?.length || 0})
          </h2>
          <Badge tone="blue">{boardData?.now_preparing?.length || 0} Preparing</Badge>
        </div>
        {!boardData?.ready_for_pickup?.length ? (
          <div className="text-xs text-slate-500">No tokens currently marked READY in this canteen.</div>
        ) : (
          <div className="flex flex-wrap gap-2">
            {boardData.ready_for_pickup.map((t) => (
              <button
                key={t.token_code}
                type="button"
                onClick={() => {
                  setVerifyMode("token");
                  setManualInput(t.token_code);
                  void runVerification({ pickup_token: t.token_code });
                }}
                className="rounded-xl border border-emerald-300 bg-emerald-50 px-3 py-2 text-left hover:bg-emerald-100 transition"
              >
                <div className="font-extrabold text-sm text-emerald-950">{t.token_code}</div>
                <div className="text-[11px] text-emerald-700">{t.counter_name}</div>
              </button>
            ))}
          </div>
        )}
      </Card>
    </div>
  );
};
