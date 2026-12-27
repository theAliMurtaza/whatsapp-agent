"use client";

import React, { useState } from "react";
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import {
  ShoppingBag,
  PoundSterling,
  MessageSquareWarning,
  AlertTriangle,
  XCircle,
  Download,
  ArrowUpRight,
} from "lucide-react";
import { API_BASE_URL, apiFetch } from "@/lib/api-client";
import { Badge, Button, Card, Input } from "@/components/ui/primitives";

interface RateMetric {
  numerator: number;
  denominator: number;
  percentage: number | null;
  display: string;
}

interface ReportingSummary {
  business_id: string;
  timezone: string;
  currency: string;
  date_from: string;
  date_to: string;
  calculated_at: string;
  include_simulator: boolean;
  confirmed_orders_count: number;
  cancelled_orders_count: number;
  booked_value_minor: number;
  booked_value_formatted: string;
  collected_cash_minor: number;
  collected_cash_formatted: string;
  open_handovers_count: number;
  low_stock_variants_count: number;
  failed_sends_count: number;
  quote_conversion: RateMetric;
  return_rate: RateMetric;
  unresolved_shipments_count: number;
  response_time_median_seconds: number | null;
  response_time_p95_seconds: number | null;
  llm_provider: string;
}

export default function OverviewPage() {
  const today = new Date().toISOString().slice(0, 10);
  const thirtyDaysAgo = new Date(Date.now() - 30 * 86400_000)
    .toISOString()
    .slice(0, 10);

  const [dateFrom, setDateFrom] = useState(thirtyDaysAgo);
  const [dateTo, setDateTo] = useState(today);
  const [includeSimulator, setIncludeSimulator] = useState(true);

  const { data, isLoading, isError, refetch } = useQuery<ReportingSummary>({
    queryKey: ["reporting-summary", dateFrom, dateTo, includeSimulator],
    queryFn: () =>
      apiFetch<ReportingSummary>(
        `/api/v1/reports/summary?date_from=${dateFrom}&date_to=${dateTo}&include_simulator=${includeSimulator}`
      ),
  });

  const csvUrl = `${API_BASE_URL}/api/v1/reports/summary.csv?date_from=${dateFrom}&date_to=${dateTo}&include_simulator=${includeSimulator}`;

  return (
    <div className="max-w-7xl mx-auto space-y-5">
      <div className="flex flex-col sm:flex-row sm:items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-[#141c17]">Merchant Overview</h1>
          <p className="text-sm text-[#4c5d53]">
            All figures derive directly from persisted PostgreSQL records
            {data ? ` (${data.timezone} · ${data.currency})` : ""}.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Input
            type="date"
            aria-label="Date from"
            value={dateFrom}
            onChange={(e) => setDateFrom(e.target.value)}
            className="w-36"
          />
          <span className="text-xs text-[#4c5d53]">to</span>
          <Input
            type="date"
            aria-label="Date to"
            value={dateTo}
            onChange={(e) => setDateTo(e.target.value)}
            className="w-36"
          />
          <label className="inline-flex items-center gap-1.5 text-xs text-[#3a4a41] bg-white border border-[#cfd8d3] rounded-md px-2.5 h-9 cursor-pointer">
            <input
              type="checkbox"
              checked={includeSimulator}
              onChange={(e) => setIncludeSimulator(e.target.checked)}
            />
            Include simulator traffic
          </label>
          <a href={csvUrl} target="_blank" rel="noreferrer">
            <Button variant="outline" size="md">
              <Download className="w-4 h-4" /> Export CSV
            </Button>
          </a>
        </div>
      </div>

      {isLoading && (
        <Card className="p-6 text-sm text-[#4c5d53]">
          Loading pilot metrics...
        </Card>
      )}
      {isError && (
        <Card className="p-6 text-sm text-[#991b1b] flex items-center justify-between">
          <span>Unable to load reporting summary.</span>
          <Button variant="outline" size="sm" onClick={() => refetch()}>
            Retry
          </Button>
        </Card>
      )}

      {data && (
        <>
          {!data.include_simulator && (
            <div className="text-xs text-[#4c5d53] bg-white border border-[#dfe5e1] rounded-md px-3 py-2">
              Showing <strong>live production traffic only</strong> (FR-23: simulator
              orders and duplicate events are excluded). Toggle &ldquo;Include simulator
              traffic&rdquo; above to inspect demo walkthrough orders.
            </div>
          )}

          {/* Actionable KPI Cards — each links directly to filtered records */}
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3">
            <Link href="/orders?status=confirmed" className="block group">
              <Card className="p-4 h-full hover:border-[#14532d] transition-colors">
                <div className="flex items-center justify-between text-xs text-[#4c5d53]">
                  <span>Confirmed Orders</span>
                  <ShoppingBag className="w-4 h-4 text-[#14532d]" />
                </div>
                <div className="mt-2 text-2xl font-bold text-[#141c17]">
                  {data.confirmed_orders_count}
                </div>
                <div className="mt-1 text-xs text-[#5c6f64] flex items-center justify-between">
                  <span>{data.cancelled_orders_count} cancelled</span>
                  <ArrowUpRight className="w-3.5 h-3.5 opacity-60 group-hover:opacity-100" />
                </div>
              </Card>
            </Link>

            <Link href="/orders" className="block group">
              <Card className="p-4 h-full hover:border-[#14532d] transition-colors">
                <div className="flex items-center justify-between text-xs text-[#4c5d53]">
                  <span>Booked Value</span>
                  <PoundSterling className="w-4 h-4 text-[#14532d]" />
                </div>
                <div className="mt-2 text-2xl font-bold text-[#141c17]">
                  {data.booked_value_formatted}
                </div>
                <div className="mt-1 text-xs text-[#5c6f64] flex items-center justify-between">
                  <span>Collected: {data.collected_cash_formatted}</span>
                  <ArrowUpRight className="w-3.5 h-3.5 opacity-60 group-hover:opacity-100" />
                </div>
              </Card>
            </Link>

            <Link href="/inbox?mode=human" className="block group">
              <Card className="p-4 h-full hover:border-[#b45309] transition-colors">
                <div className="flex items-center justify-between text-xs text-[#4c5d53]">
                  <span>Open Handovers</span>
                  <MessageSquareWarning className="w-4 h-4 text-[#b45309]" />
                </div>
                <div className="mt-2 text-2xl font-bold text-[#141c17]">
                  {data.open_handovers_count}
                </div>
                <div className="mt-1 text-xs text-[#5c6f64] flex items-center justify-between">
                  <span>Needs staff action</span>
                  <ArrowUpRight className="w-3.5 h-3.5 opacity-60 group-hover:opacity-100" />
                </div>
              </Card>
            </Link>

            <Link href="/catalog?lowStock=1" className="block group">
              <Card className="p-4 h-full hover:border-[#b45309] transition-colors">
                <div className="flex items-center justify-between text-xs text-[#4c5d53]">
                  <span>Low Stock SKUs</span>
                  <AlertTriangle className="w-4 h-4 text-[#b45309]" />
                </div>
                <div className="mt-2 text-2xl font-bold text-[#141c17]">
                  {data.low_stock_variants_count}
                </div>
                <div className="mt-1 text-xs text-[#5c6f64] flex items-center justify-between">
                  <span>At or below threshold</span>
                  <ArrowUpRight className="w-3.5 h-3.5 opacity-60 group-hover:opacity-100" />
                </div>
              </Card>
            </Link>

            <Link href="/settings#jobs" className="block group">
              <Card className="p-4 h-full hover:border-[#b91c1c] transition-colors">
                <div className="flex items-center justify-between text-xs text-[#4c5d53]">
                  <span>Failed Sends</span>
                  <XCircle className="w-4 h-4 text-[#b91c1c]" />
                </div>
                <div className="mt-2 text-2xl font-bold text-[#141c17]">
                  {data.failed_sends_count}
                </div>
                <div className="mt-1 text-xs text-[#5c6f64] flex items-center justify-between">
                  <span>Review queue</span>
                  <ArrowUpRight className="w-3.5 h-3.5 opacity-60 group-hover:opacity-100" />
                </div>
              </Card>
            </Link>
          </div>

          {/* Pilot Measurement Table (FR-23) */}
          <Card className="overflow-hidden">
            <div className="px-4 py-3 border-b border-[#dfe5e1] flex items-center justify-between">
              <h2 className="text-sm font-semibold text-[#141c17]">
                Pilot Measurement Indicators (FR-23)
              </h2>
              <Badge variant="neutral">
                Calculated {new Date(data.calculated_at).toLocaleTimeString()}
              </Badge>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead className="bg-[#f7f8f7] text-xs text-[#4c5d53] border-b border-[#dfe5e1]">
                  <tr>
                    <th className="text-left px-4 py-2.5 font-semibold">Measure</th>
                    <th className="text-left px-4 py-2.5 font-semibold">Observed Value</th>
                    <th className="text-left px-4 py-2.5 font-semibold">Definition &amp; Cohort Note</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#eef2ef]">
                  <tr>
                    <td className="px-4 py-3 font-medium">Quote conversion</td>
                    <td className="px-4 py-3 font-semibold text-[#14532d]">
                      {data.quote_conversion.display}
                    </td>
                    <td className="px-4 py-3 text-xs text-[#4c5d53]">
                      Distinct carts confirmed within 24h of first quote / mature quoted carts
                    </td>
                  </tr>
                  <tr>
                    <td className="px-4 py-3 font-medium">Booked vs. Collected</td>
                    <td className="px-4 py-3 font-semibold">
                      {data.booked_value_formatted} booked ·{" "}
                      {data.collected_cash_formatted} collected
                    </td>
                    <td className="px-4 py-3 text-xs text-[#4c5d53]">
                      Confirmed order totals less cancellations; collected payments tracked separately
                    </td>
                  </tr>
                  <tr>
                    <td className="px-4 py-3 font-medium">Return rate</td>
                    <td className="px-4 py-3 font-semibold">
                      {data.return_rate.display}
                    </td>
                    <td className="px-4 py-3 text-xs text-[#4c5d53]">
                      Returned / (delivered + returned) in dispatch cohort ·{" "}
                      <strong>{data.unresolved_shipments_count}</strong> unresolved in-transit
                    </td>
                  </tr>
                  <tr>
                    <td className="px-4 py-3 font-medium">Response time</td>
                    <td className="px-4 py-3 font-semibold">
                      {data.response_time_median_seconds !== null
                        ? `Median ${data.response_time_median_seconds}s · p95 ${data.response_time_p95_seconds}s`
                        : "No data"}
                    </td>
                    <td className="px-4 py-3 text-xs text-[#4c5d53]">
                      New enquiry to first substantive reply (excludes automated acknowledgements)
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          </Card>
        </>
      )}
    </div>
  );
}
