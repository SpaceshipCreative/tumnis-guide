import { useState, type ReactNode } from "react";

import { BrandMark } from "../common/icons";
import { CARD } from "../common/ui";
import { TITLE } from "./styles";

// A failed fetch has no problem response. Release the form on either failure
// and let the user retry it explicitly, preserving the step and their input.
export function useAuthSubmission() {
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  async function submit(send: () => Promise<void>) {
    if (busy) return;
    setError(null);
    setBusy(true);
    try {
      await send();
    } catch {
      setError(
        "We couldn't reach Tumnis. Check your connection and try again.",
      );
    } finally {
      setBusy(false);
    }
  }
  return { busy, error, setError, submit };
}

export function AuthFrame({
  title,
  children,
}: {
  title: string;
  children: ReactNode;
}) {
  return (
    <div className="mx-auto flex min-h-[85dvh] max-w-[26rem] flex-col justify-center py-6">
      <div className={`${CARD} overflow-hidden`}>
        <div className="relative flex h-28 items-start gap-2 overflow-hidden bg-accent-soft p-6 text-lg font-semibold tracking-tight sm:h-32 sm:p-8">
          <BrandMark />
          <span className="leading-8">Tumnis Guide</span>
          <svg
            aria-hidden="true"
            viewBox="0 0 420 125"
            preserveAspectRatio="xMaxYMax slice"
            className="absolute inset-0 size-full text-accent"
          >
            <circle cx="339" cy="53" r="36" fill="currentColor" opacity=".08" />
            <circle cx="339" cy="53" r="26" fill="currentColor" opacity=".13" />
            <circle cx="339" cy="53" r="17" fill="var(--tg-surface)" />
            <path
              d="M0 97 64 75 96 84 137 70 188 91 277 36 341 79 405 46 420 55V125H0Z"
              fill="currentColor"
              opacity=".14"
            />
            <path
              d="M0 87 49 96 108 79 184 103 269 60 322 89 364 68 420 83V125H0Z"
              fill="currentColor"
              opacity=".26"
            />
            <path
              d="M0 99Q62 81 141 102T313 98L420 67V125H0Z"
              fill="currentColor"
              opacity=".48"
            />
            <path
              d="M0 122Q91 98 178 114T355 102L420 85V125H0Z"
              fill="currentColor"
              opacity=".82"
            />
            <path
              transform="translate(44 -10)"
              d="m226 46 5 3 5-3m5-12 7 4 7-4m-35-3 3 2 3-2"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.6"
              strokeLinecap="round"
            />
          </svg>
        </div>
        <div className="flex flex-col gap-5 p-6 sm:p-8">
          <h1 className={TITLE}>{title}</h1>
          {children}
        </div>
      </div>
    </div>
  );
}
