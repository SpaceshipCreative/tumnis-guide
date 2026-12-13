import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { expect, test, vi } from "vitest";

import { server } from "../../test/msw/server";
import { SetupPage } from "./SetupPage";

test("[P0-13][SEC-1][UX 11] T-P0-13-42 setup must recover after a network error and explain password length up front", async () => {
  server.use(http.post("*/v1/setup", () => HttpResponse.error()));
  const user = userEvent.setup();
  render(<SetupPage onDone={vi.fn()} />);
  const password = screen.getByLabelText("Password");
  expect(password).toHaveAccessibleDescription(/12 characters/);
  await user.type(screen.getByLabelText("Email"), "owner@example.org");
  await user.type(password, "example password");
  const submit = screen.getByRole("button", { name: "Continue" });
  await user.click(submit);
  expect(await screen.findByRole("alert")).toHaveTextContent(/try again/i);
  expect(submit).toBeEnabled();
  expect(password).toHaveValue("example password");
});
