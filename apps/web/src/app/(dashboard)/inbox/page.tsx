"use client";

import React, { useState } from "react";
import { useSearchParams } from "next/navigation";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Send,
  UserPlus,
  Play,
  Lock,
  ArrowLeft,
  ShoppingCart,
  AlertCircle,
} from "lucide-react";
import { apiFetch, ApiError } from "@/lib/api-client";
import {
  Badge,
  Button,
  Card,
  Select,
  Textarea,
} from "@/components/ui/primitives";

interface ChatSummary {
  id: string;
  customer_id: string;
  customer_name: string | null;
  customer_identity: string;
  mode: string;
  assignee_user_id: string | null;
  assignee_name: string | null;
  handover_reason: string | null;
  handover_summary: string | null;
  language: string;
  window_open: boolean;
  opted_out: boolean;
  is_simulator: boolean;
  last_message_preview: string | null;
  updated_at: string;
}

interface ChatMessage {
  id: string;
  direction: string;
  sender_type: string;
  body: string;
  delivery_status: string;
  failure_reason: string | null;
  created_at: string;
}

interface ChatDetail {
  conversation: ChatSummary;
  messages: ChatMessage[];
  active_cart: {
    id: string;
    lines: {
      sku: string;
      title: string;
      size: string;
      quantity: number;
      unit_price_formatted: string;
    }[];
  } | null;
  active_quote: {
    id: string;
    version: number;
    status: string;
    total_formatted: string;
    expires_at: string;
  } | null;
  recent_orders: {
    id: string;
    public_reference: string;
    status: string;
    total_formatted: string;
  }[];
}

export default function InboxPage() {
  const params = useSearchParams();
  const queryClient = useQueryClient();
  const [modeFilter, setModeFilter] = useState(params.get("mode") || "");
  const [langFilter, setLangFilter] = useState("");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [replyBody, setReplyBody] = useState("");
  const [isInternalNote, setIsInternalNote] = useState(false);
  const [templateName, setTemplateName] = useState("");
  const [actionError, setActionError] = useState<string | null>(null);

  const { data: chats = [], isLoading } = useQuery<ChatSummary[]>({
    queryKey: ["chats", modeFilter, langFilter],
    queryFn: () => {
      const qs = new URLSearchParams();
      if (modeFilter) qs.set("mode", modeFilter);
      if (langFilter) qs.set("language", langFilter);
      return apiFetch<ChatSummary[]>(`/api/v1/chats?${qs.toString()}`);
    },
    refetchInterval: 4000, // Short polling for pilot inbox
  });

  const activeChatId = selectedId || (chats.length > 0 ? chats[0].id : null);

  const { data: detail } = useQuery<ChatDetail>({
    queryKey: ["chat-detail", activeChatId],
    queryFn: () => apiFetch<ChatDetail>(`/api/v1/chats/${activeChatId}`),
    enabled: Boolean(activeChatId),
    refetchInterval: 4000,
  });

  const claimMutation = useMutation({
    mutationFn: (id: string) =>
      apiFetch(`/api/v1/chats/${id}/claim`, { method: "POST" }),
    onSuccess: () => {
      setActionError(null);
      queryClient.invalidateQueries({ queryKey: ["chats"] });
      queryClient.invalidateQueries({ queryKey: ["chat-detail", activeChatId] });
    },
  });

  const resumeMutation = useMutation({
    mutationFn: (id: string) =>
      apiFetch(`/api/v1/chats/${id}/resume-ai`, { method: "POST" }),
    onSuccess: () => {
      setActionError(null);
      queryClient.invalidateQueries({ queryKey: ["chats"] });
      queryClient.invalidateQueries({ queryKey: ["chat-detail", activeChatId] });
    },
  });

  const replyMutation = useMutation({
    mutationFn: () =>
      apiFetch(`/api/v1/chats/${activeChatId}/reply`, {
        method: "POST",
        body: JSON.stringify({
          body: replyBody.trim(),
          is_internal_note: isInternalNote,
          template_name: templateName || null,
        }),
      }),
    onSuccess: () => {
      setReplyBody("");
      setActionError(null);
      queryClient.invalidateQueries({ queryKey: ["chat-detail", activeChatId] });
      queryClient.invalidateQueries({ queryKey: ["chats"] });
    },
    onError: (err: unknown) => {
      setActionError(err instanceof ApiError ? err.message : "Failed to send");
    },
  });

  const handleReplySubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!replyBody.trim() || !activeChatId) return;
    replyMutation.mutate();
  };

  return (
    <div className="max-w-7xl mx-auto space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h1 className="text-xl font-bold text-[#141c17]">Live Inbox</h1>
          <p className="text-xs text-[#4c5d53]">
            Polling every 4s · Private internal notes are highlighted in amber
            and never sent to shoppers.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Select
            aria-label="Filter by mode"
            value={modeFilter}
            onChange={(e) => setModeFilter(e.target.value)}
          >
            <option value="">All modes</option>
            <option value="human">Human handover</option>
            <option value="ai">AI active</option>
          </Select>
          <Select
            aria-label="Filter by language"
            value={langFilter}
            onChange={(e) => setLangFilter(e.target.value)}
          >
            <option value="">All languages</option>
            <option value="en">English (EN)</option>
            <option value="de">German (DE)</option>
            <option value="fr">French (FR)</option>
          </Select>
        </div>
      </div>

      {/* Desktop 3-pane / Mobile single-pane layout */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-3 min-h-[600px]">
        {/* Pane 1: Conversation List */}
        <Card
          className={`lg:col-span-3 flex flex-col overflow-hidden ${
            selectedId ? "hidden lg:flex" : "flex"
          }`}
        >
          <div className="px-3 py-2.5 border-b border-[#dfe5e1] text-xs font-semibold text-[#4c5d53] bg-[#f7f8f7]">
            Conversations ({chats.length})
          </div>
          <div className="flex-1 overflow-y-auto divide-y divide-[#eef2ef]">
            {isLoading && (
              <div className="p-4 text-xs text-[#5c6f64]">Loading inbox...</div>
            )}
            {!isLoading && chats.length === 0 && (
              <div className="p-4 text-xs text-[#5c6f64]">
                No conversations match these filters yet. Start one in the Chat
                Simulator.
              </div>
            )}
            {chats.map((c) => (
              <button
                key={c.id}
                type="button"
                onClick={() => setSelectedId(c.id)}
                className={`w-full text-left p-3 hover:bg-[#f7f8f7] transition-colors cursor-pointer ${
                  activeChatId === c.id ? "bg-[#e9f5ee]/60" : ""
                }`}
              >
                <div className="flex items-center justify-between gap-1">
                  <span className="text-sm font-semibold text-[#141c17] truncate">
                    {c.customer_name || c.customer_identity}
                  </span>
                  <Badge variant={c.mode === "human" ? "amber" : "green"}>
                    {c.mode === "human" ? "Staff" : "AI"}
                  </Badge>
                </div>
                <div className="text-xs text-[#5c6f64] truncate mt-0.5">
                  {c.last_message_preview || "No messages yet"}
                </div>
                <div className="flex items-center gap-1.5 mt-1.5 text-[11px] text-[#6b7b72]">
                  <span>{c.language.toUpperCase()}</span>
                  {c.is_simulator && <span>· Sim</span>}
                  {c.assignee_name && <span>· {c.assignee_name}</span>}
                </div>
              </button>
            ))}
          </div>
        </Card>

        {/* Pane 2: Chat Timeline + Sticky Composer */}
        <Card
          className={`lg:col-span-6 flex flex-col overflow-hidden ${
            selectedId ? "flex" : "hidden lg:flex"
          }`}
        >
          {detail ? (
            <>
              <div className="px-3 py-2.5 border-b border-[#dfe5e1] bg-white flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2 min-w-0">
                  <button
                    type="button"
                    onClick={() => setSelectedId(null)}
                    className="lg:hidden p-1 rounded hover:bg-[#f1f4f2]"
                    aria-label="Back to list"
                  >
                    <ArrowLeft className="w-4 h-4" />
                  </button>
                  <div className="min-w-0">
                    <div className="text-sm font-semibold truncate">
                      {detail.conversation.customer_name ||
                        detail.conversation.customer_identity}
                    </div>
                    <div className="text-xs text-[#5c6f64] truncate">
                      {detail.conversation.customer_identity} ·{" "}
                      {detail.conversation.window_open
                        ? "24h window open"
                        : "Outside 24h window (template required)"}
                    </div>
                  </div>
                </div>
                <div className="flex items-center gap-1.5">
                  {detail.conversation.mode === "ai" ? (
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() => claimMutation.mutate(detail.conversation.id)}
                    >
                      <UserPlus className="w-3.5 h-3.5" /> Claim chat
                    </Button>
                  ) : (
                    <Button
                      size="sm"
                      variant="secondary"
                      onClick={() =>
                        resumeMutation.mutate(detail.conversation.id)
                      }
                    >
                      <Play className="w-3.5 h-3.5" /> Resume AI
                    </Button>
                  )}
                </div>
              </div>

              {detail.conversation.handover_reason && (
                <div className="px-3 py-2 bg-[#fef3c7] border-b border-[#fde68a] text-xs text-[#92400e] flex items-start gap-2">
                  <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" />
                  <div>
                    <strong>Handover:</strong>{" "}
                    {detail.conversation.handover_reason}
                    {detail.conversation.handover_summary && (
                      <div className="mt-0.5 opacity-90">
                        {detail.conversation.handover_summary}
                      </div>
                    )}
                  </div>
                </div>
              )}

              <div className="flex-1 overflow-y-auto p-3 space-y-2.5 bg-[#f7f8f7] max-h-[420px]">
                {detail.messages.map((m) => {
                  const isNote = m.direction === "internal_note";
                  const isInbound = m.direction === "inbound";
                  return (
                    <div
                      key={m.id}
                      className={`flex flex-col ${
                        isNote
                          ? "items-center"
                          : isInbound
                          ? "items-start"
                          : "items-end"
                      }`}
                    >
                      <div
                        dir="auto"
                        className={`max-w-[85%] rounded-lg px-3 py-2 text-sm whitespace-pre-wrap ${
                          isNote
                            ? "bg-[#fef3c7] border border-[#f59e0b]/50 text-[#78350f] w-full"
                            : isInbound
                            ? "bg-white border border-[#dfe5e1] text-[#141c17]"
                            : "bg-[#14532d] text-white"
                        }`}
                      >
                        {isNote && (
                          <div className="text-[11px] font-bold uppercase tracking-wide mb-1 flex items-center gap-1">
                            <Lock className="w-3 h-3" /> Private Internal Note
                          </div>
                        )}
                        {m.body}
                      </div>
                      <span className="text-[11px] text-[#6b7b72] mt-0.5 px-1">
                        {m.sender_type} · {m.delivery_status}
                        {m.failure_reason ? ` (${m.failure_reason})` : ""} ·{" "}
                        {new Date(m.created_at).toLocaleTimeString()}
                      </span>
                    </div>
                  );
                })}
              </div>

              {/* Sticky Composer */}
              <form
                onSubmit={handleReplySubmit}
                className="p-3 border-t border-[#dfe5e1] bg-white space-y-2"
              >
                <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      onClick={() => setIsInternalNote(false)}
                      className={`px-2.5 py-1 rounded font-medium cursor-pointer ${
                        !isInternalNote
                          ? "bg-[#14532d] text-white"
                          : "bg-[#f1f4f2] text-[#3a4a41]"
                      }`}
                    >
                      Outgoing Reply
                    </button>
                    <button
                      type="button"
                      onClick={() => setIsInternalNote(true)}
                      className={`px-2.5 py-1 rounded font-medium cursor-pointer ${
                        isInternalNote
                          ? "bg-[#b45309] text-white"
                          : "bg-[#f1f4f2] text-[#3a4a41]"
                      }`}
                    >
                      Internal Note
                    </button>
                  </div>
                  {!isInternalNote && !detail.conversation.window_open && (
                    <Select
                      aria-label="Approved template"
                      value={templateName}
                      onChange={(e) => setTemplateName(e.target.value)}
                      className="h-7 text-xs"
                    >
                      <option value="">Free-form (blocked &gt;24h)</option>
                      <option value="order_shipment_update">
                        Template: order_shipment_update
                      </option>
                      <option value="support_follow_up">
                        Template: support_follow_up
                      </option>
                    </Select>
                  )}
                </div>

                {actionError && (
                  <div
                    role="alert"
                    className="text-xs text-[#991b1b] bg-[#fee2e2] border border-[#fecaca] rounded px-2.5 py-1.5"
                  >
                    {actionError}
                  </div>
                )}

                <div className="flex gap-2">
                  <Textarea
                    rows={2}
                    placeholder={
                      isInternalNote
                        ? "Write a private internal note visible only to staff..."
                        : "Reply to shopper..."
                    }
                    value={replyBody}
                    onChange={(e) => setReplyBody(e.target.value)}
                    className={
                      isInternalNote ? "bg-[#fffbeb] border-[#f59e0b]" : ""
                    }
                  />
                  <Button
                    type="submit"
                    variant={isInternalNote ? "outline" : "primary"}
                    disabled={replyMutation.isPending || !replyBody.trim()}
                    className="self-end"
                  >
                    <Send className="w-4 h-4" />
                  </Button>
                </div>
              </form>
            </>
          ) : (
            <div className="flex-1 flex items-center justify-center text-sm text-[#5c6f64] p-6">
              Select a conversation to view messages.
            </div>
          )}
        </Card>

        {/* Pane 3: Customer, Cart & Order Context */}
        <Card className="lg:col-span-3 p-3.5 space-y-4 overflow-y-auto">
          <div className="text-xs font-semibold text-[#4c5d53] uppercase tracking-wide">
            Shopper &amp; Cart Context
          </div>

          {detail ? (
            <>
              <div className="space-y-1 text-xs">
                <div className="font-semibold text-sm text-[#141c17]">
                  {detail.conversation.customer_name || "Unknown Shopper"}
                </div>
                <div className="text-[#4c5d53]">
                  {detail.conversation.customer_identity}
                </div>
                <div className="flex flex-wrap gap-1 pt-1">
                  <Badge variant="neutral">
                    Lang: {detail.conversation.language.toUpperCase()}
                  </Badge>
                  <Badge
                    variant={detail.conversation.opted_out ? "red" : "green"}
                  >
                    {detail.conversation.opted_out ? "Opted Out" : "Messaging OK"}
                  </Badge>
                </div>
              </div>

              <div className="border-t border-[#eef2ef] pt-3 space-y-2">
                <div className="text-xs font-semibold text-[#141c17] flex items-center gap-1.5">
                  <ShoppingCart className="w-3.5 h-3.5 text-[#14532d]" /> Open Cart
                </div>
                {detail.active_cart && detail.active_cart.lines.length > 0 ? (
                  <ul className="space-y-1.5 text-xs">
                    {detail.active_cart.lines.map((ln) => (
                      <li
                        key={ln.sku}
                        className="p-2 rounded bg-[#f7f8f7] border border-[#eef2ef]"
                      >
                        <div className="font-medium">{ln.title}</div>
                        <div className="text-[#4c5d53]">
                          {ln.sku} · Size {ln.size} × {ln.quantity} (
                          {ln.unit_price_formatted})
                        </div>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p className="text-xs text-[#6b7b72]">No open cart items.</p>
                )}
              </div>

              {detail.active_quote && (
                <div className="border-t border-[#eef2ef] pt-3 space-y-1 text-xs">
                  <div className="font-semibold text-[#141c17]">Active Quote</div>
                  <div className="p-2 rounded bg-[#e9f5ee] text-[#14532d]">
                    v{detail.active_quote.version} ·{" "}
                    <strong>{detail.active_quote.total_formatted}</strong>
                    <div className="text-[11px] opacity-80">
                      Expires{" "}
                      {new Date(
                        detail.active_quote.expires_at
                      ).toLocaleTimeString()}
                    </div>
                  </div>
                </div>
              )}

              <div className="border-t border-[#eef2ef] pt-3 space-y-2">
                <div className="text-xs font-semibold text-[#141c17]">
                  Recent Orders
                </div>
                {detail.recent_orders.length > 0 ? (
                  <ul className="space-y-1.5 text-xs">
                    {detail.recent_orders.map((o) => (
                      <li
                        key={o.id}
                        className="flex items-center justify-between p-2 rounded bg-[#f7f8f7] border border-[#eef2ef]"
                      >
                        <span className="font-mono font-medium">
                          {o.public_reference}
                        </span>
                        <span className="font-semibold">
                          {o.total_formatted}
                        </span>
                        <Badge variant="neutral">{o.status}</Badge>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p className="text-xs text-[#6b7b72]">No orders yet.</p>
                )}
              </div>
            </>
          ) : (
            <p className="text-xs text-[#6b7b72]">No conversation selected.</p>
          )}
        </Card>
      </div>
    </div>
  );
}
