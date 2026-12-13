// Regression cases from the UI audit. Each runs on the phone and the laptop.
import {
  expect,
  openProject,
  openShell,
  projectCardNamed,
  projectIdByName,
  recordWrites,
  scrollsSideways,
  seedUser,
  test,
} from "../fixtures";

test(
  "T-P0-13-41 a dropped connection must not strand sign-in",
  { tag: ["@P0-13", "@SEC-1", "@UX-11"] },
  async ({ page, seededApp }) => {
    const user = seedUser();
    await page.goto(`${seededApp.baseURL}/login`);
    await page.getByLabel("Email").fill(user.email);
    await page.getByLabel("Password").fill(user.password);
    await page.route("**/v1/auth/login", (route) => route.abort(), {
      times: 1,
    });
    const submit = page.getByRole("button", { name: "Sign in" });
    await submit.click();
    await expect(page.getByRole("alert")).toContainText(/try again/i);
    await expect(submit).toBeEnabled();
    expect((await submit.boundingBox())?.height).toBeGreaterThanOrEqual(44);
    await submit.click();
    await expect(page.getByLabel("Authentication code")).toBeFocused();
    await page.getByRole("button", { name: "Back to sign in" }).click();
    await expect(page.getByLabel("Email")).toHaveValue(user.email);
    await expect(page.getByLabel("Password")).toHaveValue("");
    await expect(page.getByLabel("Password")).toBeFocused();
  },
);

test(
  "T-P0-25-41 Quick add has a pointer target outside the work area and offers projects before typing",
  { tag: ["@P0-25", "@FR-3.3", "@UX-11"] },
  async ({ signedInPage: page }, testInfo) => {
    await page.goto("/tasks");
    const bar =
      testInfo.project.name === "phone"
        ? page.getByRole("navigation", { name: "Primary" })
        : page.getByRole("banner");
    const add = bar.getByRole("button", { name: "Quick add" });
    await expect(add).toBeVisible();
    await add.click();
    const picker = page.getByRole("combobox", { name: "Project" });
    await picker.focus();
    const acme = page.getByRole("option", { name: "Acme brand refresh" });
    await expect(acme).toBeVisible();
    expect((await acme.boundingBox())?.height).toBeGreaterThanOrEqual(44);
    await acme.click();
    await expect(picker).toHaveValue("Acme brand refresh");
    await page.keyboard.press("Escape");
    await expect(add).toBeFocused();
  },
);

test(
  "T-P0-26-41 a nested Settings page loses its active destination and tab title",
  { tag: ["@P0-26", "@UX-11"] },
  async ({ page }) => {
    await openShell(page, "/settings/working-hours");
    const nav = page.getByRole("navigation", { name: "Primary" });
    await expect(nav.getByRole("link", { name: "Settings" })).toHaveAttribute(
      "aria-current",
      "page",
    );
    await expect(page).toHaveTitle(/Working hours.*Tumnis Guide/);
    await nav.getByRole("link", { name: "Tasks" }).click();
    await expect(page).toHaveTitle(/Tasks.*Tumnis Guide/);
    await expect(
      nav.getByRole("link", { name: "Settings" }),
    ).not.toHaveAttribute("aria-current");
    expect(await scrollsSideways(page)).toBe(false);
  },
);

test(
  "T-P0-23-41 Today must open details without starting a task",
  { tag: ["@P0-23", "@FR-1.2", "@UX-1"] },
  async ({ page }) => {
    await openShell(page);
    const writes = recordWrites(page, /\/status$/);
    const today = page.getByRole("region", { name: "Today", exact: true });
    const task = today.getByRole("link", { name: "Outline lesson one" });
    await expect(task).toBeVisible();
    await task.click();
    await expect(page).toHaveURL(/\/\?task=/);
    await expect(
      page.getByRole("textbox", { name: "Title", exact: true }),
    ).toHaveValue("Outline lesson one");
    expect(writes).toHaveLength(0);
  },
);

test(
  "T-P0-23-42 project health and open counts need usable targets",
  { tag: ["@P0-23", "@FR-1.1", "@UX-11"] },
  async ({ page }) => {
    await openShell(page);
    const name = "Acme brand refresh";
    const id = await projectIdByName(page.request, name);
    const card = projectCardNamed(page, name);
    const project = card.getByRole("link", { name, exact: true });
    await expect(project).toBeVisible();
    expect((await project.boundingBox())?.height).toBeGreaterThanOrEqual(44);
    const open = card.getByRole("link", { name: /open/i });
    await open.click();
    await expect(page).toHaveURL(`/projects/${id}`);
    await expect(
      page.getByRole("heading", { name, exact: true }),
    ).toBeVisible();
  },
);

test(
  "T-P0-24-41 project and status filters must be visible, combinable and reversible",
  { tag: ["@P0-24", "@FR-3.7", "@UX-11"] },
  async ({ page }) => {
    await openShell(page, "/tasks?status=today");
    const status = page.getByRole("combobox", { name: "Status" });
    const project = page.getByRole("combobox", { name: "Project" });
    await expect(status).toHaveValue("today");
    const id = await projectIdByName(page.request, "Acme brand refresh");
    await project.selectOption(id);
    const list = page.getByRole("list", { name: "Tasks" });
    await expect(list.getByRole("listitem")).toHaveCount(1);
    await expect(list).toContainText("Send logo drafts to Acme");
    await page.reload();
    await expect(project).toHaveValue(id);
    await expect(status).toHaveValue("today");
    const task = list.getByRole("link", { name: "Send logo drafts to Acme" });
    await expect(task).toBeVisible();
    expect((await task.boundingBox())?.height).toBeGreaterThanOrEqual(44);
    expect(await scrollsSideways(page)).toBe(false);
    await page.getByRole("link", { name: "Show all" }).click();
    await expect(page).toHaveURL("/tasks");
    await expect(list).toContainText("Outline lesson one");
  },
);

test(
  "T-P0-24-42 the project composer needs a visible submit action in both modes",
  { tag: ["@P0-24", "@FR-3.3", "@UX-11"] },
  async ({ page }) => {
    await openProject(page, "Acme brand refresh");
    const composer = page.getByRole("form", { name: "Composer" });
    const add = composer.getByRole("button", { name: "Add task" });
    await expect(add).toBeDisabled();
    await composer.getByRole("button", { name: "Ask the agent" }).click();
    await expect(
      composer.getByRole("button", { name: "Send question" }),
    ).toBeDisabled();
    await composer.getByRole("button", { name: "Ask the agent" }).click();
    await composer
      .getByRole("textbox", { name: "New task" })
      .fill("Review the layout");
    await add.click();
    await expect(
      page.getByText("Review the layout", { exact: true }).first(),
    ).toBeVisible();
    expect(await scrollsSideways(page)).toBe(false);
  },
);

test(
  "T-P0-25-42 palette results need a way to reach the full filtered search",
  { tag: ["@P0-25", "@FR-3.9", "@UX-7"] },
  async ({ page }) => {
    await openShell(page);
    await page.getByRole("button", { name: "Search", exact: true }).click();
    const palette = page.getByRole("dialog", { name: "Search" });
    await palette.getByRole("searchbox").fill("Acme");
    const all = palette.getByRole("link", { name: "View all results" });
    await expect(all).toBeVisible();
    await all.click();
    await expect(palette).toHaveCount(0);
    await expect(page.getByRole("searchbox")).toHaveValue("Acme");
    await expect(page.getByRole("radio", { name: "All" })).toBeChecked();
    const hit = page
      .getByRole("list", { name: "Results" })
      .getByRole("link")
      .first();
    await expect(hit).toBeVisible();
    expect((await hit.boundingBox())?.height).toBeGreaterThanOrEqual(44);
  },
);

test(
  "T-P1-13-41 audit 09 a missing review link must never select an unrelated decision",
  { tag: ["@P1-13", "@FR-6.1", "@UX-7"] },
  async ({ page }) => {
    const writes = recordWrites(page, /\/decide$/);
    await openShell(page, "/review?item=00000000-0000-4000-8000-000000000001");
    await expect(page.getByRole("article").first()).toBeVisible();
    await expect(page.getByRole("alert")).toContainText(
      /no longer|unavailable/i,
    );
    await page.keyboard.press("Enter");
    await expect(page.locator("article:focus")).toHaveCount(0);
    expect(writes).toHaveLength(0);
  },
);

test(
  "T-P0-24-43 portrait tablets must fit all project views without a clipped workspace",
  { tag: ["@P0-24", "@FR-2.8", "@UX-11"] },
  async ({ page }, testInfo) => {
    test.skip(testInfo.project.name !== "laptop", "resizes the desktop window");
    await page.setViewportSize({ width: 768, height: 1024 });
    await openProject(page, "Acme brand refresh");
    const composer = page.getByRole("form", { name: "Composer" });
    await expect(composer).toBeVisible();
    expect((await composer.boundingBox())?.width).toBeGreaterThanOrEqual(343);
    expect(await scrollsSideways(page)).toBe(false);
    await expect(page.getByRole("button", { name: "Context" })).toBeVisible();
  },
);

test(
  "T-P0-24-44 even a short AI label needs a thumb-sized target",
  { tag: ["@P0-24", "@FR-3.3", "@UX-11"] },
  async ({ page }, testInfo) => {
    test.skip(testInfo.project.name !== "phone", "phone touch targets");
    await openProject(page, "Acme brand refresh");
    const label = page.getByRole("button", { name: "AI", exact: true }).first();
    await expect(label).toBeVisible();
    expect((await label.boundingBox())?.width).toBeGreaterThanOrEqual(44);
    expect((await label.boundingBox())?.height).toBeGreaterThanOrEqual(44);
  },
);
