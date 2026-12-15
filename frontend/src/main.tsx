// The app (P0-22): the generated client configured once, one QueryClient, the router
// and the service worker. The live socket opens in the shell once signed in (APP-11).
import "./lib/zodConfig";
// Inter, self-hosted (DS-01): the variable weight axis, normal style; each script's file
// loads only when the page uses it (unicode-range).
import "@fontsource-variable/inter/wght.css";
import "./styles.css";

import { QueryClientProvider } from "@tanstack/react-query";
import { RouterProvider } from "@tanstack/react-router";
import { lazy, StrictMode, Suspense } from "react";
import { createRoot } from "react-dom/client";

import { configureClient } from "./lib/client";
import { setUnauthorizedHandler } from "./lib/fetch";
import { appHotkeys, installHotkeys } from "./lib/hotkeys";
import { forgetProjects, trackKnownProjects } from "./lib/knownProjects";
import { registerServiceWorker } from "./lib/serviceWorker";
import { PUBLIC_PATHS, sessionProbeOptions } from "./lib/session";
import { createQueryClient } from "./queryClient";
import { createAppRouter } from "./router";

configureClient();
const queryClient = createQueryClient();

// Picker runs in its own document. Keep the project shell, live connection,
// hotkeys and client-side navigation out of that page.
const PickerPage = lazy(() => import("./components/knowledge/GooglePicker"));

function startApp() {
  const router = createAppRouter({ queryClient });
  setUnauthorizedHandler(() => {
    forgetProjects();
    queryClient.removeQueries({ queryKey: sessionProbeOptions().queryKey });
    if (router.state.location.pathname !== "/login") {
      void router.navigate({ to: "/login", replace: true });
    }
  });
  trackKnownProjects(queryClient);
  installHotkeys(
    appHotkeys,
    () => !PUBLIC_PATHS.has(router.state.location.pathname),
  );
  registerServiceWorker();
  return <RouterProvider router={router} />;
}

const root = document.getElementById("root");
if (root) {
  createRoot(root).render(
    <StrictMode>
      <QueryClientProvider client={queryClient}>
        {window.location.pathname === "/google-picker" ? (
          <Suspense fallback={<p role="status">Loading Google Docs…</p>}>
            <PickerPage />
          </Suspense>
        ) : (
          startApp()
        )}
      </QueryClientProvider>
    </StrictMode>,
  );
}
