"use client";

import React, { useState } from "react";
import { useRouter } from "next/navigation";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";
import { ShieldCheck, Globe } from "lucide-react";
import { apiFetch, ApiError, setCsrfToken } from "@/lib/api-client";
import { Button, Card, Input } from "@/components/ui/primitives";
import type { AuthMe } from "@/lib/use-auth";

const loginSchema = z.object({
  email: z.string().email("Enter a valid merchant email address"),
  password: z.string().min(4, "Password is required"),
});

type LoginFormValues = z.infer<typeof loginSchema>;

export default function LoginPage() {
  const router = useRouter();
  const [serverError, setServerError] = useState<string | null>(null);
  const {
    register,
    handleSubmit,
    formState: { errors, isSubmitting },
  } = useForm<LoginFormValues>({
    resolver: zodResolver(loginSchema),
    defaultValues: { email: "owner@northgate-uk.demo", password: "" },
  });

  const onSubmit = async (values: LoginFormValues) => {
    setServerError(null);
    try {
      const me = await apiFetch<AuthMe>("/api/v1/auth/login", {
        method: "POST",
        body: JSON.stringify(values),
      });
      setCsrfToken(me.csrf_token);
      router.push("/");
    } catch (err) {
      if (err instanceof ApiError) {
        setServerError(err.message);
      } else {
        setServerError("Unable to reach the CommercePilot API.");
      }
    }
  };

  return (
    <div className="min-h-screen bg-[#f7f8f7] flex items-center justify-center p-4">
      <Card className="w-full max-w-md p-6 space-y-5">
        <div className="space-y-1.5">
          <div className="inline-flex items-center gap-1.5 text-xs font-semibold text-[#14532d] bg-[#e9f5ee] px-2.5 py-1 rounded-full">
            <Globe className="w-3.5 h-3.5" /> International Merchant Portal
          </div>
          <h1 className="text-xl font-bold text-[#141c17]">
            Sign in to CommercePilot AI
          </h1>
          <p className="text-sm text-[#4c5d53]">
            WhatsApp sales automation &amp; order operations for UK, USA, Australia,
            Germany, and European retailers.
          </p>
        </div>

        <form onSubmit={handleSubmit(onSubmit)} className="space-y-4" noValidate>
          <div className="space-y-1">
            <label
              htmlFor="email"
              className="block text-xs font-semibold text-[#2d3b33]"
            >
              Work email
            </label>
            <Input
              id="email"
              type="email"
              autoComplete="email"
              aria-invalid={Boolean(errors.email)}
              {...register("email")}
            />
            {errors.email && (
              <p role="alert" className="text-xs text-[#b91c1c]">
                {errors.email.message}
              </p>
            )}
          </div>

          <div className="space-y-1">
            <label
              htmlFor="password"
              className="block text-xs font-semibold text-[#2d3b33]"
            >
              Password
            </label>
            <Input
              id="password"
              type="password"
              autoComplete="current-password"
              aria-invalid={Boolean(errors.password)}
              {...register("password")}
            />
            {errors.password && (
              <p role="alert" className="text-xs text-[#b91c1c]">
                {errors.password.message}
              </p>
            )}
          </div>

          {serverError && (
            <div
              role="alert"
              className="text-xs bg-[#fee2e2] text-[#991b1b] border border-[#fecaca] rounded-md px-3 py-2"
            >
              {serverError}
            </div>
          )}

          <Button
            type="submit"
            size="lg"
            className="w-full"
            disabled={isSubmitting}
          >
            {isSubmitting ? "Signing in..." : "Sign in"}
          </Button>
        </form>

        <div className="border-t border-[#dfe5e1] pt-4 text-xs text-[#4c5d53] space-y-1.5">
          <div className="flex items-center gap-1.5 font-medium text-[#141c17]">
            <ShieldCheck className="w-4 h-4 text-[#14532d]" />
            Local demo credentials
          </div>
          <p>
            Generated locally during database seeding. Retrieve them from{" "}
            <code className="bg-[#f1f4f2] px-1.5 py-0.5 rounded text-[#141c17]">
              .demo-credentials.json
            </code>{" "}
            (UK store: <code>owner@northgate-uk.demo</code>, Berlin store:{" "}
            <code>owner@atelier-berlin.demo</code>).
          </p>
        </div>
      </Card>
    </div>
  );
}
