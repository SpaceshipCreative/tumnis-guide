import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { expect, test, vi } from "vitest";

import { server } from "../../test/msw/server";
import { SetupPage } from "./SetupPage";

test("[P0-13][SEC-1][FR-9.2] T-P0-13-31 setup accepts a spaced TOTP with a leading zero and rejects malformed codes", async () => {
  const sent: unknown[] = [];
  server.use(
    http.post("*/v1/setup", () =>
      HttpResponse.json({
        setup_token: "setup",
        otpauth_uri: "otpauth://totp/example?secret=EXAMPLE",
      }),
    ),
    http.post("*/v1/setup/totp", async ({ request }) => {
      sent.push(await request.json());
      return new HttpResponse(null, { status: 204 });
    }),
  );
  const user = userEvent.setup();
  const onDone = vi.fn();
  render(<SetupPage onDone={onDone} />);
  await user.type(screen.getByLabelText("Email"), "owner@example.org");
  await user.type(screen.getByLabelText("Password"), "example password");
  await user.click(screen.getByRole("button", { name: "Continue" }));
  const field = await screen.findByLabelText("Authentication code");
  const verify = screen.getByRole("button", { name: "Verify" });

  for (const value of ["", "12345", "1234567", "123x456"]) {
    await user.clear(field);
    if (value) await user.type(field, value);
    await user.click(verify);
    expect(screen.getByRole("alert")).toHaveTextContent(/6 digits|6-digit/i);
    expect(sent).toHaveLength(0);
  }

  await user.clear(field);
  await user.paste(" 012 345 ");
  expect(screen.queryByRole("alert")).toBeNull();
  await user.click(verify);
  await waitFor(() => {
    expect(onDone).toHaveBeenCalledOnce();
  });
  expect(sent).toEqual([{ setup_token: "setup", code: "012345" }]);
});
