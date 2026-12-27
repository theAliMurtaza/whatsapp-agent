"use client";

import React, { useState } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  LayoutDashboard,
  MessageSquare,
  Package,
  ShoppingBag,
  Users,
  BookOpen,
  Settings,
  FlaskConical,
  PanelLeftClose,
  PanelLeftOpen,
  PauseCircle,
  PlayCircle,
  LogOut,
  Menu,
  X,
  Globe,
  Cpu,
} from "lucide-react";
import { apiFetch } from "@/lib/api-client";
import { useAuthMe } from "@/lib/use-auth";
import { Badge, Button, Select } from "@/components/ui/primitives";
import { cn } from "@/lib/utils";

const NAV_ITEMS = [
  { href: "/", label: "Overview", icon: LayoutDashboard },
  { href: "/inbox", label: "Live Inbox", icon: MessageSquare },
  { href: "/catalog", label: "Products", icon: Package },
  { href: "/orders", label: "Orders", icon: ShoppingBag },
  { href: "/customers", label: "Customers", icon: Users },
  { href: "/knowledge", label: "Knowledge & Testing", icon: BookOpen },
  { href: "/simulator", label: "Chat Simulator", icon: FlaskConical },
  { href: "/settings", label: "Settings & Health", icon: Settings },
];

export default function DashboardLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  const pathname = usePathname();
  const router = useRouter();
  const queryClient = useQueryClient();
  const { data: me, isLoading, isError } = useAuthMe();
  const [collapsed, setCollapsed] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);

  const { data: biz } = useQuery<{
    id: string;
    trading_name: string;
    currency: string;
    timezone: string;
    country_code: string;
    ai_paused: boolean;
    is_demo: boolean;
  }>({
    queryKey: ["business-settings", me?.active_business_id],
    queryFn: () => apiFetch("/api/v1/settings/business"),
    enabled: Boolean(me?.active_business_id),
  });

  const switchMutation = useMutation({
    mutationFn: (businessId: string) =>
      apiFetch("/api/v1/auth/switch-business", {
        method: "POST",
        body: JSON.stringify({ business_id: businessId }),
      }),
    onSuccess: () => {
      queryClient.invalidateQueries();
    },
  });

  const pauseMutation = useMutation({
    mutationFn: (paused: boolean) =>
      apiFetch(`/api/v1/settings/pause-ai?paused=${paused}`, {
        method: "POST",
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["business-settings"] });
    },
  });

  const logoutMutation = useMutation({
    mutationFn: () => apiFetch("/api/v1/auth/logout", { method: "POST" }),
    onSuccess: () => {
      queryClient.clear();
      router.push("/login");
    },
  });

  if (isLoading) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-[#f7f8f7] text-sm text-[#4c5d53]">
        Loading CommercePilot AI workspace...
      </div>
    );
  }

  if (isError || !me) {
    if (typeof window !== "undefined") {
      router.replace("/login");
    }
    return (
      <div className="min-h-screen flex items-center justify-center bg-[#f7f8f7] text-sm text-[#4c5d53]">
        Redirecting to sign in...
      </div>
    );
  }

  return (
    <div className="min-h-screen flex flex-col bg-[#f7f8f7]">
      {/* Unmistakable Simulator / Demo Mode Banner */}
      {(me.demo_mode || biz?.is_demo) && (
        <div
          role="status"
          className="bg-[#fef3c7] border-b border-[#f59e0b]/40 px-4 py-1.5 text-xs font-medium text-[#78350f] flex flex-wrap items-center justify-between gap-2"
        >
          <div className="flex items-center gap-2">
            <FlaskConical className="w-3.5 h-3.5 shrink-0" />
            <span>
              <strong>DEMO / SIMULATOR ENVIRONMENT</strong> — External WhatsApp sends are{" "}
              {me.whatsapp_external_sends_enabled ? "ENABLED" : "DISABLED (captured locally)"}. Fictional
              international store data only.
            </span>
          </div>
          <div className="flex items-center gap-2">
            <Badge variant="blue" className="text-[11px]">
              <Cpu className="w-3 h-3 mr-1" />
              LLM: {me.llm_provider}
            </Badge>
            <Link
              href="/simulator?startDemo=1"
              className="underline font-semibold hover:text-[#451a03]"
            >
              Start demo conversation →
            </Link>
          </div>
        </div>
      )}

      <div className="flex flex-1 min-h-0">
        {/* Desktop Collapsible Sidebar */}
        <aside
          aria-label="Primary Navigation"
          className={cn(
            "hidden md:flex flex-col bg-white border-r border-[#dfe5e1] transition-all duration-150 shrink-0",
            collapsed ? "w-16" : "w-60"
          )}
        >
          <div className="h-14 px-3 border-b border-[#dfe5e1] flex items-center justify-between">
            {!collapsed && (
              <div className="min-w-0">
                <div className="text-sm font-bold text-[#14532d] tracking-tight truncate">
                  CommercePilot AI
                </div>
                <div className="text-[11px] text-[#5c6f64] truncate flex items-center gap-1">
                  <Globe className="w-3 h-3" /> UK · USA · AU · EU
                </div>
              </div>
            )}
            <button
              type="button"
              onClick={() => setCollapsed((c) => !c)}
              aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
              className="p-1.5 rounded-md text-[#4c5d53] hover:bg-[#f1f4f2]"
            >
              {collapsed ? (
                <PanelLeftOpen className="w-4 h-4" />
              ) : (
                <PanelLeftClose className="w-4 h-4" />
              )}
            </button>
          </div>

          <nav className="flex-1 p-2 space-y-0.5 overflow-y-auto">
            {NAV_ITEMS.map((item) => {
              const Icon = item.icon;
              const active =
                item.href === "/"
                  ? pathname === "/"
                  : pathname.startsWith(item.href);
              return (
                <Link
                  key={item.href}
                  href={item.href}
                  className={cn(
                    "flex items-center gap-2.5 px-2.5 py-2 rounded-md text-sm font-medium transition-colors",
                    active
                      ? "bg-[#e9f5ee] text-[#14532d]"
                      : "text-[#3a4a41] hover:bg-[#f1f4f2]"
                  )}
                  title={collapsed ? item.label : undefined}
                >
                  <Icon className="w-4 h-4 shrink-0" />
                  {!collapsed && <span className="truncate">{item.label}</span>}
                </Link>
              );
            })}
          </nav>

          <div className="p-3 border-t border-[#dfe5e1] space-y-2">
            {!collapsed && (
              <div className="text-xs text-[#4c5d53] truncate">
                <div className="font-medium text-[#141c17] truncate">
                  {me.full_name}
                </div>
                <div className="truncate">{me.active_role}</div>
              </div>
            )}
            <Button
              variant="ghost"
              size="sm"
              className="w-full justify-start text-[#4c5d53]"
              onClick={() => logoutMutation.mutate()}
            >
              <LogOut className="w-4 h-4 shrink-0" />
              {!collapsed && <span>Sign out</span>}
            </Button>
          </div>
        </aside>

        {/* Mobile Drawer */}
        {mobileOpen && (
          <div className="fixed inset-0 z-50 md:hidden flex">
            <div
              className="fixed inset-0 bg-black/30"
              onClick={() => setMobileOpen(false)}
            />
            <div className="relative z-10 w-64 max-w-[80vw] bg-white h-full flex flex-col border-r border-[#dfe5e1]">
              <div className="h-14 px-4 border-b border-[#dfe5e1] flex items-center justify-between">
                <span className="font-bold text-[#14532d]">CommercePilot AI</span>
                <button
                  type="button"
                  onClick={() => setMobileOpen(false)}
                  aria-label="Close navigation menu"
                  className="p-1.5 rounded-md hover:bg-[#f1f4f2]"
                >
                  <X className="w-5 h-5" />
                </button>
              </div>
              <nav className="flex-1 p-2 space-y-1 overflow-y-auto">
                {NAV_ITEMS.map((item) => {
                  const Icon = item.icon;
                  const active =
                    item.href === "/"
                      ? pathname === "/"
                      : pathname.startsWith(item.href);
                  return (
                    <Link
                      key={item.href}
                      href={item.href}
                      onClick={() => setMobileOpen(false)}
                      className={cn(
                        "flex items-center gap-3 px-3 py-2.5 rounded-md text-sm font-medium",
                        active
                          ? "bg-[#e9f5ee] text-[#14532d]"
                          : "text-[#3a4a41] hover:bg-[#f1f4f2]"
                      )}
                    >
                      <Icon className="w-4 h-4" />
                      <span>{item.label}</span>
                    </Link>
                  );
                })}
              </nav>
              <div className="p-3 border-t border-[#dfe5e1]">
                <Button
                  variant="outline"
                  size="sm"
                  className="w-full"
                  onClick={() => logoutMutation.mutate()}
                >
                  <LogOut className="w-4 h-4" /> Sign out
                </Button>
              </div>
            </div>
          </div>
        )}

        {/* Main Column */}
        <div className="flex-1 flex flex-col min-w-0">
          <header className="h-14 bg-white border-b border-[#dfe5e1] px-3 md:px-6 flex items-center justify-between gap-2 shrink-0">
            <div className="flex items-center gap-2 min-w-0">
              <button
                type="button"
                onClick={() => setMobileOpen(true)}
                aria-label="Open navigation menu"
                className="md:hidden p-2 rounded-md text-[#3a4a41] hover:bg-[#f1f4f2]"
              >
                <Menu className="w-5 h-5" />
              </button>

              {me.memberships.length > 0 ? (
                <Select
                  aria-label="Active Merchant Store"
                  value={me.active_business_id || ""}
                  onChange={(e) => switchMutation.mutate(e.target.value)}
                  className="max-w-[230px] text-xs sm:text-sm font-medium"
                >
                  {me.memberships.map((m) => (
                    <option key={m.business_id} value={m.business_id}>
                      {m.trading_name} ({m.currency})
                    </option>
                  ))}
                </Select>
              ) : (
                <span className="text-sm font-semibold truncate">
                  {biz?.trading_name || "Platform Operator"}
                </span>
              )}

              {biz && (
                <Badge variant="neutral" className="hidden lg:inline-flex">
                  {biz.country_code} · {biz.currency} · {biz.timezone}
                </Badge>
              )}
            </div>

            <div className="flex items-center gap-2 shrink-0">
              <Link href="/simulator?startDemo=1">
                <Button variant="secondary" size="sm">
                  <FlaskConical className="w-3.5 h-3.5" />
                  <span className="hidden sm:inline">Start demo</span>
                </Button>
              </Link>

              {me.active_role === "owner" && biz && (
                <Button
                  variant={biz.ai_paused ? "danger" : "outline"}
                  size="sm"
                  onClick={() => pauseMutation.mutate(!biz.ai_paused)}
                  disabled={pauseMutation.isPending}
                >
                  {biz.ai_paused ? (
                    <>
                      <PlayCircle className="w-3.5 h-3.5" />
                      <span>AI Paused — Resume</span>
                    </>
                  ) : (
                    <>
                      <PauseCircle className="w-3.5 h-3.5" />
                      <span className="hidden sm:inline">Pause AI</span>
                    </>
                  )}
                </Button>
              )}
            </div>
          </header>

          <main className="flex-1 p-3 sm:p-5 md:p-6 overflow-x-hidden">
            {children}
          </main>
        </div>
      </div>
    </div>
  );
}
