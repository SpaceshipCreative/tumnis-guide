import { screen, within } from "@testing-library/react";
import { expect, test } from "vitest";

import { renderRoute } from "../../test/render";

test.fails(
  "[P5-07][FR-3.9][FR-15.3] T-P5-07-07 the header and search box both advertise knowledge",
  async () => {
    const { user } = await renderRoute("/", { viewport: "laptop" });
    const trigger = await screen.findByRole("button", { name: "Search" });
    expect(trigger).toHaveTextContent(/tasks, projects and knowledge/i);
    await user.click(trigger);
    const dialog = await screen.findByRole("dialog", { name: "Search" });
    expect(within(dialog).getByRole("searchbox")).toHaveAttribute(
      "placeholder",
      expect.stringMatching(/tasks, projects and knowledge/i),
    );
  },
);
