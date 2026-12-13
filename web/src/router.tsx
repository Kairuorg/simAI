import { QueryClient } from "@tanstack/react-query";
import {
  createRootRouteWithContext,
  createRoute,
  createRouter,
  Outlet,
  redirect,
} from "@tanstack/react-router";
import { LoginPage, SetupPage } from "@/routes/auth-pages";
import { TodayPage } from "@/routes/today";
import { api } from "@/lib/api";

interface RouterContext {
  queryClient: QueryClient;
}

const rootRoute = createRootRouteWithContext<RouterContext>()({ component: Outlet });

async function setupRequired(qc: QueryClient): Promise<boolean> {
  const status = await qc.ensureQueryData({ queryKey: ["setup-status"], queryFn: api.setupStatus });
  return status.setup_required;
}

const indexRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/",
  beforeLoad: async ({ context }) => {
    if (await setupRequired(context.queryClient)) throw redirect({ to: "/setup" });
    const me = await context.queryClient.ensureQueryData({ queryKey: ["me"], queryFn: api.me });
    if (!me) throw redirect({ to: "/login" });
  },
  component: TodayPage,
});

const loginRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/login",
  beforeLoad: async ({ context }) => {
    if (await setupRequired(context.queryClient)) throw redirect({ to: "/setup" });
  },
  component: LoginPage,
});

const setupRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/setup",
  beforeLoad: async ({ context }) => {
    if (!(await setupRequired(context.queryClient))) throw redirect({ to: "/login" });
  },
  component: SetupPage,
});

export function buildRouter(queryClient: QueryClient) {
  return createRouter({
    routeTree: rootRoute.addChildren([indexRoute, loginRoute, setupRoute]),
    context: { queryClient },
    defaultPendingComponent: () => null,
  });
}

declare module "@tanstack/react-router" {
  interface Register {
    router: ReturnType<typeof buildRouter>;
  }
}
