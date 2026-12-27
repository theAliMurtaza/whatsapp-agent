"use client";

import React, { useState } from "react";
import { useSearchParams } from "next/navigation";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Truck, CheckCircle, XCircle, Banknote, RotateCcw } from "lucide-react";
import { apiFetch, ApiError } from "@/lib/api-client";
import { Badge, Button, Card, Input, Select } from "@/components/ui/primitives";

interface Order {
  id: string;
  public_reference: string;
  status: string;
  total_minor: number;
  total_formatted: string;
  subtotal_formatted: string;
  delivery_fee_formatted: string;
  collected_amount_minor: number;
  collected_amount_formatted: string;
  collected_at: string | null;
  payment_terms: string;
  address_snapshot: {
    recipient_name?: string;
    city?: string;
    postal_code?: string;
  };
  is_simulator: boolean;
  lines: {
    id: string;
    sku_snapshot: string;
    title_snapshot: string;
    size_snapshot: string;
    quantity: number;
  }[];
  shipment: {
    carrier: string;
    tracking_reference: string | null;
    status: string;
  } | null;
  created_at: string;
}

export default function OrdersPage() {
  const params = useSearchParams();
  const queryClient = useQueryClient();
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState(params.get("status") || "");
  const [feedback, setFeedback] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const { data: orders = [], isLoading } = useQuery<Order[]>({
    queryKey: ["orders", search, statusFilter],
    queryFn: () => {
      const qs = new URLSearchParams();
      if (search) qs.set("search", search);
      if (statusFilter) qs.set("status_filter", statusFilter);
      return apiFetch<Order[]>(`/api/v1/orders?${qs.toString()}`);
    },
  });

  const refresh = (msg: string) => {
    setFeedback(msg);
    setErrorMsg(null);
    queryClient.invalidateQueries({ queryKey: ["orders"] });
    queryClient.invalidateQueries({ queryKey: ["variants"] });
    queryClient.invalidateQueries({ queryKey: ["reporting-summary"] });
  };

  const onErr = (err: unknown) => {
    setErrorMsg(err instanceof ApiError ? err.message : "Order action failed");
  };

  const dispatchMutation = useMutation({
    mutationFn: (orderId: string) =>
      apiFetch(`/api/v1/orders/${orderId}/dispatch`, {
        method: "POST",
        body: JSON.stringify({
          carrier: "DPD / Royal Mail Tracked 24",
          tracking_reference: `TRK-${orderId.slice(0, 8).toUpperCase()}`,
        }),
      }),
    onSuccess: () =>
      refresh("Order dispatched: on-hand and reserved units reduced together."),
    onError: onErr,
  });

  const cancelMutation = useMutation({
    mutationFn: (orderId: string) =>
      apiFetch(`/api/v1/orders/${orderId}/cancel`, {
        method: "POST",
        body: JSON.stringify({ reason: "Cancelled by staff before dispatch" }),
      }),
    onSuccess: () => refresh("Order cancelled and stock reservation released."),
    onError: onErr,
  });

  const deliverMutation = useMutation({
    mutationFn: ({
      orderId,
      outcome,
      restock,
    }: {
      orderId: string;
      outcome: "delivered" | "returned";
      restock: boolean;
    }) =>
      apiFetch(`/api/v1/orders/${orderId}/delivery-outcome`, {
        method: "POST",
        body: JSON.stringify({
          outcome,
          restock_resellable_units: restock,
          notes: `Marked ${outcome} by merchant staff`,
        }),
      }),
    onSuccess: (_, vars) =>
      refresh(`Order marked as ${vars.outcome}.`),
    onError: onErr,
  });

  const collectMutation = useMutation({
    mutationFn: ({ orderId, amountMinor }: { orderId: string; amountMinor: number }) =>
      apiFetch(`/api/v1/orders/${orderId}/collection`, {
        method: "POST",
        body: JSON.stringify({ amount_minor: amountMinor }),
      }),
    onSuccess: () => refresh("Payment collection recorded separately."),
    onError: onErr,
  });

  const returnTicketMutation = useMutation({
    mutationFn: (orderId: string) =>
      apiFetch("/api/v1/returns", {
        method: "POST",
        body: JSON.stringify({
          order_id: orderId,
          reason: "Shopper requested post-delivery exchange inspection",
        }),
      }),
    onSuccess: () =>
      refresh(
        "Return ticket opened for staff review (no automatic refund or restock)."
      ),
    onError: onErr,
  });

  return (
    <div className="max-w-7xl mx-auto space-y-4">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
        <div>
          <h1 className="text-xl font-bold text-[#141c17]">
            Orders &amp; Fulfilment
          </h1>
          <p className="text-sm text-[#4c5d53]">
            Record dispatch, delivery, returns, and payment collection separately
            with atomic stock transitions.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Input
            placeholder="Search order ref (CP-...)"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            className="w-48"
          />
          <Select
            aria-label="Filter order status"
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
          >
            <option value="">All statuses</option>
            <option value="confirmed">Confirmed</option>
            <option value="dispatched">Dispatched</option>
            <option value="delivered">Delivered</option>
            <option value="cancelled">Cancelled</option>
            <option value="returned">Returned</option>
          </Select>
        </div>
      </div>

      {feedback && (
        <div className="text-xs bg-[#e9f5ee] text-[#14532d] border border-[#bfe2cd] rounded-md px-3 py-2">
          {feedback}
        </div>
      )}
      {errorMsg && (
        <div
          role="alert"
          className="text-xs bg-[#fee2e2] text-[#991b1b] border border-[#fecaca] rounded-md px-3 py-2"
        >
          {errorMsg}
        </div>
      )}

      <Card className="overflow-hidden">
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="bg-[#f7f8f7] text-xs text-[#4c5d53] border-b border-[#dfe5e1]">
              <tr>
                <th className="text-left px-3 py-2.5 font-semibold">Reference</th>
                <th className="text-left px-3 py-2.5 font-semibold">Items</th>
                <th className="text-left px-3 py-2.5 font-semibold">Destination</th>
                <th className="text-right px-3 py-2.5 font-semibold">Total</th>
                <th className="text-right px-3 py-2.5 font-semibold">Collected</th>
                <th className="text-left px-3 py-2.5 font-semibold">Status</th>
                <th className="text-right px-3 py-2.5 font-semibold">Fulfilment Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#eef2ef]">
              {isLoading && (
                <tr>
                  <td colSpan={7} className="p-4 text-xs text-[#5c6f64]">
                    Loading orders...
                  </td>
                </tr>
              )}
              {!isLoading && orders.length === 0 && (
                <tr>
                  <td colSpan={7} className="p-6 text-center text-xs text-[#5c6f64]">
                    No orders found. Complete a purchase in the Chat Simulator to
                    see verified orders here.
                  </td>
                </tr>
              )}
              {orders.map((o) => (
                <tr key={o.id} className="hover:bg-[#f9fbfa]">
                  <td className="px-3 py-3 align-top">
                    <div className="font-mono text-xs font-bold text-[#141c17]">
                      {o.public_reference}
                    </div>
                    <div className="text-[11px] text-[#5c6f64]">
                      {new Date(o.created_at).toLocaleString()}
                      {o.is_simulator ? " · Sim" : ""}
                    </div>
                  </td>
                  <td className="px-3 py-3 align-top text-xs">
                    {o.lines.map((l) => (
                      <div key={l.id}>
                        <strong>{l.sku_snapshot}</strong> ({l.size_snapshot}) ×{" "}
                        {l.quantity}
                      </div>
                    ))}
                  </td>
                  <td className="px-3 py-3 align-top text-xs text-[#4c5d53]">
                    <div className="font-medium text-[#141c17]">
                      {o.address_snapshot.recipient_name}
                    </div>
                    <div>
                      {o.address_snapshot.city}{" "}
                      {o.address_snapshot.postal_code || ""}
                    </div>
                  </td>
                  <td className="px-3 py-3 align-top text-right font-semibold">
                    <div>{o.total_formatted}</div>
                    <div className="text-[11px] font-normal text-[#5c6f64]">
                      incl. {o.delivery_fee_formatted} ship
                    </div>
                  </td>
                  <td className="px-3 py-3 align-top text-right text-xs">
                    {o.collected_at ? (
                      <Badge variant="green">{o.collected_amount_formatted}</Badge>
                    ) : (
                      <span className="text-[#6b7b72]">Uncollected</span>
                    )}
                  </td>
                  <td className="px-3 py-3 align-top">
                    <Badge
                      variant={
                        o.status === "delivered"
                          ? "green"
                          : o.status === "cancelled" || o.status === "returned"
                          ? "red"
                          : o.status === "dispatched"
                          ? "blue"
                          : "amber"
                      }
                    >
                      {o.status}
                    </Badge>
                    {o.shipment && (
                      <div className="text-[11px] text-[#5c6f64] mt-1">
                        {o.shipment.carrier}
                      </div>
                    )}
                  </td>
                  <td className="px-3 py-3 align-top text-right">
                    <div className="flex flex-wrap justify-end gap-1">
                      {o.status === "confirmed" && (
                        <>
                          <Button
                            size="sm"
                            onClick={() => dispatchMutation.mutate(o.id)}
                          >
                            <Truck className="w-3.5 h-3.5" /> Dispatch
                          </Button>
                          <Button
                            size="sm"
                            variant="danger"
                            onClick={() => cancelMutation.mutate(o.id)}
                          >
                            <XCircle className="w-3.5 h-3.5" /> Cancel
                          </Button>
                        </>
                      )}
                      {o.status === "dispatched" && (
                        <>
                          <Button
                            size="sm"
                            onClick={() =>
                              deliverMutation.mutate({
                                orderId: o.id,
                                outcome: "delivered",
                                restock: false,
                              })
                            }
                          >
                            <CheckCircle className="w-3.5 h-3.5" /> Delivered
                          </Button>
                          <Button
                            size="sm"
                            variant="outline"
                            onClick={() =>
                              deliverMutation.mutate({
                                orderId: o.id,
                                outcome: "returned",
                                restock: true,
                              })
                            }
                          >
                            <RotateCcw className="w-3.5 h-3.5" /> Returned
                          </Button>
                        </>
                      )}
                      {o.status !== "cancelled" && !o.collected_at && (
                        <Button
                          size="sm"
                          variant="secondary"
                          onClick={() =>
                            collectMutation.mutate({
                              orderId: o.id,
                              amountMinor: o.total_minor,
                            })
                          }
                        >
                          <Banknote className="w-3.5 h-3.5" /> Collect Payment
                        </Button>
                      )}
                      {(o.status === "dispatched" || o.status === "delivered") && (
                        <Button
                          size="sm"
                          variant="ghost"
                          onClick={() => returnTicketMutation.mutate(o.id)}
                        >
                          Open Return Ticket
                        </Button>
                      )}
                    </div>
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
