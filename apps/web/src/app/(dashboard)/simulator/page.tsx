"use client";

import React, { useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Send, Sparkles, UserCheck, RotateCcw, Globe } from "lucide-react";
import { apiFetch } from "@/lib/api-client";
import { Badge, Button, Card, Input } from "@/components/ui/primitives";

interface SimMessage {
  id: string;
  direction: string;
  sender_type: string;
  message_type: string;
  body: string;
  interactive_payload?: {
    type?: string;
    buttons?: { id: string; title: string; action: string }[];
  } | null;
  delivery_status: string;
  created_at: string;
}

interface SimResponse {
  conversation_id: string;
  mode: string;
  language: string;
  messages: SimMessage[];
}

const DEMO_PRESETS = [
  {
    label: "EN (UK): Search black L < £50",
    text: "Hi, do you have a black oversized t-shirt in Large under £50?",
  },
  {
    label: "EN: Select first one",
    text: "I'll take the first one.",
  },
  {
    label: "EN: Full UK address",
    text: "Oliver Bennett, 24 Baker Street, London, W1U 3BW",
  },
  {
    label: "DE: Suche Schwarz L < 50 EUR",
    text: "Hallo, habt ihr ein schwarzes Oversized-T-Shirt in Größe L unter 50 EUR?",
  },
  {
    label: "FR: T-shirt noir L < 50 €",
    text: "Bonjour, avez-vous un t-shirt noir oversize taille L à moins de 50 € ?",
  },
  {
    label: "Complaint / Exchange -> Handover",
    text: "I received the wrong size and want an exchange — please let me speak to staff.",
  },
];

export default function SimulatorPage() {
  const searchParams = useSearchParams();
  const queryClient = useQueryClient();

  const [shopperIdentity, setShopperIdentity] = useState("+447700900101");
  const [shopperName, setShopperName] = useState("Oliver Bennett");
  const [inputText, setInputText] = useState("");
  const [messages, setMessages] = useState<SimMessage[]>([]);
  const [convMode, setConvMode] = useState<string>("ai");
  const [convLang, setConvLang] = useState<string>("en");
  const [convId, setConvId] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const startDemoMutation = useMutation({
    mutationFn: () =>
      apiFetch<{
        shopper_identity: string;
        shopper_name: string;
        suggested_first_message: string;
      }>("/api/v1/simulator/start-demo", { method: "POST" }),
    onSuccess: (data) => {
      setShopperIdentity(data.shopper_identity);
      setShopperName(data.shopper_name);
      setInputText(data.suggested_first_message);
      setMessages([]);
      setConvId(null);
      setConvMode("ai");
      setErrorMsg(null);
    },
  });

  useEffect(() => {
    if (searchParams.get("startDemo") === "1") {
      startDemoMutation.mutate();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [searchParams]);

  const sendMutation = useMutation({
    mutationFn: (payload: { body: string; interactive_action?: string }) =>
      apiFetch<SimResponse>("/api/v1/simulator/send", {
        method: "POST",
        body: JSON.stringify({
          shopper_identity: shopperIdentity,
          shopper_name: shopperName,
          body: payload.body,
          interactive_action: payload.interactive_action,
          process_sync: true,
        }),
      }),
    onSuccess: (data) => {
      setMessages(data.messages);
      setConvMode(data.mode);
      setConvLang(data.language);
      setConvId(data.conversation_id);
      setInputText("");
      setErrorMsg(null);
      queryClient.invalidateQueries({ queryKey: ["orders"] });
      queryClient.invalidateQueries({ queryKey: ["variants"] });
      queryClient.invalidateQueries({ queryKey: ["chats"] });
    },
    onError: (err: Error) => {
      setErrorMsg(err.message);
    },
  });

  const handleSend = (e: React.FormEvent) => {
    e.preventDefault();
    if (!inputText.trim()) return;
    sendMutation.mutate({ body: inputText.trim() });
  };

  return (
    <div className="max-w-5xl mx-auto space-y-4">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
        <div>
          <h1 className="text-xl font-bold text-[#141c17]">
            Isolated WhatsApp Chat Simulator
          </h1>
          <p className="text-sm text-[#4c5d53]">
            Exercises the exact LangGraph agent, PostgreSQL checkout, row locks,
            and outbox pipeline without sending external WhatsApp messages.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Button
            variant="secondary"
            size="sm"
            onClick={() => startDemoMutation.mutate()}
            disabled={startDemoMutation.isPending}
          >
            <RotateCcw className="w-3.5 h-3.5" /> New Demo Shopper
          </Button>
          <Button
            variant="outline"
            size="sm"
            onClick={() => {
              setShopperIdentity("+447700900202");
              setShopperName("Amelia Clarke (Shopper 2)");
              setMessages([]);
              setConvId(null);
              setConvMode("ai");
            }}
          >
            <UserCheck className="w-3.5 h-3.5" /> Switch to Shopper 2
          </Button>
        </div>
      </div>

      {/* Shopper Identity Bar */}
      <Card className="p-3 flex flex-wrap items-center gap-3">
        <div className="flex-1 min-w-[160px]">
          <label className="block text-[11px] font-semibold text-[#4c5d53] mb-1">
            Shopper WhatsApp Number
          </label>
          <Input
            value={shopperIdentity}
            onChange={(e) => setShopperIdentity(e.target.value)}
          />
        </div>
        <div className="flex-1 min-w-[160px]">
          <label className="block text-[11px] font-semibold text-[#4c5d53] mb-1">
            Shopper Profile Name
          </label>
          <Input
            value={shopperName}
            onChange={(e) => setShopperName(e.target.value)}
          />
        </div>
        <div className="flex items-center gap-2 pt-4">
          <Badge variant={convMode === "ai" ? "green" : "amber"}>
            Mode: {convMode === "ai" ? "AI Active" : "Handed Over to Staff"}
          </Badge>
          <Badge variant="neutral">
            <Globe className="w-3 h-3 mr-1" />
            {convLang.toUpperCase()}
          </Badge>
        </div>
      </Card>

      {/* Quick International Demo Prompts */}
      <div className="flex flex-wrap gap-1.5">
        {DEMO_PRESETS.map((p) => (
          <button
            key={p.label}
            type="button"
            onClick={() => sendMutation.mutate({ body: p.text })}
            disabled={sendMutation.isPending}
            className="text-xs px-2.5 py-1.5 rounded-full bg-white border border-[#cfd8d3] text-[#24322a] hover:border-[#14532d] hover:bg-[#e9f5ee] transition-colors cursor-pointer"
          >
            <Sparkles className="w-3 h-3 inline mr-1 text-[#14532d]" />
            {p.label}
          </button>
        ))}
      </div>

      {/* Chat Transcript */}
      <Card className="flex flex-col h-[480px]">
        <div className="px-4 py-2.5 border-b border-[#dfe5e1] bg-[#f7f8f7] flex items-center justify-between text-xs text-[#4c5d53]">
          <span>
            Simulated WhatsApp thread{" "}
            {convId ? `(${convId.slice(0, 8)})` : "(ready)"}
          </span>
          <span>Automatic text direction (LTR/RTL) per message</span>
        </div>

        <div className="flex-1 overflow-y-auto p-4 space-y-3 bg-[#f4f7f5]">
          {messages.length === 0 && (
            <div className="h-full flex items-center justify-center text-sm text-[#5c6f64] text-center px-4">
              Send a message below or click a quick international demo prompt above
              to start a guided UK/EU/US/AU purchase walkthrough.
            </div>
          )}

          {messages.map((m) => {
            const isShopper = m.direction === "inbound";
            return (
              <div
                key={m.id}
                className={`flex flex-col ${
                  isShopper ? "items-end" : "items-start"
                }`}
              >
                <div
                  dir="auto"
                  className={`max-w-[85%] sm:max-w-[75%] rounded-lg px-3.5 py-2.5 text-sm whitespace-pre-wrap shadow-2xs ${
                    isShopper
                      ? "bg-[#14532d] text-white"
                      : "bg-white border border-[#dfe5e1] text-[#141c17]"
                  }`}
                >
                  {m.body}

                  {/* Interactive Confirm / Edit / Cancel Buttons */}
                  {!isShopper &&
                    m.interactive_payload?.buttons &&
                    m.interactive_payload.buttons.length > 0 && (
                      <div className="mt-3 pt-2.5 border-t border-[#eef2ef] flex flex-wrap gap-2">
                        {m.interactive_payload.buttons.map((btn) => (
                          <Button
                            key={btn.id}
                            size="sm"
                            variant={
                              btn.action === "confirm"
                                ? "primary"
                                : btn.action === "cancel"
                                ? "danger"
                                : "outline"
                            }
                            disabled={sendMutation.isPending}
                            onClick={() =>
                              sendMutation.mutate({
                                body: btn.title,
                                interactive_action: btn.id,
                              })
                            }
                          >
                            {btn.title}
                          </Button>
                        ))}
                      </div>
                    )}
                </div>
                <span className="text-[11px] text-[#6b7b72] mt-1 px-1">
                  {m.sender_type} · {m.delivery_status} ·{" "}
                  {new Date(m.created_at).toLocaleTimeString()}
                </span>
              </div>
            );
          })}
        </div>

        {errorMsg && (
          <div className="px-4 py-2 text-xs bg-[#fee2e2] text-[#991b1b] border-t border-[#fecaca]">
            {errorMsg}
          </div>
        )}

        <form
          onSubmit={handleSend}
          className="p-3 border-t border-[#dfe5e1] bg-white flex items-center gap-2"
        >
          <Input
            placeholder="Type as the shopper (English, German, French, or RTL)..."
            value={inputText}
            onChange={(e) => setInputText(e.target.value)}
            disabled={sendMutation.isPending}
          />
          <Button type="submit" disabled={sendMutation.isPending || !inputText.trim()}>
            <Send className="w-4 h-4" />
            <span>{sendMutation.isPending ? "Sending..." : "Send"}</span>
          </Button>
        </form>
      </Card>
    </div>
  );
}
