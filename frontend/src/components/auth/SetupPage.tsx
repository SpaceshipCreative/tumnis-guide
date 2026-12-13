// First-run setup (P0-13): the owner's email and password, then the authenticator
// secret shown once and its first code. Restyled and routed at /setup by P0-22.
import { useId, useState } from "react";

import { apiFetch, problemDetail } from "../../lib/fetch";
import { AuthenticationCodeField } from "./AuthenticationCodeField";
import { AuthFrame, useAuthSubmission } from "./AuthFrame";
import { BUTTON, ERROR, FORM, INPUT, LABEL } from "./styles";

interface Started {
  otpauth_uri: string;
  setup_token: string;
}

function secretOf(uri: string): string {
  return new URL(uri).searchParams.get("secret") ?? "";
}

export function SetupPage({ onDone }: { onDone: () => void }) {
  const passwordHint = useId();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [started, setStarted] = useState<Started | null>(null);
  const [code, setCode] = useState("");
  const { busy, error, setError, submit } = useAuthSubmission();

  async function start() {
    const timezone = Intl.DateTimeFormat().resolvedOptions().timeZone;
    const response = await apiFetch("/v1/setup", {
      method: "POST",
      body: JSON.stringify({ email, password, timezone }),
    });
    if (!response.ok) {
      setError(await problemDetail(response));
      return;
    }
    setPassword("");
    setStarted((await response.json()) as Started);
  }

  async function confirm() {
    if (started === null) return;
    const response = await apiFetch("/v1/setup/totp", {
      method: "POST",
      body: JSON.stringify({
        setup_token: started.setup_token,
        code,
      }),
    });
    if (!response.ok) {
      setError(await problemDetail(response));
      return;
    }
    onDone();
  }

  return (
    <AuthFrame title="Set up Tumnis">
      {started === null ? (
        <form
          aria-label="Set up"
          className={FORM}
          onSubmit={(e) => {
            e.preventDefault();
            void submit(start);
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
              autoComplete="new-password"
              minLength={12}
              aria-describedby={passwordHint}
              required
              value={password}
              onChange={(e) => {
                setPassword(e.target.value);
              }}
            />
          </label>
          <p id={passwordHint} className="-mt-3 text-sm text-muted">
            Use at least 12 characters.
          </p>
          <button type="submit" className={BUTTON} disabled={busy}>
            Continue
          </button>
        </form>
      ) : (
        <form
          aria-label="Two-step verification"
          className={FORM}
          onSubmit={(e) => {
            e.preventDefault();
            void submit(confirm);
          }}
        >
          <p>
            Add this account to your authenticator app. It is shown only once.
          </p>
          <p>
            <a
              className="font-medium text-accent underline"
              href={started.otpauth_uri}
            >
              Open in authenticator
            </a>
          </p>
          <p>
            Secret:{" "}
            <code className="break-all">{secretOf(started.otpauth_uri)}</code>
          </p>
          <AuthenticationCodeField
            code={code}
            setCode={setCode}
            setError={setError}
          />
          <button type="submit" className={BUTTON} disabled={busy}>
            Verify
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
