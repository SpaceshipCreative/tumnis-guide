// Sign in (P0-13, SEC-1): the password step, then the authentication code. Restyled
// and routed at /login by P0-22.
import { useState } from "react";

import { apiFetch, problemDetail } from "../../lib/fetch";
import { AuthenticationCodeField } from "./AuthenticationCodeField";
import { AuthFrame, useAuthSubmission } from "./AuthFrame";
import { BUTTON, ERROR, FORM, INPUT, LABEL } from "./styles";

type Step = { kind: "password" } | { kind: "code"; preauth: string };

export function LoginPage({ onSignedIn }: { onSignedIn: () => void }) {
  const [step, setStep] = useState<Step>({ kind: "password" });
  const [returning, setReturning] = useState(false);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const { busy, error, setError, submit } = useAuthSubmission();

  async function submitPassword() {
    const response = await apiFetch("/v1/auth/login", {
      method: "POST",
      body: JSON.stringify({ email, password }),
    });
    if (!response.ok) {
      setError(await problemDetail(response));
      return;
    }
    const body = (await response.json()) as { preauth: string };
    setPassword("");
    setStep({ kind: "code", preauth: body.preauth });
  }

  async function submitCode() {
    if (step.kind !== "code") return;
    const response = await apiFetch("/v1/auth/totp", {
      method: "POST",
      body: JSON.stringify({ preauth: step.preauth, code }),
    });
    if (!response.ok) {
      setError(await problemDetail(response));
      return;
    }
    onSignedIn();
  }

  return (
    <AuthFrame
      title={step.kind === "password" ? "Sign in" : "Two-step verification"}
    >
      {step.kind === "password" ? (
        <form
          aria-label="Sign in"
          className={FORM}
          onSubmit={(e) => {
            e.preventDefault();
            void submit(submitPassword);
          }}
        >
          <label className={LABEL}>
            Email
            <input
              className={INPUT}
              type="email"
              autoComplete="username"
              required
              value={email}
              onChange={(e) => {
                setEmail(e.target.value);
              }}
            />
          </label>
          <label className={LABEL}>
            Password
            <input
              className={INPUT}
              type="password"
              autoComplete="current-password"
              autoFocus={returning}
              required
              value={password}
              onChange={(e) => {
                setPassword(e.target.value);
              }}
            />
          </label>
          <button type="submit" className={BUTTON} disabled={busy}>
            {busy ? "Signing in…" : "Sign in"}
          </button>
        </form>
      ) : (
        <form
          aria-label="Two-step verification"
          className={FORM}
          onSubmit={(e) => {
            e.preventDefault();
            void submit(submitCode);
          }}
        >
          <AuthenticationCodeField
            code={code}
            setCode={setCode}
            setError={setError}
          />
          <button type="submit" className={BUTTON} disabled={busy}>
            {busy ? "Verifying…" : "Verify"}
          </button>
          <button
            type="button"
            disabled={busy}
            className="min-h-11 text-sm font-medium text-accent hover:underline"
            onClick={() => {
              setStep({ kind: "password" });
              setError(null);
              setCode("");
              setReturning(true);
            }}
          >
            Back to sign in
          </button>
        </form>
      )}
      {error !== null && (
        <p role="alert" className={ERROR}>
          {error}
        </p>
      )}
    </AuthFrame>
  );
}
