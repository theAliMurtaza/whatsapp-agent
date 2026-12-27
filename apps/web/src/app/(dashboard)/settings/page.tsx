"use client";

import React, { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  CheckCircle2,
  AlertTriangle,
  Globe,
  RefreshCw,
  ShieldAlert,
  UserX,
} from "lucide-react";
import { apiFetch, ApiError } from "@/lib/api-client";
import { Badge, Button, Card, Input, Select } from "@/components/ui/primitives";

interface RegionPreset {
  code: string;
  name: string;
  currency: string;
  timezone: string;
  languages: string[];
  postcode_label: string;
  tax_label: string;
  default_order_limit_minor: number;
  sample_delivery_zones: Record<string, number>;
}

interface BizSettings {
  id: string;
  trading_name: string;
  status: string;
  country_code: string;
  currency: string;
  timezone: string;
  languages: string[];
  support_contact: string;
  escalation_recipient: string;
  policy_owner: string;
  delivery_zones: Record<string, number>;
  payment_terms_label: string;
  cod_limit_minor: number;
  ai_paused: boolean;
  live_enabled: boolean;
  sandbox_test_order_passed: boolean;
  chat_retention_days: number;
  missing_onboarding_items: string[];
}

interface StaffRow {
  user_id: string;
  email: string;
  full_name: string;
  role: string;
  status: string;
}

interface ChannelRow {
  id: string;
  channel_type: string;
  display_phone_number: string;
  provider_phone_id: string;
  last_health_status: string;
  verified_inbound_at: string | null;
}

interface AutomationRow {
  rule_key: string;
  display_name: string;
  enabled: boolean;
  last_run_at: string | null;
  last_outcome: string | null;
  last_attempt_count: number;
}

interface OutboxJob {
  id: string;
  event_type: string;
  event_key: string;
  status: string;
  attempt_count: number;
  last_error: string | null;
}

export default function SettingsPage() {
  const queryClient = useQueryClient();
  const [feedback, setFeedback] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const { data: presetsData } = useQuery<{ presets: RegionPreset[] }>({
    queryKey: ["region-presets"],
    queryFn: () => apiFetch("/api/v1/regions/presets"),
  });

  const { data: biz } = useQuery<BizSettings>({
    queryKey: ["business-settings"],
    queryFn: () => apiFetch("/api/v1/settings/business"),
  });

  const { data: staff = [] } = useQuery<StaffRow[]>({
    queryKey: ["staff"],
    queryFn: () => apiFetch("/api/v1/settings/staff"),
  });

  const { data: channels = [] } = useQuery<ChannelRow[]>({
    queryKey: ["channels"],
    queryFn: () => apiFetch("/api/v1/settings/channels"),
  });

  const { data: automations = [] } = useQuery<AutomationRow[]>({
    queryKey: ["automations"],
    queryFn: () => apiFetch("/api/v1/automations"),
  });

  const { data: jobs = [] } = useQuery<OutboxJob[]>({
    queryKey: ["outbox-jobs"],
    queryFn: () => apiFetch("/api/v1/ops/outbox-jobs"),
  });

  const [tradingName, setTradingName] = useState("");
  const [supportContact, setSupportContact] = useState("");
  const [currency, setCurrency] = useState("GBP");
  const [timezone, setTimezone] = useState("Europe/London");
  const [countryCode, setCountryCode] = useState("UK");
  const [zonesJson, setZonesJson] = useState("{}");

  useEffect(() => {
    if (biz) {
      setTradingName(biz.trading_name);
      setSupportContact(biz.support_contact);
      setCurrency(biz.currency);
      setTimezone(biz.timezone);
      setCountryCode(biz.country_code);
      setZonesJson(JSON.stringify(biz.delivery_zones, null, 2));
    }
  }, [biz]);

  const applyPreset = (code: string) => {
    const p = presetsData?.presets.find((x) => x.code === code);
    if (!p) return;
    setCountryCode(p.code);
    setCurrency(p.currency);
    setTimezone(p.timezone);
    setZonesJson(JSON.stringify(p.sample_delivery_zones, null, 2));
    setFeedback(`Loaded ${p.name} (${p.currency} · ${p.timezone}) preset. Click Save Settings to apply.`);
  };

  const saveSettingsMutation = useMutation({
    mutationFn: () => {
      const parsedZones = JSON.parse(zonesJson);
      return apiFetch("/api/v1/settings/business", {
        method: "PATCH",
        body: JSON.stringify({
          trading_name: tradingName,
          support_contact: supportContact,
          country_code: countryCode,
          currency,
          timezone,
          delivery_zones: parsedZones,
        }),
      });
    },
    onSuccess: () => {
      setFeedback("International store settings saved.");
      setErrorMsg(null);
      queryClient.invalidateQueries({ queryKey: ["business-settings"] });
    },
    onError: (e: unknown) =>
      setErrorMsg(e instanceof ApiError ? e.message : "Invalid settings or JSON"),
  });

  const activateMutation = useMutation({
    mutationFn: () =>
      apiFetch("/api/v1/settings/activate-live", { method: "POST" }),
    onSuccess: () => {
      setFeedback("Live responses enabled and approval recorded.");
      setErrorMsg(null);
      queryClient.invalidateQueries({ queryKey: ["business-settings"] });
    },
    onError: (e: unknown) =>
      setErrorMsg(e instanceof ApiError ? e.message : "Activation blocked"),
  });

  const revokeStaffMutation = useMutation({
    mutationFn: (userId: string) =>
      apiFetch(`/api/v1/settings/staff/${userId}/revoke`, { method: "POST" }),
    onSuccess: () => {
      setFeedback("Staff access revoked and active sessions invalidated.");
      queryClient.invalidateQueries({ queryKey: ["staff"] });
    },
  });

  const toggleRuleMutation = useMutation({
    mutationFn: ({ key, enabled }: { key: string; enabled: boolean }) =>
      apiFetch(`/api/v1/automations/${key}`, {
        method: "PATCH",
        body: JSON.stringify({ enabled }),
      }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["automations"] }),
  });

  const replayJobMutation = useMutation({
    mutationFn: (jobId: string) =>
      apiFetch(`/api/v1/ops/outbox-jobs/${jobId}/replay`, { method: "POST" }),
    onSuccess: () => {
      setFeedback("Outbox job replayed.");
      queryClient.invalidateQueries({ queryKey: ["outbox-jobs"] });
    },
  });

  return (
    <div className="max-w-7xl mx-auto space-y-5">
      <div>
        <h1 className="text-xl font-bold text-[#141c17]">
          Settings, International Regions &amp; Health
        </h1>
        <p className="text-sm text-[#4c5d53]">
          Configure UK, USA, Australia, Germany &amp; European market presets,
          onboarding readiness, staff roles, WhatsApp channels, and background
          job recovery.
        </p>
      </div>

      {feedback && (
        <div className="text-xs bg-[#e9f5ee] text-[#14532d] border border-[#bfe2cd] rounded px-3 py-2">
          {feedback}
        </div>
      )}
      {errorMsg && (
        <div
          role="alert"
          className="text-xs bg-[#fee2e2] text-[#991b1b] border border-[#fecaca] rounded px-3 py-2"
        >
          {errorMsg}
        </div>
      )}

      {/* Onboarding Readiness Checklist (FR-02..FR-04) */}
      {biz && (
        <Card className="p-4 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="text-sm font-semibold">
                Onboarding &amp; Live Activation Readiness (FR-04)
              </h2>
              <p className="text-xs text-[#4c5d53]">
                Status: <strong>{biz.status}</strong> · Live responses:{" "}
                <strong>{biz.live_enabled ? "Enabled" : "Disabled"}</strong>
              </p>
            </div>
            <Button
              onClick={() => activateMutation.mutate()}
              disabled={activateMutation.isPending}
            >
              {biz.live_enabled ? "Re-verify Live Activation" : "Enable Live Responses"}
            </Button>
          </div>
          {biz.missing_onboarding_items.length === 0 ? (
            <div className="text-xs text-[#14532d] flex items-center gap-1.5">
              <CheckCircle2 className="w-4 h-4" /> All required catalogue,
              delivery, support contact, channel, and test-order checks pass.
            </div>
          ) : (
            <ul className="text-xs text-[#92400e] bg-[#fef3c7] rounded p-3 space-y-1">
              {biz.missing_onboarding_items.map((item) => (
                <li key={item} className="flex items-center gap-1.5">
                  <AlertTriangle className="w-3.5 h-3.5 shrink-0" /> {item}
                </li>
              ))}
            </ul>
          )}
        </Card>
      )}

      {/* International Market Settings */}
      <Card className="p-4 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-sm font-semibold flex items-center gap-1.5">
            <Globe className="w-4 h-4 text-[#14532d]" /> International Store
            Configuration
          </h2>
          <div className="flex items-center gap-2 text-xs">
            <span className="text-[#4c5d53]">Load market preset:</span>
            <Select
              aria-label="International Region Preset"
              value={countryCode}
              onChange={(e) => applyPreset(e.target.value)}
            >
              {(presetsData?.presets || []).map((p) => (
                <option key={p.code} value={p.code}>
                  {p.name} ({p.currency} · {p.timezone})
                </option>
              ))}
            </Select>
          </div>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
          <div>
            <label className="block text-xs font-medium mb-1">Trading Name</label>
            <Input
              value={tradingName}
              onChange={(e) => setTradingName(e.target.value)}
            />
          </div>
          <div>
            <label className="block text-xs font-medium mb-1">Support Contact</label>
            <Input
              value={supportContact}
              onChange={(e) => setSupportContact(e.target.value)}
            />
          </div>
          <div>
            <label className="block text-xs font-medium mb-1">Currency (ISO)</label>
            <Input
              value={currency}
              onChange={(e) => setCurrency(e.target.value.toUpperCase())}
            />
          </div>
          <div>
            <label className="block text-xs font-medium mb-1">Store Timezone</label>
            <Input
              value={timezone}
              onChange={(e) => setTimezone(e.target.value)}
            />
          </div>
        </div>

        <div>
          <label className="block text-xs font-medium mb-1">
            Delivery Zones &amp; Fees (JSON in integer minor units, e.g. 500 = £5.00 / €5.00)
          </label>
          <textarea
            rows={4}
            value={zonesJson}
            onChange={(e) => setZonesJson(e.target.value)}
            className="w-full font-mono text-xs p-2.5 border border-[#cfd8d3] rounded-md"
          />
        </div>

        <Button
          onClick={() => saveSettingsMutation.mutate()}
          disabled={saveSettingsMutation.isPending}
        >
          Save Settings
        </Button>
      </Card>

      {/* Staff Roles & Channels */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <Card className="p-4 space-y-3">
          <h2 className="text-sm font-semibold">Staff &amp; Session Revocation</h2>
          <div className="divide-y divide-[#eef2ef] text-xs">
            {staff.map((s) => (
              <div
                key={s.user_id}
                className="py-2 flex items-center justify-between gap-2"
              >
                <div>
                  <div className="font-medium text-[#141c17]">{s.full_name}</div>
                  <div className="text-[#5c6f64]">
                    {s.email} · {s.role}
                  </div>
                </div>
                <div className="flex items-center gap-2">
                  <Badge variant={s.status === "active" ? "green" : "red"}>
                    {s.status}
                  </Badge>
                  {s.status === "active" && s.role !== "owner" && (
                    <Button
                      size="sm"
                      variant="danger"
                      onClick={() => revokeStaffMutation.mutate(s.user_id)}
                    >
                      <UserX className="w-3.5 h-3.5" /> Revoke
                    </Button>
                  )}
                </div>
              </div>
            ))}
          </div>
        </Card>

        <Card className="p-4 space-y-3">
          <h2 className="text-sm font-semibold">Channel Health (WhatsApp &amp; Simulator)</h2>
          <div className="divide-y divide-[#eef2ef] text-xs">
            {channels.map((ch) => (
              <div
                key={ch.id}
                className="py-2 flex items-center justify-between gap-2"
              >
                <div>
                  <div className="font-medium">{ch.display_phone_number}</div>
                  <div className="text-[#5c6f64] font-mono">
                    {ch.channel_type} · {ch.provider_phone_id}
                  </div>
                </div>
                <Badge
                  variant={
                    ch.last_health_status === "healthy" ? "green" : "amber"
                  }
                >
                  {ch.last_health_status}
                </Badge>
              </div>
            ))}
          </div>
        </Card>
      </div>

      {/* Automations & Failed Outbox Jobs (FR-22) */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4" id="jobs">
        <Card className="p-4 space-y-3">
          <h2 className="text-sm font-semibold">Automations (FR-22)</h2>
          <div className="divide-y divide-[#eef2ef] text-xs">
            {automations.map((a) => (
              <div
                key={a.rule_key}
                className="py-2 flex items-center justify-between gap-2"
              >
                <div>
                  <div className="font-medium text-[#141c17]">{a.display_name}</div>
                  <div className="text-[#5c6f64]">
                    Last outcome: {a.last_outcome || "Never run"} · Attempts:{" "}
                    {a.last_attempt_count}
                  </div>
                </div>
                <Button
                  size="sm"
                  variant={a.enabled ? "secondary" : "outline"}
                  onClick={() =>
                    toggleRuleMutation.mutate({
                      key: a.rule_key,
                      enabled: !a.enabled,
                    })
                  }
                >
                  {a.enabled ? "Enabled" : "Disabled"}
                </Button>
              </div>
            ))}
          </div>
        </Card>

        <Card className="p-4 space-y-3">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-semibold flex items-center gap-1.5">
              <ShieldAlert className="w-4 h-4 text-[#b45309]" /> Outbox Jobs &amp;
              Recovery Queue
            </h2>
          </div>
          <div className="divide-y divide-[#eef2ef] text-xs max-h-64 overflow-y-auto">
            {jobs.length === 0 && (
              <p className="text-[#6b7b72]">No outbox jobs recorded yet.</p>
            )}
            {jobs.map((j) => (
              <div
                key={j.id}
                className="py-2 flex items-center justify-between gap-2"
              >
                <div className="min-w-0">
                  <div className="font-medium truncate">{j.event_type}</div>
                  <div className="text-[#5c6f64] truncate font-mono text-[11px]">
                    {j.event_key}
                  </div>
                  {j.last_error && (
                    <div className="text-[#b91c1c] truncate">{j.last_error}</div>
                  )}
                </div>
                <div className="flex items-center gap-1.5 shrink-0">
                  <Badge
                    variant={
                      j.status === "completed"
                        ? "green"
                        : j.status === "failed_review"
                        ? "red"
                        : "neutral"
                    }
                  >
                    {j.status}
                  </Badge>
                  {j.status === "failed_review" && (
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() => replayJobMutation.mutate(j.id)}
                    >
                      <RefreshCw className="w-3 h-3" /> Replay
                    </Button>
                  )}
                </div>
              </div>
            ))}
          </div>
        </Card>
      </div>
    </div>
  );
}
