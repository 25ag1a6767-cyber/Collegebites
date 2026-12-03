import React, { useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { QRCodeSVG } from "qrcode.react";
import {
  AlertTriangle,
  BellRing,
  CheckCircle2,
  Clock,
  HelpCircle,
  PackageCheck,
  RefreshCw,
  RotateCcw,
  Utensils,
  XCircle,
} from "lucide-react";
import { api, getApiError } from "../../api/client";
import { useRealtimeSync } from "../../hooks/useRealtimeSync";
import { useAppStore } from "../../store/useAppStore";
import { useOfflineStore } from "../../store/useOfflineStore";
import { fetchWithOfflineCache, readOfflineCache, saveOfflineCache } from "../../utils/offlineSync";
import type { Order, ReceiptSnapshot } from "../../types";
import { enableBrowserPushNotifications, playOrderAlertChime, showBrowserNotification } from "../../utils/notifications";
import { computeClockOffsetMs, computeServerSyncedCountdown } from "../../utils/countdown";
import { BrandLoadingState, BrandLogo } from "../../components/branding/BrandLogo";
import { ReceiptSlip } from "../../components/receipt/ReceiptSlip";
import { Badge, Button, Card, ConfirmModal, useToast } from "../../components/ui/Primitives";
import { RealtimeStatusBadge } from "../../components/ui/RealtimeStatusBadge";
import { getPublicRazorpayKeyId, openRazorpayModal } from "../../utils/razorpay";

const LIFECYCLE_STEPS = [
  { key: "PAYMENT_PENDING", label: "Payment Pending" },
  { key: "QUEUED", label: "Paid & In Kitchen" },
  { key: "READY", label: "Ready for Pickup" },
  { key: "COLLECTED", label: "Collected" },
];

const OrderCountdownBar: React.FC<{
  order: Order;
  clockOffsetMs: number;
  onThresholdCrossed: () => void;
}> = React.memo(({ order, clockOffsetMs, onThresholdCrossed }) => {
  const isTerminal = ["READY", "COMPLETED", "CANCELLED", "REJECTED", "PAYMENT_FAILED"].includes(order.status);
  const [nowMs, setNowMs] = useState(() => Date.now());
  const syncedStagesRef = useRef<Set<string>>(new Set());

  useEffect(() => {
    if (isTerminal) return;
    const id = setInterval(() => {
      setNowMs(Date.now());
    }, 1000);
    const onVisible = () => {
      if (document.visibilityState === "visible") {
        setNowMs(Date.now());
      }
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      clearInterval(id);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [isTerminal]);

  const snap = computeServerSyncedCountdown({
    status: order.status,
    paidAtIso: order.paid_at,
    confirmedAtIso: order.confirmed_at,
    createdAtIso: order.created_at,
    prepDeadlineIso: order.prep_deadline_at,
    estimatedPickupIso: order.estimated_pickup_at,
    isDelayed: Boolean(order.is_delayed),
    clockOffsetMs,
    nowMs,
  });

  // Trigger one authoritative backend sync when crossing 10:00, 05:00, or 00:00 so
  // warnings/delay flags persist immediately even without external cron workers.
  useEffect(() => {
    if (isTerminal) return;
    if (snap.stage === "warning_10m" && !order.warning_10_sent_at && !syncedStagesRef.current.has("warning_10m")) {
      syncedStagesRef.current.add("warning_10m");
      onThresholdCrossed();
    } else if (snap.stage === "warning_5m" && !order.warning_5_sent_at && !syncedStagesRef.current.has("warning_5m")) {
      syncedStagesRef.current.add("warning_5m");
      onThresholdCrossed();
    } else if (snap.stage === "delayed" && !order.is_delayed && !syncedStagesRef.current.has("delayed")) {
      syncedStagesRef.current.add("delayed");
      onThresholdCrossed();
    }
  }, [isTerminal, snap.stage, order.warning_10_sent_at, order.warning_5_sent_at, order.is_delayed, onThresholdCrossed]);

  const barTone =
    snap.stage === "ready" || snap.stage === "collected"
      ? "bg-emerald-500"
      : snap.stage === "delayed"
      ? "bg-red-600"
      : snap.stage === "warning_5m"
      ? "bg-orange-600"
      : snap.stage === "warning_10m"
      ? "bg-amber-500"
      : "bg-[#76010d]";

  return (
    <div className="space-y-2.5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="text-xs font-semibold text-slate-700">
          {snap.stage === "ready" ? (
            <span className="text-emerald-700 font-extrabold">
              Order READY at {order.counter_name}! Present your Pickup QR code now.
            </span>
          ) : snap.stage === "delayed" ? (
            <span className="text-red-700 font-extrabold">
              30-min target passed — Order marked DELAYED (still active in kitchen queue).
            </span>
          ) : (
            <span>
              30-min Preparation Target:{" "}
              <strong className="font-mono text-sm text-[#380106]">{snap.formatted}</strong> remaining{" "}
              <span className="text-slate-500">
                (Target {new Date(snap.targetMs).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })})
              </span>
            </span>
          )}
        </div>
        <span
          className={`rounded-full px-2.5 py-0.5 text-xs font-black font-mono ${
            snap.stage === "delayed"
              ? "bg-red-100 text-red-800"
              : snap.stage === "warning_5m"
              ? "bg-orange-100 text-orange-800"
              : snap.stage === "warning_10m"
              ? "bg-amber-100 text-amber-800"
              : snap.stage === "ready"
              ? "bg-emerald-100 text-emerald-800"
              : "bg-[#fdf8f0] text-[#76010d]"
          }`}
        >
          {snap.stage === "ready" ? "READY" : snap.stage === "delayed" ? "00:00 • DELAYED" : snap.formatted}
        </span>
      </div>

      <div className="h-2.5 w-full rounded-full bg-slate-100 overflow-hidden">
        <div className={`h-full transition-all duration-500 ${barTone}`} style={{ width: `${snap.progressPct}%` }} />
      </div>

      {snap.stage === "warning_10m" && (
        <div className="flex items-start gap-2 rounded-xl border border-amber-300 bg-amber-50 px-3 py-2 text-xs text-amber-900">
          <AlertTriangle className="h-4 w-4 shrink-0 text-amber-600 mt-0.5" />
          <span>
            <strong>10-Minute Warning:</strong> Under 10 minutes left on the 30-minute preparation window. Your order
            remains queued for <strong>{order.counter_name}</strong>.
          </span>
        </div>
      )}
      {snap.stage === "warning_5m" && (
        <div className="flex items-start gap-2 rounded-xl border border-orange-300 bg-orange-50 px-3 py-2 text-xs text-orange-950">
          <AlertTriangle className="h-4 w-4 shrink-0 text-orange-600 mt-0.5" />
          <span>
            <strong>5-Minute Urgent Warning:</strong> Final 5 minutes remaining on the preparation target. The kitchen
            is finalizing your order for <strong>{order.counter_name}</strong>.
          </span>
        </div>
      )}
      {snap.stage === "delayed" && (
        <div className="flex items-start gap-2 rounded-xl border border-red-300 bg-red-50 px-3 py-2.5 text-xs text-red-950">
          <AlertTriangle className="h-4 w-4 shrink-0 text-red-600 mt-0.5" />
          <span>
            <strong>ORDER DELAYED:</strong> Preparation exceeded the 30-minute target. Your order stays prioritized in
            the active kitchen queue and your <strong>Pickup QR remains 100% valid</strong>. You will be alerted as soon
            as the kitchen marks it READY.
          </span>
        </div>
      )}
    </div>
  );
});

export const OrderTrackingPage: React.FC = () => {
  const { orderNumber } = useParams<{ orderNumber: string }>();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const { pushToast } = useToast();
  const { user, accessToken, guestOrderTokens, setSelectedCanteen } = useAppStore();
  const isOnline = useOfflineStore((s) => s.isOnline);
  const offlineCachedOrder = useMemo(
    () => (orderNumber && user?.id ? readOfflineCache<Order>(`order:${user.id}:${orderNumber}`) : null),
    [orderNumber, user?.id, isOnline]
  );

  const guestToken = orderNumber ? guestOrderTokens[orderNumber] : undefined;
  const [confirmCancelOpen, setConfirmCancelOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [notifPerm, setNotifPerm] = useState<string>(() =>
    typeof window !== "undefined" && "Notification" in window ? Notification.permission : "unsupported"
  );
  const [clockOffsetMs, setClockOffsetMs] = useState(0);
  const realtimeLiveRef = useRef(false);
  const prevTrackStateRef = useRef<{ status: string; delayed: number; warningStage: string | null; isDelayed: boolean } | null>(null);
  const effectiveToken = guestToken || undefined;
  const guestHeaders = effectiveToken ? { "X-Guest-Token": effectiveToken } : undefined;
  const canQueryOrder = Boolean(orderNumber && (accessToken || effectiveToken));

  const { data: order, error, refetch } = useQuery<Order>({
    queryKey: ["order", user?.id || "guest", orderNumber, effectiveToken],
    enabled: canQueryOrder,
    retry: false,
    queryFn: () =>
      fetchWithOfflineCache(`order:${user?.id || "guest"}:${orderNumber}`, async () => {
        const data: Order = (await api.get(`/orders/${encodeURIComponent(orderNumber!)}`, { headers: guestHeaders })).data;
        if (data?.server_time) {
          setClockOffsetMs(computeClockOffsetMs(data.server_time, Date.now()));
        }
        return data;
      }),
    refetchInterval: (query) => {
      const st = query.state.data?.status;
      if (st && ["COMPLETED", "CANCELLED", "REJECTED", "PAYMENT_FAILED"].includes(st)) return false;
      return !isOnline ? false : realtimeLiveRef.current ? 45000 : 8000;
    },
    refetchIntervalInBackground: false,
  });

  // Re-sync authoritative server time & order state on online reconnect or tab return (never extends deadline)
  useEffect(() => {
    if (!canQueryOrder) return;
    const handleResync = () => {
      if (typeof navigator !== "undefined" && navigator.onLine === false) return;
      void refetch();
    };
    const handleVisibility = () => {
      if (document.visibilityState === "visible") handleResync();
    };
    window.addEventListener("online", handleResync);
    document.addEventListener("visibilitychange", handleVisibility);
    return () => {
      window.removeEventListener("online", handleResync);
      document.removeEventListener("visibilitychange", handleVisibility);
    };
  }, [canQueryOrder, refetch]);

  const isTerminalOrder = Boolean(
    order?.status && ["COMPLETED", "CANCELLED", "REJECTED", "PAYMENT_FAILED"].includes(order.status)
  );

  const { status: orderSyncStatus, lastSyncedAt: orderLastSyncedAt } = useRealtimeSync<{ order?: Order }>({
    enabled: Boolean(order?.id && !isTerminalOrder && (accessToken || effectiveToken)),
    ssePath: order?.id ? `/realtime/orders/${order.id}/stream` : null,
    wsPath: order?.id ? `/ws/orders/${order.id}` : null,
    wsGuestToken: effectiveToken,
    queryKeys: [
      ["order", user?.id || "guest", orderNumber, effectiveToken],
      ["receipt", user?.id || "guest", orderNumber, effectiveToken],
    ],
    onSnapshot: (snap) => {
      if (snap?.order) {
        if (snap.order.server_time) {
          setClockOffsetMs(computeClockOffsetMs(snap.order.server_time, Date.now()));
        }
        if (orderNumber && user?.id) saveOfflineCache(`order:${user.id}:${orderNumber}`, snap.order);
        qc.setQueryData(["order", user?.id || "guest", orderNumber, effectiveToken], snap.order);
        if (snap.order.payment_status === "CONFIRMED") {
          qc.invalidateQueries({ queryKey: ["receipt", user?.id || "guest", orderNumber, effectiveToken] });
        }
      }
    },
  });
  realtimeLiveRef.current = orderSyncStatus === "live";

  const { data: receipt, refetch: refetchReceipt } = useQuery<ReceiptSnapshot>({
    queryKey: ["receipt", user?.id || "guest", orderNumber, effectiveToken],
    enabled: Boolean(canQueryOrder && order && order.payment_status === "CONFIRMED"),
    retry: false,
    queryFn: () =>
      fetchWithOfflineCache(`receipt:${user?.id || "guest"}:${orderNumber}`, async () =>
        (await api.get(`/tokens/receipts/${encodeURIComponent(orderNumber!)}`, { headers: guestHeaders })).data
      ),
  });

  // Real-time stream + WS handled by useRealtimeSync above

  const handleConfirmCancelOrder = async () => {
    if (!order) return;
    setBusy(true);
    try {
      await api.post(
        `/orders/${order.id}/cancel`,
        { reason: "Cancelled by customer before preparation" },
        { headers: guestHeaders }
      );
      pushToast("Order cancelled (payment record retained per policy)", "info");
      setConfirmCancelOpen(false);
      refetch();
    } catch (err) {
      pushToast(getApiError(err, "Cannot cancel order at this stage"), "error");
    } finally {
      setBusy(false);
    }
  };

  const handleSyncRazorpayStatus = async () => {
    if (!order) return;
    setBusy(true);
    try {
      const res = await api.post<Order>(`/payments/razorpay/sync/${order.id}`, {}, { headers: guestHeaders });
      if (res.data.payment_status === "CONFIRMED") {
        pushToast(`Payment verified! Pickup Token: ${res.data.pickup_token_code}`, "success");
        refetch();
        refetchReceipt();
      } else {
        pushToast("No captured Razorpay payment found yet. Complete payment or retry below.", "info");
        refetch();
      }
    } catch (err) {
      pushToast(getApiError(err, "Could not sync payment status"), "error");
    } finally {
      setBusy(false);
    }
  };

  const handleRetryOnlinePayment = async () => {
    if (!order) return;
    setBusy(true);
    try {
      const res = await api.post<Order>(
        `/payments/retry/${order.id}`,
        { payment_method: "razorpay" },
        { headers: guestHeaders }
      );
      const ordForModal =
        effectiveToken && !res.data.guest_access_token
          ? { ...res.data, guest_access_token: effectiveToken }
          : res.data;
      if (ordForModal.razorpay_order_id && getPublicRazorpayKeyId(ordForModal)) {
        const opened = await openRazorpayModal({
          order: ordForModal,
          onVerified: () => {
            pushToast("Payment verified! Pickup token issued.", "success");
            refetch();
            refetchReceipt();
          },
          onError: (err) => {
            pushToast(getApiError(err, "Razorpay payment failed"), "error");
            refetch();
          },
          onDismiss: () => pushToast("Payment window closed before completion.", "info"),
        });
        if (opened) return;
      }
      throw new Error("Live Razorpay checkout credentials are not configured in this environment.");
    } catch (err) {
      pushToast(getApiError(err, "Retry failed"), "error");
    } finally {
      setBusy(false);
    }
  };

  useEffect(() => {
    if (!order) return;
    const prev = prevTrackStateRef.current;
    const curWarning = order.warning_stage || null;
    const curDelayed = Boolean(order.is_delayed);
    if (!prev) {
      // Opening an order after a warning/delay was already issued shows persistent banners
      // without firing a false fresh toast/chime for historical events.
      prevTrackStateRef.current = {
        status: order.status,
        delayed: order.delayed_minutes,
        warningStage: curWarning,
        isDelayed: curDelayed,
      };
      return;
    }
    if (prev.status !== order.status) {
      playOrderAlertChime(order.status === "READY");
      const msg =
        order.status === "READY"
          ? `Token ${order.pickup_token_code || order.order_number} is READY at ${order.counter_name}!`
          : order.status === "COMPLETED"
          ? `Order ${order.order_number} collected. Enjoy your meal!`
          : `Order ${order.order_number} is now ${order.status}`;
      pushToast(msg, order.status === "READY" ? "success" : "info");
      void showBrowserNotification(`Order ${order.status}`, msg, `/orders/${order.order_number}`);
    } else if (curDelayed && !prev.isDelayed) {
      playOrderAlertChime(true);
      const msg = `Token ${order.pickup_token_code || order.order_number} is marked DELAYED. It stays active in the kitchen queue and your QR remains valid.`;
      pushToast(msg, "info");
      void showBrowserNotification("Order Delayed", msg, `/orders/${order.order_number}`);
    } else if (curWarning && curWarning !== prev.warningStage && curWarning !== "delayed") {
      const minsLabel = curWarning === "warning_5m" ? "5 minutes" : "10 minutes";
      const msg = `Preparation update: under ${minsLabel} remaining on target for Token ${order.pickup_token_code || order.order_number}.`;
      pushToast(msg, "info");
    } else if (order.delayed_minutes > prev.delayed) {
      playOrderAlertChime(true);
      const msg = `Order ${order.order_number} delayed (+${order.delayed_minutes}m): ${order.delay_reason || ""}`;
      pushToast(msg, "info");
      void showBrowserNotification("Order Delayed", msg, `/orders/${order.order_number}`);
    }
    prevTrackStateRef.current = {
      status: order.status,
      delayed: order.delayed_minutes,
      warningStage: curWarning,
      isDelayed: curDelayed,
    };
  }, [order, pushToast]);

  if (!canQueryOrder) {
    return (
      <div className="mx-auto max-w-md px-4 py-12">
        <Card className="p-6 text-center space-y-4">
          <h1 className="text-lg font-extrabold text-slate-900">Sign In Required</h1>
          <p className="text-xs text-slate-600">
            Order status and receipts are strictly private to the owner account. Please sign in to view your orders.
          </p>
          <div className="flex justify-center gap-2">
            <Button onClick={() => navigate("/login")}>Sign In</Button>
            <Button variant="outline" onClick={() => navigate("/orders")}>
              My Orders &amp; Receipts
            </Button>
          </div>
        </Card>
      </div>
    );
  }

  if (error) {
    return (
      <div className="mx-auto max-w-md px-4 py-12">
        <Card className="p-6 text-center space-y-4">
          <h1 className="text-lg font-extrabold text-slate-900">Access Restricted</h1>
          <p className="text-xs text-slate-600">
            This order or receipt does not belong to your signed-in account or could not be found.
          </p>
          <div className="flex justify-center gap-2">
            <Button onClick={() => navigate("/orders")}>Go to My Receipts</Button>
            {!accessToken && (
              <Button variant="outline" onClick={() => navigate("/login")}>
                Sign In
              </Button>
            )}
          </div>
        </Card>
      </div>
    );
  }

  if (!order) {
    return <BrandLoadingState message="Loading order details..." />;
  }

  const currentStage =
    order.lifecycle_stage ||
    (order.status === "COMPLETED"
      ? "COLLECTED"
      : order.status === "READY"
      ? "READY"
      : order.payment_status === "CONFIRMED"
      ? "QUEUED"
      : "PAYMENT_PENDING");
  const currentStepIdx = Math.max(0, LIFECYCLE_STEPS.findIndex((s) => s.key === currentStage));
  const isTerminalFail = ["CANCELLED", "REJECTED", "PAYMENT_FAILED"].includes(order.status);

  const handleReorderOrder = async () => {
    setBusy(true);
    try {
      let added = 0;
      for (const it of order.items) {
        if (!it.food_item_id) continue;
        const addons: { addon_id: string; quantity: number }[] = [];
        let spiceLevel: string | null = null;
        let sugarLevel: string | null = null;
        const removedIngredients: string[] = [];
        for (const c of it.customizations || []) {
          if (c.customization_type === "addon" && c.addon_id) addons.push({ addon_id: c.addon_id, quantity: c.quantity || 1 });
          else if (c.customization_type === "spice") spiceLevel = c.option_value;
          else if (c.customization_type === "sugar") sugarLevel = c.option_value;
          else if (c.customization_type === "remove_ingredient") removedIngredients.push(c.option_value);
        }
        try {
          await api.post("/carts/items", {
            canteen_id: order.canteen_id,
            food_item_id: it.food_item_id,
            variant_id: it.variant_id || null,
            quantity: it.quantity,
            spice_level: spiceLevel,
            sugar_level: sugarLevel,
            removed_ingredients: removedIngredients,
            addons,
            special_instructions: it.special_instructions || null,
          });
          added += 1;
        } catch {
          // continue adding remaining items
        }
      }
      if (added === 0) {
        pushToast("These dishes are currently unavailable to reorder", "error");
        return;
      }
      setSelectedCanteen(order.canteen_id);
      qc.invalidateQueries({ queryKey: ["cart", order.canteen_id] });
      pushToast(`Added ${added} item(s) to cart!`, "success");
      navigate("/checkout");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="mx-auto max-w-5xl px-4 py-6 space-y-6">
      {/* Status Banner */}
      <Card className="p-6 no-print">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div className="flex items-start gap-3">
            <BrandLogo size="md" className="hidden sm:inline-flex mt-0.5" />
            <div>
              <div className="text-xs font-bold uppercase text-slate-400">
                {order.canteen_name} • {order.counter_name}
              </div>
              <h1 className="text-2xl font-extrabold text-slate-900">Order {order.order_number}</h1>
              <div className="mt-1 flex flex-wrap items-center gap-2 text-xs text-slate-600">
                <Badge tone={order.payment_status === "CONFIRMED" ? "green" : "amber"}>
                  Payment: {order.payment_status}
                </Badge>
                <Badge tone={isTerminalFail ? "red" : order.status === "READY" ? "green" : order.is_delayed ? "red" : "blue"}>
                  Status: {order.status === "COMPLETED" ? "COLLECTED" : order.is_delayed && order.status !== "READY" ? "DELAYED (IN QUEUE)" : order.status}
                </Badge>
                <RealtimeStatusBadge status={orderSyncStatus} lastSyncedAt={orderLastSyncedAt} />
                {!isOnline && offlineCachedOrder?.cachedAt && (
                  <Badge tone="amber">
                    Offline Snapshot ({new Date(offlineCachedOrder.cachedAt).toLocaleTimeString()})
                  </Badge>
                )}
                {order.is_delayed && order.status !== "READY" && order.status !== "COMPLETED" && (
                  <Badge tone="red">DELAYED • QR Valid</Badge>
                )}
                {order.delayed_minutes > 0 && (
                  <Badge tone="amber">
                    Delayed +{order.delayed_minutes}m ({order.delay_reason})
                  </Badge>
                )}
              </div>
            </div>
          </div>

          {order.pickup_token_code && (
            <div className="flex items-center gap-3">
              <div className="rounded-2xl bg-[#380106] px-6 py-3 text-center text-white">
                <div className="text-[10px] font-bold uppercase tracking-widest text-[#fdedce]">Pickup Token</div>
                <div className="text-4xl font-black tracking-wider">{order.pickup_token_code}</div>
              </div>
              {order.qr_token_raw && (
                <div className="rounded-2xl border border-slate-200 bg-white p-2 text-center shadow-sm">
                  <QRCodeSVG value={order.qr_token_raw} size={74} />
                  <div className="text-[9px] font-bold text-slate-500 mt-0.5">Pickup QR</div>
                </div>
              )}
            </div>
          )}
        </div>

        {/* Live Progress Timeline */}
        {!isTerminalFail ? (
          <div className="mt-6 space-y-3">
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
              {LIFECYCLE_STEPS.map((step, idx) => {
                const reached = currentStepIdx >= idx;
                return (
                  <div
                    key={step.key}
                    className={`rounded-xl border p-2.5 text-center text-xs font-bold transition ${
                      reached
                        ? "border-emerald-500 bg-emerald-50 text-emerald-800"
                        : "border-slate-200 bg-slate-50 text-slate-400"
                    }`}
                  >
                    <div className="mx-auto mb-1 flex h-5 w-5 items-center justify-center rounded-full bg-white shadow-sm">
                      {reached ? <CheckCircle2 className="h-3.5 w-3.5 text-emerald-600" /> : <Clock className="h-3 w-3" />}
                    </div>
                    {step.label}
                  </div>
                );
              })}
            </div>
            {order.payment_status === "CONFIRMED" && order.status !== "COMPLETED" && (
              <div className="space-y-3">
                <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 rounded-2xl border border-[#76010d]/15 bg-[#fdf8f0] p-3">
                  <div>
                    <div className="text-[10px] font-bold uppercase text-slate-500">Counter Queue Position</div>
                    <div className="text-lg font-black text-[#5d010a]">
                      {order.status === "READY" ? "READY NOW" : order.queue_position ? `#${order.queue_position}` : "In Queue"}
                    </div>
                    <div className="text-[10px] text-slate-400">Live position for your counter</div>
                  </div>
                  <div>
                    <div className="text-[10px] font-bold uppercase text-slate-500">Orders Ahead at Counter</div>
                    <div className="text-lg font-black text-slate-900">
                      {order.status === "READY"
                        ? "0 orders"
                        : `${order.orders_ahead_count ?? 0} ${order.orders_ahead_count === 1 ? "order" : "orders"}`}
                    </div>
                  </div>
                  <div>
                    <div className="text-[10px] font-bold uppercase text-slate-500">Assigned Pickup Counter</div>
                    <div className="text-sm font-bold text-slate-900 truncate">
                      {order.counter_name || "Main Counter"}
                    </div>
                  </div>
                  <div>
                    <div className="text-[10px] font-bold uppercase text-slate-500">Estimated Wait (Not Guaranteed)</div>
                    <div className="flex items-center gap-1.5">
                      <span className="text-lg font-black text-emerald-700">
                        {order.status === "READY"
                          ? "Ready now"
                          : (order as any).waiting_time_available === false
                          ? (order as any).waiting_time_message || "Estimated wait unavailable."
                          : order.dynamic_wait_minutes != null || order.estimated_prep_minutes > 0
                          ? `~${order.dynamic_wait_minutes ?? order.estimated_prep_minutes + order.delayed_minutes} min`
                          : "Estimated wait unavailable."}
                      </span>
                      {order.is_priority && <Badge tone="red">PRIORITY</Badge>}
                    </div>
                    <div className="text-[10px] text-slate-400">
                      Last updated:{" "}
                      {(order as any).last_updated_at
                        ? new Date((order as any).last_updated_at).toLocaleTimeString()
                        : orderLastSyncedAt
                        ? new Date(orderLastSyncedAt).toLocaleTimeString()
                        : new Date(order.confirmed_at || order.created_at).toLocaleTimeString()}
                    </div>
                  </div>
                </div>
                <OrderCountdownBar
                  order={order}
                  clockOffsetMs={clockOffsetMs}
                  onThresholdCrossed={() => {
                    void refetch();
                  }}
                />
              </div>
            )}
          </div>
        ) : (
          <div className="mt-5 flex items-center gap-3 rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-900">
            <XCircle className="h-6 w-6 shrink-0 text-red-600" />
            <div>
              <strong>Order {order.status}:</strong>{" "}
              {order.payment_status === "CONFIRMED"
                ? "Payment record retained. Contact the college finance office for any exceptional adjustment."
                : "No confirmed payment was recorded."}
            </div>
          </div>
        )}

        <div className="mt-5 flex flex-wrap items-center justify-between gap-3 border-t border-slate-100 pt-4">
          <div className="text-xs text-slate-500 flex flex-wrap items-center gap-3">
            <span className="inline-flex items-center gap-1">
              <Utensils className="h-4 w-4" /> Est. Prep: ~{order.estimated_prep_minutes + order.delayed_minutes} mins
            </span>
            {notifPerm !== "granted" && notifPerm !== "unsupported" && (
              <button
                type="button"
                onClick={async () => {
                  const res = await enableBrowserPushNotifications();
                  setNotifPerm(Notification.permission);
                  if (res.granted) pushToast("Live Ready alerts enabled for your browser!", "success");
                }}
                className="inline-flex items-center gap-1 rounded-full bg-[#fdf8f0] border border-[#76010d]/25 px-2.5 py-0.5 text-[11px] font-bold text-[#76010d]"
              >
                <BellRing className="h-3 w-3" /> Enable Ready Alerts
              </button>
            )}
          </div>
          <div className="flex flex-wrap gap-2">
            {order.payment_status !== "CONFIRMED" && ["PAYMENT_PENDING", "PAYMENT_FAILED"].includes(order.status) && (
              <>
                <Button size="sm" variant="primary" disabled={busy || !isOnline} onClick={() => void handleRetryOnlinePayment()}>
                  <RefreshCw className="h-3.5 w-3.5" /> Pay via Razorpay
                </Button>
                {order.status === "PAYMENT_PENDING" && (
                  <Button size="sm" variant="outline" disabled={busy || !isOnline} onClick={() => void handleSyncRazorpayStatus()}>
                    Check Payment Status
                  </Button>
                )}
              </>
            )}
            {order.payment_status === "CONFIRMED" && (
              <Button
                size="sm"
                variant="outline"
                disabled={busy}
                onClick={async () => {
                  try {
                    const invSuffix = effectiveToken
                      ? `?guest_access_token=${encodeURIComponent(effectiveToken)}`
                      : "";
                    const res = await api.get(`/invoices/${order.id}/pdf${invSuffix}`, {
                      responseType: "blob",
                    });
                    const url = URL.createObjectURL(res.data);
                    const a = document.createElement("a");
                    a.href = url;
                    a.download = `Invoice-${order.order_number}.pdf`;
                    a.click();
                    URL.revokeObjectURL(url);
                  } catch (err) {
                    pushToast(getApiError(err, "Failed to download tax invoice PDF"), "error");
                  }
                }}
              >
                <PackageCheck className="h-3.5 w-3.5" /> Tax Invoice PDF
              </Button>
            )}
            {order.items.length > 0 && (
              <Button size="sm" variant="outline" disabled={busy} onClick={() => void handleReorderOrder()}>
                <RotateCcw className="h-3.5 w-3.5" /> Reorder
              </Button>
            )}
            {["PAYMENT_PENDING", "PLACED", "ACCEPTED"].includes(order.status) && (
              <Button size="sm" variant="outline" disabled={busy} onClick={() => setConfirmCancelOpen(true)}>
                Cancel Order
              </Button>
            )}
            <Link to={`/support?order_id=${order.id}`}>
              <Button size="sm" variant="ghost">
                <HelpCircle className="h-4 w-4" /> Report Issue
              </Button>
            </Link>
          </div>
        </div>

        {order.status_history && order.status_history.length > 0 && (
          <div className="mt-4 border-t border-slate-100 pt-3">
            <div className="text-[11px] font-bold uppercase text-slate-400 mb-2">Order Activity Log</div>
            <div className="flex flex-wrap gap-2">
              {order.status_history.map((h) => (
                <div key={h.id} className="rounded-lg bg-slate-50 border border-slate-200/80 px-2.5 py-1 text-[11px] text-slate-700">
                  <strong>{h.to_status}</strong> •{" "}
                  {new Date(h.created_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" })}
                  {h.reason ? ` (${h.reason})` : ""}
                </div>
              ))}
            </div>
          </div>
        )}
      </Card>

      {/* Complete Printable Receipt & QR Code */}
      {receipt ? (
        <div className="space-y-2">
          <div className="flex items-center gap-2 px-1 no-print">
            <PackageCheck className="h-5 w-5 text-emerald-600" />
            <h2 className="text-lg font-extrabold text-slate-900">Official Digital Token Slip & Payment Receipt</h2>
          </div>
          <ReceiptSlip receipt={receipt} guestToken={effectiveToken} onPrinted={() => refetchReceipt()} />
        </div>
      ) : (
        <Card className="p-6 text-center text-sm text-slate-600 no-print">
          Pickup token, QR code, and complete receipt are generated automatically once backend payment confirmation succeeds.
        </Card>
      )}

      <ConfirmModal
        open={confirmCancelOpen}
        title={`Cancel Order ${order.order_number}?`}
        message="Are you sure you want to cancel this order? Note: Paid orders cannot be refunded through the CollegeBites app per college policy."
        confirmLabel="Confirm Cancellation"
        busy={busy}
        onCancel={() => setConfirmCancelOpen(false)}
        onConfirm={handleConfirmCancelOrder}
      />
    </div>
  );
};
