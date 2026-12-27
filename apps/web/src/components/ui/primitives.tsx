import React from "react";
import { cn } from "@/lib/utils";

interface ButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: "primary" | "secondary" | "outline" | "danger" | "ghost";
  size?: "sm" | "md" | "lg";
}

export function Button({
  variant = "primary",
  size = "md",
  className,
  ...props
}: ButtonProps) {
  const variants = {
    primary:
      "bg-[#14532d] text-white hover:bg-[#166534] border border-transparent shadow-xs",
    secondary:
      "bg-[#e9f5ee] text-[#14532d] hover:bg-[#d6ecdf] border border-[#c5e2d0]",
    outline:
      "bg-white text-[#141c17] hover:bg-[#f1f4f2] border border-[#cfd8d3]",
    danger:
      "bg-[#b91c1c] text-white hover:bg-[#991b1b] border border-transparent",
    ghost: "bg-transparent text-[#3d4d44] hover:bg-[#eef2ef] border border-transparent",
  };
  const sizes = {
    sm: "h-8 px-2.5 text-xs font-medium rounded-md",
    md: "h-9 px-3.5 text-sm font-medium rounded-md",
    lg: "h-10 px-4 text-sm font-semibold rounded-md",
  };
  return (
    <button
      className={cn(
        "inline-flex items-center justify-center gap-1.5 transition-colors disabled:opacity-50 disabled:cursor-not-allowed cursor-pointer",
        variants[variant],
        sizes[size],
        className
      )}
      {...props}
    />
  );
}

export function Card({
  className,
  ...props
}: React.HTMLAttributes<HTMLDivElement>) {
  return (
    <div
      className={cn(
        "bg-white border border-[#dfe5e1] rounded-lg shadow-[0_1px_2px_rgba(20,28,23,0.03)]",
        className
      )}
      {...props}
    />
  );
}

export function Badge({
  variant = "neutral",
  className,
  ...props
}: React.HTMLAttributes<HTMLSpanElement> & {
  variant?: "neutral" | "green" | "amber" | "red" | "blue";
}) {
  const styles = {
    neutral: "bg-[#f1f4f2] text-[#3a4a41] border-[#dfe5e1]",
    green: "bg-[#e9f5ee] text-[#14532d] border-[#bfe2cd]",
    amber: "bg-[#fef3c7] text-[#92400e] border-[#fde68a]",
    red: "bg-[#fee2e2] text-[#991b1b] border-[#fecaca]",
    blue: "bg-[#e0f2fe] text-[#075985] border-[#bae6fd]",
  };
  return (
    <span
      className={cn(
        "inline-flex items-center px-2 py-0.5 text-xs font-medium rounded-full border whitespace-nowrap",
        styles[variant],
        className
      )}
      {...props}
    />
  );
}

export function Input({
  className,
  ...props
}: React.InputHTMLAttributes<HTMLInputElement>) {
  return (
    <input
      className={cn(
        "w-full h-9 px-3 text-sm bg-white border border-[#cfd8d3] rounded-md text-[#141c17] placeholder:text-[#7c8c83] focus:border-[#14532d] focus:outline-none",
        className
      )}
      {...props}
    />
  );
}

export function Select({
  className,
  ...props
}: React.SelectHTMLAttributes<HTMLSelectElement>) {
  return (
    <select
      className={cn(
        "h-9 px-3 text-sm bg-white border border-[#cfd8d3] rounded-md text-[#141c17] focus:border-[#14532d] focus:outline-none",
        className
      )}
      {...props}
    />
  );
}

export function Textarea({
  className,
  ...props
}: React.TextareaHTMLAttributes<HTMLTextAreaElement>) {
  return (
    <textarea
      className={cn(
        "w-full p-2.5 text-sm bg-white border border-[#cfd8d3] rounded-md text-[#141c17] placeholder:text-[#7c8c83] focus:border-[#14532d] focus:outline-none",
        className
      )}
      {...props}
    />
  );
}
