"use client";

import React, { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FileText, Search, Upload, AlertTriangle } from "lucide-react";
import { apiFetch, ApiError } from "@/lib/api-client";
import {
  Badge,
  Button,
  Card,
  Input,
  Select,
  Textarea,
} from "@/components/ui/primitives";

interface KnowledgeDoc {
  id: string;
  title: string;
  doc_type: string;
  version: number;
  effective_date: string;
  status: string;
  warning_message: string | null;
  chunk_count: number;
}

interface TestResult {
  sandbox_mode: boolean;
  found: boolean;
  conflict: boolean;
  conflict_reason: string | null;
  passages: {
    title: string;
    version: number;
    effective_date: string;
    section_title: string;
    page_number: number;
    content: string;
  }[];
}

export default function KnowledgePage() {
  const queryClient = useQueryClient();
  const [title, setTitle] = useState("");
  const [docType, setDocType] = useState<"faq" | "size_guide">("faq");
  const [content, setContent] = useState("");
  const [testQuery, setTestQuery] = useState(
    "What is your return and exchange policy?"
  );
  const [testResult, setTestResult] = useState<TestResult | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);

  const { data: docs = [] } = useQuery<KnowledgeDoc[]>({
    queryKey: ["knowledge-docs"],
    queryFn: () => apiFetch<KnowledgeDoc[]>("/api/v1/knowledge/documents"),
  });

  const createFaqMutation = useMutation({
    mutationFn: () =>
      apiFetch("/api/v1/knowledge/faq", {
        method: "POST",
        body: JSON.stringify({
          title,
          doc_type: docType,
          content,
          publish: true,
        }),
      }),
    onSuccess: () => {
      setTitle("");
      setContent("");
      setMsg("Policy document published and indexed.");
      setErr(null);
      queryClient.invalidateQueries({ queryKey: ["knowledge-docs"] });
    },
    onError: (e: unknown) =>
      setErr(e instanceof ApiError ? e.message : "Failed to publish FAQ"),
  });

  const statusMutation = useMutation({
    mutationFn: ({ id, status }: { id: string; status: string }) =>
      apiFetch(`/api/v1/knowledge/documents/${id}/status?new_status=${status}`, {
        method: "POST",
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["knowledge-docs"] });
    },
  });

  const testMutation = useMutation({
    mutationFn: () =>
      apiFetch<TestResult>("/api/v1/knowledge/test", {
        method: "POST",
        body: JSON.stringify({ query: testQuery }),
      }),
    onSuccess: (res) => setTestResult(res),
  });

  const handlePdfUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const fd = new FormData();
    fd.append("title", file.name.replace(/\.[^.]+$/, ""));
    fd.append("publish", "true");
    fd.append("file", file);
    try {
      await apiFetch("/api/v1/knowledge/upload-pdf", {
        method: "POST",
        body: fd,
      });
      setMsg("Document uploaded and parsed.");
      setErr(null);
      queryClient.invalidateQueries({ queryKey: ["knowledge-docs"] });
    } catch (e2) {
      setErr(e2 instanceof ApiError ? e2.message : "Upload failed");
    }
  };

  return (
    <div className="max-w-7xl mx-auto space-y-5">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
        <div>
          <h1 className="text-xl font-bold text-[#141c17]">
            Knowledge Base &amp; Sandbox Testing
          </h1>
          <p className="text-sm text-[#4c5d53]">
            Publish approved FAQs, size guides, and text-based PDFs. Unreadable
            scans are flagged for manual entry. Test mode never sends messages or
            changes stock.
          </p>
        </div>
        <label className="inline-flex items-center gap-1.5 h-9 px-3.5 text-sm font-medium rounded-md bg-white border border-[#cfd8d3] hover:bg-[#f1f4f2] cursor-pointer">
          <Upload className="w-4 h-4" /> Upload Policy PDF / TXT
          <input
            type="file"
            accept=".pdf,.txt,.md"
            onChange={handlePdfUpload}
            className="hidden"
          />
        </label>
      </div>

      {msg && (
        <div className="text-xs bg-[#e9f5ee] text-[#14532d] border border-[#bfe2cd] rounded px-3 py-2">
          {msg}
        </div>
      )}
      {err && (
        <div className="text-xs bg-[#fee2e2] text-[#991b1b] border border-[#fecaca] rounded px-3 py-2">
          {err}
        </div>
      )}

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        {/* Sandbox Prompt Tester */}
        <Card className="p-4 space-y-3">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-semibold">Sandbox Retrieval Tester</h2>
            <Badge variant="blue">No sends · No stock changes</Badge>
          </div>
          <div className="flex gap-2">
            <Input
              value={testQuery}
              onChange={(e) => setTestQuery(e.target.value)}
              placeholder="Ask a policy or sizing question (EN/DE/FR)..."
            />
            <Button
              onClick={() => testMutation.mutate()}
              disabled={testMutation.isPending}
            >
              <Search className="w-4 h-4" /> Test
            </Button>
          </div>

          {testResult && (
            <div className="space-y-2 pt-2">
              {testResult.conflict && (
                <div className="text-xs bg-[#fef3c7] text-[#92400e] border border-[#fde68a] rounded p-2.5 flex items-start gap-2">
                  <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
                  <div>
                    <strong>Conflict detected (will escalate to staff):</strong>{" "}
                    {testResult.conflict_reason}
                  </div>
                </div>
              )}
              {testResult.passages.length === 0 ? (
                <p className="text-xs text-[#5c6f64]">
                  No approved passage matched (assistant will transfer to staff).
                </p>
              ) : (
                testResult.passages.map((p, idx) => (
                  <div
                    key={idx}
                    className="p-3 rounded bg-[#f7f8f7] border border-[#dfe5e1] text-xs space-y-1"
                  >
                    <div className="font-semibold text-[#14532d]">
                      {p.title} v{p.version} · {p.section_title} (p.{p.page_number})
                    </div>
                    <p className="text-[#141c17]">{p.content}</p>
                  </div>
                ))
              )}
            </div>
          )}
        </Card>

        {/* Publish New FAQ / Size Guide */}
        <Card className="p-4 space-y-3">
          <h2 className="text-sm font-semibold">Publish FAQ or Size Guide</h2>
          <div className="flex gap-2">
            <Input
              placeholder="Document title (e.g. UK/EU Shipping FAQ)"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
            />
            <Select
              value={docType}
              onChange={(e) =>
                setDocType(e.target.value as "faq" | "size_guide")
              }
            >
              <option value="faq">FAQ</option>
              <option value="size_guide">Size Guide</option>
            </Select>
          </div>
          <Textarea
            rows={4}
            placeholder="Write approved policy sections separated by blank lines..."
            value={content}
            onChange={(e) => setContent(e.target.value)}
          />
          <Button
            onClick={() => createFaqMutation.mutate()}
            disabled={createFaqMutation.isPending || !title || content.length < 10}
          >
            Publish Approved Source
          </Button>
        </Card>
      </div>

      {/* Document List */}
      <Card className="overflow-hidden">
        <table className="w-full text-sm">
          <thead className="bg-[#f7f8f7] text-xs text-[#4c5d53] border-b border-[#dfe5e1]">
            <tr>
              <th className="text-left px-3 py-2.5 font-semibold">Document</th>
              <th className="text-left px-3 py-2.5 font-semibold">Type / Version</th>
              <th className="text-left px-3 py-2.5 font-semibold">Status</th>
              <th className="text-right px-3 py-2.5 font-semibold">Chunks</th>
              <th className="text-right px-3 py-2.5 font-semibold">Actions</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-[#eef2ef]">
            {docs.map((d) => (
              <tr key={d.id}>
                <td className="px-3 py-2.5">
                  <div className="font-medium flex items-center gap-1.5">
                    <FileText className="w-4 h-4 text-[#14532d]" /> {d.title}
                  </div>
                  {d.warning_message && (
                    <div className="text-xs text-[#b45309] mt-0.5">
                      {d.warning_message}
                    </div>
                  )}
                </td>
                <td className="px-3 py-2.5 text-xs">
                  {d.doc_type} · v{d.version} ({d.effective_date})
                </td>
                <td className="px-3 py-2.5">
                  <Badge
                    variant={
                      d.status === "published"
                        ? "green"
                        : d.status === "needs_manual_entry"
                        ? "red"
                        : "neutral"
                    }
                  >
                    {d.status}
                  </Badge>
                </td>
                <td className="px-3 py-2.5 text-right text-xs">{d.chunk_count}</td>
                <td className="px-3 py-2.5 text-right space-x-1">
                  {d.status !== "published" && d.status !== "needs_manual_entry" && (
                    <Button
                      size="sm"
                      variant="secondary"
                      onClick={() =>
                        statusMutation.mutate({ id: d.id, status: "published" })
                      }
                    >
                      Publish
                    </Button>
                  )}
                  {d.status === "published" && (
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() =>
                        statusMutation.mutate({ id: d.id, status: "retired" })
                      }
                    >
                      Retire
                    </Button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>
    </div>
  );
}
