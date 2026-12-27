"use client";

import React, { useState } from "react";
import { useSearchParams } from "next/navigation";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Upload, Plus, Archive, CheckCircle2, AlertTriangle } from "lucide-react";
import { apiFetch, ApiError } from "@/lib/api-client";
import { Badge, Button, Card, Input } from "@/components/ui/primitives";

interface Variant {
  id: string;
  sku: string;
  title: string;
  category: string;
  colour: string;
  size: string;
  price_minor: number;
  price_formatted: string;
  currency: string;
  on_hand_qty: number;
  reserved_qty: number;
  available_qty: number;
  low_stock_threshold: number;
  is_active: boolean;
}

interface CsvPreview {
  valid: boolean;
  validation_token: string | null;
  file_digest: string;
  total_rows: number;
  create_count: number;
  update_count: number;
  errors: { row_number: number; sku?: string; error: string }[];
  preview_rows: {
    row_number: number;
    sku: string;
    title: string;
    price_formatted: string;
    on_hand_qty: number;
    action: string;
    preserved_reserved_qty: number;
  }[];
}

export default function CatalogPage() {
  const params = useSearchParams();
  const queryClient = useQueryClient();
  const [search, setSearch] = useState("");
  const [lowStockOnly, setLowStockOnly] = useState(
    params.get("lowStock") === "1"
  );
  const [csvText, setCsvText] = useState("");
  const [csvPreview, setCsvPreview] = useState<CsvPreview | null>(null);
  const [feedback, setFeedback] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  // Quick add form
  const [showAdd, setShowAdd] = useState(false);
  const [newSku, setNewSku] = useState("");
  const [newTitle, setNewTitle] = useState("");
  const [newColour, setNewColour] = useState("Black");
  const [newSize, setNewSize] = useState("L");
  const [newPriceMinor, setNewPriceMinor] = useState("3900");
  const [newQty, setNewQty] = useState("5");

  const { data: variants = [], isLoading } = useQuery<Variant[]>({
    queryKey: ["variants", search, lowStockOnly],
    queryFn: () => {
      const qs = new URLSearchParams();
      if (search) qs.set("search", search);
      if (lowStockOnly) qs.set("low_stock_only", "true");
      return apiFetch<Variant[]>(`/api/v1/catalog/variants?${qs.toString()}`);
    },
  });

  const adjustMutation = useMutation({
    mutationFn: ({ id, delta, reason }: { id: string; delta: number; reason: string }) =>
      apiFetch(`/api/v1/catalog/variants/${id}/stock`, {
        method: "POST",
        body: JSON.stringify({ delta_on_hand: delta, reason }),
      }),
    onSuccess: () => {
      setFeedback("Stock updated and movement recorded.");
      setErrorMsg(null);
      queryClient.invalidateQueries({ queryKey: ["variants"] });
    },
    onError: (err: unknown) => {
      setErrorMsg(err instanceof ApiError ? err.message : "Stock adjustment failed");
    },
  });

  const archiveMutation = useMutation({
    mutationFn: (id: string) =>
      apiFetch(`/api/v1/catalog/variants/${id}/archive`, { method: "POST" }),
    onSuccess: () => {
      setFeedback("Variant archived (historical order lines preserved).");
      queryClient.invalidateQueries({ queryKey: ["variants"] });
    },
  });

  const createMutation = useMutation({
    mutationFn: () =>
      apiFetch("/api/v1/catalog/variants", {
        method: "POST",
        body: JSON.stringify({
          sku: newSku,
          title: newTitle,
          colour: newColour,
          size: newSize,
          price_minor: Number(newPriceMinor),
          on_hand_qty: Number(newQty),
        }),
      }),
    onSuccess: () => {
      setShowAdd(false);
      setNewSku("");
      setNewTitle("");
      setFeedback("New variant added to catalogue.");
      setErrorMsg(null);
      queryClient.invalidateQueries({ queryKey: ["variants"] });
    },
    onError: (err: unknown) => {
      setErrorMsg(err instanceof ApiError ? err.message : "Failed to create variant");
    },
  });

  const handleCsvFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const text = await file.text();
    setCsvText(text);
    setErrorMsg(null);
    setFeedback(null);
    const fd = new FormData();
    fd.append("file", file);
    try {
      const preview = await apiFetch<CsvPreview>("/api/v1/catalog/import/preview", {
        method: "POST",
        body: fd,
      });
      setCsvPreview(preview);
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.message : "CSV preview failed");
    }
  };

  const commitCsvMutation = useMutation({
    mutationFn: () =>
      apiFetch<{ created: number; updated: number }>("/api/v1/catalog/import", {
        method: "POST",
        body: JSON.stringify({
          validation_token: csvPreview?.validation_token,
          file_digest: csvPreview?.file_digest,
          csv_content: csvText,
        }),
      }),
    onSuccess: (res) => {
      setFeedback(`CSV committed: ${res.created} created, ${res.updated} updated.`);
      setCsvPreview(null);
      setCsvText("");
      queryClient.invalidateQueries({ queryKey: ["variants"] });
    },
    onError: (err: unknown) => {
      setErrorMsg(err instanceof ApiError ? err.message : "CSV commit failed");
    },
  });

  return (
    <div className="max-w-7xl mx-auto space-y-5">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-[#141c17]">
            Products &amp; Inventory
          </h1>
          <p className="text-sm text-[#4c5d53]">
            Available = On-hand minus Reserved. CSV updates preserve active
            reservations and reject the full batch on any error.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <label className="inline-flex items-center gap-1.5 h-9 px-3.5 text-sm font-medium rounded-md bg-white border border-[#cfd8d3] hover:bg-[#f1f4f2] cursor-pointer">
            <Upload className="w-4 h-4" /> Preview CSV Import
            <input
              type="file"
              accept=".csv,text/csv"
              onChange={handleCsvFile}
              className="hidden"
            />
          </label>
          <Button onClick={() => setShowAdd((s) => !s)}>
            <Plus className="w-4 h-4" /> Add Variant
          </Button>
        </div>
      </div>

      {feedback && (
        <div className="text-xs bg-[#e9f5ee] text-[#14532d] border border-[#bfe2cd] rounded-md px-3 py-2 flex items-center gap-2">
          <CheckCircle2 className="w-4 h-4" /> {feedback}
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

      {/* Add Variant Form */}
      {showAdd && (
        <Card className="p-4 space-y-3">
          <h2 className="text-sm font-semibold">Create Sellable Variant</h2>
          <div className="grid grid-cols-1 sm:grid-cols-3 lg:grid-cols-6 gap-2.5">
            <Input
              placeholder="SKU (e.g. WHT-TEE-M)"
              value={newSku}
              onChange={(e) => setNewSku(e.target.value)}
            />
            <Input
              placeholder="Product title"
              value={newTitle}
              onChange={(e) => setNewTitle(e.target.value)}
            />
            <Input
              placeholder="Colour"
              value={newColour}
              onChange={(e) => setNewColour(e.target.value)}
            />
            <Input
              placeholder="Size (S/M/L/XL)"
              value={newSize}
              onChange={(e) => setNewSize(e.target.value)}
            />
            <Input
              type="number"
              placeholder="Price minor units (e.g. 3500)"
              value={newPriceMinor}
              onChange={(e) => setNewPriceMinor(e.target.value)}
            />
            <Input
              type="number"
              placeholder="On-hand qty"
              value={newQty}
              onChange={(e) => setNewQty(e.target.value)}
            />
          </div>
          <div className="flex justify-end gap-2">
            <Button variant="outline" size="sm" onClick={() => setShowAdd(false)}>
              Cancel
            </Button>
            <Button
              size="sm"
              onClick={() => createMutation.mutate()}
              disabled={createMutation.isPending || !newSku || !newTitle}
            >
              Save Variant
            </Button>
          </div>
        </Card>
      )}

      {/* CSV Preview Panel (FR-07) */}
      {csvPreview && (
        <Card className="p-4 space-y-3 border-[#14532d]">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="text-sm font-semibold">
                CSV Import Preview ({csvPreview.total_rows} rows)
              </h2>
              <p className="text-xs text-[#4c5d53]">
                Digest: <code>{csvPreview.file_digest.slice(0, 16)}...</code> ·{" "}
                {csvPreview.create_count} create · {csvPreview.update_count} update
              </p>
            </div>
            <div className="flex gap-2">
              <Button
                variant="outline"
                size="sm"
                onClick={() => setCsvPreview(null)}
              >
                Dismiss
              </Button>
              <Button
                size="sm"
                disabled={!csvPreview.valid || commitCsvMutation.isPending}
                onClick={() => commitCsvMutation.mutate()}
              >
                Commit Approved Batch
              </Button>
            </div>
          </div>

          {csvPreview.errors.length > 0 && (
            <div className="bg-[#fee2e2] border border-[#fecaca] rounded p-3 space-y-1 text-xs text-[#991b1b]">
              <div className="font-semibold flex items-center gap-1">
                <AlertTriangle className="w-4 h-4" /> Validation failed — entire
                batch blocked:
              </div>
              {csvPreview.errors.map((e, i) => (
                <div key={i}>
                  Row {e.row_number}
                  {e.sku ? ` (${e.sku})` : ""}: {e.error}
                </div>
              ))}
            </div>
          )}

          {csvPreview.preview_rows.length > 0 && (
            <div className="overflow-x-auto">
              <table className="w-full text-xs">
                <thead className="bg-[#f7f8f7] border-b border-[#dfe5e1]">
                  <tr>
                    <th className="text-left p-2">Row</th>
                    <th className="text-left p-2">SKU</th>
                    <th className="text-left p-2">Title</th>
                    <th className="text-left p-2">Price</th>
                    <th className="text-left p-2">On-Hand</th>
                    <th className="text-left p-2">Preserved Reserved</th>
                    <th className="text-left p-2">Action</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#eef2ef]">
                  {csvPreview.preview_rows.map((r) => (
                    <tr key={r.row_number}>
                      <td className="p-2">{r.row_number}</td>
                      <td className="p-2 font-mono">{r.sku}</td>
                      <td className="p-2">{r.title}</td>
                      <td className="p-2">{r.price_formatted}</td>
                      <td className="p-2">{r.on_hand_qty}</td>
                      <td className="p-2">{r.preserved_reserved_qty}</td>
                      <td className="p-2">
                        <Badge variant={r.action === "create" ? "green" : "blue"}>
                          {r.action}
                        </Badge>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>
      )}

      {/* Filters */}
      <div className="flex flex-wrap items-center gap-3">
        <Input
          placeholder="Search SKU, title, colour, or size..."
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          className="max-w-sm"
        />
        <label className="inline-flex items-center gap-1.5 text-xs text-[#3a4a41] cursor-pointer">
          <input
            type="checkbox"
            checked={lowStockOnly}
            onChange={(e) => setLowStockOnly(e.target.checked)}
          />
          Low stock only
        </label>
      </div>

      {/* Variants Table */}
      <Card className="overflow-hidden">
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="bg-[#f7f8f7] text-xs text-[#4c5d53] border-b border-[#dfe5e1]">
              <tr>
                <th className="text-left px-3 py-2.5 font-semibold">SKU</th>
                <th className="text-left px-3 py-2.5 font-semibold">Product</th>
                <th className="text-left px-3 py-2.5 font-semibold">Variant</th>
                <th className="text-right px-3 py-2.5 font-semibold">Price</th>
                <th className="text-right px-3 py-2.5 font-semibold">On-Hand</th>
                <th className="text-right px-3 py-2.5 font-semibold">Reserved</th>
                <th className="text-right px-3 py-2.5 font-semibold">Available</th>
                <th className="text-right px-3 py-2.5 font-semibold">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#eef2ef]">
              {isLoading && (
                <tr>
                  <td colSpan={8} className="p-4 text-xs text-[#5c6f64]">
                    Loading catalogue...
                  </td>
                </tr>
              )}
              {variants.map((v) => (
                <tr key={v.id} className="hover:bg-[#f9fbfa]">
                  <td className="px-3 py-2.5 font-mono text-xs font-semibold">
                    {v.sku}
                  </td>
                  <td className="px-3 py-2.5">
                    <div className="font-medium text-[#141c17]">{v.title}</div>
                    <div className="text-xs text-[#5c6f64]">{v.category}</div>
                  </td>
                  <td className="px-3 py-2.5 text-xs">
                    {v.colour} / {v.size}
                  </td>
                  <td className="px-3 py-2.5 text-right font-semibold">
                    {v.price_formatted}
                  </td>
                  <td className="px-3 py-2.5 text-right">{v.on_hand_qty}</td>
                  <td className="px-3 py-2.5 text-right text-[#b45309] font-medium">
                    {v.reserved_qty}
                  </td>
                  <td className="px-3 py-2.5 text-right">
                    <Badge
                      variant={
                        v.available_qty === 0
                          ? "red"
                          : v.available_qty <= v.low_stock_threshold
                          ? "amber"
                          : "green"
                      }
                    >
                      {v.available_qty}
                    </Badge>
                  </td>
                  <td className="px-3 py-2.5 text-right whitespace-nowrap space-x-1">
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() =>
                        adjustMutation.mutate({
                          id: v.id,
                          delta: 1,
                          reason: "Replenishment (+1)",
                        })
                      }
                    >
                      +1
                    </Button>
                    <Button
                      size="sm"
                      variant="outline"
                      disabled={v.available_qty <= 0}
                      onClick={() =>
                        adjustMutation.mutate({
                          id: v.id,
                          delta: -1,
                          reason: "Offline store sale (-1)",
                        })
                      }
                    >
                      -1
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      title="Archive variant"
                      onClick={() => archiveMutation.mutate(v.id)}
                    >
                      <Archive className="w-3.5 h-3.5" />
                    </Button>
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
