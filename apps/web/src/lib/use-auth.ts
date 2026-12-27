"use client";

import { useEffect } from "react";
import { useQuery } from "@tanstack/react-query";
import { apiFetch, setCsrfToken } from "@/lib/api-client";

export interface MembershipSummary {
  business_id: string;
  business_slug: string;
  trading_name: string;
  role: string;
  currency: string;
  timezone: string;
  country_code: string;
  status: string;
  is_demo: boolean;
}

export interface AuthMe {
  user_id: string;
  email: string;
  full_name: string;
  is_provider_operator: boolean;
  mfa_enabled: boolean;
  csrf_token: string;
  active_business_id: string | null;
  active_role: string | null;
  llm_provider: string;
  demo_mode: boolean;
  whatsapp_external_sends_enabled: boolean;
  memberships: MembershipSummary[];
}

export function useAuthMe() {
  const q = useQuery<AuthMe>({
    queryKey: ["auth-me"],
    queryFn: () => apiFetch<AuthMe>("/api/v1/auth/me"),
    retry: false,
  });

  useEffect(() => {
    if (q.data?.csrf_token) {
      setCsrfToken(q.data.csrf_token);
    }
  }, [q.data?.csrf_token]);

  return q;
}
