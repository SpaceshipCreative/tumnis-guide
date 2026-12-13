import { useId } from "react";

import { INPUT, LABEL } from "./styles";

interface Props {
  code: string;
  setCode: (code: string) => void;
  setError: (error: string | null) => void;
}

export function AuthenticationCodeField({ code, setCode, setError }: Props) {
  const hint = useId();
  return (
    <div className="flex flex-col gap-1">
      <label className={LABEL}>
        Authentication code
        <input
          className={INPUT}
          autoFocus
          inputMode="numeric"
          autoComplete="one-time-code"
          aria-describedby={hint}
          pattern="[0-9]{6}"
          required
          value={code}
          onChange={(event) => {
            // Authenticator apps may group digits with spaces. The browser
            // checks the pattern before it calls the form's submit handler.
            setCode(event.currentTarget.value.replace(/\s/gu, ""));
            setError(null);
          }}
          onInvalid={(event) => {
            event.preventDefault();
            event.currentTarget.focus();
            setError(
              /[a-z]/i.test(code)
                ? "Add the setup key to your authenticator app, then enter the 6-digit code it shows."
                : "Enter exactly 6 digits from your authenticator app.",
            );
          }}
        />
      </label>
      <p id={hint} className="text-sm text-muted">
        Enter the current 6-digit code from your authenticator app.
      </p>
    </div>
  );
}
