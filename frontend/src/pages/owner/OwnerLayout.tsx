import React from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, BarChart3, LayoutDashboard, LogOut, RefreshCw } from "lucide-react";
import { ownerApi } from "../../api/client";
import { BrandLogo } from "../../components/branding/BrandLogo";
import { useToast } from "../../components/ui/Primitives";
import { useAppStore } from "../../store/useAppStore";

interface OwnerLayoutProps {
  title: string;
  subtitle?: string;
  backTo?: string;
  onRefresh?: () => void;
  isRefreshing?: boolean;
  children: React.ReactNode;
}

export const OwnerLayout: React.FC<OwnerLayoutProps> = ({
  title,
  subtitle,
  backTo,
  onRefresh,
  isRefreshing = false,
  children,
}) => {
  const location = useLocation();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const { pushToast } = useToast();
  const { user, logout } = useAppStore();

  const isDetailed = location.pathname.startsWith("/owner/analytics");

  const handleLogout = async () => {
    try {
      await ownerApi.post("/auth/logout");
    } catch {
      // Clear local session even if server token already expired
    }
    logout();
    qc.clear();
    pushToast("Signed out of College Owner portal.", "info");
    navigate("/owner/login", { replace: true });
  };

  return (
    <div className="min-h-screen w-full overflow-x-hidden bg-[#fdf8f0] text-slate-900 pb-20 md:pb-8">
      <header className="sticky top-0 z-40 border-b border-[#76010d]/15 bg-white/95 backdrop-blur-md">
        <div className="mx-auto flex max-w-5xl items-center justify-between gap-2 px-3.5 py-3 sm:px-6">
          <div className="flex min-w-0 items-center gap-2.5">
            {backTo ? (
              <Link
                to={backTo}
                aria-label="Back to Overview"
                className="inline-flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border border-slate-200 bg-slate-50 text-slate-700 transition hover:border-[#76010d]/30 hover:bg-[#fdf8f0] hover:text-[#76010d]"
              >
                <ArrowLeft className="h-4 w-4" />
              </Link>
            ) : (
              <BrandLogo size="sm" />
            )}
            <div className="min-w-0">
              <div className="truncate text-sm font-extrabold tracking-tight text-[#380106] sm:text-base">
                {title}
              </div>
              <div className="truncate text-[11px] font-medium text-slate-500">
                {subtitle || user?.full_name || "College Management"}
              </div>
            </div>
          </div>

          <div className="flex shrink-0 items-center gap-1.5 sm:gap-2">
            <nav aria-label="Owner Desktop Navigation" className="hidden md:flex items-center gap-1 mr-1">
              <Link
                to="/owner"
                className={`inline-flex items-center gap-1.5 rounded-xl px-3 py-2 text-xs font-bold transition ${
                  !isDetailed
                    ? "bg-[#76010d] text-white shadow-sm"
                    : "text-slate-600 hover:bg-slate-100 hover:text-slate-900"
                }`}
              >
                <LayoutDashboard className="h-3.5 w-3.5" />
                Overview
              </Link>
              <Link
                to="/owner/analytics"
                className={`inline-flex items-center gap-1.5 rounded-xl px-3 py-2 text-xs font-bold transition ${
                  isDetailed
                    ? "bg-[#76010d] text-white shadow-sm"
                    : "text-slate-600 hover:bg-slate-100 hover:text-slate-900"
                }`}
              >
                <BarChart3 className="h-3.5 w-3.5" />
                More Analytics
              </Link>
            </nav>

            {onRefresh && (
              <button
                type="button"
                onClick={onRefresh}
                disabled={isRefreshing}
                aria-label="Refresh analytics"
                title="Refresh live data"
                className="inline-flex h-10 w-10 items-center justify-center rounded-xl border border-slate-200 bg-white text-slate-700 transition hover:border-[#76010d]/30 hover:bg-[#fdf8f0] hover:text-[#76010d] disabled:opacity-50"
              >
                <RefreshCw className={`h-4 w-4 ${isRefreshing ? "animate-spin" : ""}`} />
              </button>
            )}

            <button
              type="button"
              onClick={handleLogout}
              className="inline-flex h-10 items-center gap-1.5 rounded-xl border border-slate-200 bg-white px-3 text-xs font-bold text-slate-700 transition hover:border-red-200 hover:bg-red-50 hover:text-red-700"
            >
              <LogOut className="h-4 w-4" />
              <span className="hidden sm:inline">Sign Out</span>
            </button>
          </div>
        </div>
      </header>

      <main className="mx-auto w-full max-w-5xl px-3.5 py-4 sm:px-6 sm:py-6">{children}</main>

      <nav
        aria-label="Owner Mobile Navigation"
        className="md:hidden fixed bottom-0 inset-x-0 z-40 border-t border-slate-200 bg-white/95 backdrop-blur-md shadow-[0_-4px_20px_rgba(15,23,42,0.06)] pb-[env(safe-area-inset-bottom)]"
      >
        <div className="mx-auto grid max-w-md grid-cols-2">
          <Link
            to="/owner"
            className={`flex flex-col items-center justify-center gap-1 py-2.5 text-xs font-bold transition ${
              !isDetailed ? "text-[#76010d]" : "text-slate-500"
            }`}
          >
            <LayoutDashboard className={`h-5 w-5 ${!isDetailed ? "stroke-[2.5]" : ""}`} />
            <span>Overview</span>
          </Link>
          <Link
            to="/owner/analytics"
            className={`flex flex-col items-center justify-center gap-1 py-2.5 text-xs font-bold transition ${
              isDetailed ? "text-[#76010d]" : "text-slate-500"
            }`}
          >
            <BarChart3 className={`h-5 w-5 ${isDetailed ? "stroke-[2.5]" : ""}`} />
            <span>More Analytics</span>
          </Link>
        </div>
      </nav>
    </div>
  );
};
