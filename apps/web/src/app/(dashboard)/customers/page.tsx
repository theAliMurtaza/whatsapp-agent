"use client";

import React, { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Download, Shield } from "lucide-react";
import { API_BASE_URL, apiFetch } from "@/lib/api-client";
import { useAuthMe } from "@/lib/use-auth";
import { Badge, Button, Card, Input } from "@/components/ui/primitives";

interface CustomerRow {
  id: string;
  display_name: string | null;
  channel_identity: string;
  preferred_language: string;
  opted_out: boolean;
  is_simulator: boolean;
  masked_address: {
    recipient_name?: string;
    street_address?: string;
    city?: string;
    postal_code?: string;
  } | null;
  orders_count: number;
  open_carts_count: number;
  consent_history: {
    consent_type: string;
    granted: boolean;
    source: string;
    purpose: string;
    recorded_at: string;
  }[];
}

export default function CustomersPage() {
  const [search, setSearch] = useState("");
  const { data: me } = useAuthMe();
  const { data: customers = [], isLoading } = useQuery<CustomerRow[]>({
    queryKey: ["customers", search],
    queryFn: () =>
      apiFetch<CustomerRow[]>(
        `/api/v1/customers${search ? `?search=${encodeURIComponent(search)}` : ""}`
      ),
  });

  return (
    <div className="max-w-7xl mx-auto space-y-4">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
        <div>
          <h1 className="text-xl font-bold text-[#141c17]">Customers &amp; Consent</h1>
          <p className="text-sm text-[#4c5d53]">
            Addresses are masked by default (UK/EU GDPR privacy). Sensitive CSV
            exports are restricted to merchant owners and audit-logged.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Input
            placeholder="Search name or phone..."
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            className="w-56"
          />
          {me?.active_role === "owner" && (
            <a
              href={`${API_BASE_URL}/api/v1/customers/export.csv`}
              target="_blank"
              rel="noreferrer"
            >
              <Button variant="outline">
                <Download className="w-4 h-4" /> Owner Export CSV
              </Button>
            </a>
          )}
        </div>
      </div>

      <Card className="overflow-hidden">
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="bg-[#f7f8f7] text-xs text-[#4c5d53] border-b border-[#dfe5e1]">
              <tr>
                <th className="text-left px-3 py-2.5 font-semibold">Shopper</th>
                <th className="text-left px-3 py-2.5 font-semibold">Masked Address</th>
                <th className="text-left px-3 py-2.5 font-semibold">Language</th>
                <th className="text-right px-3 py-2.5 font-semibold">Orders / Carts</th>
                <th className="text-left px-3 py-2.5 font-semibold">Consent History</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#eef2ef]">
              {isLoading && (
                <tr>
                  <td colSpan={5} className="p-4 text-xs text-[#5c6f64]">
                    Loading customers...
                  </td>
                </tr>
              )}
              {customers.map((c) => (
                <tr key={c.id}>
                  <td className="px-3 py-3 align-top">
                    <div className="font-medium text-[#141c17]">
                      {c.display_name || "Shopper"}
                    </div>
                    <div className="text-xs text-[#5c6f64] font-mono">
                      {c.channel_identity}
                    </div>
                  </td>
                  <td className="px-3 py-3 align-top text-xs text-[#4c5d53]">
                    {c.masked_address ? (
                      <span className="inline-flex items-center gap-1">
                        <Shield className="w-3 h-3 text-[#14532d]" />
                        {c.masked_address.street_address},{" "}
                        {c.masked_address.city} {c.masked_address.postal_code}
                      </span>
                    ) : (
                      <span className="text-[#8a9a90]">No address stored</span>
                    )}
                  </td>
                  <td className="px-3 py-3 align-top">
                    <Badge variant="neutral">
                      {c.preferred_language.toUpperCase()}
                    </Badge>{" "}
                    {c.opted_out && <Badge variant="red">Opted Out</Badge>}
                  </td>
                  <td className="px-3 py-3 align-top text-right text-xs">
                    <strong>{c.orders_count}</strong> orders · {c.open_carts_count}{" "}
                    open carts
                  </td>
                  <td className="px-3 py-3 align-top text-xs text-[#4c5d53]">
                    {c.consent_history.length > 0 ? (
                      c.consent_history.map((ch, idx) => (
                        <div key={idx}>
                          {ch.consent_type}:{" "}
                          <strong>{ch.granted ? "Granted" : "Revoked"}</strong> (
                          {ch.source})
                        </div>
                      ))
                    ) : (
                      <span>Inbound session only</span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
    </div>
  );
}
